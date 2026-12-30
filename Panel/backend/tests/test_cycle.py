from __future__ import annotations

from datetime import datetime, timedelta
import json
import sqlite3

import pytest
from pydantic import ValidationError

from fastapi.testclient import TestClient

from app.db import Database, _migrate_v3_to_v4
from app.ingest import ingest_usage_payload
from app.queries import build_device_cycle_summary, build_overview
from app.schemas import RemoteUsagePushPayload, UsageBucketsPayload
from tests.conftest import TZ, make_payload


GROUP_AUTH = {"Authorization": "Bearer group-secret-token-789"}


def _stable_now() -> datetime:
    """Keep cycle fixtures at midday so the suite is independent of midnight and week rollover."""
    return datetime.now(TZ).replace(hour=12, minute=0, second=0, microsecond=0)


def _bucket(day: str, model: str, display_name: str, total: int, source: str = "App") -> dict:
    return {
        "date": day,
        "model": model,
        "display_name": display_name,
        "source": source,
        "input_tokens": total // 2,
        "output_tokens": total // 4,
        "cache_read_tokens": total - total // 2 - total // 4,
        "total_tokens": total,
        "cache_share": 0.33,
        "responses": 1,
        "tool_calls": 1,
    }


def _hourly(bucket_start: str, model: str, display_name: str, total: int, source: str = "App") -> dict:
    row = _bucket(bucket_start[:10], model, display_name, total, source)
    row.pop("date")
    row["bucket_start"] = bucket_start
    return row


def _create_user_pool(client: TestClient, *, user_name: str, email: str) -> tuple[int, int]:
    user_id = client.post("/api/admin/users", json={"name": user_name, "color": "indigo"}).json()["id"]
    pool_id = client.post(
        "/api/admin/pools",
        json={"name": f"{user_name} pool", "plan_type": "ultra"},
    ).json()["id"]
    client.post(
        "/api/admin/accounts",
        json={"email": email, "role": "primary", "pool_id": pool_id, "default_user_id": user_id},
    )
    return user_id, pool_id


