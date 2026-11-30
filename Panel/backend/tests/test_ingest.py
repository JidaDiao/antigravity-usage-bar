from __future__ import annotations

from datetime import datetime, timedelta
import sqlite3
from zoneinfo import ZoneInfo

from app.config import Settings
from app.main import create_app
from app.security import hash_password
from fastapi.testclient import TestClient

from tests.conftest import date_offset, make_payload


TZ = ZoneInfo("Asia/Shanghai")
AUTH_HEADER = {"Authorization": "Bearer group-secret-token-789"}


def test_health_and_protocol_push_success_and_idempotency(client: TestClient):
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    payload = make_payload(event_id="evt-fixed-001")
    res1 = client.post(
        "/api/v1/usage/push",
        json=payload,
        headers={**AUTH_HEADER, "X-Usage-Schema-Version": "1", "X-Device-Id": "dev-mac-1"},
    )
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["ok"] is True
    assert body1["duplicate"] is False
    # Group token push does NOT auto-create users; device lands in unassigned queue, account auto-discovered!
    assert body1["user_id"] is None
    assert body1["account_id"] is not None
    assert body1["daily_upserted"] == 1
    assert body1["hourly_upserted"] == 1

    # Duplicate event_id must be idempotent and not double-count.
    res2 = client.post("/api/v1/usage/push", json=payload, headers=AUTH_HEADER)
    assert res2.status_code == 200
    assert res2.json()["duplicate"] is True


def test_schema_validation_errors_return_error_field(client: TestClient):
    bad_schema = make_payload()
    bad_schema["schema_version"] = 2
    res = client.post("/api/v1/usage/push", json=bad_schema, headers=AUTH_HEADER)
    assert res.status_code == 422
    assert "error" in res.json()

    bad_header = make_payload()
    res_hdr = client.post(
        "/api/v1/usage/push",
        json=bad_header,
        headers={**AUTH_HEADER, "X-Usage-Schema-Version": "99"},
    )
    assert res_hdr.status_code == 400
    assert "unsupported" in res_hdr.json()["error"]


