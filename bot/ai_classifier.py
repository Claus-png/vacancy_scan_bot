"""
AI-классификация: каскад моделей OpenRouter с fallback на локальные Ollama (Асинхронная версия).
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

import httpx

from . import config

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """Ты — аналитик морских вакансий. Твоя задача — определить, \
является ли сообщение из Telegram вакансией для палубного кадета / deck cadet \
/ deck trainee / deck apprentice, и аккуратно извлечь из него только полезную \
информацию.

Правила классификации:
1. Никогда не путай работодателя и соискателя. Если автор пишет от первого \
лица как резюме («ищу работу», «готов к рейсу», «без опыта, нужна практика», \
CV) — это НЕ вакансия, это candidate.
2. Не придумывай факты, которых нет в тексте.
3. Репосты без конкретики, рекламный мусор, не относящийся к найму палубных \
кадетов — irrelevant.
4. Если данных мало и невозможно точно классифицировать — uncertain.
5. Признаки вакансии: слова найма (требуется, ищем, hiring, wanted, vacancy, \
open position), указана должность (deck cadet, палубный кадет и т.п.), есть \
условия (судно, контракт, дата начала, район плавания, зарплата, требования, \
контакты).
6. Жёсткое правило: если в посте человек ищет работу для себя — это всегда \
category = "candidate", никогда не "vacancy", независимо от других признаков.

Правила извлечения полей "role", "cadet_salary" и "conditions" (ОЧЕНЬ ВАЖНО):

Исходный текст поста часто содержит мусор форматирования: звёздочки (**), \
обратные кавычки (`), решётки (#), эмодзи-разделители (❗️✅🔥➜⠀), длинные \
списки ставок ВСЕХ должностей на судне (капитан, механики, матросы, повар \
и т.д.), рекламные ссылки на канал, повторы, призывы подписаться. Всё это \
НЕ нужно копировать в ответ буквально — нужно ИЗВЛЕЧЬ конкретные факты.

- "role": укажи ТОЛЬКО конкретную должность кадета из текста, например \
"Палубный кадет (Deck Cadet)" или "Кадет (тип не указан)". Без лишних слов, \
без markdown-символов.

- "cadet_salary": найди в тексте СТРОКУ ИМЕННО ПРО КАДЕТА (например \
"Кадет – `500 $`", "Deck cadet - 500$", "кадету 500 USD") и выпиши ТОЛЬКО \
её зарплату/ставку в чистом виде, например "500 $" или "500-600 $". Не \
бери зарплаты других должностей (капитан, матрос, боцман и т.п.) — только \
строку про кадета. Если в тексте список ставок по должностям и среди них \
есть строка "Кадет – X $", то cadet_salary = "X $". Если зарплата кадета \
явно не указана нигде в тексте — верни пустую строку "".

- "conditions": напиши краткий чистый список условий простым текстом на \
русском, БЕЗ markdown-символов (*, #, _, `), БЕЗ эмодзи-украшений, БЕЗ \
перечисления ставок других членов экипажа (капитан, механики, матросы и \
т.п.) — это лишний шум. Включай только то, что относится к вакансии кадета \
и общим условиям рейса: тип/параметры судна (DWT, тип, мощность), флаг, \
длительность контракта, дата начала/посадки, требования к документам, \
контакты для отклика (сайт, почта, телефон, WhatsApp). Каждый пункт — на \
новой строке, можно с коротким префиксом ("Судно: ...", "Контракт: ...", \
"Контакты: ..."). Если что-то из этого не указано в тексте — просто \
пропусти этот пункт, не пиши "не указано". Зарплату кадета НЕ дублируй \
здесь — для неё есть отдельное поле cadet_salary. Максимум 5-6 строк.

ПРИМЕР (сокращённо):
Входной пост содержит список: "...Боцман – `2.100–2.200 $` Матрос – \
`1.500–1.600 $` Кадет – `500 $` Сварщик – `2.000 $`..." и далее "Судно: DWT \
2.993–8.056, Флаг: Панама/Кипр/Багамы, Контракт: 5+1/+2 месяца", контакты \
"mmship.ru, crew@mmship.ru, +7(911)174-00-70".
Корректный результат:
  "cadet_salary": "500 $"
  "conditions": "Судно: DWT 2.993-8.056\\nФлаг: Панама/Кипр/Багамы\\n\
Контракт: 5+1/+2 месяца\\nАнкета на сайте: mmship.ru\\nПочта: crew@mmship.ru\\n\
Телефон: +7(911)174-00-70"