def test_cycle_range_conserves_pool_user_totals_and_boundary_precision(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    alice_id = client.post("/api/admin/users", json={"name": "Alice", "color": "indigo"}).json()["id"]
    bob_id = client.post("/api/admin/users", json={"name": "Bob", "color": "emerald"}).json()["id"]
    pool_id = client.post("/api/admin/pools", json={"name": "Cycle pool", "plan_type": "ultra"}).json()["id"]
    client.post("/api/admin/accounts", json={"email": "cycle-a@example.com", "pool_id": pool_id, "default_user_id": alice_id})
    client.post("/api/admin/accounts", json={"email": "cycle-b@example.com", "pool_id": pool_id, "default_user_id": bob_id})

    now = _stable_now()
    boundary = (now - timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    reset = boundary + timedelta(days=7)
    p_alice = make_payload(
        device_id="cycle-alice",
        email="cycle-a@example.com",
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [{
                "bucket_id": "gemini:weekly",
                "label": "Gemini Models",
                "window": "weekly",
                "remaining_fraction": 0.8,
                "reset_time": reset.isoformat(timespec="seconds"),
            }],
        },
        daily_buckets=[
            _bucket((now.date() - timedelta(days=3)).isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 500_000),
            _bucket(boundary.date().isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 100_000),
        ],
        hourly_buckets=[_hourly(boundary.isoformat(timespec="seconds"), "gemini-2.5-pro", "Gemini 2.5 Pro", 100_000)],
    )
    p_bob = make_payload(
        device_id="cycle-bob",
        email="cycle-b@example.com",
        daily_buckets=[_bucket(boundary.date().isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 200_000)],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=p_alice, headers=GROUP_AUTH).status_code == 200
    assert client.post("/api/v1/usage/push", json=p_bob, headers=GROUP_AUTH).status_code == 200
    assert client.patch("/api/admin/devices/cycle-alice", json={"user_id": alice_id}).status_code == 200
    assert client.patch("/api/admin/devices/cycle-bob", json={"user_id": bob_id}).status_code == 200

    overview = client.get("/api/dashboard/overview?range=cycle&source=all").json()
    assert overview["overall"]["total_tokens"] == 300_000
    assert sum(item["usage"]["total_tokens"] for item in overview["users"]) == 300_000
    pool = next(item for item in overview["pools"] if item["id"] == pool_id)
    assert pool["usage"]["total_tokens"] == 300_000
    assert pool["weekly_quota"]["cycle_total_tokens"] == 300_000
    assert pool["weekly_quota"]["cycle_start"] == boundary.isoformat(timespec="seconds")
    assert pool["weekly_quota"]["has_multiple_cycles"] is False
    assert overview["range"]["cycle_source"] == "live_quota"
    assert overview["range"]["has_multiple_cycles"] is False
    assert overview["range"]["chart_unit"] == "hour"
    assert sum(bucket["total_tokens"] for bucket in overview["series"]["buckets"]) == 300_000
    assert overview["range"]["cycle_start"] == boundary.isoformat(timespec="seconds")

    summary = client.get("/api/v1/cycle/summary?device_id=cycle-alice", headers=GROUP_AUTH).json()
    assert summary["pools"][0]["cycle_start"] == boundary.isoformat(timespec="seconds")
    assert summary["pools"][0]["cycle_source"] == "live_quota"

    alice_detail = client.get(f"/api/dashboard/users/{alice_id}?range=cycle").json()
    assert alice_detail["overall"]["total_tokens"] == 100_000
    assert sum(item["usage"]["total_tokens"] for item in alice_detail["pools"]) == 100_000

    pool_detail = client.get(f"/api/dashboard/pools/{pool_id}?range=cycle").json()
    assert pool_detail["overall"]["total_tokens"] == 300_000
    assert sum(bucket["total_tokens"] for bucket in pool_detail["series"]["buckets"]) == 300_000

    personal = client.get(f"/api/dashboard/my?range=cycle&user_id={alice_id}").json()
    assert personal["overall"]["total_tokens"] == 100_000
    assert sum(item["my_usage"]["total_tokens"] for item in personal["subscriptions"]) == 100_000


def test_cycle_range_handles_just_expired_and_calendar_fallback(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    user_id, pool_id = _create_user_pool(client, user_name="Cycle owner", email="cycle-expired@example.com")
    now = _stable_now()
    reset = now - timedelta(days=2)
    payload = make_payload(
        device_id="cycle-expired-device",
        email="cycle-expired@example.com",
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [{
                "bucket_id": "gemini:weekly",
                "label": "Gemini Models",
                "window": "weekly",
                "remaining_fraction": 0.1,
                "reset_time": reset.isoformat(timespec="seconds"),
            }],
        },
        daily_buckets=[_bucket(reset.date().isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 120_000)],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=payload, headers=GROUP_AUTH).status_code == 200
    assert client.patch("/api/admin/devices/cycle-expired-device", json={"user_id": user_id}).status_code == 200

    overview = client.get("/api/dashboard/overview?range=cycle").json()
    assert overview["overall"]["total_tokens"] == 0
    assert overview["range"]["cycle_source"] == "live_quota"
    assert overview["range"]["cycle_start"].startswith(reset.isoformat(timespec="seconds")[:13])
    pool = next(item for item in overview["pools"] if item["id"] == pool_id)
    assert pool["weekly_quota"]["overall_used_fraction"] == 0.0
    assert pool["weekly_quota"]["buckets"][0]["cycle_state"] == "reset_idle"

    # A second pool with no weekly snapshot falls back to Shanghai's current Monday.
    user2_id, pool2_id = _create_user_pool(client, user_name="Calendar owner", email="cycle-calendar@example.com")
    monday = now.date() - timedelta(days=now.weekday())
    calendar_payload = make_payload(
        device_id="cycle-calendar-device",
        email="cycle-calendar@example.com",
        daily_buckets=[_bucket(monday.isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 80_000)],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=calendar_payload, headers=GROUP_AUTH).status_code == 200
    assert client.patch("/api/admin/devices/cycle-calendar-device", json={"user_id": user2_id}).status_code == 200
    overview2 = client.get("/api/dashboard/overview?range=cycle").json()
    calendar_pool = next(item for item in overview2["pools"] if item["id"] == pool2_id)
    assert calendar_pool["weekly_quota"]["cycle_source"] == "calendar_week"
    assert calendar_pool["weekly_quota"]["cycle_start"].startswith(monday.isoformat())
    assert calendar_pool["usage"]["total_tokens"] == 80_000


def test_cycle_boundary_pre_reset_hourly_does_not_leak_daily_usage(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    user_id, pool_id = _create_user_pool(client, user_name="Boundary owner", email="cycle-boundary@example.com")
    now = _stable_now()
    cycle_start = now - timedelta(days=1) + timedelta(hours=3)
    reset = cycle_start + timedelta(days=7)
    boundary_day = cycle_start.date().isoformat()
    payload = make_payload(
        device_id="cycle-boundary-device",
        email="cycle-boundary@example.com",
        now=now,
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [{
                "bucket_id": "gemini:weekly",
                "label": "Gemini Models",
                "window": "weekly",
                "remaining_fraction": 0.8,
                "reset_time": reset.isoformat(timespec="seconds"),
            }],
        },
        daily_buckets=[
            _bucket(boundary_day, "gemini-2.5-pro", "Gemini 2.5 Pro", 100_000),
            _bucket(now.date().isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 50_000),
        ],
        hourly_buckets=[
            _hourly(
                (cycle_start - timedelta(hours=5)).isoformat(timespec="seconds"),
                "gemini-2.5-pro",
                "Gemini 2.5 Pro",
                100_000,
            )
        ],
    )
    assert client.post("/api/v1/usage/push", json=payload, headers=GROUP_AUTH).status_code == 200
    assert client.patch("/api/admin/devices/cycle-boundary-device", json={"user_id": user_id}).status_code == 200

    overview = client.get("/api/dashboard/overview?range=cycle").json()
    assert overview["overall"]["total_tokens"] == 50_000
    pool = next(item for item in overview["pools"] if item["id"] == pool_id)
    assert pool["usage"]["total_tokens"] == 50_000
    assert pool["weekly_quota"]["cycle_total_tokens"] == 50_000


def test_cycle_range_conserves_cross_family_cycles_and_boundary_precision(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    gemini_user_id, pool_id = _create_user_pool(client, user_name="Gemini owner", email="cycle-gemini@example.com")
    claude_user_id = client.post("/api/admin/users", json={"name": "Claude owner", "color": "emerald"}).json()["id"]
    client.post(
        "/api/admin/accounts",
        json={
            "email": "cycle-claude@example.com",
            "role": "family_member",
            "pool_id": pool_id,
            "default_user_id": claude_user_id,
        },
    )

    now = _stable_now()
    gemini_reset = now + timedelta(days=5)
    claude_reset = now + timedelta(days=2)
    gemini_start = gemini_reset - timedelta(days=7)
    claude_start = claude_reset - timedelta(days=7)
    gemini_boundary = gemini_start.replace(minute=0, second=0, microsecond=0)
    claude_boundary = claude_start.replace(minute=0, second=0, microsecond=0)

    gemini_payload = make_payload(
        device_id="cycle-cross-gemini",
        email="cycle-gemini@example.com",
        now=now,
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [{
                "bucket_id": "gemini:weekly",
                "label": "Gemini Models",
                "window": "weekly",
                "remaining_fraction": 0.8,
                "reset_time": gemini_reset.isoformat(timespec="seconds"),
            }],
        },
        daily_buckets=[_bucket(gemini_boundary.date().isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 100_000)],
        hourly_buckets=[
            _hourly(
                gemini_boundary.isoformat(timespec="seconds"),
                "gemini-2.5-pro",
                "Gemini 2.5 Pro",
                100_000,
            )
        ],
    )
    claude_payload = make_payload(
        device_id="cycle-cross-claude",
        email="cycle-claude@example.com",
        now=now,
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [{
                "bucket_id": "claude:weekly",
                "label": "Claude and GPT models",
                "window": "weekly",
                "remaining_fraction": 0.7,
                "reset_time": claude_reset.isoformat(timespec="seconds"),
            }],
        },
        daily_buckets=[_bucket(claude_boundary.date().isoformat(), "claude-3-7-sonnet", "Claude Sonnet", 200_000)],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=gemini_payload, headers=GROUP_AUTH).status_code == 200
    assert client.post("/api/v1/usage/push", json=claude_payload, headers=GROUP_AUTH).status_code == 200
    assert client.patch("/api/admin/devices/cycle-cross-gemini", json={"user_id": gemini_user_id}).status_code == 200
    assert client.patch("/api/admin/devices/cycle-cross-claude", json={"user_id": claude_user_id}).status_code == 200

    overview = client.get("/api/dashboard/overview?range=cycle&source=all").json()
    assert overview["overall"]["total_tokens"] == 300_000
    assert sum(item["usage"]["total_tokens"] for item in overview["users"]) == 300_000
    pool = next(item for item in overview["pools"] if item["id"] == pool_id)
    assert pool["usage"]["total_tokens"] == 300_000
    assert pool["weekly_quota"]["cycle_total_tokens"] == 300_000
    assert pool["weekly_quota"]["has_multiple_cycles"] is True
    assert overview["range"]["has_multiple_cycles"] is True
    assert overview["range"]["chart_unit"] == "day"
    assert sum(bucket["total_tokens"] for bucket in overview["series"]["buckets"]) == 300_000


