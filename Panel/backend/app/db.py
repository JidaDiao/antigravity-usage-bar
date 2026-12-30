from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import os
from pathlib import Path
import sqlite3
from threading import Lock
from typing import Iterator
from zoneinfo import ZoneInfo

from app.config import Settings
from app.security import hash_password


SCHEMA_VERSION = 4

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
    "cyan",
    "lime",
    "fuchsia",
    "slate",
    "pink",
    "yellow",
)

ACCOUNT_ROLES = ("primary", "family_member", "standalone", "unknown")
POOL_PLAN_TYPES = ("ultra_20x", "ultra_5x", "ultra", "pro", "free", "custom")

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
    guard_enabled INTEGER NOT NULL DEFAULT 0,
    guard_policy_ttl_seconds INTEGER NOT NULL DEFAULT 600,
    guard_fast_sync_ratio REAL NOT NULL DEFAULT 0.85,
    guard_fast_sync_interval_seconds INTEGER NOT NULL DEFAULT 60,
    guard_fail_mode TEXT NOT NULL DEFAULT 'open',
    viewer_password_hash TEXT NOT NULL,
    admin_password_hash TEXT NOT NULL,
    group_ingest_token TEXT NOT NULL,
    auth_version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    color TEXT NOT NULL DEFAULT 'indigo',
    daily_token_limit INTEGER,
    monthly_token_limit INTEGER,
    is_hidden INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subscription_pools (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    plan_type TEXT NOT NULL DEFAULT 'ultra',
    primary_account_id INTEGER,
    color TEXT NOT NULL DEFAULT 'indigo',
    monthly_cost REAL,
    cost_currency TEXT NOT NULL DEFAULT 'USD',
    cost_split_mode TEXT NOT NULL DEFAULT 'total_tokens',
    window_5h_token_limit INTEGER,
    weekly_token_limit INTEGER,
    monthly_token_limit INTEGER,
    is_hidden INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    account_name TEXT,
    label TEXT,
    role TEXT NOT NULL DEFAULT 'unknown',
    pool_id INTEGER REFERENCES subscription_pools(id) ON DELETE SET NULL,
    default_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    detected_tier_id TEXT,
    detected_tier_name TEXT,
    last_quota_json TEXT,
    quota_observed_at TEXT,
    quota_observed_device_id TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    observed_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    manual_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    custom_label TEXT,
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
    last_summary_json TEXT NOT NULL,
    last_usage_generated_at TEXT,
    last_policy_json TEXT,
    last_policy_issued_at TEXT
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

-- Account-attributed delta ledger tables (account_id = 0 denotes unassigned/unknown account).
CREATE TABLE IF NOT EXISTS account_usage_hourly (
    device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL DEFAULT 0,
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
    PRIMARY KEY (device_id, account_id, bucket_start, source, model_key)
);

CREATE TABLE IF NOT EXISTS account_usage_daily (
    device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL DEFAULT 0,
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
    PRIMARY KEY (device_id, account_id, date, source, model_key)
);

CREATE TABLE IF NOT EXISTS account_prompts_hourly (
    device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL DEFAULT 0,
    bucket_start TEXT NOT NULL,
    date_key TEXT NOT NULL,
    source TEXT NOT NULL,
    user_prompts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id, account_id, bucket_start, source)
);

CREATE TABLE IF NOT EXISTS account_prompts_daily (
    device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL DEFAULT 0,
    date TEXT NOT NULL,
    source TEXT NOT NULL,
    user_prompts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (device_id, account_id, date, source)
);

CREATE TABLE IF NOT EXISTS push_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    token_prefix TEXT NOT NULL,
    bound_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    revoked_at TEXT,
    last_used_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_events (
    event_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    user_id INTEGER,
    account_id INTEGER,
    trigger TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    status TEXT NOT NULL,
    token_label TEXT NOT NULL DEFAULT 'group'
);

