"""
Telegram-юзербот для поиска вакансий "deck cadet / палубный кадет".

Обходит каналы и группы аккаунта, фильтрует посты через AI,
присылает найденные вакансии дайджестом получателям из .env.
Подробности — в README.md.
"""

from __future__ import annotations

import asyncio
import datetime
import logging
import re
from dataclasses import dataclass, field
from typing import AsyncIterator, Optional

from telethon import TelegramClient, events, utils as tl_utils
from telethon.tl.custom.dialog import Dialog
from telethon.tl.types import Channel, Chat, Message, User

from . import ai_classifier, config, filters, notifier_format, storage

logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

_NOTIFY_CATS = {"vacancy", "uncertain"}

# /cover 123, cover 123, cv 123, +123, + 123 — всё это генерирует письмо
_COVER_RE = [
    re.compile(r"^(?:/)?(?:cover|cv|letter)\s+(\d+)\s*$", re.IGNORECASE),
    re.compile(r"^\+\s*(\d+)\s*$"),
]


@dataclass
class ScanStats:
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

    def bump(self, category: Optional[str]) -> None:
        key = category or "unknown"
        self.by_category[key] = self.by_category.get(key, 0) + 1

    def summary(self) -> str:
        cats = ", ".join(f"{k}={v}" for k, v in sorted(self.by_category.items())) or "—"
        return (
            f"диалогов: {self.dialogs_scanned}/{self.dialogs_total}, "
            f"сообщений просмотрено: {self.messages_seen}, "
            f"в окне {config.HISTORY_HOURS}ч: {self.messages_in_range}, "
            f"уже обработано ранее: {self.messages_skipped_processed}, "
            f"отсеяно фильтром: {self.messages_filtered_out}, "
            f"отправлено в AI: {self.messages_sent_to_ai} (ошибок AI: {self.ai_failures}), "
            f"уведомлений: {self.notifications_sent}, "
            f"категории: {cats}"
        )


def _title(entity) -> str:
    return getattr(entity, "title", None) or getattr(entity, "first_name", None) or "Без названия"


def _make_link(entity, msg_id: int) -> str:
    # публичный канал — ссылка через username, приватный — через /c/<id>
    username = getattr(entity, "username", None)
    if username:
        return f"https://t.me/{username}/{msg_id}"

    try:
        peer_id = tl_utils.get_peer_id(entity)
    except Exception:
        logger.debug("get_peer_id не смог определить id для %s", entity)
        return "—"

    # get_peer_id для каналов/супергрупп возвращает -100<internal_id>
    raw = str(peer_id)
    if raw.startswith("-100"):
        raw = raw[4:]
    elif raw.startswith("-"):
        raw = raw[1:]
    else:
        return "—"

    return f"https://t.me/c/{raw}/{msg_id}"


async def _get_chats(client: TelegramClient) -> AsyncIterator[Dialog]:
    # личные переписки и Избранное пропускаем, EXCLUDED_USER_IDS — подстраховка
    async for dlg in client.iter_dialogs():
        e = dlg.entity
        if isinstance(e, User):
            continue
        if isinstance(e, (Channel, Chat)):
            if getattr(e, "id", None) in config.EXCLUDED_USER_IDS:
                continue
            yield dlg


async def _get_targets(client: TelegramClient) -> list:
    # Telethon не отправит на голый ID без кэша — резолвим через username первым
    targets = []
    for uid, username in config.RECIPIENTS_MAP:
        entity = None
        if username:
            try:
                entity = await client.get_entity(f"@{username.lstrip('@')}")
            except Exception:
                logger.warning("Не удалось найти @%s, пробуем по id %s", username, uid)

        if entity is None and uid:
            try:
                entity = await client.get_entity(uid)
            except Exception:
                logger.error(
                    "Не удалось определить получателя (id=%s, username=%s). "
                    "Решение: пусть напишет юзерботу любое сообщение — Telethon закэширует.",
                    uid, username,
                )
                continue

        if entity is not None:
            targets.append(entity)

    if not targets:
        logger.error("Ни одного получателя не найдено — уведомления не придут.")

    return targets