def test_cycle_other_only_bucket_covers_all_model_families_once(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    user_id, pool_id = _create_user_pool(client, user_name="All models owner", email="cycle-all@example.com")
    now = _stable_now()
    reset = now + timedelta(days=6)
    boundary = (reset - timedelta(days=7)).replace(minute=0, second=0, microsecond=0)
    payload = make_payload(
        device_id="cycle-all-device",
        email="cycle-all@example.com",
        now=now,
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [{
                "bucket_id": "weekly",
                "label": "All Models",
                "window": "weekly",
                "remaining_fraction": 0.75,
                "reset_time": reset.isoformat(timespec="seconds"),
            }],
        },
        daily_buckets=[
            _bucket(boundary.date().isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 100_000),
            _bucket(boundary.date().isoformat(), "claude-3-7-sonnet", "Claude Sonnet", 50_000),
        ],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=payload, headers=GROUP_AUTH).status_code == 200
    assert client.patch("/api/admin/devices/cycle-all-device", json={"user_id": user_id}).status_code == 200

    overview = client.get("/api/dashboard/overview?range=cycle").json()
    assert overview["overall"]["total_tokens"] == 150_000
    assert sum(item["usage"]["total_tokens"] for item in overview["users"]) == 150_000
    pool = next(item for item in overview["pools"] if item["id"] == pool_id)
    assert pool["usage"]["total_tokens"] == 150_000
    assert pool["weekly_quota"]["cycle_total_tokens"] == 150_000
    assert len(pool["weekly_quota"]["buckets"]) == 1
    assert pool["weekly_quota"]["buckets"][0]["family"] == "other"


def test_cycle_weekly_bucket_priority_prefers_active_canonical_bucket(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    user_id, pool_id = _create_user_pool(client, user_name="Priority owner", email="cycle-priority@example.com")
    now = _stable_now()
    old_reset = now - timedelta(days=2)
    active_reset = now + timedelta(days=5)
    active_start = active_reset - timedelta(days=7)
    payload = make_payload(
        device_id="cycle-priority-device",
        email="cycle-priority@example.com",
        now=now,
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [
                {
                    "bucket_id": "gemini:legacy",
                    "label": "Gemini 2.5 Pro",
                    "window": "weekly",
                    "remaining_fraction": 0.1,
                    "reset_time": old_reset.isoformat(timespec="seconds"),
                },
                {
                    "bucket_id": "gemini:weekly",
                    "label": "Gemini Models",
                    "window": "weekly",
                    "remaining_fraction": 0.8,
                    "reset_time": active_reset.isoformat(timespec="seconds"),
                },
            ],
        },
        daily_buckets=[_bucket(active_start.date().isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 90_000)],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=payload, headers=GROUP_AUTH).status_code == 200
    assert client.patch("/api/admin/devices/cycle-priority-device", json={"user_id": user_id}).status_code == 200

    overview = client.get("/api/dashboard/overview?range=cycle").json()
    pool = next(item for item in overview["pools"] if item["id"] == pool_id)
    weekly = pool["weekly_quota"]
    assert [bucket["label"] for bucket in weekly["buckets"]] == ["Gemini Models"]
    assert weekly["cycle_start"] == active_start.isoformat(timespec="seconds")
    assert weekly["has_multiple_cycles"] is False


def test_cycle_hour_series_keeps_later_day_hourly_bucket(app):
    client = TestClient(app)
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    user_id, _ = _create_user_pool(client, user_name="Series owner", email="cycle-series@example.com")
    now = _stable_now()
    cycle_start = now - timedelta(days=1) + timedelta(hours=3)
    reset = cycle_start + timedelta(days=7)
    payload = make_payload(
        device_id="cycle-series-device",
        email="cycle-series@example.com",
        now=now,
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [{
                "bucket_id": "gemini:weekly",
                "label": "Gemini Models",
                "window": "weekly",
                "remaining_fraction": 0.8,
                "reset_time": reset.isoformat(timespec="seconds"),
            }],
        },
        daily_buckets=[_bucket(now.date().isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 50_000)],
        hourly_buckets=[_hourly(now.isoformat(timespec="seconds"), "gemini-2.5-pro", "Gemini 2.5 Pro", 50_000)],
    )
    assert client.post("/api/v1/usage/push", json=payload, headers=GROUP_AUTH).status_code == 200
    assert client.patch("/api/admin/devices/cycle-series-device", json={"user_id": user_id}).status_code == 200

    with app.state.runtime.db.read_connection() as conn:
        overview = build_overview(
            conn,
            range_key="cycle",
            source_filter="all",
            from_date=None,
            to_date=None,
            is_admin=True,
            tz=TZ,
            now=now,
        )

    assert overview["range"]["chart_unit"] == "hour"
    hour_key = now.isoformat(timespec="seconds")
    midnight_key = now.replace(hour=0).isoformat(timespec="seconds")
    buckets = {bucket["key"]: bucket for bucket in overview["series"]["buckets"]}
    assert buckets[hour_key]["total_tokens"] == 50_000
    assert buckets[midnight_key]["total_tokens"] == 0
    assert sum(bucket["total_tokens"] for bucket in overview["series"]["buckets"]) == overview["overall"]["total_tokens"] == 50_000


