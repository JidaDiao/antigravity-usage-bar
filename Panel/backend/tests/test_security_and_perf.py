from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.queries import MAX_SERIES_BUCKETS, _build_series
from app.security import RateLimiter
from tests.conftest import TZ, make_payload


AUTH_HEADER = {"Authorization": "Bearer group-secret-token-789"}


def test_spa_fallback_blocks_prefix_traversal(tmp_path: Path):
    static_dir = tmp_path / "dist"
    static_dir.mkdir(parents=True)
    (static_dir / "index.html").write_text("<html>SPA</html>", encoding="utf-8")
    (static_dir / "app.js").write_text("console.log('ok')", encoding="utf-8")

    # Sibling directory sharing the exact prefix 'dist'
    sibling_dir = tmp_path / "dist-backup"
    sibling_dir.mkdir(parents=True)
    (sibling_dir / "secret.txt").write_text("TOP_SECRET_LEAK", encoding="utf-8")

    settings = Settings(
        db_path=tmp_path / "usage.db",
        static_dir=static_dir,
        public_url="https://panel.example.com",
        timezone_name="Asia/Shanghai",
        session_secret="sec-0123456789abcdef0123456789",
        initial_viewer_password="vp",
        initial_admin_password="ap",
        initial_ingest_token="tok",
    )
    app = create_app(settings)
    client = TestClient(app)

    # Normal static asset works
    ok_res = client.get("/app.js")
    assert ok_res.status_code == 200
    assert "console.log" in ok_res.text

    # Prefix traversal attempt via raw ASGI scope (so httpx doesn't normalize '..' away)
    # Wait: TestClient / httpx normalizes URL paths, so also test via direct ASGI call or encoded '..'
    res_direct = client.get("/..%2Fdist-backup%2Fsecret.txt")
    assert "TOP_SECRET_LEAK" not in res_direct.text

    # Also invoke the route handler / ASGI app directly with an unnormalized path '/..//dist-backup/secret.txt'
    import asyncio

    async def call_unnormalized(path: str) -> tuple[int, bytes]:
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
        }
        status_code = 0
        chunks: list[bytes] = []

        called = False

        async def receive():
            nonlocal called
            if not called:
                called = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await asyncio.sleep(0.01)
            return {"type": "http.disconnect"}

        async def send(msg):
            nonlocal status_code
            if msg["type"] == "http.response.start":
                status_code = msg["status"]
            elif msg["type"] == "http.response.body":
                chunks.append(msg.get("body", b""))

        await app(scope, receive, send)
        return status_code, b"".join(chunks)

    status_code, body = asyncio.run(call_unnormalized("/../dist-backup/secret.txt"))
    assert status_code in (200, 404)
    assert b"TOP_SECRET_LEAK" not in body
    assert b"SPA" in body or status_code == 404


def test_chunked_streaming_body_limit_returns_413(tmp_path: Path):
    tiny_settings = Settings(
        db_path=tmp_path / "tiny.db",
        static_dir=tmp_path / "dist",
        public_url="https://panel.example.com",
        timezone_name="Asia/Shanghai",
        session_secret="sec-0123456789abcdef0123456789",
        initial_viewer_password="vp",
        initial_admin_password="ap",
        initial_ingest_token="tok",
        max_body_bytes=512,
    )
    app = create_app(tiny_settings)
    client = TestClient(app)

    def chunk_gen():
        for _ in range(10):
            yield b"a" * 128

    # Generator content sends Transfer-Encoding: chunked without Content-Length
    res = client.post(
        "/api/v1/usage/push",
        content=chunk_gen(),
        headers={"Authorization": "Bearer tok", "Content-Type": "application/json"},
    )
    assert res.status_code == 413
    assert "error" in res.json()
    assert res.headers.get("X-Content-Type-Options") == "nosniff"