async def _notify(client: TelegramClient, targets: list, text: str) -> None:
    for t in targets:
        try:
            await client.send_message(t, text, parse_mode=None)
        except Exception:
            logger.exception("Не удалось отправить сообщение %s", _title(t))


def _parse_cover(text: str) -> Optional[int]:
    raw = (text or "").strip()
    for pat in _COVER_RE:
        m = pat.fullmatch(raw)
        if m:
            return int(m.group(1))
    return None


async def _handle_cover(client: TelegramClient, event) -> None:
    if getattr(event, "sender_id", None) not in config.RECIPIENTS:
        return

    vid = _parse_cover(event.raw_text or "")
    if vid is None:
        return

    vacancy = storage.get_vacancy(vid)
    if vacancy is None:
        await event.reply(f"Не нашёл вакансию #{vid}. Проверь номер в дайджесте.", parse_mode=None)
        return

    letter = ai_classifier.generate_cover_letter(vacancy)
    if not letter:
        await event.reply(f"Не удалось сгенерировать письмо для #{vid}. Попробуй позже.", parse_mode=None)
        return

    role = vacancy.get("role") or "вакансии"
    await event.reply(f"✉️ Сопроводительное письмо для вакансии #{vid} — {role}\n\n{letter}", parse_mode=None)


async def _process_msg(
    dialog: Dialog,
    msg: Message,
    stats: ScanStats,
    found: dict[int, notifier_format.VacancyItem],
) -> None:
    ch_id = dialog.id
    msg_id = msg.id

    if storage.is_processed(ch_id, msg_id):
        stats.messages_skipped_processed += 1
        return

    # .text покрывает и обычный текст, и подпись к медиа
    text = msg.text or msg.message or ""

    ok, reason = filters.quick_filter(text)
    if not ok:
        stats.messages_filtered_out += 1
        storage.mark_processed(ch_id, msg_id, status="filtered", category=reason)
        return

    ch_title = _title(dialog.entity)
    stats.messages_sent_to_ai += 1
    logger.info("Прошло фильтр: %s / msg_id=%s (%s)", ch_title, msg_id, reason)

    result = ai_classifier.classify_message(text, ch_title)
    if result is None:
        stats.ai_failures += 1
        # ai_failed — не финальный, повторим через AI_RETRY_MINS
        storage.mark_processed(ch_id, msg_id, status="ai_failed", category=None)
        logger.error("AI не смог классифицировать %s/%s", ch_id, msg_id)
        return

    cat = result["category"]
    stats.bump(cat)
    storage.mark_processed(ch_id, msg_id, status="processed", category=cat)

    if cat not in _NOTIFY_CATS:
        return

    link = _make_link(dialog.entity, msg_id)
    vid = storage.upsert_vacancy(
        source_channel_id=ch_id,
        source_message_id=msg_id,
        source_text=text,
        channel_title=ch_title,
        role=result.get("role", "—"),
        summary=result.get("summary", "—"),
        cadet_salary=result.get("cadet_salary", ""),
        conditions=result.get("conditions", "—"),
        message_date=msg.date,
        link=link,
        confidence=result.get("confidence", "—"),
        category=cat,
    )

    found[vid] = notifier_format.VacancyItem(
        vacancy_id=vid,
        channel_title=ch_title,
        role=result.get("role", "—"),
        summary=result.get("summary", "—"),
        cadet_salary=result.get("cadet_salary", ""),
        conditions=result.get("conditions", "—"),
        message_date=msg.date,
        link=link,
        confidence=result.get("confidence", "—"),
        category=cat,
    )
    logger.info("Найдена вакансия: #%s %s/%s (%s)", vid, ch_id, msg_id, cat)