def test_cycle_range_conserves_multiple_pools_with_independent_resets(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    first_user_id, first_pool_id = _create_user_pool(client, user_name="First pool owner", email="cycle-pool-a@example.com")
    second_user_id, second_pool_id = _create_user_pool(client, user_name="Second pool owner", email="cycle-pool-b@example.com")
    now = _stable_now()

    first_reset = now + timedelta(days=6)
    second_reset = now + timedelta(days=3)
    first_start = (first_reset - timedelta(days=7)).replace(minute=0, second=0, microsecond=0)
    second_start = (second_reset - timedelta(days=7)).replace(minute=0, second=0, microsecond=0)
    first_payload = make_payload(
        device_id="cycle-pool-a-device",
        email="cycle-pool-a@example.com",
        now=now,
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [{
                "bucket_id": "gemini:weekly",
                "label": "Gemini Models",
                "window": "weekly",
                "remaining_fraction": 0.8,
                "reset_time": first_reset.isoformat(timespec="seconds"),
            }],
        },
        daily_buckets=[_bucket(first_start.date().isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 120_000)],
        hourly_buckets=[],
    )
    second_payload = make_payload(
        device_id="cycle-pool-b-device",
        email="cycle-pool-b@example.com",
        now=now,
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [{
                "bucket_id": "gemini:weekly",
                "label": "Gemini Models",
                "window": "weekly",
                "remaining_fraction": 0.7,
                "reset_time": second_reset.isoformat(timespec="seconds"),
            }],
        },
        daily_buckets=[_bucket(second_start.date().isoformat(), "gemini-2.5-pro", "Gemini 2.5 Pro", 180_000)],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=first_payload, headers=GROUP_AUTH).status_code == 200
    assert client.post("/api/v1/usage/push", json=second_payload, headers=GROUP_AUTH).status_code == 200
    assert client.patch("/api/admin/devices/cycle-pool-a-device", json={"user_id": first_user_id}).status_code == 200
    assert client.patch("/api/admin/devices/cycle-pool-b-device", json={"user_id": second_user_id}).status_code == 200

    overview = client.get("/api/dashboard/overview?range=cycle&source=all").json()
    assert overview["overall"]["total_tokens"] == 300_000
    assert sum(item["usage"]["total_tokens"] for item in overview["users"]) == 300_000
    assert sum(item["usage"]["total_tokens"] for item in overview["pools"]) == 300_000
    assert overview["range"]["has_multiple_cycles"] is True
    assert overview["range"]["chart_unit"] == "day"
    assert sum(bucket["total_tokens"] for bucket in overview["series"]["buckets"]) == 300_000
    by_pool = {item["id"]: item for item in overview["pools"]}
    assert by_pool[first_pool_id]["weekly_quota"]["cycle_total_tokens"] == 120_000
    assert by_pool[second_pool_id]["weekly_quota"]["cycle_total_tokens"] == 180_000