def test_decoupled_users_devices_accounts_never_auto_create_or_hop_users(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200

    # Admin creates one real person "张三"
    u = client.post("/api/admin/users", json={"name": "张三", "color": "indigo"}).json()
    uid = u["id"]

    # Device 1 (Mac) logs in with Account A, Device 2 (Linux) logs in with Account B
    now = datetime.now(TZ)
    today = now.date().isoformat()
    hour_iso = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    p1 = make_payload(
        device_id="dev-zs-mac",
        email="SubA@Gmail.com",
        display_name="Zhang San",
        tier_id="g1-ultra-tier",
        tier_name="Google AI Ultra",
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "live",
            "buckets": [
                {
                    "bucket_id": "gemini-5h",
                    "label": "Gemini Models",
                    "window": "5h",
                    "remaining_fraction": 0.72,
                    "reset_time": (now + timedelta(hours=3)).isoformat(timespec="seconds"),
                }
            ],
        },
        daily_buckets=[
            {
                "date": today,
                "model": None,
                "display_name": "未知模型",
                "source": "App",
                "input_tokens": 1_000,
                "output_tokens": 500,
                "cache_read_tokens": 2_500,
                "total_tokens": 4_000,
                "cache_share": 0.7143,
                "responses": 2,
                "tool_calls": 1,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": None,
                "display_name": "未知模型",
                "source": "App",
                "input_tokens": 1_000,
                "output_tokens": 500,
                "cache_read_tokens": 2_500,
                "total_tokens": 4_000,
                "cache_share": 0.7143,
                "responses": 2,
                "tool_calls": 1,
            }
        ],
    )
    p2 = make_payload(
        device_id="dev-zs-linux",
        hostname="gpu-01",
        platform="linux",
        client_kind="linux-cli",
        email="subb@gmail.com",
        display_name=None,
        daily_buckets=[
            {
                "date": today,
                "model": "claude-opus-4-5-thinking",
                "display_name": "Claude Opus 4.5 (thinking)",
                "source": "CLI",
                "input_tokens": 2_000,
                "output_tokens": 1_000,
                "cache_read_tokens": 3_000,
                "total_tokens": 6_000,
                "cache_share": 0.6,
                "responses": 4,
                "tool_calls": 9,
            }
        ],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=p1, headers=AUTH_HEADER).status_code == 200
    assert client.post("/api/v1/usage/push", json=p2, headers=AUTH_HEADER).status_code == 200

    # Still only 1 user ("张三") and 2 auto-discovered accounts, 2 unassigned devices!
    ov0 = client.get("/api/dashboard/overview?range=today").json()
    assert ov0["fleet"]["user_count"] == 1
    assert ov0["fleet"]["account_count"] == 2
    assert ov0["fleet"]["unassigned_device_count"] == 2
    assert ov0["unassigned_devices"]["usage"]["total_tokens"] == 10_000

    # Admin assigns both devices to 张三
    assert client.patch("/api/admin/devices/dev-zs-mac", json={"user_id": uid}).status_code == 200
    assert client.patch("/api/admin/devices/dev-zs-linux", json={"user_id": uid}).status_code == 200

    # Even if dev-zs-mac now switches to a brand-new account subc@gmail.com, it stays owned by 张三!
    p1_switch = make_payload(
        device_id="dev-zs-mac",
        email="subc@gmail.com",
        daily_buckets=[
            {
                "date": today,
                "model": None,
                "display_name": "未知模型",
                "source": "App",
                "input_tokens": 1_500,
                "output_tokens": 700,
                "cache_read_tokens": 3_800,
                "total_tokens": 6_000,
                "cache_share": 0.717,
                "responses": 3,
                "tool_calls": 2,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": None,
                "display_name": "未知模型",
                "source": "App",
                "input_tokens": 1_500,
                "output_tokens": 700,
                "cache_read_tokens": 3_800,
                "total_tokens": 6_000,
                "cache_share": 0.717,
                "responses": 3,
                "tool_calls": 2,
            }
        ],
    )
    r_sw = client.post("/api/v1/usage/push", json=p1_switch, headers=AUTH_HEADER)
    assert r_sw.status_code == 200
    assert r_sw.json()["user_id"] == uid

    ov = client.get("/api/dashboard/overview?range=today").json()
    assert ov["fleet"]["user_count"] == 1
    assert ov["fleet"]["account_count"] == 3
    assert ov["fleet"]["unassigned_device_count"] == 0
    assert ov["users"][0]["name"] == "张三"
    assert ov["users"][0]["device_count"] == 2
    assert ov["users"][0]["usage"]["total_tokens"] == 12_000

    # Verify delta attribution split dev-zs-mac cleanly: 4k on suba@gmail.com, 2k on subc@gmail.com!
    unassigned_pool_accs = {a["email"]: a["usage"]["total_tokens"] for a in ov["unassigned_pool"]["accounts"]}
    assert unassigned_pool_accs["suba@gmail.com"] == 4_000
    assert unassigned_pool_accs["subc@gmail.com"] == 2_000
    assert unassigned_pool_accs["subb@gmail.com"] == 6_000
    assert sum(unassigned_pool_accs.values()) == ov["overall"]["total_tokens"] == 12_000


