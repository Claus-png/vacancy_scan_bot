"""
Форматирование уведомлений.

Вакансии собираются в блоки и пакуются в одно сообщение (до BATCH_SIZE штук).
parse_mode=None — исходные тексты полны спецсимволов, markdown их ломает.
"""
from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import Optional

BATCH_SIZE = 8
_MAX_MESSAGE_LEN = 3800  # с запасом от лимита Telegram
_CONDITIONS_MAX_LEN = 500

_CONFIDENCE_MAP = {
    "высокая": "🟢 высокая",
    "средняя": "🟡 средняя",
    "низкая": "🔴 низкая",
    "high": "🟢 высокая",
    "medium": "🟡 средняя",
    "low": "🔴 низкая",
}


@dataclass
class VacancyItem:
    vacancy_id: Optional[int]
    channel_title: str
    role: str
    summary: str
    cadet_salary: str
    conditions: str
    message_date: Optional[datetime.datetime]
    link: str
    confidence: str
    category: str


def _conf(confidence: str) -> str:
    return _CONFIDENCE_MAP.get((confidence or "").strip().lower(), f"⚪ {confidence or 'неизвестно'}")


def _clean(text: str) -> str:
    """Сжимает пробелы/переводы строк, обрезает длинное."""
    if not text:
        return "—"
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    cleaned = "\n".join(lines)
    if len(cleaned) > _CONDITIONS_MAX_LEN:
        cleaned = cleaned[:_CONDITIONS_MAX_LEN].rstrip() + "…"
    return cleaned or "—"


def _inline(text: str) -> str:
    return " ".join((text or "").split()) or "—"


def fmt_vacancy(item: VacancyItem) -> str:
    date_str = item.message_date.strftime("%Y-%m-%d %H:%M") if item.message_date else "неизвестно"
    salary = _inline(item.cadet_salary) if item.cadet_salary and item.cadet_salary.strip() else None

    lines = [f"📢 {_inline(item.channel_title)}"]

    if item.vacancy_id is not None:
        lines.append(f"🆔 Вакансия: #{item.vacancy_id}")

    lines.append(f"🧑‍✈️ Должность: {_inline(item.role)}")

    if salary:
        lines.append(f"💰 Зарплата кадета: {salary}")

    lines += [
        f"📝 Суть: {_inline(item.summary)}",
        "📋 Условия:",
        _clean(item.conditions),
        f"🕒 Дата: {date_str}",
        f"🔗 Ссылка: {item.link}",
        f"🎯 Уверенность: {_conf(item.confidence)}",
    ]

    if item.category == "uncertain":
        lines.append("⚠️ Сомнительно — нужна ручная проверка")

    return "\n".join(lines)


def build_digest(items: list[VacancyItem], batch_size: int = BATCH_SIZE) -> list[str]:
    """Упаковывает вакансии в сообщения по batch_size, не превышая лимит длины."""
    if not items:
        return []

    sep = "\n\n━━━━━━━━━━━━━━\n\n"
    messages: list[str] = []
    cur_blocks: list[str] = []
    cur_len = 0

    for item in items:
        block = fmt_vacancy(item)
        added = len(block) + (len(sep) if cur_blocks else 0)

        if cur_blocks and (cur_len + added > _MAX_MESSAGE_LEN or len(cur_blocks) >= batch_size):
            messages.append(sep.join(cur_blocks))
            cur_blocks = []
            cur_len = 0
            added = len(block)

        cur_blocks.append(block)
        cur_len += added

    if cur_blocks:
        messages.append(sep.join(cur_blocks))

    total = len(items)
    for i, msg in enumerate(messages, start=1):
        if len(messages) > 1:
            header = f"🚢 Новые вакансии ({i}/{len(messages)}, всего {total})\n\n"
        else:
            header = f"🚢 Новые вакансии ({total})\n\n"
        messages[i - 1] = header + msg

    return messages
