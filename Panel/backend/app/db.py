from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import os
from pathlib import Path
import sqlite3
from typing import Iterator

from app.config import Settings
from app.security import hash_password


MEMBER_COLOR_TOKENS = (
    "indigo",
    "sky",
    "emerald",
    "coral",
    "amber",
    "violet",
    "rose",
    "teal",
    "blue",
    "orange",
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS app_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    group_name TEXT NOT NULL DEFAULT 'Antigravity 拼车看板',
    monthly_plan_cost REAL,
    cost_currency TEXT NOT NULL DEFAULT 'USD',
    cost_split_mode TEXT NOT NULL DEFAULT 'total_tokens',
    daily_member_token_limit INTEGER,
    monthly_member_token_limit INTEGER,
    group_monthly_token_limit INTEGER,
    online_threshold_minutes INTEGER NOT NULL DEFAULT 15,
    expose_group_token_to_viewers INTEGER NOT NULL DEFAULT 1,
    viewer_password_hash TEXT NOT NULL,
    admin_password_hash TEXT NOT NULL,
    group_ingest_token TEXT NOT NULL,
    auth_version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_email TEXT UNIQUE,
    fallback_key TEXT UNIQUE,
    display_name TEXT,
    custom_name TEXT,
    account_name TEXT,
    color TEXT NOT NULL DEFAULT 'indigo',
    daily_token_limit INTEGER,
    monthly_token_limit INTEGER,
    is_hidden INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
    manual_member_override INTEGER NOT NULL DEFAULT 0,
    label TEXT,
    hostname TEXT NOT NULL,
    platform TEXT NOT NULL,
    os_version TEXT NOT NULL,
    arch TEXT NOT NULL,
    client_kind TEXT NOT NULL,
    client_version TEXT NOT NULL,
    member_display_name TEXT,
    account_email TEXT,
    account_name TEXT,
    account_source TEXT NOT NULL DEFAULT 'none',
    account_observed_at TEXT,
    last_sent_at TEXT NOT NULL,
    last_received_at TEXT NOT NULL,
    last_trigger TEXT NOT NULL,
    file_count INTEGER NOT NULL DEFAULT 0,
    read_failures INTEGER NOT NULL DEFAULT 0,
    last_summary_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_hourly (
    device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    bucket_start TEXT NOT NULL,
    date_key TEXT NOT NULL,
    source TEXT NOT NULL,
    model_key TEXT NOT NULL,
    model TEXT,
    display_name TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    responses INTEGER NOT NULL DEFAULT 0,
    tool_calls INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id, bucket_start, source, model_key)
);

CREATE TABLE IF NOT EXISTS usage_daily (
    device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    source TEXT NOT NULL,
    model_key TEXT NOT NULL,
    model TEXT,
    display_name TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    responses INTEGER NOT NULL DEFAULT 0,
    tool_calls INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id, date, source, model_key)
);

CREATE TABLE IF NOT EXISTS prompts_hourly (
    device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    bucket_start TEXT NOT NULL,
    date_key TEXT NOT NULL,
    source TEXT NOT NULL,
    user_prompts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id, bucket_start, source)
);

CREATE TABLE IF NOT EXISTS prompts_daily (
    device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    source TEXT NOT NULL,
    user_prompts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id, date, source)
);

CREATE TABLE IF NOT EXISTS push_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    token_prefix TEXT NOT NULL,
    bound_member_id INTEGER REFERENCES members(id) ON DELETE SET NULL,
    revoked_at TEXT,
    last_used_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_events (
    event_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    member_id INTEGER,
    trigger TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    status TEXT NOT NULL,
    token_label TEXT NOT NULL DEFAULT 'group'
);

CREATE INDEX IF NOT EXISTS idx_devices_member_id ON devices(member_id);
CREATE INDEX IF NOT EXISTS idx_usage_daily_date_device ON usage_daily(date, device_id);
CREATE INDEX IF NOT EXISTS idx_usage_hourly_date_device ON usage_hourly(date_key, device_id);
CREATE INDEX IF NOT EXISTS idx_prompts_daily_date_device ON prompts_daily(date, device_id);
CREATE INDEX IF NOT EXISTS idx_prompts_hourly_date_device ON prompts_hourly(date_key, device_id);
CREATE INDEX IF NOT EXISTS idx_ingest_events_received ON ingest_events(received_at DESC);
"""


def pick_member_color(index: int) -> str:
    return MEMBER_COLOR_TOKENS[index % len(MEMBER_COLOR_TOKENS)]


class Database:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db_path: Path = settings.db_path

    def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.db_path.parent, 0o700)
        except OSError:
            pass

        conn = self._connect()
        try:
            conn.executescript(SCHEMA_SQL)
        finally:
            conn.close()

        with self.write_connection() as conn:
            row = conn.execute("SELECT id FROM app_settings WHERE id = 1").fetchone()
            if row is None:
                now_iso = datetime.now(self.settings.timezone).isoformat(timespec="seconds")
                conn.execute(
                    """
                    INSERT INTO app_settings (
                        id, group_name, monthly_plan_cost, cost_currency, cost_split_mode,
                        daily_member_token_limit, monthly_member_token_limit, group_monthly_token_limit,
                        online_threshold_minutes, expose_group_token_to_viewers,
                        viewer_password_hash, admin_password_hash, group_ingest_token,
                        auth_version, updated_at
                    ) VALUES (1, ?, NULL, 'USD', 'total_tokens', NULL, NULL, NULL, 15, 1, ?, ?, ?, 1, ?)
                    """,
                    (
                        "Antigravity 拼车看板",
                        hash_password(self.settings.initial_viewer_password),
                        hash_password(self.settings.initial_admin_password),
                        self.settings.initial_ingest_token,
                        now_iso,
                    ),
                )
        try:
            if self.db_path.exists():
                os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path,
            timeout=10.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    @contextmanager
    def read_connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write_connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()


def get_app_settings(conn: sqlite3.Connection) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM app_settings WHERE id = 1").fetchone()
    if row is None:
        raise RuntimeError("app_settings row not initialized")
    return row
