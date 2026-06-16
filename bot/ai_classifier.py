"""
AI-классификация постов и генерация сопроводительных писем.

Каскад: сначала бесплатные модели OpenRouter по порядку,
при любом сбое — следующая. Если OpenRouter полностью лёг — Ollama.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Optional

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
7. ВАЖНО: Если ищут Engine Cadet, Electrical Cadet, Motorman, Wiper, Cook — \
это ВСЕГДА category = "irrelevant". Тебе нужны ТОЛЬКО палубные кадеты (Deck Cadet).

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
  "summary": "краткая суть поста на русском, 1-2 предложения строго в одну строку без переносов (\n)",
  "cadet_salary": "зарплата именно кадета, например '500 $', или '' если не указана",
  "conditions": "чистый список условий по строкам, без markdown и мусора, без зарплат других должностей"
}
"""

COVER_PROMPT = """Ты — кандидат на морскую вакансию.
Твоя задача — написать короткое сообщение в мессенджер (крюингу или судовладельцу) для отклика на вакансию.

Правила:
- Пиши от первого лица. Тон: живой, уверенный, спокойный.
- Это сообщение в Telegram/WhatsApp, а не официальное письмо в госдуму. Никакого канцелярита, сложных деепричастных оборотов и фраз вроде "Я обладаю всеми необходимыми навыками" или "Спешу откликнуться".
- Письмо должно быть коротким: поздоровался, назвал вакансию, коротко обозначил интерес и готовность выслать CV/документы. Максимум 3-4 предложения.
- Никаких списков, markdown-разметки (*, **), хэштегов и эмодзи (максимум один 🤝 в конце, если уместно).
- Не выдумывай опыт, сертификаты или возраст. Оперируй только нейтральными фактами.

Пример хорошего вайба:
"Добрый день! Увидел вакансию палубного кадета на [Тип судна]. Готов рассмотреть предложение и выслать документы. Подскажите, куда лучше направить анкету?"

Верни ТОЛЬКО текст самого сообщения, без кавычек и вводных слов.
"""

_REQUIRED_FIELDS = {
    "is_vacancy", "category", "confidence", "reason",
    "role", "summary", "cadet_salary", "conditions",
}
_VALID_CATEGORIES = {"vacancy", "candidate", "irrelevant", "uncertain"}


def _user_prompt(text: str, channel_title: str) -> str:
    return f"Канал: {channel_title}\n\nТекст сообщения:\n{text}"


def _extract_json(raw: str) -> Optional[dict[str, Any]]:
    raw = (raw or "").strip()
    if not raw:
        return None

    # модели иногда оборачивают ответ в ```json
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw[:4].lower() == "json":
            raw = raw[4:]
        raw = raw.strip()

    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        pass

    # последний шанс — вырезаем первый {...}
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(raw[start:end + 1])
        except (json.JSONDecodeError, ValueError):
            pass

    return None


def _validate_classification(content: str) -> Optional[dict[str, Any]]:
    data = _extract_json(content)
    if not isinstance(data, dict):
        return None
    if not _REQUIRED_FIELDS.issubset(data.keys()):
        return None
    if data["category"] not in _VALID_CATEGORIES:
        return None
    return data


def _validate_text(content: str) -> Optional[str]:
    text = content.strip()
    return text or None


def _call_openrouter(model: str, system: str, user: str, temperature: float) -> Optional[str]:
    if not config.OR_KEY:
        logger.warning("OR_KEY не задан — пропускаем модель %s", model)
        return None

    try:
        resp = httpx.post(
            config.OR_URL,
            headers={
                "Authorization": f"Bearer {config.OR_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": temperature,
            },
            timeout=config.OR_TIMEOUT,
        )
    except httpx.TimeoutException:
        logger.warning("OpenRouter: таймаут (%s)", model)
        return None
    except httpx.RequestError as exc:
        logger.warning("OpenRouter: сетевая ошибка (%s): %s", model, exc)
        return None

    if resp.status_code == 429:
        logger.warning("OpenRouter: rate limit для %s", model)
        return None
    if resp.status_code != 200:
        logger.warning("OpenRouter: код %s от %s", resp.status_code, model)
        return None

    try:
        content = resp.json()["choices"][0]["message"]["content"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError):
        logger.warning("OpenRouter: битый ответ от %s", model)
        return None

    return content if content and content.strip() else None


def _call_ollama(model: str, system: str, user: str) -> Optional[str]:
    try:
        resp = httpx.post(
            config.OLLAMA_URL,
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "stream": False,
            },
            timeout=None,  # локальная, таймаут не нужен
        )
    except httpx.RequestError as exc:
        logger.error("Ollama (%s) недоступна: %s", model, exc)
        return None

    if resp.status_code != 200:
        logger.error("Ollama (%s): код %s", model, resp.status_code)
        return None

    try:
        content = resp.json()["message"]["content"]
    except (json.JSONDecodeError, KeyError, TypeError):
        logger.error("Ollama (%s): неожиданный формат ответа", model)
        return None

    return content if content and content.strip() else None


def _cascade(
    system: str,
    user: str,
    validate: Callable[[str], Optional[Any]],
    *,
    temperature: float,
    label: str,
) -> Optional[Any]:
    """Перебирает OpenRouter-модели, потом Ollama — берём первый валидный ответ."""
    for model in config.OR_MODELS:
        logger.info("%s: пробуем %s", label, model)
        raw = _call_openrouter(model, system, user, temperature)
        if raw is None:
            continue
        result = validate(raw)
        if result is not None:
            return result
        logger.info("%s: %s — невалидный ответ, идём дальше", label, model)

    for model in config.OLLAMA_MODELS:
        logger.info("%s: OpenRouter недоступен, fallback на Ollama (%s)", label, model)
        raw = _call_ollama(model, system, user)
        if raw is None:
            continue
        result = validate(raw)
        if result is not None:
            return result
        logger.info("%s: Ollama %s — невалидный ответ", label, model)

    return None


def classify_message(text: str, channel_title: str) -> Optional[dict[str, Any]]:
    """None — все модели упали или дали мусор."""
    result = _cascade(
        SYSTEM_PROMPT,
        _user_prompt(text, channel_title),
        _validate_classification,
        temperature=0.1,
        label="Классификация",
    )
    if result is None:
        logger.error("Полный провал классификации (все модели)")
    return result


def _cover_prompt(vacancy: dict[str, Any]) -> str:
    lines = [
        f"ID вакансии: {vacancy.get('id')}",
        f"Канал: {vacancy.get('channel_title', '—')}",
        f"Должность: {vacancy.get('role', '—')}",
        f"Краткая суть: {vacancy.get('summary', '—')}",
    ]

    salary = (vacancy.get("cadet_salary") or "").strip()
    if salary:
        lines.append(f"Зарплата кадета: {salary}")

    conditions = (vacancy.get("conditions") or "").strip()
    if conditions:
        lines.append("Условия:")
        lines.append(conditions)

    link = (vacancy.get("link") or "").strip()
    if link:
        lines.append(f"Ссылка: {link}")

    return "\n".join(lines)


def generate_cover_letter(vacancy: dict[str, Any]) -> Optional[str]:
    return _cascade(
        COVER_PROMPT,
        _cover_prompt(vacancy),
        _validate_text,
        temperature=0.4,
        label="Cover letter",
    )