def test_cycle_summary_auth_isolation_and_fallback_group(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    alice_id, pool_id = _create_user_pool(client, user_name="Summary Alice", email="summary-a@example.com")
    bob_id, other_pool_id = _create_user_pool(client, user_name="Summary Bob", email="summary-b@example.com")
    assert pool_id != other_pool_id
    carol_id = client.post("/api/admin/users", json={"name": "Summary Carol", "color": "amber"}).json()["id"]
    assert client.post(
        "/api/admin/accounts",
        json={"email": "summary-c@example.com", "pool_id": pool_id, "default_user_id": carol_id},
    ).status_code == 200

    assert client.post(
        "/api/v1/usage/push",
        json=make_payload(device_id="summary-alice-device", email="summary-a@example.com"),
        headers=GROUP_AUTH,
    ).status_code == 200
    assert client.post(
        "/api/v1/usage/push",
        json=make_payload(device_id="summary-bob-device", email="summary-b@example.com"),
        headers=GROUP_AUTH,
    ).status_code == 200
    assert client.patch("/api/admin/devices/summary-alice-device", json={"user_id": alice_id}).status_code == 200
    assert client.patch("/api/admin/devices/summary-bob-device", json={"user_id": bob_id}).status_code == 200
    token = client.post("/api/admin/tokens", json={"name": "Summary Alice", "bound_user_id": alice_id}).json()["token"]
    personal = {"Authorization": f"Bearer {token}"}

    assert client.get("/api/v1/cycle/summary", headers=personal).status_code == 400
    assert client.get("/api/v1/cycle/summary?device_id=missing", headers=personal).status_code == 403
    assert client.get("/api/v1/cycle/summary?device_id=summary-bob-device", headers=personal).status_code == 403
    personal_summary = client.get("/api/v1/cycle/summary?device_id=summary-alice-device", headers=personal)
    assert personal_summary.status_code == 200
    personal_body = personal_summary.json()
    assert [item["pool_id"] for item in personal_body["pools"]] == [pool_id]
    assert "summary-b@example.com" not in personal_summary.text
    assert personal_body["default_pool_id"] == pool_id
    participants = personal_body["pools"][0]["participants"]
    carol = next(item for item in participants if item["user_id"] == carol_id)
    assert carol["cycle_tokens"] == 0
    assert carol["share_of_used"] == 0

    assert client.get("/api/v1/cycle/summary?device_id=missing", headers=GROUP_AUTH).status_code == 404
    assert client.get("/api/v1/cycle/summary?device_id=summary-alice-device").status_code == 401
    group_summary = client.get("/api/v1/cycle/summary?device_id=summary-alice-device", headers=GROUP_AUTH)
    assert group_summary.status_code == 200
    assert {item["pool_id"] for item in group_summary.json()["pools"]} == {pool_id, other_pool_id}



def test_cycle_summary_group_token_lists_visible_pools_for_unpooled_device(app):
    client = TestClient(app)
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    assert client.post("/api/admin/pools", json={"name": "Unrelated pool", "plan_type": "ultra"}).status_code == 200
    assert client.post(
        "/api/v1/usage/push",
        json=make_payload(device_id="summary-fallback-device", email="fallback@example.com"),
        headers=GROUP_AUTH,
    ).status_code == 200
    fallback = client.get("/api/v1/cycle/summary?device_id=summary-fallback-device", headers=GROUP_AUTH)
    assert fallback.status_code == 200
    body = fallback.json()
    assert len(body["pools"]) == 1
    assert body["default_pool_id"] is None
    assert body["fallback_group"] is None


def test_cycle_summary_fallback_group_includes_unassigned_usage(app):
    client = TestClient(app)
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    alice_id = client.post("/api/admin/users", json={"name": "Fallback Alice", "color": "indigo"}).json()["id"]
    assert client.post(
        "/api/v1/usage/push",
        json=make_payload(device_id="fallback-assigned-device", email="fallback-assigned@example.com"),
        headers=GROUP_AUTH,
    ).status_code == 200
    assert client.post(
        "/api/v1/usage/push",
        json=make_payload(device_id="fallback-unassigned-device", email="fallback-unassigned@example.com"),
        headers=GROUP_AUTH,
    ).status_code == 200
    assert client.patch("/api/admin/devices/fallback-assigned-device", json={"user_id": alice_id}).status_code == 200

    response = client.get("/api/v1/cycle/summary?device_id=fallback-assigned-device", headers=GROUP_AUTH)
    assert response.status_code == 200
    fallback = response.json()["fallback_group"]
    assert fallback["cycle_total_tokens"] == 166_000
    assert fallback["participant_count"] == 2
    assert sum(item["cycle_tokens"] for item in fallback["participants"]) == 166_000
    assert sum(item["share_of_used"] for item in fallback["participants"]) == 1.0
    unassigned = next(item for item in fallback["participants"] if item["user_id"] is None)
    assert unassigned["user_name"] == "待分配设备"
    assert unassigned["user_color"] == "slate"


def _weekly(family, remaining, reset=None):
    return {
        "bucket_id": f"{family}:weekly",
        "label": "Gemini Models" if family == "gemini" else "Claude and GPT models",
        "window": "weekly",
        "remaining_fraction": remaining,
        "reset_time": reset.isoformat(timespec="seconds") if reset else None,
    }


def _snapshot(observed, *buckets):
    return {"observed_at": observed.isoformat(timespec="seconds"), "source": "quota_summary", "buckets": list(buckets)}


def test_cycle_reset_idle_conserves_all_views_without_halving_share(client):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).is_success
    uid, pid = _create_user_pool(client, user_name="Alpha", email="alpha@example.com")
    now = datetime.now(TZ).replace(microsecond=0)
    hour = now.replace(minute=0, second=0).isoformat()
    payload = make_payload(
        device_id="alpha-mac", email="alpha@example.com", now=now,
        quota=_snapshot(now, _weekly("gemini", 0.9475, now + timedelta(days=6)), _weekly("claude_gpt", 1)),
        daily_buckets=[
            _bucket(hour[:10], "gemini-pro", "Gemini", 105_000),
            _bucket(hour[:10], "claude-sonnet", "Claude", 900_000),
        ],
        hourly_buckets=[
            _hourly(hour, "gemini-pro", "Gemini", 105_000),
            _hourly(hour, "claude-sonnet", "Claude", 900_000),
        ],
    )
    assert client.post("/api/v1/usage/push", json=payload, headers=GROUP_AUTH).is_success
    overview, user, pool, viewer = [
        client.get(f"/api/dashboard/{path}", params={"range": "cycle", "user_id": uid}).json()
        for path in ("overview", f"users/{uid}", f"pools/{pid}", "my")
    ]
    summary = client.get("/api/v1/cycle/summary?device_id=alpha-mac", headers=GROUP_AUTH).json()
    for view in (overview, user, pool, viewer):
        assert view["overall"]["total_tokens"] == sum(b["total_tokens"] for b in view["series"]["buckets"]) == 105_000
    assert overview["users"][0]["usage"]["total_tokens"] == overview["pools"][0]["usage"]["total_tokens"] == 105_000
    assert viewer["subscriptions"][0]["my_usage"]["total_tokens"] == 105_000
    for weekly in (overview["pools"][0]["weekly_quota"], pool["pool"]["weekly_quota"],
                   viewer["subscriptions"][0]["weekly_quota"], summary["pools"][0]):
        gem, claude = weekly["buckets"]
        assert gem["cycle_state"] == "active" and gem["used_fraction"] == 0.0525
        assert claude["cycle_state"] == "reset_idle"
        assert claude["cycle_tokens"] == claude["cycle_api_cost_usd"] == 0
        assert weekly["cycle_total_tokens"] == gem["cycle_tokens"] == 105_000
        assert weekly["overall_used_fraction"] is weekly["overall_remaining_fraction"] is None
        assert weekly["estimated_full_week_tokens"] == 2_000_000 and weekly["is_partial_estimate"]
        person, = weekly["participants"]
        assert person["share_of_weekly_quota"] is None
        assert person["by_family"]["gemini"]["share_of_quota"] == 0.0525
        assert person["cycle_tokens"] == 105_000
        assert person["cycle_api_cost_usd"] == weekly["cycle_api_cost_usd"] == gem["cycle_api_cost_usd"]
    for badge in (overview["users"][0]["pools"][0], user["pools"][0]):
        assert badge["weekly_quota_share"] is badge["pool_weekly_used_fraction"] is badge["pool_weekly_remaining_fraction"] is None
        assert badge["weekly_by_family"][0]["user_share_of_quota"] == 0.0525
        assert badge["weekly_by_family"][1]["user_tokens"] == 0
    for private in ("alpha@example.com", "account_id", "observed_device_id", "hostname", "last_quota_json"):
        assert private not in str(summary)


def _push_at(db, at, *buckets, email="clock@example.com", device="clock", hours=(), daily=(), **extra):
    data = make_payload(
        device_id=device, email=email, now=at, quota=_snapshot(at, *buckets) if buckets else None,
        daily_buckets=list(daily), hourly_buckets=[
            _hourly(hour.isoformat(), "gemini-pro", "Gemini", count) for hour, count in hours
        ], daily_prompts=[], hourly_prompts=[], **extra,
    )
    payload = RemoteUsagePushPayload.model_validate(data)
    with db.write_connection() as conn:
        return ingest_usage_payload(conn, payload=payload, tz=TZ, now=at)


def _pool_at(db, at, device="clock"):
    with db.read_connection() as conn:
        summary = build_device_cycle_summary(conn, device_id=device, bound_user_id=None, tz=TZ, now=at)
        return summary["pools"][0]


def _overview_at(db, at):
    with db.read_connection() as conn:
        return build_overview(
            conn, range_key="cycle", source_filter="all", from_date=None, to_date=None, is_admin=True, tz=TZ, now=at,
        )


def _clock_pool(client):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).is_success
    return _create_user_pool(client, user_name="Clock", email="clock@example.com")


