"""
Telegram userbot для поиска вакансий "deck cadet / палубный кадет".

Новая архитектура с очередью задач (Task Queue):
1. Продюсер (Сканер): Быстро обходит диалоги, применяет регулярные выражения и текстовые фильтры.
   Если сообщение подходит, оно мгновенно помещается в асинхронную очередь задач и маркируется
   в БД как "queued". Поток Telethon больше не блокируется ожиданиями нейросетей.
2. Воркер (Обработчик): Фоновая задача, которая непрерывно извлекает сообщения из очереди,
   поочередно отправляет их в асинхронный каскад моделей AI (OpenRouter -> Ollama) и сразу
   отправляет подтвержденные вакансии получателям.
"""
from __future__ import annotations

import asyncio
import datetime
import logging
from typing import AsyncIterator, Optional

from dataclasses import dataclass, field

from telethon import TelegramClient, utils as tl_utils
from telethon.tl.types import Channel, Chat, Message, User
from telethon.tl.custom.dialog import Dialog

from . import ai_classifier, config, filters, notifier_format, storage

logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# Глобальная асинхронная очередь для AI-обработки
ai_queue: asyncio.Queue[dict] = asyncio.Queue()

# Категории, которые приводят к отправке уведомления
_NOTIFY_CATEGORIES = {"vacancy", "uncertain"}


@dataclass
class ScanStats:
    """Статистика одного прохода сканирования истории — для диагностики."""

    dialogs_total: int = 0
    dialogs_scanned: int = 0
    messages_seen: int = 0
    messages_in_range: int = 0
    messages_skipped_old: int = 0
    messages_skipped_processed: int = 0
    messages_filtered_out: int = 0
    messages_queued: int = 0

    def summary(self) -> str:
        return (
            f"диалогов: {self.dialogs_scanned}/{self.dialogs_total}, "
            f"сообщений просмотрено: {self.messages_seen}, "
            f"в окне {config.HISTORY_DEPTH_HOURS}ч: {self.messages_in_range}, "
            f"уже обработано ранее: {self.messages_skipped_processed}, "
            f"отсеяно быстрым фильтром: {self.messages_filtered_out}, "
            f"добавлено в очередь к AI: {self.messages_queued}"
        )


def _entity_title(entity) -> str:
    return getattr(entity, "title", None) or getattr(entity, "first_name", None) or "Без названия"


def _message_link(entity, message_id: int) -> str:
    """Строит ссылку на сообщение (публичную или для приватных через /c/)."""
    username = getattr(entity, "username", None)
    if username:
        return f"https://t.me/{username}/{message_id}"

    try:
        peer_id = tl_utils.get_peer_id(entity)
    except Exception:
        return "—"

    internal_id = str(peer_id)
    if internal_id.startswith("-100"):
        internal_id = internal_id[4:]
    elif internal_id.startswith("-"):
        internal_id = internal_id[1:]
    else:
        return "—"

    return f"https://t.me/c/{internal_id}/{message_id}"


async def _iter_target_dialogs(client: TelegramClient) -> AsyncIterator[Dialog]:
    """Все каналы, группы, супергруппы и чаты — без личных переписок с людьми."""
    async for dialog in client.iter_dialogs():
        entity = dialog.entity

        if isinstance(entity, User):
            continue

        if isinstance(entity, (Channel, Chat)):
            entity_id = getattr(entity, "id", None)
            if entity_id is not None and entity_id in config.EXCLUDED_USER_IDS:
                continue
            yield dialog