def test_delta_attribution_handles_shrinkage_with_exact_conservation(client: TestClient):
    today = date_offset(0)
    hour_iso = datetime.now(TZ).replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    # Push 1: Account A logs 60k tokens
    p1 = make_payload(
        device_id="dev-shrink",
        email="a@example.com",
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 12_000,
                "output_tokens": 6_000,
                "cache_read_tokens": 42_000,
                "total_tokens": 60_000,
                "cache_share": 0.7778,
                "responses": 6,
                "tool_calls": 12,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 12_000,
                "output_tokens": 6_000,
                "cache_read_tokens": 42_000,
                "total_tokens": 60_000,
                "cache_share": 0.7778,
                "responses": 6,
                "tool_calls": 12,
            }
        ],
    )
    assert client.post("/api/v1/usage/push", json=p1, headers=AUTH_HEADER).status_code == 200

    # Push 2: Device switches to Account B and grows to 100k (+40k on B)
    p2 = make_payload(
        device_id="dev-shrink",
        email="b@example.com",
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 20_000,
                "output_tokens": 10_000,
                "cache_read_tokens": 70_000,
                "total_tokens": 100_000,
                "cache_share": 0.7778,
                "responses": 10,
                "tool_calls": 20,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 20_000,
                "output_tokens": 10_000,
                "cache_read_tokens": 70_000,
                "total_tokens": 100_000,
                "cache_share": 0.7778,
                "responses": 10,
                "tool_calls": 20,
            }
        ],
    )
    assert client.post("/api/v1/usage/push", json=p2, headers=AUTH_HEADER).status_code == 200

    # Push 3: Local logs on today shrink from 100k to 50k -> ledger must downscale proportionally and stay conserved!
    p3 = make_payload(
        device_id="dev-shrink",
        email="b@example.com",
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 10_000,
                "output_tokens": 5_000,
                "cache_read_tokens": 35_000,
                "total_tokens": 50_000,
                "cache_share": 0.7778,
                "responses": 5,
                "tool_calls": 10,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 10_000,
                "output_tokens": 5_000,
                "cache_read_tokens": 35_000,
                "total_tokens": 50_000,
                "cache_share": 0.7778,
                "responses": 5,
                "tool_calls": 10,
            }
        ],
    )
    assert client.post("/api/v1/usage/push", json=p3, headers=AUTH_HEADER).status_code == 200

    assert client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200
    ov = client.get("/api/dashboard/overview?range=today").json()
    assert ov["overall"]["total_tokens"] == 50_000
    by_email = {a["email"]: a["usage"]["total_tokens"] for a in ov["unassigned_pool"]["accounts"]}
    assert by_email["a@example.com"] == 30_000
    assert by_email["b@example.com"] == 20_000
    assert sum(by_email.values()) == 50_000


def test_history_preservation_policy_for_older_days_vs_recent_days(client: TestClient):
    today = date_offset(0)
    yesterday = date_offset(-1)
    five_days_ago = date_offset(-5)

    p1 = make_payload(
        device_id="dev-hist",
        email="hist@example.com",
        daily_buckets=[
            {
                "date": five_days_ago,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 20_000,
                "output_tokens": 10_000,
                "cache_read_tokens": 70_000,
                "total_tokens": 100_000,
                "cache_share": 0.7778,
                "responses": 10,
                "tool_calls": 20,
            },
            {
                "date": yesterday,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 10_000,
                "output_tokens": 5_000,
                "cache_read_tokens": 35_000,
                "total_tokens": 50_000,
                "cache_share": 0.7778,
                "responses": 5,
                "tool_calls": 8,
            },
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 5_000,
                "output_tokens": 2_000,
                "cache_read_tokens": 13_000,
                "total_tokens": 20_000,
                "cache_share": 0.7222,
                "responses": 2,
                "tool_calls": 4,
            },
        ],
        daily_prompts=[
            {"date": five_days_ago, "source": "App", "user_prompts": 9},
            {"date": yesterday, "source": "App", "user_prompts": 4},
            {"date": today, "source": "App", "user_prompts": 3},
        ],
    )
    assert client.post("/api/v1/usage/push", json=p1, headers=AUTH_HEADER).status_code == 200

    p2 = make_payload(
        device_id="dev-hist",
        email="hist@example.com",
        daily_buckets=[
            {
                "date": five_days_ago,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 3_000,
                "output_tokens": 2_000,
                "cache_read_tokens": 10_000,
                "total_tokens": 15_000,
                "cache_share": 0.7692,
                "responses": 2,
                "tool_calls": 3,
            },
            {
                "date": yesterday,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 8_000,
                "output_tokens": 4_000,
                "cache_read_tokens": 28_000,
                "total_tokens": 40_000,
                "cache_share": 0.7778,
                "responses": 4,
                "tool_calls": 6,
            },
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 7_000,
                "output_tokens": 3_000,
                "cache_read_tokens": 20_000,
                "total_tokens": 30_000,
                "cache_share": 0.7407,
                "responses": 3,
                "tool_calls": 5,
            },
        ],
        daily_prompts=[
            {"date": five_days_ago, "source": "App", "user_prompts": 2},
            {"date": yesterday, "source": "App", "user_prompts": 3},
            {"date": today, "source": "App", "user_prompts": 6},
        ],
    )
    assert client.post("/api/v1/usage/push", json=p2, headers=AUTH_HEADER).status_code == 200

    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    overview = client.get("/api/dashboard/overview?range=7d").json()
    assert overview["overall"]["total_tokens"] == 170_000
    assert (
        overview["overall"]["input_tokens"]
        + overview["overall"]["output_tokens"]
        + overview["overall"]["cache_read_tokens"]
        == overview["overall"]["total_tokens"]
    )
    assert overview["overall"]["user_prompts"] == 18