def test_cycle_idle_activation_exhaustion_projection_and_frozen_statement(app, client):
    db = app.state.runtime.db
    _clock_pool(client)
    start = _stable_now() - timedelta(days=9)
    reset = start + timedelta(days=7)
    _push_at(db, start, _weekly("gemini", 0.9999))
    _push_at(db, start + timedelta(hours=1), _weekly("gemini", 1))
    idle = _pool_at(db, start + timedelta(hours=1))
    assert idle["cycle_start"] == start.isoformat()
    assert idle["buckets"][0]["cycle_state"] == "reset_idle" and idle["cycle_total_tokens"] == 0

    at = start + timedelta(hours=2)
    _push_at(db, at, _weekly("gemini", 0.98, reset - timedelta(hours=1)), hours=[(at, 20_000)])
    active = _pool_at(db, at)
    assert active["cycle_start"] == start.isoformat()  # clamp to idle start
    assert active["estimated_full_week_tokens"] == 1_000_000 and active["low_confidence"]
    reset -= timedelta(hours=1)
    _push_at(db, at + timedelta(minutes=5), _weekly("gemini", 1))
    assert _pool_at(db, at + timedelta(minutes=5))["buckets"][0]["cycle_state"] == "active"

    exhausted_at = start + timedelta(days=3, minutes=30)
    _push_at(db, exhausted_at, _weekly("gemini", 0, reset + timedelta(minutes=10)),
             hours=[(exhausted_at, 80_000)])
    later = exhausted_at + timedelta(hours=2)
    overage = _bucket(later.date().isoformat(), "gemini-pro", "Gemini", 580_000)
    _push_at(db, later, _weekly("gemini", 0.2, reset), hours=[(later, 500_000)], daily=[overage])
    db.init()
    pool = _pool_at(db, later)
    b = pool["buckets"][0]
    assert b["is_exhausted"] and b["cycle_state"] == "exhausted"
    assert b["exhausted_at"] == exhausted_at.isoformat()
    assert b["estimated_full_week_tokens"] == b["cycle_tokens"] == pool["cycle_total_tokens"] == 100_000
    assert b["estimated_full_week_api_cost_usd"] == b["cycle_api_cost_usd"] == pool["cycle_api_cost_usd"] > 0
    assert pool["overall_used_fraction"] == 1 and pool["participants"][0]["share_of_weekly_quota"] == 1
    overview = _overview_at(db, later)
    assert overview["overall"]["total_tokens"] == sum(r["total_tokens"] for r in overview["series"]["buckets"]) == 100_000

    projection = _pool_at(db, reset)["buckets"][0]
    assert projection["cycle_state"] == "reset_idle" and not projection["is_exhausted"]
    assert projection["cycle_start"] == reset.isoformat() and projection["cycle_reset_at"] is None
    assert projection["used_fraction"] == projection["cycle_tokens"] == projection["cycle_api_cost_usd"] == 0
    assert projection["remaining_fraction"] == 1 and projection["exhausted_at"] is None
    previous = projection["previous_cycle"]
    assert previous == {
        "cycle_start": start.isoformat(), "cycle_end": reset.isoformat(), "cycle_tokens": 100_000,
        "cycle_api_cost_usd": b["cycle_api_cost_usd"], "used_fraction": 1.0, "exhausted_at": exhausted_at.isoformat(),
    }
    with db.read_connection() as conn:
        row = conn.execute("SELECT * FROM quota_cycles").fetchone()
        assert row["status"] == "exhausted" and row["min_remaining_fraction"] == 0
        assert row["last_remaining_fraction"] == 0.2 and row["closed_at"] is None
    _push_at(db, reset + timedelta(minutes=1), _weekly("gemini", 1, reset))
    _push_at(db, reset + timedelta(minutes=5), _weekly("gemini", 1))
    with db.read_connection() as conn:
        closed, idle = conn.execute("SELECT * FROM quota_cycles ORDER BY id").fetchall()
        assert closed["status"] == "closed" and closed["closed_at"] == (reset + timedelta(minutes=1)).isoformat()
        assert closed["final_tokens"] == 100_000 and closed["final_api_cost_usd"] == b["cycle_api_cost_usd"]
        assert idle["status"] == "reset_idle" and idle["cycle_start"] == reset.isoformat()
    # Late backfill cannot rewrite the sealed statement, even after another activation.
    next_at = reset + timedelta(hours=1)
    _push_at(db, next_at, _weekly("gemini", 0.9, reset + timedelta(days=7)),
             hours=[(at, 700_000), (next_at, 10_000)])
    next_bucket = _pool_at(db, next_at)["buckets"][0]
    assert next_bucket["previous_cycle"] == previous and next_bucket["cycle_tokens"] == 10_000


def test_active_cycle_keeps_estimates_after_expired_snapshot(app, client):
    db = app.state.runtime.db
    _clock_pool(client)
    at = _stable_now()
    reset = at + timedelta(days=6)
    _push_at(db, at, _weekly("gemini", 0.8, reset), hours=[(at, 50_000)])
    active = _pool_at(db, at)["buckets"][0]
    assert active["estimated_full_week_tokens"] == 250_000
    assert active["estimated_full_week_api_cost_usd"] > 0

    later = at + timedelta(minutes=5)
    expired = _weekly("gemini", 0, reset - timedelta(days=7))
    _push_at(db, later, expired)
    with db.read_connection() as conn:
        raw = conn.execute("SELECT last_quota_json FROM accounts WHERE email = 'clock@example.com'").fetchone()[0]
        assert json.loads(raw)["buckets"][0]["reset_time"] == expired["reset_time"]
    bucket = _pool_at(db, later)["buckets"][0]
    assert bucket["cycle_state"] == "active" and bucket["cycle_reset_at"] == reset.isoformat()
    assert not bucket["is_expired"]
    assert bucket["estimated_full_week_tokens"] == active["estimated_full_week_tokens"]
    assert bucket["estimated_full_week_api_cost_usd"] == active["estimated_full_week_api_cost_usd"]


def test_cycle_new_reset_seals_backfill_and_rejects_late_family_account(app, client):
    db = app.state.runtime.db
    _, pid = _clock_pool(client)
    assert client.post("/api/admin/accounts", json={"email": "late@example.com", "pool_id": pid}).is_success
    at = _stable_now() - timedelta(days=4)
    reset = at + timedelta(hours=3)
    _push_at(db, at, _weekly("gemini", 0.4, reset), hours=[(at, 50_000)])
    now = reset + timedelta(hours=1)
    new_reset = reset + timedelta(days=7)
    _push_at(db, now, _weekly("gemini", 0.8, new_reset),
             hours=[(at, 90_000), (reset, 12_000)], event_id="roll")
    duplicate = _push_at(db, now, _weekly("gemini", 0.1, new_reset), event_id="roll")
    assert duplicate.duplicate
    _push_at(db, now + timedelta(minutes=1), _weekly("gemini", 0, reset),
             email="late@example.com", device="late")
    _push_at(db, now + timedelta(minutes=2), _weekly("gemini", 0, new_reset - timedelta(minutes=11)),
             email="late@example.com", device="late")
    _push_at(db, now - timedelta(minutes=1), _weekly("gemini", 0.1, new_reset),
             email="late@example.com", device="another")
    pool = _pool_at(db, now + timedelta(hours=1))
    assert pool["cycle_total_tokens"] == 12_000 and pool["overall_remaining_fraction"] == 0.8
    b = pool["buckets"][0]
    assert b["previous_cycle"]["cycle_tokens"] == 90_000
    assert b["cycle_state"] == "active" and b["cycle_reset_at"] == new_reset.isoformat()
    with db.read_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM quota_cycles WHERE status='closed'").fetchone()[0] == 1


