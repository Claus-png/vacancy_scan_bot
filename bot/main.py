from __future__ import annotations

import asyncio
import datetime
import logging
from typing import AsyncIterator, Optional

from dataclasses import dataclass, field

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from telethon import TelegramClient, utils as tl_utils
from telethon.tl.types import Channel, Chat, Message, User
from telethon.tl.custom.dialog import Dialog

from . import ai_classifier, config, filters, notifier_format, storage

logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# Категории, которые приводят к отправке уведомления.
_NOTIFY_CATEGORIES = {"vacancy", "uncertain"}


@dataclass
class ScanStats:
    """Статистика одного прохода сканирования — для диагностики."""

    dialogs_total: int = 0
    dialogs_scanned: int = 0
    messages_seen: int = 0
    messages_in_range: int = 0
    messages_skipped_old: int = 0
    messages_skipped_processed: int = 0
    messages_filtered_out: int = 0
    messages_sent_to_ai: int = 0
    ai_failures: int = 0
    notifications_sent: int = 0
    by_category: dict = field(default_factory=dict)

    def bump_category(self, category: Optional[str]) -> None:
        key = category or "unknown"
        self.by_category[key] = self.by_category.get(key, 0) + 1

    def summary(self) -> str:
        cats = ", ".join(f"{k}={v}" for k, v in sorted(self.by_category.items())) or "—"
        return (
            f"диалогов: {self.dialogs_scanned}/{self.dialogs_total}, "
            f"сообщений просмотрено: {self.messages_seen}, "
            f"в окне {config.HISTORY_DEPTH_HOURS}ч: {self.messages_in_range}, "
            f"уже обработано ранее: {self.messages_skipped_processed}, "
            f"отсеяно фильтром: {self.messages_filtered_out}, "
            f"отправлено в AI: {self.messages_sent_to_ai} (ошибок AI: {self.ai_failures}), "
            f"уведомлений: {self.notifications_sent}, "
            f"категории: {cats}"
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

    # get_peer_id для каналов/супергрупп возвращает -100<internal_id>
    internal_id = str(peer_id)
    if internal_id.startswith("-100"):
        internal_id = internal_id[4:]
    elif internal_id.startswith("-"):
        internal_id = internal_id[1:]
    else:
        return "—"

    return f"https://t.me/c/{internal_id}/{message_id}"


async def _iter_target_dialogs(client: TelegramClient) -> AsyncIterator[Dialog]:
    """
    Все каналы, группы, супергруппы и чаты — без личных переписок с людьми.

    iter_dialogs() по умолчанию проходит ВСЕ диалоги, включая архивные
    папки — Telethon не фильтрует по папкам, в отличие от официального
    клиента. Поэтому архивные каналы/группы тоже попадут в обход.

    Явно исключаем:
      - Saved Messages и любые диалоги с самим собой (is_self);
      - личные переписки с людьми вообще;
      - служебные/собственные аккаунты из config.EXCLUDED_USER_IDS,
        если они каким-то образом попали бы в число каналов/групп
        (например, бот по ошибке состоит в диалоге как с User).
    """
    async for dialog in client.iter_dialogs():
        entity = dialog.entity

        if isinstance(entity, User):
            # Saved Messages, личные диалоги, свои служебные аккаунты —
            # всё это User-сущности, их не сканируем вообще.
            continue

        if isinstance(entity, (Channel, Chat)):
            entity_id = getattr(entity, "id", None)
            if entity_id is not None and entity_id in config.EXCLUDED_USER_IDS:
                continue
            yield dialog


async def _send_to_recipients(bot: Bot, text: str) -> None:
    """Отправляет сообщение всем получателям через Bot API (aiogram)."""
    for user_id in config.RECIPIENTS:
        try:
            await bot.send_message(user_id, text)
            logger.debug("Отправлено получателю %s", user_id)
        except Exception:
            logger.exception("Не удалось отправить сообщение получателю %s", user_id)


async def _process_message(
    dialog: Dialog,
    message: Message,
    stats: ScanStats,
    found_items: list[notifier_format.VacancyItem],
) -> None:
    entity = dialog.entity
    channel_id = dialog.id
    message_id = message.id

    if storage.is_processed(channel_id, message_id):
        stats.messages_skipped_processed += 1
        return

    # message.message может быть пустым для медиа с подписью без текста в
    # некоторых случаях — message.text охватывает и обычный текст, и caption.
    text = message.text or message.message or ""

    should_call_ai, reason = filters.quick_filter(text)
    if not should_call_ai:
        stats.messages_filtered_out += 1
        storage.mark_processed(channel_id, message_id, status="filtered", category=reason)
        return

    channel_title = _entity_title(entity)
    stats.messages_sent_to_ai += 1
    logger.info("Прошло фильтр: %s / msg_id=%s (%s)", channel_title, message_id, reason)

    result = ai_classifier.classify_message(text, channel_title)
    if result is None:
        stats.ai_failures += 1
        # Не отмечаем как окончательно обработанное, чтобы можно было
        # повторить попытку на следующем цикле, но фиксируем факт неудачи.
        storage.mark_processed(channel_id, message_id, status="ai_failed", category=None)
        logger.error("AI classification failed: %s/%s", channel_id, message_id)
        return

    category = result["category"]
    stats.bump_category(category)
    storage.mark_processed(channel_id, message_id, status="processed", category=category)

    if category not in _NOTIFY_CATEGORIES:
        return

    found_items.append(
        notifier_format.VacancyItem(
            channel_title=channel_title,
            role=result.get("role", "—"),
            summary=result.get("summary", "—"),
            cadet_salary=result.get("cadet_salary", ""),
            conditions=result.get("conditions", "—"),
            message_date=message.date,
            link=_message_link(entity, message_id),
            confidence=result.get("confidence", "—"),
            category=category,
        )
    )
    logger.info("Найдена вакансия: %s/%s (%s)", channel_id, message_id, category)


async def _scan_dialog(
    client: TelegramClient,
    dialog: Dialog,
    since: datetime.datetime,
    stats: ScanStats,
    found_items: list[notifier_format.VacancyItem],
) -> None:
    """
    Сканирует один диалог.

    Режим зависит от наличия сохранённого last_message_id для этого
    channel_id:
      - Если last_message_id ИЗВЕСТЕН (инкрементальный скан) — берём
        только сообщения с id > last_message_id (min_id), с лимитом
        INCREMENTAL_MAX_MESSAGES_PER_CHAT. Окно по времени (since) всё
        равно проверяется как доп. защита, но min_id — основной критерий.
      - Если last_message_id НЕИЗВЕСТЕН (первый запуск / исторический
        бэкап) — идём по времени (since) с лимитом
        HISTORY_MAX_MESSAGES_PER_CHAT.

    В обоих случаях обновляем last_message_id на максимальный увиденный
    message_id, чтобы следующий проход был инкрементальным.
    """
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

            # Окно по времени применяем только в режиме исторического
            # бэкапа (когда last_message_id ещё неизвестен). В
            # инкрементальном режиме min_id уже гарантирует только новые
            # сообщения, и обрезать их по времени не нужно.
            if last_message_id is None and message.date < since:
                stats.messages_skipped_old += 1
                break  # сообщения идут от новых к старым — далее всё старее

            # message.text покрывает и обычный текст, и подписи к медиа —
            # не пропускаем сообщения с медиа+caption.
            if not (message.text or message.message):
                continue

            stats.messages_in_range += 1
            await _process_message(dialog, message, stats, found_items)
            checked += 1
    except Exception:
        logger.warning("Ошибка при обработке диалога '%s' (%s)", title, dialog.id, exc_info=True)
        return

    if max_seen_id:
        storage.set_last_message_id(channel_id, max_seen_id)

    stats.dialogs_scanned += 1
    if checked:
        logger.debug("Проверено %s новых сообщений в '%s'", checked, title)


async def scan_once(client: TelegramClient) -> tuple[ScanStats, list[notifier_format.VacancyItem]]:
    """
    Один проход по всем целевым диалогам.

    Возвращает (статистика прохода, список найденных вакансий — без
    привязки к порядку дат соседних каналов; сортировка выполняется
    вызывающим кодом).
    """
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=config.HISTORY_DEPTH_HOURS)
    stats = ScanStats()
    found_items: list[notifier_format.VacancyItem] = []

    dialogs = []
    async for dialog in _iter_target_dialogs(client):
        dialogs.append(dialog)
    stats.dialogs_total = len(dialogs)

    logger.info("Найдено диалогов для сканирования: %s", stats.dialogs_total)

    for dialog in dialogs:
        await _scan_dialog(client, dialog, since, stats, found_items)

    return stats, found_items