def test_device_history_reattribution_modes(client: TestClient):
    today = date_offset(0)
    assert client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200

    # Create two accounts upfront
    acc1 = client.post("/api/admin/accounts", json={"email": "acc1@gmail.com", "role": "primary"}).json()["id"]
    acc2 = client.post("/api/admin/accounts", json={"email": "acc2@gmail.com", "role": "family_member"}).json()["id"]

    # Device pushes 10k with NO observed email -> goes to account_id = 0
    p1 = make_payload(
        device_id="dev-reattrib",
        email=None,
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 2_000,
                "output_tokens": 1_000,
                "cache_read_tokens": 7_000,
                "total_tokens": 10_000,
                "cache_share": 0.7778,
                "responses": 2,
                "tool_calls": 4,
            }
        ],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=p1, headers=AUTH_HEADER).status_code == 200

    # Mode 1: backfill_unassigned moves the 10k from account_id=0 into acc1
    r_bf = client.patch(
        "/api/admin/devices/dev-reattrib",
        json={"manual_account_id": acc1, "history_mode": "backfill_unassigned"},
    )
    assert r_bf.status_code == 200
    ov1 = client.get("/api/dashboard/overview?range=today").json()
    accs1 = {a["id"]: a["usage"]["total_tokens"] for a in ov1["unassigned_pool"]["accounts"]}
    assert accs1.get(acc1) == 10_000
    assert 0 not in accs1

    # Mode 2: switch to acc2 with future_only -> old 10k stays on acc1, new +5k goes to acc2
    assert client.patch(
        "/api/admin/devices/dev-reattrib",
        json={"manual_account_id": acc2, "history_mode": "future_only"},
    ).status_code == 200
    p2 = make_payload(
        device_id="dev-reattrib",
        email=None,
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 3_000,
                "output_tokens": 1_500,
                "cache_read_tokens": 10_500,
                "total_tokens": 15_000,
                "cache_share": 0.7778,
                "responses": 3,
                "tool_calls": 6,
            }
        ],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=p2, headers=AUTH_HEADER).status_code == 200
    ov2 = client.get("/api/dashboard/overview?range=today").json()
    accs2 = {a["id"]: a["usage"]["total_tokens"] for a in ov2["unassigned_pool"]["accounts"]}
    assert accs2.get(acc1) == 10_000
    assert accs2.get(acc2) == 5_000

    # Mode 3: reassign_all moves all 15k to acc2
    assert client.patch(
        "/api/admin/devices/dev-reattrib",
        json={"manual_account_id": acc2, "history_mode": "reassign_all"},
    ).status_code == 200
    ov3 = client.get("/api/dashboard/overview?range=today").json()
    accs3 = {a["id"]: a["usage"]["total_tokens"] for a in ov3["unassigned_pool"]["accounts"]}
    assert accs3.get(acc1) == 0
    assert accs3.get(acc2) == 15_000


