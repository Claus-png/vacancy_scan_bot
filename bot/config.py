"""
Настройки бота.

Все параметры берутся из `.env`. Секреты в коде не хранятся и в логи не попадают.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


def _env_int(name: str, default: str) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value else int(default)


def _env_path(name: str, default: str) -> Path:
    path = Path(os.getenv(name, default))
    return path if path.is_absolute() else BASE_DIR / path


# Telegram (userbot)
TG_API_ID: int = _env_int("TG_API_ID", "0")
TG_API_HASH: str = os.getenv("TG_API_HASH", "")
TG_PHONE: str = os.getenv("TG_PHONE", "")
TG_SESSION_PATH: Path = _env_path("TG_SESSION_PATH", "session/userbot")

# Получатели уведомлений.
# Формат: RECIPIENTS=id:username,id:username,...
# username можно опустить: 1234567890,9876543210:someone
# id — числовой Telegram user id (узнать через @userinfobot).
def _parse_recipients(raw: str) -> list[tuple[int, str]]:
    result = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        bits = part.split(":", 1)
        uid_str = bits[0].strip()
        if not uid_str.isdigit():
            continue
        uname = bits[1].strip() if len(bits) > 1 else ""
        result.append((int(uid_str), uname))
    return result

RECIPIENTS_MAP: list[tuple[int, str]] = _parse_recipients(os.getenv("RECIPIENTS", ""))
RECIPIENTS: list[int] = [uid for uid, _ in RECIPIENTS_MAP if uid]

# Свои/служебные аккаунты — исключаются из сканирования диалогов.
EXCLUDED_USER_IDS: set[int] = set(RECIPIENTS)

# Режим работы
POLL_INTERVAL: int = _env_int("POLL_INTERVAL", "1800")  # 30 минут
HISTORY_HOURS: int = _env_int("HISTORY_HOURS", "48")

# Лимит сообщений за проход на чат, если по диалогу ещё нет отметки
# last_message_id (первый проход / исторический бэкап).
HISTORY_MSG_LIMIT: int = _env_int("HISTORY_MSG_LIMIT", "3000")

# Лимит сообщений на чат при обычной проверке (новых обычно мало).
INC_MSG_LIMIT: int = _env_int("INC_MSG_LIMIT", "500")

# Через сколько минут повторять попытку классификации для сообщений,
# на которых AI временно упал (status="ai_failed").
AI_RETRY_MINS: int = _env_int("AI_RETRY_MINS", "30")

# БД
DB_PATH: Path = _env_path("DB_PATH", "data/processed.sqlite3")

# OpenRouter
OR_KEY: str = os.getenv("OR_KEY", "")
OR_URL: str = os.getenv("OR_URL", "https://openrouter.ai/api/v1/chat/completions")
OR_TIMEOUT: int = _env_int("OR_TIMEOUT", "300")  # 5 минут

# Каскад моделей, перебираются по порядку до первого валидного ответа.
OR_MODELS: list[str] = [
    "nvidia/nemotron-3-super-120b-a12b:free",
    "google/gemma-4-31b-it:free",
    "openai/gpt-oss-120b:free",
]

# Ollama (локальный fallback, если OpenRouter полностью недоступен)
OLLAMA_URL: str = os.getenv("OLLAMA_URL", "http://localhost:11434/api/chat")
OLLAMA_MODELS: list[str] = [
    model
    for model in (os.getenv("OLLAMA_MODEL_PRIMARY", ""), os.getenv("OLLAMA_MODEL_SECONDARY", ""))
    if model
]

# Ключевые слова темы (вакансии deck cadet / палубный кадет)
TOPIC_KEYWORDS: list[str] = [
    "deck cadet",
    "deck-cadet",
    "deck officer cadet",
    "deck officer trainee",
    "deck-officer-cadet",
    "deck trainee",
    "deck-trainee",
    "deck apprentice",
    "deck-apprentice",
    "trainee deck",
    "junior deck",
    "junior deck officer",
    "junior deck cadet",
    "marine cadet",
    "maritime cadet",
    "nautical cadet",
    "cadet deck",
    "deck rating cadet",
    "seaman cadet",
    "ship cadet",
    "naval cadet",
    "палубный кадет",
    "палубного кадета",
    "палубному кадету",
    "палубным кадетом",
    "палубном кадете",
    "палубная кадет",
    "кадет судоводитель",
    "кадета судоводителя",
    "кадету судоводителю",
    "кадет палубы",
    "кадета палубы",
    "кадет на палубу",
    "практикант палуба",
    "практикант на палубу",
    "практиканта на палубу",
    "практикант по палубе",
    "стажёр палуба",
    "стажёра палубы",
    "курсант палубы",
    "курсанта палубы",
    "палубный курсант",
    "палубного курсанта",
    "морской кадет",
    "морского кадета",
    "cadet",
    "кадет",
]

# Стоп-слова (признаки соискателя)
JOBSEEKER_KEYWORDS: list[str] = [
    "ищу работу",
    "ищу место",
    "ищу рейс",
    "ищу вакансию",
    "ищу вакансии",
    "в поиске работы",
    "в поиске рейса",
    "looking for job",
    "looking for position",
    "looking for cadet position",
    "looking for deck cadet job",
    "looking for deck cadet vacancy",
    "looking for seafarer job",
    "seeking job",
    "seeking position",
    "find job",
    "need job",
    "need work",
    "ready to join",
    "available for job",
    "my cv",
    "attached cv",
    "attached resume",
    "no experience",
    "without experience",
    "готов рассмотреть",
    "готов выйти",
    "готов к работе",
    "могу выйти",
    "нужна практика",
    "хочу устроиться",
    "ищу контракт",
    "резюме",
    "cv",
    "без опыта",
    "опыт работы",
    "молодой специалист",
    "выпускник",
    "студент",
    "курсант",
]

# Слова-признаки работодателя
EMPLOYER_KEYWORDS: list[str] = [
    "требуется",
    "требуются",
    "требуется кадет",
    "требуется на судно",
    "требуется палубный кадет",
    "вакансия",
    "вакансии",
    "открыта вакансия",
    "есть вакансия",
    "есть место",
    "ищем",
    "набираем",
    "набор",
    "приглашаем",
    "приглашаем в экипаж",
    "примем",
    "рассмотрим",
    "предлагаем",
    "подбор экипажа",
    "нужен",
    "нужны",
    "нужен кадет",
    "срочно",
    "hiring",
    "hire",
    "recruiting",
    "recruitment",
    "wanted",
    "required",
    "vacancy",
    "vacancies",
    "open position",
    "position available",
    "available position",
    "opening for",
    "we need",
    "we are looking for",
    "we are hiring",
    "we are recruiting",
    "looking to hire",
    "looking to recruit",
    "now hiring",
    "crew required",
    "deck cadet required",
    "cadet required",
    "apply now",
    "join our team",
]

LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