def test_cycle_unpooled_independence_pool_binding_moves_and_bulk_detach(app, client):
    db = app.state.runtime.db
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).is_success
    now = datetime.now(TZ).replace(microsecond=0)
    _push_at(db, now, _weekly("gemini", 1), hours=[(now, 300_000)])
    _push_at(db, now, _weekly("gemini", 0.6, now + timedelta(days=6)), email="b@example.com",
             device="dev-b", hours=[(now, 80_000)])
    assert _overview_at(db, now)["overall"]["total_tokens"] == 80_000

    def open_clocks():
        with db.read_connection() as conn:
            return dict(conn.execute("SELECT scope_key, status FROM quota_cycles WHERE status!='closed'").fetchall())

    with db.read_connection() as conn:
        a, b = [r["id"] for r in conn.execute("SELECT id FROM accounts ORDER BY id")]
    assert open_clocks() == {f"account:{a}": "reset_idle", f"account:{b}": "active"}
    pid = client.post("/api/admin/pools", json={"name": "Move", "primary_account_id": b}).json()["id"]
    assert open_clocks() == {f"account:{a}": "reset_idle", f"pool:{pid}": "active"}
    assert client.patch(f"/api/admin/accounts/{a}", json={"pool_id": pid}).is_success
    assert open_clocks() == {f"pool:{pid}": "active"}
    assert client.patch(f"/api/admin/accounts/{b}", json={"clear_pool": True}).is_success
    assert open_clocks() == {f"pool:{pid}": "reset_idle", f"account:{b}": "active"}
    assert client.patch(f"/api/admin/pools/{pid}", json={"primary_account_id": b}).is_success
    assert open_clocks() == {f"pool:{pid}": "active"}
    assert client.delete(f"/api/admin/pools/{pid}").json()["detached_accounts"] == 2
    assert open_clocks() == {f"account:{a}": "reset_idle", f"account:{b}": "active"}
    assert _overview_at(db, now)["overall"]["total_tokens"] == 80_000


