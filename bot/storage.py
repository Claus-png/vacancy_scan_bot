"""
SQLite-хранилище обработанных сообщений и вакансий.

Связка (channel_id, message_id) защищает от повторной обработки.
Вакансии хранятся отдельно с fingerprint по тексту — защита от дублей при репостах.
Команда /cover работает через get_vacancy() по vacancy_id из дайджеста.
"""

from __future__ import annotations

import datetime
import hashlib
import re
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

CREATE TABLE IF NOT EXISTS vacancies (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint        TEXT    NOT NULL UNIQUE,
    source_channel_id  INTEGER NOT NULL,
    source_message_id  INTEGER NOT NULL,
    channel_title      TEXT    NOT NULL,
    role               TEXT    NOT NULL,
    summary            TEXT    NOT NULL,
    cadet_salary       TEXT    NOT NULL,
    conditions         TEXT    NOT NULL,
    message_date       TEXT,
    link               TEXT    NOT NULL,
    confidence         TEXT    NOT NULL,
    category           TEXT    NOT NULL,
    created_at         TEXT    NOT NULL,
    updated_at         TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vacancies_source
    ON vacancies(source_channel_id, source_message_id);
"""


def init_db() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.executescript(_SCHEMA)
        conn.commit()


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def is_processed(channel_id: int, message_id: int) -> bool:
    # ai_failed — не финальный статус, повторяем через AI_RETRY_MINS
    with _connect() as conn:
        cur = conn.execute(
            "SELECT status, processed_at FROM processed_messages WHERE channel_id = ? AND message_id = ?",
            (channel_id, message_id),
        )
        row = cur.fetchone()

    if row is None:
        return False

    status, processed_at = row["status"], row["processed_at"]
    if status != "ai_failed":
        return True

    try:
        processed_ts = datetime.datetime.fromisoformat(processed_at)
    except ValueError:
        return False

    elapsed = datetime.datetime.now(datetime.timezone.utc) - processed_ts
    return elapsed < datetime.timedelta(minutes=config.AI_RETRY_MINS)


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
            (
                channel_id,
                message_id,
                datetime.datetime.now(datetime.timezone.utc).isoformat(),
                status,
                category,
            ),
        )
        conn.commit()


def get_last_message_id(channel_id: int) -> Optional[int]:
    with _connect() as conn:
        cur = conn.execute(
            "SELECT last_message_id FROM dialog_state WHERE channel_id = ?",
            (channel_id,),
        )
        row = cur.fetchone()
        return row["last_message_id"] if row else None


def set_last_message_id(channel_id: int, message_id: int) -> None:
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


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def _fingerprint(source_text: str) -> str:
    # sha256 по нормализованному тексту — репосты дают тот же хэш
    payload = _normalize_text(source_text).encode("utf-8", errors="ignore")
    return hashlib.sha256(payload).hexdigest()


def upsert_vacancy(
    *,
    source_channel_id: int,
    source_message_id: int,
    source_text: str,
    channel_title: str,
    role: str,
    summary: str,
    cadet_salary: str,
    conditions: str,
    message_date: Optional[datetime.datetime],
    link: str,
    confidence: str,
    category: str,
) -> int:
    fp = _fingerprint(source_text)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    msg_date = message_date.isoformat() if message_date else None

    with _connect() as conn:
        cur = conn.execute("SELECT id FROM vacancies WHERE fingerprint = ?", (fp,))
        row = cur.fetchone()

        if row is not None:
            vid = int(row["id"])
            conn.execute(
                """
                UPDATE vacancies SET
                    updated_at = ?,
                    channel_title = ?,
                    role = ?,
                    summary = ?,
                    cadet_salary = ?,
                    conditions = ?,
                    message_date = ?,
                    link = ?,
                    confidence = ?,
                    category = ?,
                    source_channel_id = ?,
                    source_message_id = ?
                WHERE id = ?
                """,
                (now, channel_title, role, summary, cadet_salary, conditions,
                 msg_date, link, confidence, category, source_channel_id, source_message_id, vid),
            )
            conn.commit()
            return vid

        cur = conn.execute(
            """
            INSERT INTO vacancies (
                fingerprint, source_channel_id, source_message_id, channel_title,
                role, summary, cadet_salary, conditions, message_date, link,
                confidence, category, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (fp, source_channel_id, source_message_id, channel_title,
             role, summary, cadet_salary, conditions, msg_date, link,
             confidence, category, now, now),
        )
        conn.commit()
        return int(cur.lastrowid)


def get_vacancy(vacancy_id: int) -> Optional[dict]:
    with _connect() as conn:
        cur = conn.execute(
            """
            SELECT id, source_channel_id, source_message_id, channel_title, role,
                   summary, cadet_salary, conditions, message_date, link,
                   confidence, category, created_at, updated_at
            FROM vacancies
            WHERE id = ?
            """,
            (vacancy_id,),
        )
        row = cur.fetchone()
    return dict(row) if row is not None else None