async def _resolve_recipients(client: TelegramClient) -> list:
    """Резолвит получателей в InputPeer-сущности при старте."""
    resolved = []
    for user_id, username in config.RECIPIENT_TARGETS:
        entity = None
        if username:
            try:
                entity = await client.get_entity(f"@{username.lstrip('@')}")
            except Exception:
                logger.warning("Не удалось резолвить @%s, пробуем по ID %s", username, user_id)

        if entity is None:
            try:
                entity = await client.get_entity(user_id)
            except Exception:
                logger.error(
                    "Не удалось резолвить получателя (id=%s, username=%s).",
                    user_id, username,
                )
                continue

        resolved.append(entity)

    if not resolved:
        logger.error("Не удалось резолвить ни одного получателя! Уведомления отправляться не будут.")

    return resolved


async def _send_to_recipients(client: TelegramClient, recipients: list, text: str) -> None:
    for entity in recipients:
        try:
            await client.send_message(entity, text, parse_mode=None)
        except Exception:
            logger.exception("Не удалось отправить сообщение получателю %s", _entity_title(entity))


async def ai_worker(client: TelegramClient, recipients: list) -> None:
    """
    Фоновый воркер обработки AI. Извлекает задачи из очереди,
    вызывает асинхронный классификатор и шлет результаты в ЛС.
    """
    logger.info("Фоновый AI-воркер успешно запущен и готов к обработке задач.")
    while True:
        task = await ai_queue.get()
        channel_id = task["channel_id"]
        message_id = task["message_id"]
        text = task["text"]
        channel_title = task["channel_title"]
        message_date = task["message_date"]
        link = task["link"]

        try:
            # Асинхронный вызов каскада нейросетей
            result = await ai_classifier.classify_message(text, channel_title)

            if result is None:
                # В случае полного падения моделей помечаем как ai_failed для повтора в будущем
                storage.mark_processed(channel_id, message_id, status="ai_failed", category=None)
                logger.error("Все модели отказали при обработке сообщения %s/%s", channel_id, message_id)
                continue

            category = result.get("category", "irrelevant")
            storage.mark_processed(channel_id, message_id, status="processed", category=category)

            if category in _NOTIFY_CATEGORIES:
                logger.info("Воркер подтвердил категорию (%s) для %s/%s. Отправка...", category, channel_id, message_id)

                vacancy_item = notifier_format.VacancyItem(
                    channel_title=channel_title,
                    role=result.get("role", "—"),
                    summary=result.get("summary", "—"),
                    cadet_salary=result.get("cadet_salary", ""),
                    conditions=result.get("conditions", "—"),
                    message_date=message_date,
                    link=link,
                    confidence=result.get("confidence", "—"),
                    category=category,
                )

                # Создаем и отправляем дайджест-сообщение (по одной штуке по мере поступления)
                digest_messages = notifier_format.build_digest_messages([vacancy_item])
                for digest_text in digest_messages:
                    await _send_to_recipients(client, recipients, digest_text)
            else:
                logger.info("Сообщение %s/%s классифицировано как %s. Пропускаем.", channel_id, message_id, category)

        except Exception as exc:
            logger.exception("Критическая ошибка воркера на сообщении %s/%s: %s", channel_id, message_id, exc)
            storage.mark_processed(channel_id, message_id, status="ai_failed", category=None)
        finally:
            ai_queue.task_done()


async def _process_message(
    dialog: Dialog,
    message: Message,
    stats: ScanStats,
) -> None:
    entity = dialog.entity
    channel_id = dialog.id
    message_id = message.id

    if storage.is_processed(channel_id, message_id):
        stats.messages_skipped_processed += 1
        return

    text = message.text or message.message or ""

    should_call_ai, reason = filters.quick_filter(text)
    if not should_call_ai:
        stats.messages_filtered_out += 1
        storage.mark_processed(channel_id, message_id, status="filtered", category=reason)
        return

    channel_title = _entity_title(entity)
    stats.messages_queued += 1
    logger.info("Прошло пре-фильтр: '%s' / msg_id=%s (%s). Ставим в очередь.", channel_title, message_id, reason)

    # Задаем временный статус "queued", чтобы исключить дублирование при параллельных проходах сканера
    storage.mark_processed(channel_id, message_id, status="queued", category=None)

    # Формируем задачу и мгновенно отправляем её в очередь
    task_data = {
        "channel_id": channel_id,
        "message_id": message_id,
        "text": text,
        "channel_title": channel_title,
        "message_date": message.date,
        "link": _message_link(entity, message_id),
    }
    await ai_queue.put(task_data)


