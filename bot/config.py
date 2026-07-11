"""
Конфигурация бота.

Все секреты и параметры берутся из переменных окружения (.env).
Ничего не хардкодится в коде, ничего не логируется.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# Корень проекта (один уровень выше пакета bot/)
BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


def _env_int(name: str, default: str) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value else int(default)


def _env_path(name: str, default: str) -> Path:
    value = os.getenv(name, default)
    path = Path(value)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


# --- Telegram (userbot) ---
TG_API_ID: int = _env_int("TG_API_ID", "0")
TG_API_HASH: str = os.getenv("TG_API_HASH", "")
TG_PHONE: str = os.getenv("TG_PHONE", "")
TG_SESSION_PATH: Path = _env_path("TG_SESSION_PATH", "session/userbot")

# --- Получатели результатов (жёстко ограничено) ---
# ID используются для идентификации/исключения из сканирования.
# username — для надёжного резолва entity (Telethon не может отправить
# сообщение по "голому" user_id, если сущность ещё не закэширована, а
# username резолвится через Telegram напрямую даже без предыдущих чатов).
RECIPIENT_1_ID: int = _env_int("RECIPIENT_1_ID", "7594226385")
RECIPIENT_2_ID: int = _env_int("RECIPIENT_2_ID", "8233869344")
RECIPIENT_1_USERNAME: str = os.getenv("RECIPIENT_1_USERNAME", "ethon_mils")
RECIPIENT_2_USERNAME: str = os.getenv("RECIPIENT_2_USERNAME", "teddy_ga")

RECIPIENTS: list[int] = [RECIPIENT_1_ID, RECIPIENT_2_ID]

# (id, username) пары — username используется как основной способ резолва.
RECIPIENT_TARGETS: list[tuple[int, str]] = [
    (RECIPIENT_1_ID, RECIPIENT_1_USERNAME),
    (RECIPIENT_2_ID, RECIPIENT_2_USERNAME),
]

# --- Исключённые из сканирования пользователи (свои/служебные аккаунты) ---
EXCLUDED_USER_IDS: set[int] = {RECIPIENT_1_ID, RECIPIENT_2_ID}

# --- Режим работы ---
POLL_INTERVAL_SECONDS: int = _env_int("POLL_INTERVAL_SECONDS", "1800")  # 30 минут
HISTORY_DEPTH_HOURS: int = _env_int("HISTORY_DEPTH_HOURS", "48")

# Лимит сообщений за проход на чат, если по диалогу ещё нет отметки
# last_message_id (первый проход / исторический бэкап).
HISTORY_MAX_MESSAGES_PER_CHAT: int = _env_int("HISTORY_MAX_MESSAGES_PER_CHAT", "3000")

# Лимит сообщений за проход на чат, если last_message_id уже известен
# (инкрементальный скан — обычно новых сообщений мало).
INCREMENTAL_MAX_MESSAGES_PER_CHAT: int = _env_int("INCREMENTAL_MAX_MESSAGES_PER_CHAT", "500")

# Через сколько минут повторять попытку классификации для сообщений,
# на которых AI временно упал (ai_failed).
AI_RETRY_AFTER_MINUTES: int = _env_int("AI_RETRY_AFTER_MINUTES", "30")

# --- База данных ---
DB_PATH: Path = _env_path("DB_PATH", "data/processed.sqlite3")

# --- OpenRouter ---
OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
OPENROUTER_URL: str = os.getenv("OPENROUTER_URL", "https://openrouter.ai/api/v1/chat/completions")
OPENROUTER_MODELS: list[str] = [
    "nvidia/nemotron-3-super-120b-a12b:free",
    "google/gemma-4-31b-it:free",
    "openai/gpt-oss-120b:free",
]
OPENROUTER_TIMEOUT_SECONDS: int = _env_int("OPENROUTER_TIMEOUT_SECONDS", "300")  # 5 минут

# --- Ollama (fallback, локальный каскад) ---
OLLAMA_URL: str = os.getenv("OLLAMA_URL", "http://localhost:11434/api/chat")
# Порядок: сначала главная модель без цензуры, затем второстепенная с цензурой.
OLLAMA_MODELS: list[str] = [
    os.getenv("OLLAMA_MODEL_PRIMARY", "gsex-12:latest"),
    os.getenv("OLLAMA_MODEL_SECONDARY", "gemma4:12b"),
]

# --- Ключевые слова темы (триггеры вакансий deck cadet) ---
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

# --- Стоп-слова (признаки соискателя) ---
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

# --- Слова-признаки работодателя ---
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
