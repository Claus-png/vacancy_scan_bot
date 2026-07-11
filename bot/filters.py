"""
Быстрый pre-фильтр по ключевым словам / regex.

AI вызывается только если пост прошёл этот фильтр — это снижает нагрузку
на AI-каскад и отсекает явный мусор без сетевых запросов.
"""
from __future__ import annotations

import re
from typing import Tuple

from . import config


def _normalize(text: str) -> str:
    return (text or "").lower()


def matches_topic(text: str) -> bool:
    """Есть ли в тексте признаки темы deck cadet / палубный кадет."""
    t = _normalize(text)
    for kw in config.TOPIC_KEYWORDS:
        kw_l = kw.lower()
        if " " in kw_l:
            # фразы целиком, без границ слова (там обычно уже однозначно)
            if kw_l in t:
                return True
        else:
            # отдельные слова — по границе слова, чтобы не цепляться за подстроки
            if re.search(r"\b" + re.escape(kw_l) + r"\b", t):
                return True
    return False


def looks_like_jobseeker(text: str) -> bool:
    """Грубая проверка: похож ли пост на резюме / самостоятельный поиск работы."""
    t = _normalize(text)
    return any(kw.lower() in t for kw in config.JOBSEEKER_KEYWORDS)


def has_employer_signal(text: str) -> bool:
    """Есть ли явные слова найма (работодатель ищет кандидата)."""
    t = _normalize(text)
    return any(kw.lower() in t for kw in config.EMPLOYER_KEYWORDS)


def quick_filter(text: str) -> Tuple[bool, str]:
    """
    Решает, нужно ли отправлять текст в AI.

    Возвращает (should_call_ai, reason). Жёсткое правило: если пост не
    содержит признаков темы вакансии или явно похож на резюме без признаков
    найма — AI не вызывается вовсе.
    """
    if not text or not text.strip():
        return False, "empty_text"

    if not matches_topic(text):
        return False, "no_topic_keywords"

    if looks_like_jobseeker(text) and not has_employer_signal(text):
        return False, "jobseeker_signals_only"

    return True, "ok"
