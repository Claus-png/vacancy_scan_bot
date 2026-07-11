"""
Хранилище обработанных сообщений (SQLite).

Защита от повторной обработки: пара (channel_id, message_id) — первичный
ключ. Повторный вызов mark_processed просто перезаписывает статус/категорию.
"""
from __future__ import annotations

import datetime
import sqlite3
from contextlib import contextmanager
from typing import Iterator, Optional

from . import config

_SCHEMA = """
CREATE TABLE IF NOT EXISTS processed_messages (
    channel_id   INTEGER NOT NULL,
    message_id   INTEGER NOT NULL,
    processed_at TEXT    NOT NULL,
    status       TEXT,
    category     TEXT,
    PRIMARY KEY (channel_id, message_id)
);

CREATE TABLE IF NOT EXISTS dialog_state (
    channel_id       INTEGER PRIMARY KEY,
    last_message_id  INTEGER NOT NULL,
    updated_at       TEXT    NOT NULL
);
"""


def init_db() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.executescript(_SCHEMA)
        conn.commit()


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(config.DB_PATH)
    try:
        yield conn
    finally:
        conn.close()


def is_processed(channel_id: int, message_id: int) -> bool:
    """
    Сообщение считается обработанным, если оно есть в БД со статусом
    'processed' или 'filtered'. Сообщения со статусом 'ai_failed' НЕ
    считаются окончательно обработанными до истечения AI_RETRY_AFTER_MINUTES
    — для них допускается повторная попытка классификации.
    """
    with _connect() as conn:
        cur = conn.execute(
            "SELECT status, processed_at FROM processed_messages "
            "WHERE channel_id = ? AND message_id = ?",
            (channel_id, message_id),
        )
        row = cur.fetchone()

    if row is None:
        return False

    status, processed_at = row
    if status != "ai_failed":
        return True

    # ai_failed: считаем обработанным только если retry-окно ещё не истекло
    try:
        ts = datetime.datetime.fromisoformat(processed_at)
    except ValueError:
        return False

    elapsed = datetime.datetime.now(datetime.timezone.utc) - ts
    return elapsed < datetime.timedelta(minutes=config.AI_RETRY_AFTER_MINUTES)


def mark_processed(
    channel_id: int,
    message_id: int,
    status: str = "processed",
    category: Optional[str] = None,
) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO processed_messages
                (channel_id, message_id, processed_at, status, category)
            VALUES (?, ?, ?, ?, ?)
            """,
            (channel_id, message_id, datetime.datetime.now(datetime.timezone.utc).isoformat(), status, category),
        )
        conn.commit()


def get_last_message_id(channel_id: int) -> Optional[int]:
    """Последний обработанный message_id для диалога (для инкрементального скана)."""
    with _connect() as conn:
        cur = conn.execute(
            "SELECT last_message_id FROM dialog_state WHERE channel_id = ?",
            (channel_id,),
        )
        row = cur.fetchone()
        return row[0] if row else None


def set_last_message_id(channel_id: int, message_id: int) -> None:
    """Запоминает максимальный увиденный message_id для диалога."""
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO dialog_state (channel_id, last_message_id, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                last_message_id = MAX(last_message_id, excluded.last_message_id),
                updated_at = excluded.updated_at
            """,
            (channel_id, message_id, datetime.datetime.now(datetime.timezone.utc).isoformat()),
        )
        conn.commit()