async def _scan_chat(
    client: TelegramClient,
    dialog: Dialog,
    since: datetime.datetime,
    stats: ScanStats,
    found: dict[int, notifier_format.VacancyItem],
) -> None:
    title = _title(dialog.entity)
    ch_id = dialog.id
    checked = 0
    max_id = 0

    last_id = storage.get_last_message_id(ch_id)
    if last_id is not None:
        # инкрементальный режим — только новее last_id
        kw = {"min_id": last_id, "limit": config.INC_MSG_LIMIT}
    else:
        kw = {"limit": config.HISTORY_MSG_LIMIT}

    try:
        async for msg in client.iter_messages(dialog.id, **kw):
            stats.messages_seen += 1
            max_id = max(max_id, msg.id)

            if msg.date is None:
                continue

            # временное окно только при первом проходе — min_id уже фильтрует при инкременте
            if last_id is None and msg.date < since:
                stats.messages_skipped_old += 1
                break  # сообщения идут от новых к старым

            if not (msg.text or msg.message):
                continue

            stats.messages_in_range += 1
            await _process_msg(dialog, msg, stats, found)
            checked += 1

    except Exception:
        logger.warning("Ошибка в диалоге '%s' (%s)", title, dialog.id, exc_info=True)
        return

    if max_id:
        storage.set_last_message_id(ch_id, max_id)

    stats.dialogs_scanned += 1
    if checked:
        logger.debug("Проверено %s новых сообщений в '%s'", checked, title)


async def scan_once(client: TelegramClient) -> tuple[ScanStats, list[notifier_format.VacancyItem]]:
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=config.HISTORY_HOURS)
    stats = ScanStats()
    found: dict[int, notifier_format.VacancyItem] = {}

    chats = [d async for d in _get_chats(client)]
    stats.dialogs_total = len(chats)
    logger.info("Диалогов для сканирования: %s", stats.dialogs_total)

    for dlg in chats:
        await _scan_chat(client, dlg, since, stats, found)

    return stats, list(found.values())


async def _poll_loop(client: TelegramClient, targets: list) -> None:
    epoch = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)

    while True:
        t0 = datetime.datetime.now()

        try:
            stats, found = await scan_once(client)

            if found:
                # от новых к старым — дайджест выглядит хронологически связно
                found.sort(key=lambda x: x.message_date or epoch, reverse=True)

                digests = notifier_format.build_digest(found)
                for text in digests:
                    await _notify(client, targets, text)
                    stats.notifications_sent += 1

                logger.info("Отправлено %s дайджест-сообщений с %s вакансиями", len(digests), len(found))

            logger.info("Итог прохода: %s", stats.summary())

        except Exception:
            logger.exception("Ошибка во время сканирования")

        elapsed = (datetime.datetime.now() - t0).total_seconds()
        sleep = max(config.POLL_INTERVAL - elapsed, 5)
        logger.info("Следующий проход через %.0f сек.", sleep)
        await asyncio.sleep(sleep)


async def main() -> None:
    if not config.TG_API_ID or not config.TG_API_HASH or not config.TG_PHONE:
        raise SystemExit("Не заданы TG_API_ID / TG_API_HASH / TG_PHONE в .env. Получить: https://my.telegram.org")

    if not config.RECIPIENTS_MAP or not any(uid or u for uid, u in config.RECIPIENTS_MAP):
        raise SystemExit("Не заданы получатели (RECIPIENT_1_ID/USERNAME, RECIPIENT_2_ID/USERNAME) в .env.")

    storage.init_db()

    client = TelegramClient(str(config.TG_SESSION_PATH), config.TG_API_ID, config.TG_API_HASH)
    await client.start(phone=config.TG_PHONE)
    logger.info("Userbot подключён. Ищем вакансии 'deck cadet / палубный кадет'.")

    targets = await _get_targets(client)
    logger.info("Получателей: %s/%s", len(targets), len(config.RECIPIENTS_MAP))

    @client.on(events.NewMessage(incoming=True))
    async def _on_msg(event) -> None:
        await _handle_cover(client, event)

    await _poll_loop(client, targets)


if __name__ == "__main__":
    asyncio.run(main())