def test_v1_to_v2_migration_preserves_all_data_and_fk_cascades(tmp_path):
    db_path = tmp_path / "legacy_v1.db"
    today = date_offset(0)
    now_iso = datetime.now(TZ).isoformat(timespec="seconds")

    # Build an authentic legacy v1 SQLite database.
    conn = sqlite3.connect(db_path)
    conn.executescript(
        f"""
        CREATE TABLE app_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            group_name TEXT NOT NULL DEFAULT 'Legacy Panel',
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
        CREATE TABLE members (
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
        CREATE TABLE devices (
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
        CREATE TABLE usage_hourly (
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
        CREATE TABLE usage_daily (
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
        CREATE TABLE prompts_hourly (
            device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
            bucket_start TEXT NOT NULL,
            date_key TEXT NOT NULL,
            source TEXT NOT NULL,
            user_prompts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, bucket_start, source)
        );
        CREATE TABLE prompts_daily (
            device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
            date TEXT NOT NULL,
            source TEXT NOT NULL,
            user_prompts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, date, source)
        );
        CREATE TABLE push_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            token_prefix TEXT NOT NULL,
            bound_member_id INTEGER REFERENCES members(id) ON DELETE SET NULL,
            revoked_at TEXT,
            last_used_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE ingest_events (
            event_id TEXT PRIMARY KEY,
            device_id TEXT NOT NULL,
            member_id INTEGER,
            trigger TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            received_at TEXT NOT NULL,
            status TEXT NOT NULL,
            token_label TEXT NOT NULL DEFAULT 'group'
        );
        """
    )
    conn.execute(
        """
        INSERT INTO app_settings VALUES (
            1, 'Legacy Panel', 200.0, 'USD', 'total_tokens', NULL, NULL, NULL,
            15, 1, ?, ?, 'legacy-tok', 1, ?
        )
        """,
        (hash_password("vp"), hash_password("ap"), now_iso),
    )
    conn.execute(
        """
        INSERT INTO members (id, canonical_email, custom_name, account_name, color, is_hidden, created_at, updated_at)
        VALUES (7, 'oldboss@gmail.com', '老王', 'Old Boss', 'coral', 0, ?, ?)
        """,
        (now_iso, now_iso),
    )
    conn.execute(
        """
        INSERT INTO devices VALUES (
            'dev-legacy-1', 7, 1, 'Mac', 'Mac.local', 'macos', 'macOS 15', 'arm64',
            'macos-app', '1.2.0', '老王', 'oldboss@gmail.com', 'Old Boss', 'live',
            ?, ?, ?, 'scheduled', 3, 0, '{}'
        )
        """,
        (now_iso, now_iso, now_iso),
    )
    conn.execute(
        """
        INSERT INTO usage_daily VALUES (
            'dev-legacy-1', ?, 'App', 'gemini-2.5-pro', 'gemini-2.5-pro', 'Gemini 2.5 Pro',
            10000, 5000, 35000, 50000, 10, 20
        )
        """,
        (today,),
    )
    conn.execute(
        "INSERT INTO prompts_daily VALUES ('dev-legacy-1', ?, 'App', 6)",
        (today,),
    )
    conn.execute(
        """
        INSERT INTO push_tokens (name, token_hash, token_prefix, bound_member_id, created_at)
        VALUES ('老王专属', 'deadbeef', 'agym_xxx', 7, ?)
        """,
        (now_iso,),
    )
    conn.commit()
    conn.close()

    # Boot v2 app on legacy DB -> triggers automatic migration!
    settings = Settings(
        db_path=db_path,
        static_dir=tmp_path / "dist",
        public_url="https://panel.example.com",
        timezone_name="Asia/Shanghai",
        session_secret="sec-mig",
        initial_viewer_password="vp",
        initial_admin_password="ap",
        initial_ingest_token="legacy-tok",
    )
    migrated_client = TestClient(create_app(settings))
    assert migrated_client.post("/api/auth/login", json={"password": "ap", "require_admin": True}).status_code == 200

    ov = migrated_client.get("/api/dashboard/overview?range=today").json()
    assert ov["overall"]["total_tokens"] == 50_000
    assert ov["overall"]["user_prompts"] == 6
    assert len(ov["users"]) == 1
    assert ov["users"][0]["id"] == 7
    assert ov["users"][0]["name"] == "老王"
    assert ov["users"][0]["color"] == "coral"
    assert ov["fleet"]["account_count"] == 1
    assert ov["unassigned_pool"]["accounts"][0]["email"] == "oldboss@gmail.com"
    assert ov["unassigned_pool"]["accounts"][0]["usage"]["total_tokens"] == 50_000

    # Verify push token preserved bound_user_id = 7
    toks = migrated_client.get("/api/admin/tokens").json()["tokens"]
    assert toks[0]["bound_user_id"] == 7

    # Verify ON DELETE CASCADE still works cleanly on migrated devices!
    assert migrated_client.delete("/api/admin/devices/dev-legacy-1").status_code == 200
    ov_after = migrated_client.get("/api/dashboard/overview?range=today").json()
    assert ov_after["overall"]["total_tokens"] == 0