def test_untrusted_proxy_headers_ignored_by_rate_limiter_and_trusted_xff_rightmost(tmp_path: Path):
    settings = Settings(
        db_path=tmp_path / "usage.db",
        static_dir=tmp_path / "dist",
        public_url="https://panel.example.com",
        timezone_name="Asia/Shanghai",
        session_secret="sec-0123456789abcdef0123456789",
        initial_viewer_password="viewer-pass-123",
        initial_admin_password="admin-pass-456",
        initial_ingest_token="tok",
        # Explicitly do NOT trust 'testclient' so TestClient mimics a direct untrusted peer
        trusted_proxies=frozenset({"127.0.0.1"}),
    )
    app = create_app(settings)
    client = TestClient(app)

    # Spoof different X-Real-IP headers on every failed login attempt;
    # because 'testclient' is NOT in trusted_proxies, all attempts share the real peer key 'testclient' -> 429!
    hit_429 = False
    for idx in range(15):
        r = client.post(
            "/api/auth/login",
            json={"password": "wrong"},
            headers={"X-Real-IP": f"203.0.113.{idx + 1}"},
        )
        if r.status_code == 429:
            hit_429 = True
            break
    assert hit_429 is True

    # Now trust 'testclient' and verify X-Forwarded-For picks rightmost untrusted IP
    trusted_settings = Settings(
        db_path=tmp_path / "usage2.db",
        static_dir=tmp_path / "dist",
        public_url="https://panel.example.com",
        timezone_name="Asia/Shanghai",
        session_secret="sec-0123456789abcdef0123456789",
        initial_viewer_password="viewer-pass-123",
        initial_admin_password="admin-pass-456",
        initial_ingest_token="tok",
        trusted_proxies=frozenset({"testclient", "10.0.0.1"}),
    )
    app2 = create_app(trusted_settings)
    client2 = TestClient(app2)

    # Client spoofs 198.51.100.99 on the left, real proxy appended 203.0.113.50 and trusted hop 10.0.0.1:
    # Rightmost untrusted IP is 203.0.113.50, so varying the spoofed left IP still rate-limits 203.0.113.50!
    hit_429_xff = False
    for idx in range(15):
        r = client2.post(
            "/api/auth/login",
            json={"password": "wrong"},
            headers={"X-Forwarded-For": f"198.51.100.{idx + 1}, 203.0.113.50, 10.0.0.1"},
        )
        if r.status_code == 429:
            hit_429_xff = True
            break
    assert hit_429_xff is True


def test_rate_limiter_max_keys_lru_eviction():
    limiter = RateLimiter(max_requests=5, window_seconds=60, max_keys=3)
    assert limiter.allow("k1")[0] is True
    assert limiter.allow("k2")[0] is True
    assert limiter.allow("k3")[0] is True
    # Access k1 so k2 becomes the least-recently-used key
    assert limiter.allow("k1")[0] is True
    # Adding k4 must evict k2 and keep size <= 3
    assert limiter.allow("k4")[0] is True

    assert len(limiter._buckets) == 3
    assert "k2" not in limiter._buckets
    assert set(limiter._buckets.keys()) == {"k1", "k3", "k4"}


def test_schemas_reject_extreme_dates_huge_ints_and_oversized_arrays(client: TestClient):
    # 1. Extreme past date 0001-01-01
    p_old = make_payload(
        daily_buckets=[
            {
                "date": "0001-01-01",
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 10,
                "output_tokens": 5,
                "cache_read_tokens": 0,
                "total_tokens": 15,
                "responses": 1,
                "tool_calls": 0,
            }
        ]
    )
    assert client.post("/api/v1/usage/push", json=p_old, headers=AUTH_HEADER).status_code == 422

    # 2. Extreme future date 9999-12-31
    p_future = make_payload(
        daily_buckets=[
            {
                "date": "9999-12-31",
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 10,
                "output_tokens": 5,
                "cache_read_tokens": 0,
                "total_tokens": 15,
                "responses": 1,
                "tool_calls": 0,
            }
        ]
    )
    assert client.post("/api/v1/usage/push", json=p_future, headers=AUTH_HEADER).status_code == 422

    # 3. Future bucket_start > today + 2 days
    far_future_iso = (datetime.now(TZ) + timedelta(days=5)).replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
    p_future_hour = make_payload(
        hourly_buckets=[
            {
                "bucket_start": far_future_iso,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 10,
                "output_tokens": 5,
                "cache_read_tokens": 0,
                "total_tokens": 15,
                "responses": 1,
                "tool_calls": 0,
            }
        ]
    )
    assert client.post("/api/v1/usage/push", json=p_future_hour, headers=AUTH_HEADER).status_code == 422

    # 4. Huge integer > 10**15
    today_str = datetime.now(TZ).date().isoformat()
    p_huge = make_payload(
        daily_buckets=[
            {
                "date": today_str,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 10**15 + 1,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "total_tokens": 10**15 + 1,
                "responses": 1,
                "tool_calls": 0,
            }
        ]
    )
    assert client.post("/api/v1/usage/push", json=p_huge, headers=AUTH_HEADER).status_code == 422

    # 5. Accounts > 32
    p_many_accs = make_payload()
    p_many_accs["member"]["accounts"] = [
        {"name": f"Acc {i}", "email": f"acc{i}@example.com"} for i in range(33)
    ]
    assert client.post("/api/v1/usage/push", json=p_many_accs, headers=AUTH_HEADER).status_code == 422