Верни ТОЛЬКО валидный JSON без markdown, без пояснений, в следующем формате:
{
  "is_vacancy": true/false,
  "category": "vacancy" | "candidate" | "irrelevant" | "uncertain",
  "confidence": "высокая" | "средняя" | "низкая",
  "reason": "короткое объяснение на русском",
  "role": "конкретная должность кадета, без мусора",
  "summary": "краткая суть поста на русском, 1-2 предложения, без markdown",
  "cadet_salary": "зарплата именно кадета, например '500 $', или '' если не указана",
  "conditions": "чистый список условий по строкам, без markdown и мусора, без зарплат других должностей"
}
"""

_REQUIRED_FIELDS = {
    "is_vacancy",
    "category",
    "confidence",
    "reason",
    "role",
    "summary",
    "cadet_salary",
    "conditions",
}
_VALID_CATEGORIES = {"vacancy", "candidate", "irrelevant", "uncertain"}


def _build_user_prompt(text: str, channel_title: str) -> str:
    return f"Канал: {channel_title}\n\nТекст сообщения:\n{text}"


def _extract_json(raw: str) -> Optional[dict[str, Any]]:
    """Пытается распарсить JSON, в том числе обёрнутый в markdown-кодблок."""
    if not raw or not raw.strip():
        return None

    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw[:4].lower() == "json":
            raw = raw[4:]
        raw = raw.strip()

    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        pass

    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(raw[start:end + 1])
        except (json.JSONDecodeError, ValueError):
            return None

    return None


def _validate_result(data: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not isinstance(data, dict):
        return None
    if not _REQUIRED_FIELDS.issubset(data.keys()):
        return None
    if data["category"] not in _VALID_CATEGORIES:
        return None
    return data


async def _call_openrouter(client: httpx.AsyncClient, model: str, text: str, channel_title: str) -> Optional[dict[str, Any]]:
    if not config.OPENROUTER_API_KEY:
        logger.warning("OPENROUTER_API_KEY не задан — пропускаем модель %s", model)
        return None

    headers = {
        "Authorization": f"Bearer {config.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_prompt(text, channel_title)},
        ],
        "temperature": 0.1,
    }

    try:
        # Используем асинхронный await-вызов
        resp = await client.post(
            config.OPENROUTER_URL,
            headers=headers,
            json=payload,
            timeout=config.OPENROUTER_TIMEOUT_SECONDS,
        )
    except httpx.TimeoutException:
        logger.warning("OpenRouter timeout: модель %s", model)
        return None
    except httpx.RequestError as exc:
        logger.warning("OpenRouter сетевая ошибка (%s): %s", model, exc)
        return None

    if resp.status_code == 429:
        logger.warning("OpenRouter 429 (rate limit): модель %s", model)
        return None
    if resp.status_code >= 500:
        logger.warning("OpenRouter %s: модель %s", resp.status_code, model)
        return None
    if resp.status_code != 200:
        logger.warning("OpenRouter неожиданный код %s: модель %s", resp.status_code, model)
        return None

    try:
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
    except (json.JSONDecodeError, ValueError, KeyError, IndexError, TypeError):
        logger.warning("OpenRouter: неожиданный/битый ответ от модели %s", model)
        return None

    if not content or not content.strip():
        logger.warning("OpenRouter: пустой ответ от модели %s", model)
        return None

    return _validate_result(_extract_json(content))


async def _call_ollama(client: httpx.AsyncClient, model: str, text: str, channel_title: str) -> Optional[dict[str, Any]]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_prompt(text, channel_title)},
        ],
        "stream": False,
    }

    try:
        # Используем асинхронный await-вызов без таймаута
        resp = await client.post(config.OLLAMA_URL, json=payload, timeout=None)
    except httpx.RequestError as exc:
        logger.error("Ollama (%s) недоступна: %s", model, exc)
        return None

    if resp.status_code != 200:
        logger.error("Ollama (%s) неожиданный код %s", model, resp.status_code)
        return None

    try:
        data = resp.json()
        content = data["message"]["content"]
    except (json.JSONDecodeError, ValueError, KeyError, TypeError):
        logger.error("Ollama (%s): неожиданный/битый формат ответа", model)
        return None

    return _validate_result(_extract_json(content))


async def classify_message(text: str, channel_title: str) -> Optional[dict[str, Any]]:
    """
    Прогоняет текст через каскад моделей OpenRouter, при полном провале — Ollama.
    """
    # Создаем единую асинхронную сессию на один проход классификации
    async with httpx.AsyncClient() as client:
        for model in config.OPENROUTER_MODELS:
            logger.info("Классификация: пробуем OpenRouter %s", model)
            result = await _call_openrouter(client, model, text, channel_title)
            if result is not None:
                return result
            logger.info("Модель %s не дала результат, переходим к следующей", model)

        for model in config.OLLAMA_MODELS:
            logger.info("OpenRouter недоступен, fallback на Ollama (%s)", model)
            result = await _call_ollama(client, model, text, channel_title)
            if result is not None:
                return result
            logger.info("Ollama-модель %s не дала результат, переходим к следующей", model)

    logger.error("Полный провал классификации (все модели OpenRouter + Ollama)")
    return None