def test_cycle_v3_bootstrap_atomic_retry_and_unique_open(app_settings, monkeypatch):
    from app import ingest

    db = Database(app_settings)
    db.init()
    now = datetime.now(TZ).replace(microsecond=0)
    future = now + timedelta(days=5)
    past = now - timedelta(hours=2)
    samples = [
        (1, _snapshot(now - timedelta(hours=1), _weekly("gemini", 0.8, future))),
        (1, _snapshot(now, _weekly("gemini", 0.5, future), _weekly("claude_gpt", 0, future))),
        (1, _snapshot(now, _weekly("gemini", 0.1, future - timedelta(days=1)))),
        (None, _snapshot(now, _weekly("gemini", 0.9999))),
        (None, _snapshot(now - timedelta(days=1), _weekly("gemini", 0.2, past))),
        (None, _snapshot(now, _weekly("gemini", 0, future))),
        (None, _snapshot(now, _weekly("gemini", 0.1, now - timedelta(days=8)))),
        (None, None),
    ]
    with db.write_connection() as conn:
        conn.execute("DROP TABLE quota_cycles")
        conn.execute("PRAGMA user_version = 3")
        conn.execute("INSERT INTO subscription_pools (name,created_at,updated_at) VALUES ('A',?,?)",
                     (now.isoformat(), now.isoformat()))
        for i, (pid, snap) in enumerate(samples, 1):
            obs = snap["observed_at"] if snap else now.isoformat()
            conn.execute(
                "INSERT INTO accounts (email, pool_id, last_quota_json, quota_observed_at, quota_observed_device_id, "
                "first_seen_at, last_seen_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (f"user{i}@example.com", pid, json.dumps(snap) if snap else "{bad", obs, f"d{i}", obs, obs, obs, obs),
            )
        before = conn.execute("SELECT * FROM accounts ORDER BY id").fetchall()
    # A failure after inserting all bootstrap rows must roll back the DDL and version as well.
    original = ingest.refresh_quota_cycles

    def fail_after_seed(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("simulated bootstrap failure")

    with monkeypatch.context() as patch:
        patch.setattr(ingest, "refresh_quota_cycles", fail_after_seed)
        with pytest.raises(RuntimeError, match="simulated bootstrap failure"):
            db.init()
    with db.read_connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
        assert conn.execute("SELECT name FROM sqlite_master WHERE name='quota_cycles'").fetchone() is None
    db.init()
    db.init()
    with db.read_connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
        assert conn.execute("SELECT * FROM accounts ORDER BY id").fetchall() == before
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        rows = conn.execute("SELECT * FROM quota_cycles ORDER BY id").fetchall()
        assert len(rows) == 5
        clocks = {(r["scope_key"], r["model_family"]): r for r in rows}
        gem = clocks["pool:1", "gemini"]
        assert gem["status"] == "active" and gem["last_remaining_fraction"] == 0.5
        assert gem["pool_id"] == 1 and gem["account_id"] is None and gem["observed_device_id"] == "d2"
        assert clocks["pool:1", "claude_gpt"]["status"] == "exhausted"
        assert clocks["account:4", "gemini"]["status"] == "reset_idle"
        assert clocks["account:5", "gemini"]["cycle_start"] == past.isoformat()
        assert clocks["account:6", "gemini"]["exhausted_at"] == now.isoformat()
    with sqlite3.connect(app_settings.db_path) as conn:
        conn.row_factory = sqlite3.Row
        _migrate_v3_to_v4(conn)
        assert conn.execute("SELECT * FROM quota_cycles ORDER BY id").fetchall() == rows
        fields = ",".join(k for k in gem.keys() if k != "id")
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            conn.execute(f"INSERT INTO quota_cycles ({fields}) SELECT {fields} FROM quota_cycles WHERE id=?", (gem["id"],))


def test_cycle_192h_peak_preserves_atomic_usage_and_prompt_ledgers(app):
    db = app.state.runtime.db
    now = _stable_now()
    old = (now - timedelta(hours=191)).isoformat()
    yesterday = (now - timedelta(days=1)).isoformat()

    def send(at, count, prompts):
        buckets = [_hourly(hour, "gemini-pro", "Gemini", count) for hour in (old, yesterday)]
        if count == 80:
            buckets[0].update(input_tokens=80, output_tokens=0, cache_read_tokens=0, responses=50)
        data = make_payload(
            now=at, hourly_buckets=buckets, daily_buckets=[], daily_prompts=[],
            hourly_prompts=[{"bucket_start": hour, "source": "App", "user_prompts": prompts}
                            for hour in (old, yesterday)],
        )
        data["usage"]["buckets"]["hourly_window_hours"] = 192
        with db.write_connection() as conn:
            return ingest_usage_payload(conn, payload=RemoteUsagePushPayload.model_validate(data), tz=TZ, now=at)

    send(now, 100, 10)
    assert send(now + timedelta(minutes=1), 80, 8).hourly_upserted == 1
    with db.read_connection() as conn:
        for prefix in ("", "account_"):
            rows = conn.execute(
                f"SELECT input_tokens,output_tokens,cache_read_tokens,total_tokens,responses FROM {prefix}usage_hourly "
                "ORDER BY bucket_start"
            ).fetchall()
            assert [tuple(r) for r in rows] == [(50, 25, 25, 100, 1), (40, 20, 20, 80, 1)]
            assert [r[0] for r in conn.execute(
                f"SELECT user_prompts FROM {prefix}prompts_hourly ORDER BY bucket_start"
            )] == [10, 8]
    assert send(now + timedelta(minutes=2), 120, 12).hourly_upserted == 2
    with db.read_connection() as conn:
        assert conn.execute("SELECT SUM(total_tokens) FROM account_usage_hourly").fetchone()[0] == 240
        assert conn.execute("SELECT SUM(user_prompts) FROM account_prompts_hourly").fetchone()[0] == 24


@pytest.mark.parametrize("field", ["hourly", "hourly_prompts"])
def test_cycle_hourly_payload_limit(field):
    buckets = make_payload()["usage"]["buckets"]
    buckets[field] *= 4000
    assert len(getattr(UsageBucketsPayload.model_validate(buckets), field)) == 4000
    buckets[field].append(buckets[field][0])
    with pytest.raises(ValidationError):
        UsageBucketsPayload.model_validate(buckets)


def test_cycle_partial_hourly_day_and_concurrent_rollover_share_one_snapshot(app, client):
    db = app.state.runtime.db
    _clock_pool(client)
    at = _stable_now() - timedelta(days=2)
    reset = at + timedelta(days=6)
    partial = _bucket(at.date().isoformat(), "gemini-pro", "Gemini", 120_000)
    _push_at(db, at, _weekly("gemini", 0.8, reset), daily=[partial], hours=[(at, 20_000)])
    next_at = at + timedelta(hours=1)
    with db.read_connection() as conn:
        assert conn.execute("SELECT status FROM quota_cycles").fetchone()[0] == "active"
        # A WAL writer commits while this response is being assembled.
        _push_at(db, next_at, _weekly("gemini", 0.6, reset), hours=[(next_at, 200_000)])
        during = build_overview(
            conn, range_key="cycle", source_filter="all", from_date=None, to_date=None,
            is_admin=True, tz=TZ, now=next_at,
        )
    for view, count, remaining in ((during, 120_000, 0.8), (_overview_at(db, next_at), 220_000, 0.6)):
        weekly = view["pools"][0]["weekly_quota"]
        assert view["range"]["chart_unit"] == "hour"
        assert view["overall"]["total_tokens"] == weekly["cycle_total_tokens"] == count
        assert sum(r["total_tokens"] for r in view["series"]["buckets"]) == count
        assert weekly["overall_remaining_fraction"] == remaining


def test_cycle_stale_backfill_only_raises_historical_hours(app):
    db = app.state.runtime.db
    at = _stable_now() - timedelta(days=1)
    old = at - timedelta(days=6)
    _push_at(db, at, _weekly("gemini", 0.5, at + timedelta(hours=1)),
             hours=[(old, 20_000), (at, 100_000)])
    stale = _push_at(db, at - timedelta(minutes=1), _weekly("gemini", 0, at + timedelta(days=3)),
                     hours=[(old, 30_000), (at, 10_000)])
    assert stale.stale and stale.hourly_upserted == 1
    with db.read_connection() as conn:
        assert conn.execute("SELECT last_remaining_fraction FROM quota_cycles").fetchone()[0] == 0.5
        for table in ("usage_hourly", "account_usage_hourly"):
            assert [r[0] for r in conn.execute(
                f"SELECT total_tokens FROM {table} ORDER BY bucket_start"
            )] == [30_000, 100_000]


def test_cycle_single_idle_without_prior_clock_and_calendar_reading(app, client):
    db = app.state.runtime.db
    _clock_pool(client)
    at = _stable_now() - timedelta(days=1)
    _push_at(db, at, _weekly("gemini", 1, at - timedelta(hours=2)), hours=[(at, 100_000)])
    pool = _pool_at(db, at)
    assert pool["cycle_start"] == at.isoformat() and pool["cycle_total_tokens"] == 0
    assert pool["overall_remaining_fraction"] == 1 and pool["overall_used_fraction"] == 0
    assert pool["participants"][0]["share_of_weekly_quota"] == 0
    _push_at(db, at + timedelta(minutes=5), _weekly("claude_gpt", 0.6))
    partial = _pool_at(db, at + timedelta(minutes=5))
    assert [b["cycle_state"] for b in partial["buckets"]] == ["reset_idle", "calendar_week"]
    assert partial["buckets"][1]["cycle_source"] == "calendar_week"
    assert partial["cycle_total_tokens"] == 0


def test_cycle_long_offline_idle_scope_bounds_chart_and_ignores_cached_quota(app):
    db = app.state.runtime.db
    now = _stable_now()
    old = now - timedelta(days=900)
    _push_at(db, old, _weekly("gemini", 1))
    _push_at(db, now, _weekly("gemini", 0.1, now + timedelta(days=2)),
             account_source="cached", hours=[(now, 20_000)])
    view = _overview_at(db, now)
    assert view["range"]["cycle_start"] == old.isoformat()
    assert len(view["series"]["buckets"]) <= 400
    assert view["overall"]["total_tokens"] == 0