def test_unchanged_buckets_skipped_on_repush_and_clock_rollback_with_growing_tokens_allowed(
    client: TestClient, app_settings: Settings
):
    now = datetime.now(TZ).replace(minute=30, second=0, microsecond=0)
    today_str = now.date().isoformat()
    hour_iso = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    # 1. First push -> 1 hourly and 1 daily upserted
    p1 = make_payload(
        device_id="dev-skip-1",
        email="skip@example.com",
        event_id="evt-skip-1",
        now=now,
        daily_buckets=[
            {
                "date": today_str,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_tokens": 80,
                "total_tokens": 200,
                "responses": 2,
                "tool_calls": 1,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_tokens": 80,
                "total_tokens": 200,
                "responses": 2,
                "tool_calls": 1,
            }
        ],
    )
    r1 = client.post("/api/v1/usage/push", json=p1, headers=AUTH_HEADER)
    assert r1.status_code == 200
    assert r1.json()["hourly_upserted"] == 1
    assert r1.json()["daily_upserted"] == 1

    # 2. Re-push with a new event_id and later timestamp, but IDENTICAL bucket values -> 0 upserts!
    p2 = make_payload(
        device_id="dev-skip-1",
        email="skip@example.com",
        event_id="evt-skip-2",
        now=now + timedelta(minutes=2),
        daily_buckets=p1["usage"]["buckets"]["daily"],
        hourly_buckets=p1["usage"]["buckets"]["hourly"],
        daily_prompts=p1["usage"]["buckets"]["daily_prompts"],
        hourly_prompts=p1["usage"]["buckets"]["hourly_prompts"],
    )
    r2 = client.post("/api/v1/usage/push", json=p2, headers=AUTH_HEADER)
    assert r2.status_code == 200
    assert r2.json()["stale"] is False
    assert r2.json()["hourly_upserted"] == 0
    assert r2.json()["daily_upserted"] == 0

    # 3. Clock rollback (generated_at < prev_generated_at) WITH strictly growing tokens -> NOT discarded as stale!
    p3 = make_payload(
        device_id="dev-skip-1",
        email="skip@example.com",
        event_id="evt-rollback-grow",
        now=now - timedelta(minutes=10),
        daily_buckets=[
            {
                "date": today_str,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 200,
                "output_tokens": 50,
                "cache_read_tokens": 100,
                "total_tokens": 350,
                "responses": 4,
                "tool_calls": 2,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 200,
                "output_tokens": 50,
                "cache_read_tokens": 100,
                "total_tokens": 350,
                "responses": 4,
                "tool_calls": 2,
            }
        ],
    )
    r3 = client.post("/api/v1/usage/push", json=p3, headers=AUTH_HEADER)
    assert r3.status_code == 200
    b3 = r3.json()
    assert b3["stale"] is False
    assert b3["hourly_upserted"] == 1
    assert b3["daily_upserted"] == 1

    conn = sqlite3.connect(app_settings.db_path)
    try:
        tot = conn.execute(
            "SELECT total_tokens FROM usage_daily WHERE device_id = 'dev-skip-1' AND date = ?",
            (today_str,),
        ).fetchone()[0]
        assert tot == 350
    finally:
        conn.close()


