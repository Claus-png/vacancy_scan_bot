"""
Быстрый фильтр по ключевым словам — отсекает мусор без AI.
AI вызывается только для того, что прошло сюда.
"""

from __future__ import annotations

import re
from typing import Tuple

from . import config


def _matches_topic(text: str) -> bool:
    n = text.lower()
    for kw in config.TOPIC_KEYWORDS:
        kw = kw.lower()
        if " " in kw:
            if kw in n:
                return True
        elif re.search(rf"\b{re.escape(kw)}\b", n):
            return True
    return False


def _looks_like_jobseeker(text: str) -> bool:
    n = text.lower()
    return any(kw.lower() in n for kw in config.JOBSEEKER_KEYWORDS)


def _has_employer_signal(text: str) -> bool:
    n = text.lower()
    return any(kw.lower() in n for kw in config.EMPLOYER_KEYWORDS)


def quick_filter(text: str) -> Tuple[bool, str]:
    """
    (should_call_ai, reason).
    Если темы нет или это резюме без признаков найма — AI не трогаем.
    """
    if not text or not text.strip():
        return False, "empty_text"

    if not _matches_topic(text):
        return False, "no_topic_keywords"

    if _looks_like_jobseeker(text) and not _has_employer_signal(text):
        return False, "jobseeker_signals_only"

    return True, "ok"
