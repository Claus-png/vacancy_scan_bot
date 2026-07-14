from __future__ import annotations

import datetime
import html
from dataclasses import dataclass
from typing import Optional

# Сколько вакансий помещаем в одно сообщение Telegram.
BATCH_SIZE = 8

# Лимит Telegram на длину одного сообщения (с запасом).
_MAX_MESSAGE_LEN = 3800

_CONFIDENCE_MAP = {
    "высокая": "🟢 высокая",
    "средняя": "🟡 средняя",
    "низкая": "🔴 низкая",
    "high": "🟢 высокая",
    "medium": "🟡 средняя",
    "low": "🔴 низкая",
}

_CONDITIONS_MAX_LEN = 500


@dataclass
class VacancyItem:
    """Одна классифицированная вакансия, готовая к включению в дайджест."""

    channel_title: str
    role: str
    summary: str
    cadet_salary: str
    conditions: str
    message_date: Optional[datetime.datetime]
    link: str
    confidence: str
    category: str


def _e(text: str) -> str:
    """HTML-escape строки."""
    return html.escape(text or "")


def _normalize_confidence(confidence: str) -> str:
    return _CONFIDENCE_MAP.get((confidence or "").strip().lower(), f"⚪ {_e(confidence or 'неизвестно')}")


def _clean_inline(text: str) -> str:
    """Убирает множественные пробелы, возвращает —  если пусто."""
    text = " ".join((text or "").split())
    return text or "—"


def _clean_conditions(text: str) -> str:
    """
    Нормализует многострочные условия от AI:
    - убирает пустые строки
    - обрезает каждую строку
    - ограничивает общую длину
    """
    if not text:
        return "—"
    lines = [" ".join(ln.split()) for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    result = "\n".join(lines)
    if len(result) > _CONDITIONS_MAX_LEN:
        result = result[:_CONDITIONS_MAX_LEN].rstrip() + "…"
    return result or "—"


def format_vacancy_block(item: VacancyItem) -> str:
    """
    Один блок вакансии в HTML-форматировании:

    📢 <b>Канал</b>
    🧑‍✈️ <b>Должность:</b> ...
    💰 <b>Зарплата кадета:</b> ...   (только если указана)
    📝 <b>Суть:</b> ...
    📋 <b>Условия:</b>
    ...условия построчно...
    🕒 <b>Дата:</b> ...
    🔗 <b>Ссылка:</b> <a href="...">открыть</a>
    🎯 <b>Уверенность:</b> ...
    """
    date_str = item.message_date.strftime("%Y-%m-%d %H:%M") if item.message_date else "неизвестно"
    conditions = _clean_conditions(item.conditions)
    salary = _clean_inline(item.cadet_salary)

    lines = [
        f"📢 <b>{_e(_clean_inline(item.channel_title))}</b>",
        f"🧑‍✈️ <b>Должность:</b> {_e(_clean_inline(item.role))}",
    ]

    if salary and salary != "—":
        lines.append(f"💰 <b>Зарплата кадета:</b> {_e(salary)}")

    lines += [
        f"📝 <b>Суть:</b> {_e(_clean_inline(item.summary))}",
        f"📋 <b>Условия:</b>\n{_e(conditions)}",
        f"🕒 <b>Дата:</b> {date_str}",
        f"🔗 <b>Ссылка:</b> <a href=\"{_e(item.link)}\">открыть</a>",
        f"🎯 <b>Уверенность:</b> {_normalize_confidence(item.confidence)}",
    ]

    if item.category == "uncertain":
        lines.append("⚠️ <i>Сомнительно — нужна ручная проверка</i>")

    return "\n".join(lines)


def build_digest_messages(items: list[VacancyItem], batch_size: int = BATCH_SIZE) -> list[str]:
    """
    Собирает список готовых HTML-текстов сообщений из вакансий.

    Вакансии группируются по batch_size штук на сообщение, блоки внутри
    сообщения разделяются горизонтальной чертой. Если батч превышает
    лимит длины сообщения Telegram — батч разбивается дальше, чтобы не
    обрезать текст посередине.

    Порядок items сохраняется как передан — сортировку по дате выполняет
    вызывающий код (main.py), как правило от новых к старым.
    """
    if not items:
        return []

    separator = "\n\n━━━━━━━━━━━━━━\n\n"
    messages: list[str] = []
    current_blocks: list[str] = []
    current_len = 0

    for item in items:
        block = format_vacancy_block(item)
        added_len = len(block) + (len(separator) if current_blocks else 0)

        would_overflow = current_len + added_len > _MAX_MESSAGE_LEN
        batch_full = len(current_blocks) >= batch_size

        if current_blocks and (would_overflow or batch_full):
            messages.append(separator.join(current_blocks))
            current_blocks = []
            current_len = 0
            added_len = len(block)

        current_blocks.append(block)
        current_len += added_len

    if current_blocks:
        messages.append(separator.join(current_blocks))

    total = len(items)
    for i, msg in enumerate(messages, start=1):
        if len(messages) > 1:
            header = f"🚢 <b>Новые вакансии</b> ({i}/{len(messages)}, всего {total})\n\n"
        else:
            header = f"🚢 <b>Новые вакансии</b> ({total})\n\n"
        messages[i - 1] = header + msg

    return messages
