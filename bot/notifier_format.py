"""
Форматирование уведомлений для отправки получателям.

Каждая найденная вакансия превращается в компактный, читаемый блок
(format_vacancy_block). Несколько блоков объединяются в одно сообщение
Telegram через build_digest_messages — так получатель видит сразу
пачку из нескольких вакансий (по умолчанию до BATCH_SIZE штук) вместо
потока отдельных сообщений.

ВАЖНО: сообщения отправляются как ПЛОСКИЙ ТЕКСТ (parse_mode=None в
main.py). Исходные посты в каналах часто содержат markdown-подобные
символы (*, _, `, []), которые ломают парсер Telegram Markdown при
полу-экранировании. Поэтому здесь не используется ни Markdown, ни HTML —
только эмодзи-разметка и обычные строки/ссылки. "conditions" приходит из
AI уже очищенным от мусора исходного поста (см. ai_classifier.py).
"""
from __future__ import annotations

import datetime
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


def _normalize_confidence(confidence: str) -> str:
    return _CONFIDENCE_MAP.get((confidence or "").strip().lower(), f"⚪ {confidence or 'неизвестно'}")


def _clean(text: str) -> str:
    """Сжимает повторяющиеся пробелы/переводы строк, обрезает по длине."""
    if not text:
        return "—"
    lines = [" ".join(line.split()) for line in text.splitlines()]
    lines = [line for line in lines if line]
    cleaned = "\n".join(lines)
    if len(cleaned) > _CONDITIONS_MAX_LEN:
        cleaned = cleaned[:_CONDITIONS_MAX_LEN].rstrip() + "…"
    return cleaned or "—"


def _clean_inline(text: str) -> str:
    text = " ".join((text or "").split())
    return text or "—"


def format_vacancy_block(item: VacancyItem) -> str:
    """
    Один блок вакансии (плоский текст, без markdown):

    📢 Канал
    🧑‍✈️ Должность: ...
    📝 Суть: ...
    📋 Условия:
      ...
    🕒 Дата: ...
    🔗 Ссылка: ...
    🎯 Уверенность: ...
    """
    date_str = item.message_date.strftime("%Y-%m-%d %H:%M") if item.message_date else "неизвестно"
    conditions = _clean(item.conditions)
    salary = _clean_inline(item.cadet_salary) if item.cadet_salary and item.cadet_salary.strip() else None

    lines = [
        f"📢 {_clean_inline(item.channel_title)}",
        f"🧑‍✈️ Должность: {_clean_inline(item.role)}",
    ]

    if salary:
        lines.append(f"💰 Зарплата кадета: {salary}")

    lines += [
        f"📝 Суть: {_clean_inline(item.summary)}",
        "📋 Условия:",
        conditions,
        f"🕒 Дата: {date_str}",
        f"🔗 Ссылка: {item.link}",
        f"🎯 Уверенность: {_normalize_confidence(item.confidence)}",
    ]

    if item.category == "uncertain":
        lines.append("⚠️ Сомнительно — нужна ручная проверка")

    return "\n".join(lines)


def build_digest_messages(items: list[VacancyItem], batch_size: int = BATCH_SIZE) -> list[str]:
    """
    Собирает список готовых текстов сообщений из вакансий.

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
            header = f"🚢 Новые вакансии ({i}/{len(messages)}, всего {total})\n\n"
        else:
            header = f"🚢 Новые вакансии ({total})\n\n"
        messages[i - 1] = header + msg

    return messages