async def _scan_dialog(
    client: TelegramClient,
    dialog: Dialog,
    since: datetime.datetime,
    stats: ScanStats,
) -> None:
    title = _entity_title(dialog.entity)
    channel_id = dialog.id
    checked = 0
    max_seen_id = 0

    last_message_id = storage.get_last_message_id(channel_id)

    if last_message_id is not None:
        iter_kwargs = {"min_id": last_message_id, "limit": config.INCREMENTAL_MAX_MESSAGES_PER_CHAT}
    else:
        iter_kwargs = {"limit": config.HISTORY_MAX_MESSAGES_PER_CHAT}

    try:
        async for message in client.iter_messages(dialog.id, **iter_kwargs):
            stats.messages_seen += 1

            if message.id > max_seen_id:
                max_seen_id = message.id

            if message.date is None:
                continue

            if last_message_id is None and message.date < since:
                stats.messages_skipped_old += 1
                break

            if not (message.text or message.message):
                continue

            stats.messages_in_range += 1
            await _process_message(dialog, message, stats)
            checked += 1
    except Exception:
        logger.warning("Ошибка при обработке диалога '%s' (%s)", title, dialog.id, exc_info=True)
        return

    if max_seen_id:
        storage.set_last_message_id(channel_id, max_seen_id)

    stats.dialogs_scanned += 1
    if checked:
        logger.debug("Собрано %s потенциальных постов в '%s'", checked, title)


async def scan_once(client: TelegramClient) -> ScanStats:
    """Один быстрый проход сканера для сбора постов в очередь задач."""
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=config.HISTORY_DEPTH_HOURS)
    stats = ScanStats()

    dialogs = []
    async for dialog in _iter_target_dialogs(client):
        dialogs.append(dialog)
    stats.dialogs_total = len(dialogs)

    logger.info("Найдено диалогов для сканирования: %s", stats.dialogs_total)

    for dialog in dialogs:
        await _scan_dialog(client, dialog, since, stats)

    return stats


async def main() -> None:
    if not config.TG_API_ID or not config.TG_API_HASH or not config.TG_PHONE:
        raise SystemExit(
            "Не заданы TG_API_ID / TG_API_HASH / TG_PHONE в .env. "
            "Получить их можно на https://my.telegram.org"
        )

    storage.init_db()

    client = TelegramClient(str(config.TG_SESSION_PATH), config.TG_API_ID, config.TG_API_HASH)
    await client.start(phone=config.TG_PHONE)
    logger.info("Userbot подключён. Переходим в режим параллельной обработки задач.")

    recipients = await _resolve_recipients(client)
    logger.info("Резолвлено получателей: %s/%s", len(recipients), len(config.RECIPIENT_TARGETS))

    # Запускаем асинхронный воркер в фоне
    asyncio.create_task(ai_worker(client, recipients))

    while True:
        start = datetime.datetime.now()

        try:
            # Сканер быстро пробегает по чатам и наполняет очередь задач
            stats = await scan_once(client)
            logger.info("Итог прохода сканирования: %s", stats.summary())
        except Exception:
            logger.exception("Ошибка во время сканирования каналов")

        elapsed = (datetime.datetime.now() - start).total_seconds()
        sleep_time = max(config.POLL_INTERVAL_SECONDS - elapsed, 5)
        logger.info("Сканирование завершено. Следующий обход чатов через %.0f сек. Очередь обрабатывается в фоне.", sleep_time)
        await asyncio.sleep(sleep_time)


if __name__ == "__main__":
    asyncio.run(main())