def test_payload_body_size_limit_returns_413(tmp_path):
    tiny_settings = Settings(
        db_path=tmp_path / "tiny.db",
        static_dir=tmp_path / "dist",
        public_url="https://panel.example.com",
        timezone_name="Asia/Shanghai",
        session_secret="sec",
        initial_viewer_password="vp",
        initial_admin_password="ap",
        initial_ingest_token="tok",
        max_body_bytes=512,
    )
    tiny_client = TestClient(create_app(tiny_settings))
    huge = "x" * 1024
    res = tiny_client.post(
        "/api/v1/usage/push",
        content=huge,
        headers={"Authorization": "Bearer tok", "Content-Type": "application/json"},
    )
    assert res.status_code == 413
    assert "error" in res.json()


def test_malformed_optional_quota_and_out_of_order_timestamps_never_break_ingest(client: TestClient):
    now = datetime.now(TZ)
    today = now.date().isoformat()
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200

    # 1. Malformed quota (bad reset_time, oversized strings, bad bucket types, >64 items) must NOT 422!
    p_malformed = make_payload(
        device_id="dev-resilient",
        email="resilient@example.com",
        tier_id="t" * 300,
        tier_name="n" * 300,
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "live",
            "buckets": [
                {"bucket_id": "bad-frac", "label": "Bad", "remaining_fraction": "nan"},
                {
                    "bucket_id": "ok-bucket",
                    "label": "Gemini Pro",
                    "window": "w" * 80,
                    "remaining_fraction": 0.65,
                    "reset_time": "not-an-iso-timestamp",
                },
            ],
        },
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 1_000,
                "output_tokens": 500,
                "cache_read_tokens": 500,
                "total_tokens": 2_000,
                "cache_share": 0.3333,
                "responses": 1,
                "tool_calls": 1,
            }
        ],
        hourly_buckets=[],
    )
    r1 = client.post("/api/v1/usage/push", json=p_malformed, headers=AUTH_HEADER)
    assert r1.status_code == 200

    # Completely invalid quota object degrades to None without dropping tokens.
    p_bad_quota_obj = make_payload(
        device_id="dev-resilient-2",
        email="resilient2@example.com",
        quota="completely-unexpected-shape",
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 1_000,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "total_tokens": 1_000,
                "cache_share": 0.0,
                "responses": 1,
                "tool_calls": 0,
            }
        ],
        hourly_buckets=[],
    )
    r2 = client.post("/api/v1/usage/push", json=p_bad_quota_obj, headers=AUTH_HEADER)
    assert r2.status_code == 200

    # 2. Out-of-order stale quota (and cross-timezone Z vs +08:00) must NOT overwrite fresher quota!
    t_newer_utc = (now + timedelta(minutes=10)).astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds").replace("+00:00", "Z")
    t_older_sh = (now + timedelta(minutes=5)).isoformat(timespec="seconds")
    p_newer = make_payload(
        device_id="dev-q1",
        email="shared@example.com",
        quota={
            "observed_at": t_newer_utc,
            "source": "live",
            "buckets": [{"bucket_id": "g-5h", "label": "Gemini Pro", "window": "5h", "remaining_fraction": 0.30, "reset_time": None}],
        },
        daily_buckets=[],
        hourly_buckets=[],
    )
    p_older = make_payload(
        device_id="dev-q2",
        email="shared@example.com",
        quota={
            "observed_at": t_older_sh,
            "source": "live",
            "buckets": [{"bucket_id": "g-5h", "label": "Gemini Pro", "window": "5h", "remaining_fraction": 0.90, "reset_time": None}],
        },
        daily_buckets=[],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=p_newer, headers=AUTH_HEADER).status_code == 200
    assert client.post("/api/v1/usage/push", json=p_older, headers=AUTH_HEADER).status_code == 200

    accs = {a["email"]: a for a in client.get("/api/admin/accounts").json()["accounts"]}
    assert accs["resilient@example.com"]["live_quota"]["buckets"][0]["reset_time"] is None
    assert accs["resilient2@example.com"]["live_quota"] is None
    assert accs["shared@example.com"]["live_quota"]["buckets"][0]["remaining_fraction"] == 0.30

    # 3. reassign_all on a device with no effective account must be rejected (400) rather than wiping to 0.
    p_no_acc = make_payload(device_id="dev-no-acc", email=None, daily_buckets=[], hourly_buckets=[])
    assert client.post("/api/v1/usage/push", json=p_no_acc, headers=AUTH_HEADER).status_code == 200
    bad_reattrib = client.patch(
        "/api/admin/devices/dev-no-acc",
        json={"clear_manual_account": True, "history_mode": "reassign_all"},
    )
    assert bad_reattrib.status_code == 400


