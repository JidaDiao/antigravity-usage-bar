from __future__ import annotations

from datetime import datetime, timedelta
import sqlite3

from app.config import Settings
from app.db import Database, SCHEMA_VERSION
from app.security import hash_password
from tests.conftest import TZ, date_offset, make_payload


AUTH_HEADER = {"Authorization": "Bearer group-secret-token-789"}


def _admin_login(client) -> None:
    res = client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True})
    assert res.status_code == 200


def test_out_of_order_stale_snapshot_does_not_regress_usage_or_ledger(client, app_settings):
    # Both readings must precede the server clock to avoid its future-skew clamp.
    now = datetime.now(TZ).replace(microsecond=0)
    today_str = now.date().isoformat()
    hour_iso = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    # 1. Newer snapshot (180 tokens) arrives first.
    p_newer = make_payload(
        device_id="dev-order-1",
        email="order@example.com",
        event_id="evt-newer-180",
        now=now,
        daily_buckets=[
            {
                "date": today_str,
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_tokens": 60,
                "total_tokens": 180,
                "responses": 2,
                "tool_calls": 1,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_tokens": 60,
                "total_tokens": 180,
                "responses": 2,
                "tool_calls": 1,
            }
        ],
    )
    r1 = client.post("/api/v1/usage/push", json=p_newer, headers=AUTH_HEADER)
    assert r1.status_code == 200
    assert r1.json()["stale"] is False

    # 2. Out-of-order stale snapshot (generated 5 minutes earlier, 100 tokens, distinct event_id) arrives late.
    older_time = now - timedelta(minutes=5)
    p_stale = make_payload(
        device_id="dev-order-1",
        email="order@example.com",
        event_id="evt-older-100",
        now=older_time,
        daily_buckets=[
            {
                "date": today_str,
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 60,
                "output_tokens": 10,
                "cache_read_tokens": 30,
                "total_tokens": 100,
                "responses": 1,
                "tool_calls": 0,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 60,
                "output_tokens": 10,
                "cache_read_tokens": 30,
                "total_tokens": 100,
                "responses": 1,
                "tool_calls": 0,
            }
        ],
    )
    r2 = client.post("/api/v1/usage/push", json=p_stale, headers=AUTH_HEADER)
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["stale"] is True
    assert "policy" in b2

    # Verify DB retained 180 in both usage_* and account_usage_* and logged stale_ignored.
    conn = sqlite3.connect(app_settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        uh = conn.execute(
            "SELECT total_tokens FROM usage_hourly WHERE device_id = 'dev-order-1'"
        ).fetchone()
        ud = conn.execute(
            "SELECT total_tokens FROM usage_daily WHERE device_id = 'dev-order-1'"
        ).fetchone()
        auh = conn.execute(
            "SELECT SUM(total_tokens) AS tot FROM account_usage_hourly WHERE device_id = 'dev-order-1'"
        ).fetchone()
        aud = conn.execute(
            "SELECT SUM(total_tokens) AS tot FROM account_usage_daily WHERE device_id = 'dev-order-1'"
        ).fetchone()
        ev = conn.execute(
            "SELECT status FROM ingest_events WHERE event_id = 'evt-older-100'"
        ).fetchone()
        assert int(uh["total_tokens"]) == 180
        assert int(ud["total_tokens"]) == 180
        assert int(auh["tot"]) == 180
        assert int(aud["tot"]) == 180
        assert ev["status"] == "stale_ignored"
    finally:
        conn.close()


def test_v2_to_v3_migration_is_lossless_and_idempotent(tmp_path):
    db_path = tmp_path / "v2_panel.db"
    now_iso = datetime.now(TZ).isoformat(timespec="seconds")

    # Build a v2 database without v3 guard columns or quota_rules table.
    conn = sqlite3.connect(db_path)
    conn.executescript(
        f"""
        PRAGMA user_version = 2;
        CREATE TABLE app_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            group_name TEXT NOT NULL DEFAULT 'V2 Panel',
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
        INSERT INTO app_settings VALUES (
            1, 'V2 Panel', 200.0, 'USD', 'total_tokens', NULL, NULL, NULL, 15, 1,
            '{hash_password("v")}', '{hash_password("a")}', 'tok-v2', 1, '{now_iso}'
        );
        CREATE TABLE users (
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
        INSERT INTO users (id, name, created_at, updated_at) VALUES (1, 'Alice', '{now_iso}', '{now_iso}');
        CREATE TABLE subscription_pools (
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
        CREATE TABLE accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            account_name TEXT,
            label TEXT,
            role TEXT NOT NULL DEFAULT 'unknown',
            pool_id INTEGER,
            default_user_id INTEGER,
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
        CREATE TABLE devices (
            device_id TEXT PRIMARY KEY,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            observed_account_id INTEGER,
            manual_account_id INTEGER,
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
        );
        INSERT INTO devices VALUES (
            'dev-v2', 1, NULL, NULL, NULL, 'Mac', 'mac.local', 'macos', 'macOS 15',
            'arm64', 'macos-app', '1.3.0', 'Alice', NULL, NULL, 'none', NULL,
            '{now_iso}', '{now_iso}', 'scheduled', 1, 0, '{{}}'
        );
        CREATE TABLE usage_hourly (
            device_id TEXT NOT NULL, bucket_start TEXT NOT NULL, date_key TEXT NOT NULL,
            source TEXT NOT NULL, model_key TEXT NOT NULL, model TEXT, display_name TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
            cache_read_tokens INTEGER NOT NULL DEFAULT 0, total_tokens INTEGER NOT NULL DEFAULT 0,
            responses INTEGER NOT NULL DEFAULT 0, tool_calls INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, bucket_start, source, model_key)
        );
        CREATE TABLE usage_daily (
            device_id TEXT NOT NULL, date TEXT NOT NULL, source TEXT NOT NULL,
            model_key TEXT NOT NULL, model TEXT, display_name TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
            cache_read_tokens INTEGER NOT NULL DEFAULT 0, total_tokens INTEGER NOT NULL DEFAULT 0,
            responses INTEGER NOT NULL DEFAULT 0, tool_calls INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, date, source, model_key)
        );
        CREATE TABLE prompts_hourly (
            device_id TEXT NOT NULL, bucket_start TEXT NOT NULL, date_key TEXT NOT NULL,
            source TEXT NOT NULL, user_prompts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, bucket_start, source)
        );
        CREATE TABLE prompts_daily (
            device_id TEXT NOT NULL, date TEXT NOT NULL, source TEXT NOT NULL,
            user_prompts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, date, source)
        );
        CREATE TABLE account_usage_hourly (
            device_id TEXT NOT NULL, account_id INTEGER NOT NULL DEFAULT 0, bucket_start TEXT NOT NULL,
            date_key TEXT NOT NULL, source TEXT NOT NULL, model_key TEXT NOT NULL, model TEXT,
            display_name TEXT NOT NULL, input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0, cache_read_tokens INTEGER NOT NULL DEFAULT 0,
            total_tokens INTEGER NOT NULL DEFAULT 0, responses INTEGER NOT NULL DEFAULT 0,
            tool_calls INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, account_id, bucket_start, source, model_key)
        );
        CREATE TABLE account_usage_daily (
            device_id TEXT NOT NULL, account_id INTEGER NOT NULL DEFAULT 0, date TEXT NOT NULL,
            source TEXT NOT NULL, model_key TEXT NOT NULL, model TEXT, display_name TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
            cache_read_tokens INTEGER NOT NULL DEFAULT 0, total_tokens INTEGER NOT NULL DEFAULT 0,
            responses INTEGER NOT NULL DEFAULT 0, tool_calls INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, account_id, date, source, model_key)
        );
        CREATE TABLE account_prompts_hourly (
            device_id TEXT NOT NULL, account_id INTEGER NOT NULL DEFAULT 0, bucket_start TEXT NOT NULL,
            date_key TEXT NOT NULL, source TEXT NOT NULL, user_prompts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, account_id, bucket_start, source)
        );
        CREATE TABLE account_prompts_daily (
            device_id TEXT NOT NULL, account_id INTEGER NOT NULL DEFAULT 0, date TEXT NOT NULL,
            source TEXT NOT NULL, user_prompts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, account_id, date, source)
        );
        CREATE TABLE push_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
            token_prefix TEXT NOT NULL, bound_user_id INTEGER, revoked_at TEXT, last_used_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE ingest_events (
            event_id TEXT PRIMARY KEY, device_id TEXT NOT NULL, user_id INTEGER, account_id INTEGER,
            trigger TEXT NOT NULL, sent_at TEXT NOT NULL, received_at TEXT NOT NULL,
            status TEXT NOT NULL, token_label TEXT NOT NULL DEFAULT 'group'
        );
        """
    )
    conn.close()

    settings = Settings(
        db_path=db_path,
        static_dir=tmp_path / "dist",
        public_url="https://panel.example.com",
        timezone_name="Asia/Shanghai",
        session_secret="test-session-secret-0123456789abcdef",
        initial_viewer_password="v",
        initial_admin_password="a",
        initial_ingest_token="tok-v2",
        session_ttl_seconds=3600,
        max_body_bytes=2 * 1024 * 1024,
    )
    db = Database(settings)
    db.init()
    # Second init must also be idempotent.
    db.init()

    with db.read_connection() as check_conn:
        assert check_conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        s_row = check_conn.execute("SELECT * FROM app_settings WHERE id = 1").fetchone()
        assert s_row["group_name"] == "V2 Panel"
        assert int(s_row["guard_enabled"]) == 0
        assert s_row["guard_fail_mode"] == "open"
        d_row = check_conn.execute("SELECT * FROM devices WHERE device_id = 'dev-v2'").fetchone()
        assert d_row["hostname"] == "mac.local"
        assert d_row["last_usage_generated_at"] is None
        assert check_conn.execute("SELECT COUNT(*) FROM quota_rules").fetchone()[0] == 0


def test_quota_policy_scopes_windows_metrics_and_cross_user_check_isolation(client):
    _admin_login(client)
    now = datetime.now(TZ).replace(minute=20, second=0, microsecond=0)
    today_str = now.date().isoformat()
    hour_iso = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    # Setup two users, one pool, two accounts, two devices, and per-user bound tokens.
    u_alice = client.post("/api/admin/users", json={"name": "Alice"}).json()["id"]
    u_bob = client.post("/api/admin/users", json={"name": "Bob"}).json()["id"]
    pool_id = client.post("/api/admin/pools", json={"name": "Family Ultra", "plan_type": "ultra"}).json()["id"]

    tok_alice = client.post("/api/admin/tokens", json={"name": "AliceTok", "bound_user_id": u_alice}).json()["token"]
    tok_bob = client.post("/api/admin/tokens", json={"name": "BobTok", "bound_user_id": u_bob}).json()["token"]

    # Alice pushes 1000 tokens (weighted = 500 + 4*200 + 0.1*300 = 1330).
    p_alice = make_payload(
        device_id="dev-alice",
        email="alice@example.com",
        now=now,
        daily_buckets=[
            {
                "date": today_str,
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 500,
                "output_tokens": 200,
                "cache_read_tokens": 300,
                "total_tokens": 1000,
                "responses": 2,
                "tool_calls": 0,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 500,
                "output_tokens": 200,
                "cache_read_tokens": 300,
                "total_tokens": 1000,
                "responses": 2,
                "tool_calls": 0,
            }
        ],
    )
    res_a = client.post("/api/v1/usage/push", json=p_alice, headers={"Authorization": f"Bearer {tok_alice}"})
    assert res_a.status_code == 200
    assert res_a.json()["policy"]["decision"] == "disabled"

    # Bob pushes 600 tokens.
    p_bob = make_payload(
        device_id="dev-bob",
        email="bob@example.com",
        now=now,
        daily_buckets=[
            {
                "date": today_str,
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "display_name": "Gemini 2.5 Pro",
                "source": "CLI",
                "input_tokens": 400,
                "output_tokens": 100,
                "cache_read_tokens": 100,
                "total_tokens": 600,
                "responses": 1,
                "tool_calls": 0,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "display_name": "Gemini 2.5 Pro",
                "source": "CLI",
                "input_tokens": 400,
                "output_tokens": 100,
                "cache_read_tokens": 100,
                "total_tokens": 600,
                "responses": 1,
                "tool_calls": 0,
            }
        ],
    )
    assert client.post("/api/v1/usage/push", json=p_bob, headers={"Authorization": f"Bearer {tok_bob}"}).status_code == 200

    # Put both accounts into the pool.
    accs = client.get("/api/admin/accounts").json()["accounts"]
    acc_alice_id = next(a["id"] for a in accs if a["email"] == "alice@example.com")
    acc_bob_id = next(a["id"] for a in accs if a["email"] == "bob@example.com")
    assert client.patch(f"/api/admin/accounts/{acc_alice_id}", json={"pool_id": pool_id}).status_code == 200
    assert client.patch(f"/api/admin/accounts/{acc_bob_id}", json={"pool_id": pool_id}).status_code == 200

    # Create 5 rules covering all 5 scopes and all 4 windows + both metrics.
    r_dev = client.post("/api/admin/quota-rules", json={
        "name": "Alice Dev 5h",
        "scope_type": "device",
        "device_id": "dev-alice",
        "window_kind": "5h",
        "metric": "weighted_usage",
        "limit_value": 1500,  # 1330 / 1500 = 0.8867 -> warn + fast sync!
        "warn_ratio": 0.8,
        "action": "warn",
    })
    assert r_dev.status_code == 201
    assert r_dev.json()["used"] == 1330

    r_up = client.post("/api/admin/quota-rules", json={
        "name": "Alice Pool Share",
        "scope_type": "user_pool",
        "user_id": u_alice,
        "pool_id": pool_id,
        "window_kind": "today",
        "metric": "total_tokens",
        "limit_value": 900,  # 1000 / 900 -> exceeded
        "action": "block",
    })
    assert r_up.status_code == 201
    assert r_up.json()["used"] == 1000

    assert client.post("/api/admin/quota-rules", json={
        "name": "Bob User Week",
        "scope_type": "user",
        "user_id": u_bob,
        "window_kind": "week",
        "limit_value": 2000,
    }).status_code == 201

    assert client.post("/api/admin/quota-rules", json={
        "name": "Pool Month",
        "scope_type": "pool",
        "pool_id": pool_id,
        "window_kind": "month",
        "limit_value": 5000,
    }).status_code == 201

    assert client.post("/api/admin/quota-rules", json={
        "name": "Alice Account",
        "scope_type": "account",
        "account_id": acc_alice_id,
        "window_kind": "today",
        "limit_value": 3000,
    }).status_code == 201

    # With guard_enabled=0, decision is "disabled" and allowed=True even when exceeded.
    chk_disabled = client.get("/api/v1/quota/check?device_id=dev-alice", headers={"Authorization": f"Bearer {tok_alice}"})
    assert chk_disabled.status_code == 200
    assert chk_disabled.json()["policy"]["guard_enabled"] is False
    assert chk_disabled.json()["policy"]["allowed"] is True
    assert chk_disabled.json()["policy"]["decision"] == "disabled"

    # Enable global guard -> Alice's device must be blocked!
    assert client.patch("/api/admin/settings", json={
        "guard_enabled": True,
        "guard_fail_mode": "closed",
        "guard_fast_sync_interval_seconds": 45,
    }).status_code == 200

    chk_alice = client.get("/api/v1/quota/check?device_id=dev-alice", headers={"Authorization": f"Bearer {tok_alice}"})
    assert chk_alice.status_code == 200
    pol_a = chk_alice.json()["policy"]
    assert pol_a["guard_enabled"] is True
    assert pol_a["allowed"] is False
    assert pol_a["decision"] == "block"
    assert pol_a["fail_mode"] == "closed"
    assert pol_a["suggested_sync_interval_seconds"] == 45
    assert pol_a["matched_rule"]["name"] == "Alice Pool Share"
    assert "近 5 个整点小时" in (pol_a["evaluations"][0]["window_label"]) or "今日" in pol_a["user_message"]

    # Bob's device is NOT blocked (600 / 2000, 1600 / 5000).
    chk_bob = client.get("/api/v1/quota/check?device_id=dev-bob", headers={"Authorization": f"Bearer {tok_bob}"})
    assert chk_bob.status_code == 200
    assert chk_bob.json()["policy"]["allowed"] is True
    assert chk_bob.json()["policy"]["decision"] == "allow"

    # Cross-user security isolation: bound personal token MUST get 403 for BOTH other users' devices AND non-existent devices (avoid oracle).
    cross = client.get("/api/v1/quota/check?device_id=dev-bob", headers={"Authorization": f"Bearer {tok_alice}"})
    assert cross.status_code == 403
    missing = client.get("/api/v1/quota/check?device_id=non-existent", headers={"Authorization": f"Bearer {tok_alice}"})
    assert missing.status_code == 403
    # Group token querying non-existent device returns 404; X-Device-Id header is also supported.
    missing_group = client.get("/api/v1/quota/check?device_id=non-existent", headers=AUTH_HEADER)
    assert missing_group.status_code == 404
    by_header = client.get("/api/v1/quota/check", headers={**AUTH_HEADER, "X-Device-Id": "dev-bob"})
    assert by_header.status_code == 200
    assert by_header.json()["policy"]["device_id"] == "dev-bob"
    assert client.get("/api/v1/quota/check", headers=AUTH_HEADER).status_code == 400
    assert client.get("/api/v1/quota/check?device_id=dev-bob").status_code == 401
    assert client.get("/api/v1/quota/check?device_id=dev-bob", headers={"Authorization": "Bearer bad-tok"}).status_code == 401

    # Viewer dashboard includes guard_summary for Alice.
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123", "require_admin": False}).status_code == 200
    assert client.post("/api/auth/viewer-select", json={"user_id": u_alice}).status_code == 200
    my_dash = client.get("/api/dashboard/my?range=today&source=all")
    assert my_dash.status_code == 200
    gs = my_dash.json()["guard_summary"]
    assert gs["guard_enabled"] is True
    assert gs["status"] == "block"
    assert len(gs["rules"]) >= 3

    # Re-login as admin and downgrade Alice's blocking rule to warn -> Alice is now "warn" (allowed=True, fast sync still active!).
    _admin_login(client)
    assert client.patch(f"/api/admin/quota-rules/{r_up.json()['id']}", json={"action": "warn"}).status_code == 200
    chk_alice_warn = client.get("/api/v1/quota/check?device_id=dev-alice", headers={"Authorization": f"Bearer {tok_alice}"})
    assert chk_alice_warn.status_code == 200
    pol_w = chk_alice_warn.json()["policy"]
    assert pol_w["allowed"] is True
    assert pol_w["decision"] == "warn"
    assert pol_w["suggested_sync_interval_seconds"] == 45

    # Verify admin devices endpoint reflects guard_status.
    devs = client.get("/api/admin/devices").json()["devices"]
    dev_a = next(d for d in devs if d["device_id"] == "dev-alice")
    assert dev_a["guard_status"] == "warn"

    # Delete rule cleanup works.
    assert client.delete(f"/api/admin/quota-rules/{r_up.json()['id']}").status_code == 200


def test_personal_token_cross_device_push_and_replay_return_403(client, app_settings):
    _admin_login(client)
    u_alice = client.post("/api/admin/users", json={"name": "AliceP0"}).json()["id"]
    u_bob = client.post("/api/admin/users", json={"name": "BobP0"}).json()["id"]
    tok_alice = client.post("/api/admin/tokens", json={"name": "AliceTokP0", "bound_user_id": u_alice}).json()["token"]
    tok_bob = client.post("/api/admin/tokens", json={"name": "BobTokP0", "bound_user_id": u_bob}).json()["token"]

    now = datetime.now(TZ).replace(minute=10, second=0, microsecond=0)
    today_str = now.date().isoformat()
    hour_iso = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    p_alice = make_payload(
        device_id="dev-alice-p0",
        email="alicep0@example.com",
        event_id="evt-alice-p0-1",
        now=now,
        daily_buckets=[{
            "date": today_str, "model": "MODEL_GOOGLE_GEMINI_2_5_PRO", "display_name": "Gemini 2.5 Pro",
            "source": "App", "input_tokens": 100, "output_tokens": 50, "cache_read_tokens": 0,
            "total_tokens": 150, "responses": 1, "tool_calls": 0,
        }],
        hourly_buckets=[{
            "bucket_start": hour_iso, "model": "MODEL_GOOGLE_GEMINI_2_5_PRO", "display_name": "Gemini 2.5 Pro",
            "source": "App", "input_tokens": 100, "output_tokens": 50, "cache_read_tokens": 0,
            "total_tokens": 150, "responses": 1, "tool_calls": 0,
        }],
    )
    ok_res = client.post("/api/v1/usage/push", json=p_alice, headers={"Authorization": f"Bearer {tok_alice}"})
    assert ok_res.status_code == 200

    # Bob pushing a new event_id targeting Alice's device -> 403 and must NOT write or return policy.
    p_bob_hijack = make_payload(
        device_id="dev-alice-p0",
        email="bobp0@example.com",
        event_id="evt-bob-hijack-1",
        now=now + timedelta(minutes=1),
        daily_buckets=[{
            "date": today_str, "model": "MODEL_GOOGLE_GEMINI_2_5_PRO", "display_name": "Gemini 2.5 Pro",
            "source": "App", "input_tokens": 900, "output_tokens": 100, "cache_read_tokens": 0,
            "total_tokens": 1000, "responses": 2, "tool_calls": 0,
        }],
    )
    r_hijack = client.post("/api/v1/usage/push", json=p_bob_hijack, headers={"Authorization": f"Bearer {tok_bob}"})
    assert r_hijack.status_code == 403
    assert "policy" not in r_hijack.json()

    # Bob replaying Alice's duplicate event_id -> 403 and no policy.
    r_replay_bob = client.post("/api/v1/usage/push", json=p_alice, headers={"Authorization": f"Bearer {tok_bob}"})
    assert r_replay_bob.status_code == 403
    assert "policy" not in r_replay_bob.json()

    # Alice replaying her own event_id -> 200 duplicate=True; but event_id bound to dev-alice-p0 with mismatched device_id -> 403.
    r_replay_alice = client.post("/api/v1/usage/push", json=p_alice, headers={"Authorization": f"Bearer {tok_alice}"})
    assert r_replay_alice.status_code == 200
    assert r_replay_alice.json()["duplicate"] is True

    p_mismatch = dict(p_alice)
    p_mismatch["device"] = dict(p_alice["device"], device_id="dev-other-p0")
    r_mismatch = client.post("/api/v1/usage/push", json=p_mismatch, headers={"Authorization": f"Bearer {tok_alice}"})
    assert r_mismatch.status_code == 403

    # Verify DB usage was untouched by rejected pushes.
    conn = sqlite3.connect(app_settings.db_path)
    conn.row_factory = sqlite3.Row
    tot = conn.execute("SELECT SUM(total_tokens) FROM usage_daily WHERE device_id = 'dev-alice-p0'").fetchone()[0]
    assert tot == 150
    ev_hijack = conn.execute("SELECT 1 FROM ingest_events WHERE event_id = 'evt-bob-hijack-1'").fetchone()
    assert ev_hijack is None
    conn.close()


def test_future_generated_at_clamped_and_backfill_stale_preserves_account_and_ledger(client, app_settings):
    now = datetime.now(TZ).replace(microsecond=0)
    today_str = now.date().isoformat()
    old_date_str = (now.date() - timedelta(days=3)).isoformat()
    hour_iso = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    # 1. Client with clock skewed +3 days into the future pushes -> stored generated_at must be clamped near now.
    p_future = make_payload(
        device_id="dev-clock-1",
        email="fresh@example.com",
        event_id="evt-future-clock",
        now=now + timedelta(days=3),
        daily_buckets=[{
            "date": today_str, "model": "MODEL_GOOGLE_GEMINI_2_5_PRO", "display_name": "Gemini 2.5 Pro",
            "source": "App", "input_tokens": 200, "output_tokens": 50, "cache_read_tokens": 0,
            "total_tokens": 250, "responses": 1, "tool_calls": 0,
        }],
        hourly_buckets=[{
            "bucket_start": hour_iso, "model": "MODEL_GOOGLE_GEMINI_2_5_PRO", "display_name": "Gemini 2.5 Pro",
            "source": "App", "input_tokens": 200, "output_tokens": 50, "cache_read_tokens": 0,
            "total_tokens": 250, "responses": 1, "tool_calls": 0,
        }],
        daily_prompts=[{"date": today_str, "source": "App", "user_prompts": 5}],
        hourly_prompts=[{"bucket_start": hour_iso, "source": "App", "user_prompts": 5}],
    )
    r1 = client.post("/api/v1/usage/push", json=p_future, headers=AUTH_HEADER)
    assert r1.status_code == 200
    assert r1.json()["stale"] is False

    # 2. A normal snapshot generated at now + 10min MUST NOT be marked stale because the +3d clock was clamped!
    p_normal_later = make_payload(
        device_id="dev-clock-1",
        email="fresh@example.com",
        event_id="evt-normal-later",
        now=now + timedelta(minutes=10),
        daily_buckets=[{
            "date": today_str, "model": "MODEL_GOOGLE_GEMINI_2_5_PRO", "display_name": "Gemini 2.5 Pro",
            "source": "App", "input_tokens": 300, "output_tokens": 100, "cache_read_tokens": 0,
            "total_tokens": 400, "responses": 2, "tool_calls": 0,
        }],
    )
    r2 = client.post("/api/v1/usage/push", json=p_normal_later, headers=AUTH_HEADER)
    assert r2.status_code == 200
    assert r2.json()["stale"] is False

    # 3. Stale out-of-order snapshot (generated earlier, different email, containing old_date_str < yesterday + smaller today):
    #    must backfill old_date_str, NOT overwrite current observed account email or today's 400 tokens.
    p_stale = make_payload(
        device_id="dev-clock-1",
        email="old-account@example.com",
        event_id="evt-stale-backfill",
        now=now - timedelta(minutes=30),
        daily_buckets=[
            {
                "date": today_str, "model": "MODEL_GOOGLE_GEMINI_2_5_PRO", "display_name": "Gemini 2.5 Pro",
                "source": "App", "input_tokens": 50, "output_tokens": 10, "cache_read_tokens": 0,
                "total_tokens": 60, "responses": 1, "tool_calls": 0,
            },
            {
                "date": old_date_str, "model": "MODEL_GOOGLE_GEMINI_2_5_PRO", "display_name": "Gemini 2.5 Pro",
                "source": "App", "input_tokens": 80, "output_tokens": 20, "cache_read_tokens": 0,
                "total_tokens": 100, "responses": 1, "tool_calls": 0,
            },
        ],
    )
    r3 = client.post("/api/v1/usage/push", json=p_stale, headers=AUTH_HEADER)
    assert r3.status_code == 200
    assert r3.json()["stale"] is True

    conn = sqlite3.connect(app_settings.db_path)
    conn.row_factory = sqlite3.Row
    dev_row = conn.execute("SELECT observed_account_id, last_usage_generated_at FROM devices WHERE device_id = 'dev-clock-1'").fetchone()
    fresh_acc = conn.execute("SELECT id FROM accounts WHERE email = 'fresh@example.com'").fetchone()
    assert int(dev_row["observed_account_id"]) == int(fresh_acc["id"])
    assert r3.json()["account_id"] == int(fresh_acc["id"])
    # Future generated_at must not persist as +3 days.
    stored_gen = datetime.fromisoformat(str(dev_row["last_usage_generated_at"]))
    assert stored_gen <= now + timedelta(minutes=15)
    # Today stays 400; historical old_date_str is backfilled with 100 under existing account.
    today_tot = conn.execute(
        "SELECT total_tokens FROM usage_daily WHERE device_id = 'dev-clock-1' AND date = ?", (today_str,)
    ).fetchone()[0]
    old_tot = conn.execute(
        "SELECT total_tokens FROM usage_daily WHERE device_id = 'dev-clock-1' AND date = ?", (old_date_str,)
    ).fetchone()[0]
    acc_old_tot = conn.execute(
        "SELECT total_tokens FROM account_usage_daily WHERE device_id = 'dev-clock-1' AND account_id = ? AND date = ?",
        (int(fresh_acc["id"]), old_date_str),
    ).fetchone()[0]
    assert today_tot == 400
    assert old_tot == 100
    assert acc_old_tot == 100
    conn.close()


def test_v1_to_v2_to_v3_migration_and_cascade_fk(tmp_path):
    db_path = tmp_path / "legacy_v1_to_v3.db"
    today = date_offset(0)
    now_iso = datetime.now(TZ).isoformat(timespec="seconds")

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
            canonical_email TEXT UNIQUE, fallback_key TEXT UNIQUE,
            display_name TEXT, custom_name TEXT, account_name TEXT,
            color TEXT NOT NULL DEFAULT 'indigo',
            daily_token_limit INTEGER, monthly_token_limit INTEGER,
            is_hidden INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE devices (
            device_id TEXT PRIMARY KEY,
            member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
            manual_member_override INTEGER NOT NULL DEFAULT 0,
            label TEXT, hostname TEXT NOT NULL, platform TEXT NOT NULL,
            os_version TEXT NOT NULL, arch TEXT NOT NULL,
            client_kind TEXT NOT NULL, client_version TEXT NOT NULL,
            member_display_name TEXT, account_email TEXT, account_name TEXT,
            account_source TEXT NOT NULL DEFAULT 'none', account_observed_at TEXT,
            last_sent_at TEXT NOT NULL, last_received_at TEXT NOT NULL, last_trigger TEXT NOT NULL,
            file_count INTEGER NOT NULL DEFAULT 0, read_failures INTEGER NOT NULL DEFAULT 0,
            last_summary_json TEXT NOT NULL
        );
        CREATE TABLE usage_hourly (
            device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
            bucket_start TEXT NOT NULL, date_key TEXT NOT NULL, source TEXT NOT NULL,
            model_key TEXT NOT NULL, model TEXT, display_name TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
            cache_read_tokens INTEGER NOT NULL DEFAULT 0, total_tokens INTEGER NOT NULL DEFAULT 0,
            responses INTEGER NOT NULL DEFAULT 0, tool_calls INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, bucket_start, source, model_key)
        );
        CREATE TABLE usage_daily (
            device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
            date TEXT NOT NULL, source TEXT NOT NULL, model_key TEXT NOT NULL,
            model TEXT, display_name TEXT NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
            cache_read_tokens INTEGER NOT NULL DEFAULT 0, total_tokens INTEGER NOT NULL DEFAULT 0,
            responses INTEGER NOT NULL DEFAULT 0, tool_calls INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, date, source, model_key)
        );
        CREATE TABLE prompts_hourly (
            device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
            bucket_start TEXT NOT NULL, date_key TEXT NOT NULL, source TEXT NOT NULL,
            user_prompts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, bucket_start, source)
        );
        CREATE TABLE prompts_daily (
            device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
            date TEXT NOT NULL, source TEXT NOT NULL, user_prompts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (device_id, date, source)
        );
        CREATE TABLE push_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE, token_prefix TEXT NOT NULL,
            bound_member_id INTEGER REFERENCES members(id) ON DELETE SET NULL,
            revoked_at TEXT, last_used_at TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE ingest_events (
            event_id TEXT PRIMARY KEY, device_id TEXT NOT NULL, member_id INTEGER,
            trigger TEXT NOT NULL, sent_at TEXT NOT NULL, received_at TEXT NOT NULL,
            status TEXT NOT NULL, token_label TEXT NOT NULL DEFAULT 'group'
        );
        """
    )
    conn.execute(
        "INSERT INTO app_settings VALUES (1, 'Legacy V1', 200.0, 'USD', 'total_tokens', NULL, NULL, NULL, 15, 1, ?, ?, 'tok-v1', 1, ?)",
        (hash_password("vp"), hash_password("ap"), now_iso),
    )
    conn.execute(
        "INSERT INTO members (id, canonical_email, display_name, created_at, updated_at) VALUES (1, 'v1@example.com', 'V1 User', ?, ?)",
        (now_iso, now_iso),
    )
    conn.execute(
        """
        INSERT INTO devices (
            device_id, member_id, hostname, platform, os_version, arch, client_kind, client_version,
            account_email, last_sent_at, last_received_at, last_trigger, last_summary_json
        ) VALUES ('dev-v1', 1, 'linux-box', 'linux', 'Ubuntu', 'x86_64', 'linux-cli', '1.0.0', 'v1@example.com', ?, ?, 'manual', '{}')
        """,
        (now_iso, now_iso),
    )
    conn.execute(
        "INSERT INTO usage_daily (device_id, date, source, model_key, display_name, total_tokens) VALUES ('dev-v1', ?, 'App', 'm1', 'M1', 1234)",
        (today,),
    )
    conn.commit()
    conn.close()

    settings = Settings(
        db_path=db_path, static_dir=tmp_path / "dist", public_url="https://panel.example.com",
        timezone_name="Asia/Shanghai", session_secret="test-session-secret-0123456789abcdef",
        initial_viewer_password="v", initial_admin_password="a", initial_ingest_token="tok-v1",
        session_ttl_seconds=3600, max_body_bytes=2 * 1024 * 1024,
    )
    db = Database(settings)
    db.init()
    db.init()

    with db.write_connection() as wconn:
        assert int(wconn.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION == 4
        assert int(wconn.execute("SELECT total_tokens FROM usage_daily WHERE device_id = 'dev-v1'").fetchone()[0]) == 1234
        # Insert a device-scoped quota_rule and verify ON DELETE CASCADE when device is removed.
        wconn.execute(
            """
            INSERT INTO quota_rules (name, scope_type, device_id, window_kind, metric, limit_value, warn_ratio, action, enabled, created_at, updated_at)
            VALUES ('V1 Device Cap', 'device', 'dev-v1', 'week', 'total_tokens', 10000, 0.8, 'warn', 1, ?, ?)
            """,
            (now_iso, now_iso),
        )
        assert wconn.execute("SELECT COUNT(*) FROM quota_rules WHERE device_id = 'dev-v1'").fetchone()[0] == 1
        wconn.execute("DELETE FROM devices WHERE device_id = 'dev-v1'")
        assert wconn.execute("SELECT COUNT(*) FROM quota_rules WHERE device_id = 'dev-v1'").fetchone()[0] == 0


def test_rounding_boundary_warn_and_5h_window_wording_and_merge_user_rules(client):
    _admin_login(client)
    now = datetime.now(TZ).replace(minute=15, second=0, microsecond=0)
    today_str = now.date().isoformat()
    hour_iso = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    u_alice = client.post("/api/admin/users", json={"name": "AliceBoundary"}).json()["id"]
    u_bob = client.post("/api/admin/users", json={"name": "BobBoundary"}).json()["id"]
    p = make_payload(
        device_id="dev-round-1",
        email="round@example.com",
        event_id="evt-round-1",
        now=now,
        daily_buckets=[{
            "date": today_str, "model": "MODEL_GOOGLE_GEMINI_2_5_PRO", "display_name": "Gemini 2.5 Pro",
            "source": "App", "input_tokens": 700_000, "output_tokens": 99_960, "cache_read_tokens": 0,
            "total_tokens": 799_960, "responses": 1, "tool_calls": 0,
        }],
        hourly_buckets=[{
            "bucket_start": hour_iso, "model": "MODEL_GOOGLE_GEMINI_2_5_PRO", "display_name": "Gemini 2.5 Pro",
            "source": "App", "input_tokens": 700_000, "output_tokens": 99_960, "cache_read_tokens": 0,
            "total_tokens": 799_960, "responses": 1, "tool_calls": 0,
        }],
    )
    assert client.post("/api/v1/usage/push", json=p, headers=AUTH_HEADER).status_code == 200
    assert client.patch("/api/admin/devices/dev-round-1", json={"user_id": u_alice}).status_code == 200
    assert client.patch("/api/admin/settings", json={"guard_enabled": True}).status_code == 200

    # 799,960 / 1,000,000 = 0.79996 (rounds to 0.8000 for display, MUST remain "ok" and decision="allow").
    r_dev = client.post("/api/admin/quota-rules", json={
        "name": "Boundary Rule", "scope_type": "device", "device_id": "dev-round-1",
        "window_kind": "today", "metric": "total_tokens", "limit_value": 1_000_000,
        "warn_ratio": 0.8, "action": "warn", "enabled": True,
    })
    assert r_dev.status_code == 201
    rule_id = r_dev.json()["id"]

    pol = client.get("/api/v1/quota/check?device_id=dev-round-1", headers=AUTH_HEADER).json()["policy"]
    assert pol["decision"] == "allow"
    assert pol["highest_ratio"] == 0.8
    assert pol["evaluations"][0]["status"] == "ok"

    assert client.post("/api/auth/login", json={"password": "viewer-pass-123", "require_admin": False}).status_code == 200
    assert client.post("/api/auth/viewer-select", json={"user_id": u_alice}).status_code == 200
    gs = client.get("/api/dashboard/my?range=today&source=all").json()["guard_summary"]
    assert gs["status"] == "allow"
    assert gs["rules"][0]["status"] == "ok"

    # Switch to 5h blocking rule exceeding 799,960 -> user_message must say "窗口滚动", not "重置".
    _admin_login(client)
    assert client.patch(f"/api/admin/quota-rules/{rule_id}", json={
        "window_kind": "5h", "limit_value": 500_000, "action": "block",
    }).status_code == 200
    pol_5h = client.get("/api/v1/quota/check?device_id=dev-round-1", headers=AUTH_HEADER).json()["policy"]
    assert pol_5h["decision"] == "block"
    assert "窗口滚动" in pol_5h["user_message"]
    assert "重置" not in pol_5h["user_message"]

    # User-scoped rule on Alice must migrate to Bob when merging Alice -> Bob.
    r_user = client.post("/api/admin/quota-rules", json={
        "name": "Alice User Cap", "scope_type": "user", "user_id": u_alice,
        "window_kind": "week", "metric": "total_tokens", "limit_value": 5_000_000,
        "warn_ratio": 0.8, "action": "warn", "enabled": True,
    })
    assert r_user.status_code == 201
    user_rule_id = r_user.json()["id"]

    merge_res = client.post("/api/admin/users/merge", json={"source_user_id": u_alice, "target_user_id": u_bob})
    assert merge_res.status_code == 200
    rules = client.get("/api/admin/quota-rules").json()["rules"]
    migrated = next((r for r in rules if r["id"] == user_rule_id), None)
    assert migrated is not None
    assert migrated["user_id"] == u_bob
