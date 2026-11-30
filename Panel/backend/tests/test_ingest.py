from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from app.config import Settings
from app.main import create_app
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


def test_null_model_and_multi_device_email_auto_merge(client: TestClient):
    now = datetime.now(TZ)
    today = now.date().isoformat()
    hour_iso = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    # Device 1 pushes with uppercase email and a null model entry.
    p1 = make_payload(
        device_id="dev-mac-alice",
        email="Alice@Example.com",
        display_name="Alice",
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
    r1 = client.post("/api/v1/usage/push", json=p1, headers=AUTH_HEADER)
    assert r1.status_code == 200
    member_id = r1.json()["member_id"]

    # Device 2 (Linux devbox) pushes with lowercase email -> merges into SAME member!
    p2 = make_payload(
        device_id="dev-linux-alice",
        label="GPU 服务器",
        hostname="gpu-01",
        platform="linux",
        client_kind="linux-cli",
        email="alice@example.com",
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
    r2 = client.post("/api/v1/usage/push", json=p2, headers=AUTH_HEADER)
    assert r2.status_code == 200
    assert r2.json()["member_id"] == member_id

    # Login as viewer and verify merged totals.
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    overview = client.get("/api/dashboard/overview?range=today").json()
    assert overview["fleet"]["member_count"] == 1
    assert overview["fleet"]["device_count"] == 2
    assert overview["overall"]["total_tokens"] == 10_000
    assert overview["members"][0]["device_count"] == 2
    assert overview["members"][0]["usage"]["total_tokens"] == 10_000


def test_unlinked_device_auto_merges_when_email_later_observed(client: TestClient):
    today = date_offset(0)
    old_day = date_offset(-3)

    # First push: Bob's Linux box has no observed account yet.
    p_no_email = make_payload(
        device_id="dev-bob-linux",
        email=None,
        display_name="Bob Temp",
        daily_buckets=[
            {
                "date": old_day,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "CLI",
                "input_tokens": 5_000,
                "output_tokens": 2_000,
                "cache_read_tokens": 3_000,
                "total_tokens": 10_000,
                "cache_share": 0.375,
                "responses": 5,
                "tool_calls": 8,
            }
        ],
        hourly_buckets=[],
    )
    r1 = client.post("/api/v1/usage/push", json=p_no_email, headers=AUTH_HEADER)
    assert r1.status_code == 200
    temp_member_id = r1.json()["member_id"]

    # Bob's Mac pushes with email -> creates canonical email member.
    p_mac = make_payload(
        device_id="dev-bob-mac",
        email="bob@example.com",
        display_name="Bob",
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
    )
    r2 = client.post("/api/v1/usage/push", json=p_mac, headers=AUTH_HEADER)
    bob_member_id = r2.json()["member_id"]
    assert bob_member_id != temp_member_id

    # Now Bob's Linux box observes bob@example.com -> auto-merges into Bob and brings old_day history along!
    p_linux_with_email = make_payload(
        device_id="dev-bob-linux",
        email="bob@example.com",
        display_name="Bob",
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "CLI",
                "input_tokens": 500,
                "output_tokens": 500,
                "cache_read_tokens": 0,
                "total_tokens": 1_000,
                "cache_share": 0.0,
                "responses": 1,
                "tool_calls": 0,
            }
        ],
        hourly_buckets=[],
    )
    r3 = client.post("/api/v1/usage/push", json=p_linux_with_email, headers=AUTH_HEADER)
    assert r3.status_code == 200
    assert r3.json()["member_id"] == bob_member_id

    assert client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200
    overview = client.get("/api/dashboard/overview?range=7d").json()
    # Orphaned fallback member was cleaned up automatically!
    assert overview["fleet"]["member_count"] == 1
    assert overview["fleet"]["device_count"] == 2
    # 10,000 (old_day from linux) + 2,000 (today from mac) + 1,000 (today from linux)
    assert overview["overall"]["total_tokens"] == 13_000


def test_history_preservation_policy_for_older_days_vs_recent_days(client: TestClient):
    today = date_offset(0)
    yesterday = date_offset(-1)
    five_days_ago = date_offset(-5)

    # First push: historical day has 100k tokens, yesterday has 50k, today has 20k.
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

    # Second push: Antigravity pruned local logs on five_days_ago (shrunk to 15k),
    # yesterday was corrected down to 40k, today grew to 30k.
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
    # five_days_ago preserved at 100k, yesterday overwritten to 40k, today overwritten to 30k => 170k!
    assert overview["overall"]["total_tokens"] == 170_000
    assert (
        overview["overall"]["input_tokens"]
        + overview["overall"]["output_tokens"]
        + overview["overall"]["cache_read_tokens"]
        == overview["overall"]["total_tokens"]
    )
    # Prompts: five_days_ago preserved at 9, yesterday 3, today 6 => 18!
    assert overview["overall"]["user_prompts"] == 18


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