def test_v1_to_v2_migration_rolls_back_atomically_on_fk_violation(tmp_path):
    db_path = tmp_path / "broken_v1.db"
    now_iso = datetime.now(TZ).isoformat(timespec="seconds")

    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        PRAGMA foreign_keys = OFF;
        CREATE TABLE app_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            group_name TEXT NOT NULL DEFAULT 'Broken',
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
        CREATE TABLE members (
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
        CREATE TABLE devices (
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
        CREATE TABLE usage_hourly (device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE, bucket_start TEXT NOT NULL, date_key TEXT NOT NULL, source TEXT NOT NULL, model_key TEXT NOT NULL, model TEXT, display_name TEXT NOT NULL, input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0, cache_read_tokens INTEGER NOT NULL DEFAULT 0, total_tokens INTEGER NOT NULL DEFAULT 0, responses INTEGER NOT NULL DEFAULT 0, tool_calls INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (device_id, bucket_start, source, model_key));
        CREATE TABLE usage_daily (device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE, date TEXT NOT NULL, source TEXT NOT NULL, model_key TEXT NOT NULL, model TEXT, display_name TEXT NOT NULL, input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0, cache_read_tokens INTEGER NOT NULL DEFAULT 0, total_tokens INTEGER NOT NULL DEFAULT 0, responses INTEGER NOT NULL DEFAULT 0, tool_calls INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (device_id, date, source, model_key));
        CREATE TABLE prompts_hourly (device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE, bucket_start TEXT NOT NULL, date_key TEXT NOT NULL, source TEXT NOT NULL, user_prompts INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (device_id, bucket_start, source));
        CREATE TABLE prompts_daily (device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE, date TEXT NOT NULL, source TEXT NOT NULL, user_prompts INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (device_id, date, source));
        CREATE TABLE push_tokens (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, token_prefix TEXT NOT NULL, bound_member_id INTEGER REFERENCES members(id) ON DELETE SET NULL, revoked_at TEXT, last_used_at TEXT, created_at TEXT NOT NULL);
        CREATE TABLE ingest_events (event_id TEXT PRIMARY KEY, device_id TEXT NOT NULL, member_id INTEGER, trigger TEXT NOT NULL, sent_at TEXT NOT NULL, received_at TEXT NOT NULL, status TEXT NOT NULL, token_label TEXT NOT NULL DEFAULT 'group');
        """
    )
    # Insert a device referencing non-existent member_id = 999 to force an FK violation during migration.
    conn.execute(
        """
        INSERT INTO devices VALUES (
            'dev-orphan', 999, 0, 'Mac', 'Mac.local', 'macos', 'macOS 15', 'arm64',
            'macos-app', '1.2.0', 'Orphan', NULL, NULL, 'none',
            NULL, ?, ?, 'scheduled', 0, 0, '{}'
        )
        """,
        (now_iso, now_iso),
    )
    conn.commit()
    conn.close()

    settings = Settings(
        db_path=db_path,
        static_dir=tmp_path / "dist",
        public_url="https://panel.example.com",
        timezone_name="Asia/Shanghai",
        session_secret="sec-mig",
        initial_viewer_password="vp",
        initial_admin_password="ap",
        initial_ingest_token="tok",
    )
    import pytest

    with pytest.raises(RuntimeError, match="foreign_key_check failed"):
        create_app(settings)

    # Verify the rollback left the original legacy v1 schema completely intact!
    check_conn = sqlite3.connect(db_path)
    tables = {r[0] for r in check_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "members" in tables
    assert "users" not in tables
    assert check_conn.execute("PRAGMA user_version").fetchone()[0] == 0
    check_conn.close()
