from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from tests.conftest import TZ, date_offset, make_payload


GROUP_AUTH = {"Authorization": "Bearer group-secret-token-789"}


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

    now = datetime.now(TZ)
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
            _bucket(date_offset(-3), "gemini-2.5-pro", "Gemini 2.5 Pro", 500_000),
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
    assert overview["range"]["cycle_source"] == "live_quota"
    assert overview["range"]["chart_unit"] == "hour"
    assert sum(bucket["total_tokens"] for bucket in overview["series"]["buckets"]) == 300_000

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
    now = datetime.now(TZ)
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
    assert overview["overall"]["total_tokens"] == 120_000
    assert overview["range"]["cycle_source"] == "live_quota"
    assert overview["range"]["cycle_start"].startswith(reset.isoformat(timespec="seconds")[:13])
    pool = next(item for item in overview["pools"] if item["id"] == pool_id)
    assert pool["weekly_quota"]["overall_used_fraction"] is None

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


def test_cycle_range_conserves_cross_family_cycles_and_uses_daily_fallback_after_old_hourly(client: TestClient):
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

    now = datetime.now(TZ)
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
        # This hourly row is before the cycle-start hour. The device must fall
        # back to its boundary-day daily total rather than lose the 100k row.
        hourly_buckets=[
            _hourly(
                (gemini_boundary - timedelta(hours=3)).isoformat(timespec="seconds"),
                "gemini-2.5-pro",
                "Gemini 2.5 Pro",
                10_000,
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


def test_cycle_range_conserves_multiple_pools_with_independent_resets(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    first_user_id, first_pool_id = _create_user_pool(client, user_name="First pool owner", email="cycle-pool-a@example.com")
    second_user_id, second_pool_id = _create_user_pool(client, user_name="Second pool owner", email="cycle-pool-b@example.com")
    now = datetime.now(TZ)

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



def test_cycle_summary_returns_fallback_group_without_pools(app):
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
    assert body["pools"] == []
    assert body["fallback_group"]["cycle_total_tokens"] == 83_000