CREATE TABLE IF NOT EXISTS quota_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    scope_type TEXT NOT NULL CHECK (scope_type IN ('device', 'user', 'account', 'pool', 'user_pool')),
    device_id TEXT REFERENCES devices(device_id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    account_id INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
    pool_id INTEGER REFERENCES subscription_pools(id) ON DELETE CASCADE,
    window_kind TEXT NOT NULL CHECK (window_kind IN ('5h', 'today', 'week', 'month')),
    metric TEXT NOT NULL DEFAULT 'total_tokens' CHECK (metric IN ('total_tokens', 'weighted_usage')),
    limit_value INTEGER NOT NULL CHECK (limit_value > 0),
    warn_ratio REAL NOT NULL DEFAULT 0.8 CHECK (warn_ratio > 0 AND warn_ratio <= 1.0),
    action TEXT NOT NULL DEFAULT 'warn' CHECK (action IN ('warn', 'block')),
    enabled INTEGER NOT NULL DEFAULT 1,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_devices_user_id ON devices(user_id);
CREATE INDEX IF NOT EXISTS idx_devices_observed_account ON devices(observed_account_id);
CREATE INDEX IF NOT EXISTS idx_devices_manual_account ON devices(manual_account_id);
CREATE INDEX IF NOT EXISTS idx_accounts_pool_id ON accounts(pool_id);
CREATE INDEX IF NOT EXISTS idx_usage_daily_date_device ON usage_daily(date, device_id);
CREATE INDEX IF NOT EXISTS idx_usage_hourly_date_device ON usage_hourly(date_key, device_id);
CREATE INDEX IF NOT EXISTS idx_usage_hourly_bucket_device ON usage_hourly(bucket_start, device_id);
CREATE INDEX IF NOT EXISTS idx_prompts_daily_date_device ON prompts_daily(date, device_id);
CREATE INDEX IF NOT EXISTS idx_prompts_hourly_date_device ON prompts_hourly(date_key, device_id);
CREATE INDEX IF NOT EXISTS idx_prompts_hourly_bucket_device ON prompts_hourly(bucket_start, device_id);
CREATE INDEX IF NOT EXISTS idx_account_usage_daily_date_account ON account_usage_daily(date, account_id, device_id);
CREATE INDEX IF NOT EXISTS idx_account_usage_daily_device_date ON account_usage_daily(device_id, date);
CREATE INDEX IF NOT EXISTS idx_account_usage_hourly_date_account ON account_usage_hourly(date_key, account_id, device_id);
CREATE INDEX IF NOT EXISTS idx_account_usage_hourly_bucket_account ON account_usage_hourly(bucket_start, account_id, device_id);
CREATE INDEX IF NOT EXISTS idx_account_usage_hourly_device_bucket ON account_usage_hourly(device_id, bucket_start);
CREATE INDEX IF NOT EXISTS idx_account_prompts_daily_date_account ON account_prompts_daily(date, account_id, device_id);
CREATE INDEX IF NOT EXISTS idx_account_prompts_hourly_date_account ON account_prompts_hourly(date_key, account_id, device_id);
CREATE INDEX IF NOT EXISTS idx_account_prompts_hourly_bucket_account ON account_prompts_hourly(bucket_start, account_id, device_id);
CREATE INDEX IF NOT EXISTS idx_ingest_events_received ON ingest_events(received_at DESC);
CREATE INDEX IF NOT EXISTS idx_quota_rules_enabled_scope ON quota_rules(enabled, scope_type, window_kind);
"""


def pick_member_color(index: int) -> str:
    return MEMBER_COLOR_TOKENS[index % len(MEMBER_COLOR_TOKENS)]


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(r["name"]) for r in rows}


def _migrate_v3_to_v4(conn: sqlite3.Connection, *, tz: ZoneInfo = ZoneInfo("Asia/Shanghai")) -> None:
    """Install and seed the cycle ledger atomically, including on a fresh database."""
    # Import lazily so bootstrap and admin changes use the same snapshot rules as ingestion.
    from app.ingest import refresh_quota_cycles

    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS quota_cycles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope_type TEXT NOT NULL CHECK (scope_type IN ('pool', 'account')),
                pool_id INTEGER REFERENCES subscription_pools(id) ON DELETE CASCADE,
                account_id INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
                scope_key TEXT NOT NULL,
                model_family TEXT NOT NULL CHECK (model_family IN ('gemini', 'claude_gpt', 'other')),
                status TEXT NOT NULL CHECK (status IN ('active', 'reset_idle', 'exhausted', 'closed')),
                cycle_start TEXT NOT NULL,
                cycle_reset_at TEXT,
                exhausted_at TEXT,
                closed_at TEXT,
                last_remaining_fraction REAL NOT NULL CHECK (last_remaining_fraction BETWEEN 0 AND 1),
                min_remaining_fraction REAL NOT NULL CHECK (min_remaining_fraction BETWEEN 0 AND 1),
                observed_at TEXT NOT NULL,
                observed_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
                observed_device_id TEXT,
                start_source TEXT NOT NULL CHECK (start_source IN ('live_quota', 'observed_reset', 'prior_reset')),
                final_tokens INTEGER,
                final_api_cost_usd REAL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((scope_type = 'pool' AND pool_id IS NOT NULL AND account_id IS NULL
                        AND scope_key = 'pool:' || pool_id)
                    OR (scope_type = 'account' AND account_id IS NOT NULL AND pool_id IS NULL
                        AND scope_key = 'account:' || account_id)),
                CHECK (min_remaining_fraction <= last_remaining_fraction),
                CHECK (status != 'exhausted' OR exhausted_at IS NOT NULL),
                CHECK (status != 'closed' OR
                       (closed_at IS NOT NULL AND final_tokens IS NOT NULL AND final_api_cost_usd IS NOT NULL))
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_quota_cycles_scope_family_status "
            "ON quota_cycles(scope_key, model_family, status, id DESC)"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_quota_cycles_one_open "
            "ON quota_cycles(scope_key, model_family) WHERE status IN ('active', 'reset_idle', 'exhausted')"
        )
        if conn.execute("PRAGMA user_version").fetchone()[0] < 4:
            refresh_quota_cycles(conn, tz=tz)
            conn.execute("PRAGMA user_version = 4")
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _migrate_v2_to_v3(conn: sqlite3.Connection) -> None:
    """Idempotently migrate v2 schema to v3 (guard settings, device watermark/policy cache, quota_rules)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        app_cols = _table_columns(conn, "app_settings")
        app_additions = [
            ("guard_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("guard_policy_ttl_seconds", "INTEGER NOT NULL DEFAULT 600"),
            ("guard_fast_sync_ratio", "REAL NOT NULL DEFAULT 0.85"),
            ("guard_fast_sync_interval_seconds", "INTEGER NOT NULL DEFAULT 60"),
            ("guard_fail_mode", "TEXT NOT NULL DEFAULT 'open'"),
        ]
        for col, ddl in app_additions:
            if col not in app_cols:
                conn.execute(f"ALTER TABLE app_settings ADD COLUMN {col} {ddl}")

        dev_cols = _table_columns(conn, "devices")
        dev_additions = [
            ("last_usage_generated_at", "TEXT"),
            ("last_policy_json", "TEXT"),
            ("last_policy_issued_at", "TEXT"),
        ]
        for col, ddl in dev_additions:
            if col not in dev_cols:
                conn.execute(f"ALTER TABLE devices ADD COLUMN {col} {ddl}")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS quota_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                scope_type TEXT NOT NULL CHECK (scope_type IN ('device', 'user', 'account', 'pool', 'user_pool')),
                device_id TEXT REFERENCES devices(device_id) ON DELETE CASCADE,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                account_id INTEGER REFERENCES accounts(id) ON DELETE CASCADE,
                pool_id INTEGER REFERENCES subscription_pools(id) ON DELETE CASCADE,
                window_kind TEXT NOT NULL CHECK (window_kind IN ('5h', 'today', 'week', 'month')),
                metric TEXT NOT NULL DEFAULT 'total_tokens' CHECK (metric IN ('total_tokens', 'weighted_usage')),
                limit_value INTEGER NOT NULL CHECK (limit_value > 0),
                warn_ratio REAL NOT NULL DEFAULT 0.8 CHECK (warn_ratio > 0 AND warn_ratio <= 1.0),
                action TEXT NOT NULL DEFAULT 'warn' CHECK (action IN ('warn', 'block')),
                enabled INTEGER NOT NULL DEFAULT 1,
                note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_quota_rules_enabled_scope ON quota_rules(enabled, scope_type, window_kind)"
        )
        conn.execute("PRAGMA user_version = 3;")
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _migrate_v1_to_v2(conn: sqlite3.Connection, now_iso: str) -> None:
    """Losslessly migrate a legacy v1 schema (members-coupled) to v2 (four-layer decoupled)."""
    conn.execute("PRAGMA foreign_keys = OFF;")
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Re-check under the IMMEDIATE write lock so concurrent cold starts never double-migrate.
        if not _table_exists(conn, "members") or _table_exists(conn, "users"):
            conn.execute("COMMIT")
            return

        # Create new v2 entity and ledger tables.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                color TEXT NOT NULL DEFAULT 'indigo',
                daily_token_limit INTEGER,
                monthly_token_limit INTEGER,
                is_hidden INTEGER NOT NULL DEFAULT 0,
                note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS subscription_pools (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                plan_type TEXT NOT NULL DEFAULT 'ultra',
                primary_account_id INTEGER,
                color TEXT NOT NULL DEFAULT 'indigo',
                monthly_cost REAL,
                cost_currency TEXT NOT NULL DEFAULT 'USD',
                cost_split_mode TEXT NOT NULL DEFAULT 'total_tokens',
                window_5h_token_limit INTEGER,
                weekly_token_limit INTEGER,
                monthly_token_limit INTEGER,
                is_hidden INTEGER NOT NULL DEFAULT 0,
                note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                account_name TEXT,
                label TEXT,
                role TEXT NOT NULL DEFAULT 'unknown',
                pool_id INTEGER REFERENCES subscription_pools(id) ON DELETE SET NULL,
                default_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                detected_tier_id TEXT,
                detected_tier_name TEXT,
                last_quota_json TEXT,
                quota_observed_at TEXT,
                quota_observed_device_id TEXT,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS account_usage_hourly (
                device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
                account_id INTEGER NOT NULL DEFAULT 0,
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
                PRIMARY KEY (device_id, account_id, bucket_start, source, model_key)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS account_usage_daily (
                device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
                account_id INTEGER NOT NULL DEFAULT 0,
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
                PRIMARY KEY (device_id, account_id, date, source, model_key)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS account_prompts_hourly (
                device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
                account_id INTEGER NOT NULL DEFAULT 0,
                bucket_start TEXT NOT NULL,
                date_key TEXT NOT NULL,
                source TEXT NOT NULL,
                user_prompts INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (device_id, account_id, bucket_start, source)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS account_prompts_daily (
                device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
                account_id INTEGER NOT NULL DEFAULT 0,
                date TEXT NOT NULL,
                source TEXT NOT NULL,
                user_prompts INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (device_id, account_id, date, source)
            )
            """
        )

        # 1. Migrate legacy members -> users preserving exact IDs.
        old_members = conn.execute("SELECT * FROM members ORDER BY id ASC").fetchall()
        old_devices = conn.execute("SELECT * FROM devices").fetchall()
        dev_by_member: dict[int, list[sqlite3.Row]] = {}
        for d in old_devices:
            dev_by_member.setdefault(int(d["member_id"]), []).append(d)

        for m in old_members:
            mid = int(m["id"])
            m_devs = dev_by_member.get(mid, [])
            if m["custom_name"]:
                resolved_name = str(m["custom_name"]).strip()
            elif m["display_name"]:
                resolved_name = str(m["display_name"]).strip()
            elif m["account_name"]:
                resolved_name = str(m["account_name"]).strip()
            elif m["canonical_email"]:
                resolved_name = str(m["canonical_email"]).split("@", 1)[0]
            elif m_devs:
                first = m_devs[0]
                resolved_name = str(first["label"] or first["hostname"] or first["device_id"][:8])
            else:
                resolved_name = f"成员 #{mid}"

            conn.execute(
                """
                INSERT INTO users (
                    id, name, color, daily_token_limit, monthly_token_limit,
                    is_hidden, note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)
                """,
                (
                    mid,
                    resolved_name or f"成员 #{mid}",
                    str(m["color"] or "indigo"),
                    m["daily_token_limit"],
                    m["monthly_token_limit"],
                    int(m["is_hidden"] or 0),
                    str(m["created_at"] or now_iso),
                    str(m["updated_at"] or now_iso),
                ),
            )

        # 2. Seed decoupled accounts from distinct observed emails on devices & legacy members.
        email_meta: dict[str, dict[str, str | None]] = {}
        for m in old_members:
            raw_email = m["canonical_email"]
            if raw_email and str(raw_email).strip():
                em = str(raw_email).strip().lower()
                email_meta.setdefault(
                    em,
                    {
                        "account_name": m["account_name"],
                        "first_seen_at": str(m["created_at"] or now_iso),
                        "last_seen_at": str(m["updated_at"] or now_iso),
                    },
                )
        for d in old_devices:
            raw_email = d["account_email"]
            if raw_email and str(raw_email).strip():
                em = str(raw_email).strip().lower()
                existing = email_meta.get(em)
                seen_at = str(d["account_observed_at"] or d["last_received_at"] or now_iso)
                if existing is None:
                    email_meta[em] = {
                        "account_name": d["account_name"],
                        "first_seen_at": seen_at,
                        "last_seen_at": seen_at,
                    }
                else:
                    if not existing["account_name"] and d["account_name"]:
                        existing["account_name"] = d["account_name"]
                    if seen_at > str(existing["last_seen_at"] or ""):
                        existing["last_seen_at"] = seen_at

        email_to_account_id: dict[str, int] = {}
        for em in sorted(email_meta.keys()):
            info = email_meta[em]
            cursor = conn.execute(
                """
                INSERT INTO accounts (
                    email, account_name, label, role, pool_id, default_user_id,
                    detected_tier_id, detected_tier_name, last_quota_json,
                    quota_observed_at, quota_observed_device_id,
                    first_seen_at, last_seen_at, created_at, updated_at
                ) VALUES (?, ?, NULL, 'unknown', NULL, NULL, NULL, NULL, NULL, NULL, NULL, ?, ?, ?, ?)
                """,
                (
                    em,
                    info["account_name"],
                    info["first_seen_at"] or now_iso,
                    info["last_seen_at"] or now_iso,
                    now_iso,
                    now_iso,
                ),
            )
            email_to_account_id[em] = int(cursor.lastrowid)

        # 3. Rebuild devices table without manual_member_override, adding decoupled FKs.
        conn.execute(
            """
            CREATE TABLE devices_v2 (
                device_id TEXT PRIMARY KEY,
                user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                observed_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
                manual_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
                custom_label TEXT,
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
            )
            """
        )

        device_account_map: dict[str, int] = {}
        for d in old_devices:
            raw_email = d["account_email"]
            em = str(raw_email).strip().lower() if raw_email and str(raw_email).strip() else None
            acc_id = email_to_account_id.get(em) if em else None
            device_account_map[str(d["device_id"])] = acc_id or 0
            conn.execute(
                """
                INSERT INTO devices_v2 (
                    device_id, user_id, observed_account_id, manual_account_id, custom_label,
                    label, hostname, platform, os_version, arch, client_kind, client_version,
                    member_display_name, account_email, account_name, account_source,
                    account_observed_at, last_sent_at, last_received_at, last_trigger,
                    file_count, read_failures, last_summary_json
                ) VALUES (?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    d["device_id"],
                    int(d["member_id"]),
                    acc_id,
                    d["label"],
                    d["hostname"],
                    d["platform"],
                    d["os_version"],
                    d["arch"],
                    d["client_kind"],
                    d["client_version"],
                    d["member_display_name"],
                    em,
                    d["account_name"],
                    d["account_source"],
                    d["account_observed_at"],
                    d["last_sent_at"],
                    d["last_received_at"],
                    d["last_trigger"],
                    int(d["file_count"] or 0),
                    int(d["read_failures"] or 0),
                    d["last_summary_json"],
                ),
            )

        conn.execute("DROP TABLE devices")
        conn.execute("ALTER TABLE devices_v2 RENAME TO devices")

        # 4. Backfill account-attributed ledger tables from existing device facts.
        conn.execute(
            """
            INSERT INTO account_usage_hourly (
                device_id, account_id, bucket_start, date_key, source, model_key, model, display_name,
                input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            )
            SELECT u.device_id, COALESCE(d.observed_account_id, 0), u.bucket_start, u.date_key,
                   u.source, u.model_key, u.model, u.display_name,
                   u.input_tokens, u.output_tokens, u.cache_read_tokens, u.total_tokens,
                   u.responses, u.tool_calls
            FROM usage_hourly u
            JOIN devices d ON d.device_id = u.device_id
            """
        )
        conn.execute(
            """
            INSERT INTO account_usage_daily (
                device_id, account_id, date, source, model_key, model, display_name,
                input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            )
            SELECT u.device_id, COALESCE(d.observed_account_id, 0), u.date,
                   u.source, u.model_key, u.model, u.display_name,
                   u.input_tokens, u.output_tokens, u.cache_read_tokens, u.total_tokens,
                   u.responses, u.tool_calls
            FROM usage_daily u
            JOIN devices d ON d.device_id = u.device_id
            """
        )
        conn.execute(
            """
            INSERT INTO account_prompts_hourly (device_id, account_id, bucket_start, date_key, source, user_prompts)
            SELECT p.device_id, COALESCE(d.observed_account_id, 0), p.bucket_start, p.date_key, p.source, p.user_prompts
            FROM prompts_hourly p
            JOIN devices d ON d.device_id = p.device_id
            """
        )
        conn.execute(
            """
            INSERT INTO account_prompts_daily (device_id, account_id, date, source, user_prompts)
            SELECT p.device_id, COALESCE(d.observed_account_id, 0), p.date, p.source, p.user_prompts
            FROM prompts_daily p
            JOIN devices d ON d.device_id = p.device_id
            """
        )

        # 5. Rebuild push_tokens (bound_member_id -> bound_user_id).
        conn.execute(
            """
            CREATE TABLE push_tokens_v2 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                token_prefix TEXT NOT NULL,
                bound_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                revoked_at TEXT,
                last_used_at TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO push_tokens_v2 (
                id, name, token_hash, token_prefix, bound_user_id, revoked_at, last_used_at, created_at
            )
            SELECT id, name, token_hash, token_prefix, bound_member_id, revoked_at, last_used_at, created_at
            FROM push_tokens
            """
        )
        conn.execute("DROP TABLE push_tokens")
        conn.execute("ALTER TABLE push_tokens_v2 RENAME TO push_tokens")

        # 6. Rebuild ingest_events (member_id -> user_id + account_id).
        conn.execute(
            """
            CREATE TABLE ingest_events_v2 (
                event_id TEXT PRIMARY KEY,
                device_id TEXT NOT NULL,
                user_id INTEGER,
                account_id INTEGER,
                trigger TEXT NOT NULL,
                sent_at TEXT NOT NULL,
                received_at TEXT NOT NULL,
                status TEXT NOT NULL,
                token_label TEXT NOT NULL DEFAULT 'group'
            )
            """
        )
        conn.execute(
            """
            INSERT INTO ingest_events_v2 (
                event_id, device_id, user_id, account_id, trigger, sent_at, received_at, status, token_label
            )
            SELECT e.event_id, e.device_id, e.member_id, d.observed_account_id,
                   e.trigger, e.sent_at, e.received_at, e.status, e.token_label
            FROM ingest_events e
            LEFT JOIN devices d ON d.device_id = e.device_id
            """
        )
        conn.execute("DROP TABLE ingest_events")
        conn.execute("ALTER TABLE ingest_events_v2 RENAME TO ingest_events")

        # 7. Drop legacy members table and create all v2 indexes.
        conn.execute("DROP TABLE members")
        for stmt in INDEX_SQL.strip().split(";"):
            cleaned = stmt.strip()
            if cleaned and "quota_rules" not in cleaned:
                conn.execute(cleaned)

        conn.execute("PRAGMA user_version = 2;")

        # Validate foreign keys BEFORE committing so any violation rolls back atomically.
        fk_errors = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_errors:
            raise RuntimeError(f"v1->v2 migration foreign_key_check failed: {len(fk_errors)} violations")

        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON;")


class Database:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db_path: Path = settings.db_path
        self._write_commits = 0
        self._commit_lock = Lock()

    def init(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.db_path.parent, 0o700)
        except OSError:
            pass

        now_iso = datetime.now(self.settings.timezone).isoformat(timespec="seconds")
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            has_legacy_members = _table_exists(conn, "members")
            has_users = _table_exists(conn, "users")

            if has_legacy_members and not has_users:
                _migrate_v1_to_v2(conn, now_iso)
                _migrate_v2_to_v3(conn)
            else:
                conn.executescript(SCHEMA_SQL)
                conn.executescript(INDEX_SQL)
                if version < 3:
                    _migrate_v2_to_v3(conn)
            if version < SCHEMA_VERSION:
                _migrate_v3_to_v4(conn, tz=self.settings.timezone)
        finally:
            conn.close()

        with self.write_connection() as conn:
            row = conn.execute("SELECT id FROM app_settings WHERE id = 1").fetchone()
            if row is None:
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
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        conn.execute("PRAGMA cache_size=-8000;")
        return conn

    @contextmanager
    def read_connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            # A dashboard response must read cycles, ledger and series from one WAL snapshot.
            conn.execute("BEGIN")
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write_connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        committed = False
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT")
                committed = True
            if committed:
                should_checkpoint = False
                with self._commit_lock:
                    self._write_commits += 1
                    if self._write_commits >= 50:
                        self._write_commits = 0
                        should_checkpoint = True
                if should_checkpoint:
                    try:
                        conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
                    except sqlite3.OperationalError:
                        pass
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