async def main() -> None:
    if not config.TG_API_ID or not config.TG_API_HASH or not config.TG_PHONE:
        raise SystemExit(
            "Не заданы TG_API_ID / TG_API_HASH / TG_PHONE в .env. "
            "Получить их можно на https://my.telegram.org"
        )
    if not config.BOT_TOKEN:
        raise SystemExit(
            "Не задан BOT_TOKEN в .env. "
            "Создай бота через @BotFather и добавь токен."
        )

    storage.init_db()

    # Userbot — только читает диалоги.
    userbot = TelegramClient(str(config.TG_SESSION_PATH), config.TG_API_ID, config.TG_API_HASH)
    await userbot.start(phone=config.TG_PHONE)
    logger.info("Userbot подключён. Сканируем вакансии 'deck cadet / палубный кадет'.")

    # Bot — только отправляет дайджесты получателям.
    bot = Bot(
        token=config.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    bot_info = await bot.get_me()
    logger.info("Bot API подключён: @%s", bot_info.username)

    try:
        while True:
            start = datetime.datetime.now()

            try:
                stats, found_items = await scan_once(userbot)

                if found_items:
                    # Сортируем от новых к старым — независимо от порядка
                    # обхода каналов, дайджест будет хронологически связным.
                    found_items.sort(
                        key=lambda item: item.message_date or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc),
                        reverse=True,
                    )

                    digest_messages = notifier_format.build_digest_messages(found_items)
                    for digest_text in digest_messages:
                        await _send_to_recipients(bot, digest_text)
                        stats.notifications_sent += 1

                    logger.info(
                        "Отправлено %s дайджест-сообщений с %s вакансиями",
                        len(digest_messages),
                        len(found_items),
                    )

                logger.info("Итог прохода: %s", stats.summary())
            except Exception:
                logger.exception("Ошибка во время сканирования")

            elapsed = (datetime.datetime.now() - start).total_seconds()
            sleep_time = max(config.POLL_INTERVAL_SECONDS - elapsed, 5)
            logger.info("Сканирование завершено. Следующий проход через %.0f сек.", sleep_time)
            await asyncio.sleep(sleep_time)
    finally:
        await bot.session.close()
        await userbot.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