def test_settings_from_env_hardens_default_passwords_unless_allowed(monkeypatch, tmp_path: Path, caplog):
    monkeypatch.setenv("PANEL_DB_PATH", str(tmp_path / "env.db"))
    monkeypatch.setenv("PANEL_STATIC_DIR", str(tmp_path / "dist"))
    monkeypatch.delenv("PANEL_VIEWER_PASSWORD", raising=False)
    monkeypatch.delenv("PANEL_ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("PANEL_ALLOW_DEFAULT_PASSWORDS", raising=False)

    with caplog.at_level(logging.WARNING, logger="app.config"):
        s1 = Settings.from_env(env_file=tmp_path / "nonexistent.env")
    assert s1.initial_viewer_password != "antigravity-viewer"
    assert s1.initial_admin_password != "antigravity-admin"
    assert len(s1.initial_viewer_password) >= 12
    assert len(s1.initial_admin_password) >= 16
    assert any("PANEL_VIEWER_PASSWORD" in rec.message for rec in caplog.records)

    monkeypatch.setenv("PANEL_ALLOW_DEFAULT_PASSWORDS", "1")
    s2 = Settings.from_env(env_file=tmp_path / "nonexistent.env")
    assert s2.initial_viewer_password == "antigravity-viewer"
    assert s2.initial_admin_password == "antigravity-admin"


def test_build_series_caps_buckets_and_guards_date_max(app_settings: Settings):
    from app.db import Database

    db = Database(app_settings)
    db.init()
    now = datetime.now(TZ)

    with db.read_connection() as conn:
        # Huge weekly span (1000+ years) capped at MAX_SERIES_BUCKETS
        res_week = _build_series(
            conn,
            range_spec={
                "mode": "daily",
                "chart_unit": "week",
                "start_date": date(1000, 1, 1),
                "end_date": date.max,
            },
            source_filter="all",
            allowed_devices=["dev-1"],
            device_to_user_key={"dev-1": "unassigned"},
            account_to_pool_key={0: "unassigned"},
            filter_account_ids=None,
            now=now,
            tz=TZ,
        )
        assert len(res_week["buckets"]) <= MAX_SERIES_BUCKETS
        assert res_week["buckets"][-1]["key"] <= date.max.isoformat()

        # Huge daily span capped at MAX_SERIES_BUCKETS
        res_day = _build_series(
            conn,
            range_spec={
                "mode": "daily",
                "chart_unit": "day",
                "start_date": date(2020, 1, 1),
                "end_date": date(2026, 12, 31),
            },
            source_filter="all",
            allowed_devices=["dev-1"],
            device_to_user_key={"dev-1": "unassigned"},
            account_to_pool_key={0: "unassigned"},
            filter_account_ids=None,
            now=now,
            tz=TZ,
        )
        assert len(res_day["buckets"]) == MAX_SERIES_BUCKETS


def test_quota_check_uses_readonly_when_policy_and_token_fresh(client: TestClient, app, monkeypatch):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    uid = client.post("/api/admin/users", json={"name": "Owner"}).json()["id"]
    tok = client.post("/api/admin/tokens", json={"name": "Tok", "bound_user_id": uid}).json()["token"]

    assert (
        client.post(
            "/api/v1/usage/push",
            json=make_payload(device_id="dev-qc-1"),
            headers={"Authorization": f"Bearer {tok}"},
        ).status_code
        == 200
    )

    # First check after push: policy_id matches, token last_used_at is < 5 min old -> 0 write_connection calls!
    write_calls = 0
    orig_write = app.state.runtime.db.write_connection

    def counting_write():
        nonlocal write_calls
        write_calls += 1
        return orig_write()

    monkeypatch.setattr(app.state.runtime.db, "write_connection", counting_write)
    r1 = client.get("/api/v1/quota/check?device_id=dev-qc-1", headers={"Authorization": f"Bearer {tok}"})
    assert r1.status_code == 200
    assert write_calls == 0

    # Enable guard -> policy changes -> triggers 1 write_connection to persist new policy_id!
    monkeypatch.setattr(app.state.runtime.db, "write_connection", orig_write)
    assert client.patch("/api/admin/settings", json={"guard_enabled": True}).status_code == 200

    write_calls = 0
    monkeypatch.setattr(app.state.runtime.db, "write_connection", counting_write)
    r2 = client.get("/api/v1/quota/check?device_id=dev-qc-1", headers={"Authorization": f"Bearer {tok}"})
    assert r2.status_code == 200
    assert write_calls == 1

    # Immediate repeat check -> 0 write_connection calls again!
    write_calls = 0
    r3 = client.get("/api/v1/quota/check?device_id=dev-qc-1", headers={"Authorization": f"Bearer {tok}"})
    assert r3.status_code == 200
    assert write_calls == 0
