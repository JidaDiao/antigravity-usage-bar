from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import pytest

from tests.conftest import date_offset, make_payload


TZ = ZoneInfo("Asia/Shanghai")
AUTH_HEADER = {"Authorization": "Bearer group-secret-token-789"}


def _seed_decoupled_carpool(client: TestClient) -> dict[str, int]:
    """
    Sets up a realistic multi-device, multi-account, multi-pool carpool:
      - Users: Alice, Bob
      - Pools:
          Pool 1 ("Ultra 1号车", $250/mo): primary owner1@gmail.com + sub1@gmail.com
          Pool 2 ("Ultra 2号车", $250/mo): primary owner2@gmail.com
      - Devices:
          dev-a-mac (Alice)   -> owner1@gmail.com (Pool 1): 200k today (App, Claude) + 100k today (CLI, Gemini) = 300k
          dev-a-linux (Alice) -> owner2@gmail.com (Pool 2): 100k today (CLI, GPT)
          dev-b-mac (Bob)     -> sub1@gmail.com   (Pool 1): 600k today (App, Gemini)
      Total = 1,000,000 tokens:
          By User: Bob 600k, Alice 400k (sum = 1,000k)
          By Pool: Pool 1 = 900k (owner1 300k + sub1 600k; Alice 300k = 1/3, Bob 600k = 2/3), Pool 2 = 100k (Alice 100%)
    """
    now = datetime.now(TZ)
    today = now.date().isoformat()
    hour_iso = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200

    alice_id = client.post("/api/admin/users", json={"name": "Alice", "color": "indigo"}).json()["id"]
    bob_id = client.post("/api/admin/users", json={"name": "Bob", "color": "emerald"}).json()["id"]

    pool1_id = client.post(
        "/api/admin/pools",
        json={
            "name": "Ultra 1号车",
            "plan_type": "ultra",
            "color": "indigo",
            "monthly_cost": 250.0,
            "cost_currency": "USD",
            "cost_split_mode": "total_tokens",
            "window_5h_token_limit": 800_000,
            "weekly_token_limit": 2_000_000,
        },
    ).json()["id"]
    pool2_id = client.post(
        "/api/admin/pools",
        json={
            "name": "Ultra 2号车",
            "plan_type": "ultra",
            "color": "coral",
            "monthly_cost": 250.0,
            "cost_currency": "USD",
            "cost_split_mode": "total_tokens",
        },
    ).json()["id"]

    acc_o1 = client.post(
        "/api/admin/accounts",
        json={"email": "owner1@gmail.com", "label": "一号主号", "role": "primary", "pool_id": pool1_id},
    ).json()["id"]
    acc_s1 = client.post(
        "/api/admin/accounts",
        json={"email": "sub1@gmail.com", "label": "一号子号B", "role": "family_member", "pool_id": pool1_id},
    ).json()["id"]
    acc_o2 = client.post(
        "/api/admin/accounts",
        json={"email": "owner2@gmail.com", "label": "二号主号", "role": "primary", "pool_id": pool2_id},
    ).json()["id"]

    # Push devices with live quota on sub1
    p_a1 = make_payload(
        device_id="dev-a-mac",
        email="owner1@gmail.com",
        display_name="Alice",
        tier_name="Google AI Ultra",
        daily_buckets=[
            {
                "date": today,
                "model": "claude-opus-4-5-thinking",
                "display_name": "Claude Opus 4.5 (thinking)",
                "source": "App",
                "input_tokens": 100_000,
                "output_tokens": 50_000,
                "cache_read_tokens": 50_000,
                "total_tokens": 200_000,
                "cache_share": 0.3333,
                "responses": 20,
                "tool_calls": 40,
            },
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "CLI",
                "input_tokens": 20_000,
                "output_tokens": 10_000,
                "cache_read_tokens": 70_000,
                "total_tokens": 100_000,
                "cache_share": 0.7778,
                "responses": 10,
                "tool_calls": 15,
            },
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": "claude-opus-4-5-thinking",
                "display_name": "Claude Opus 4.5 (thinking)",
                "source": "App",
                "input_tokens": 100_000,
                "output_tokens": 50_000,
                "cache_read_tokens": 50_000,
                "total_tokens": 200_000,
                "cache_share": 0.3333,
                "responses": 20,
                "tool_calls": 40,
            },
            {
                "bucket_start": hour_iso,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "CLI",
                "input_tokens": 20_000,
                "output_tokens": 10_000,
                "cache_read_tokens": 70_000,
                "total_tokens": 100_000,
                "cache_share": 0.7778,
                "responses": 10,
                "tool_calls": 15,
            },
        ],
        daily_prompts=[
            {"date": today, "source": "App", "user_prompts": 8},
            {"date": today, "source": "CLI", "user_prompts": 4},
        ],
        hourly_prompts=[
            {"bucket_start": hour_iso, "source": "App", "user_prompts": 8},
            {"bucket_start": hour_iso, "source": "CLI", "user_prompts": 4},
        ],
    )
    p_a2 = make_payload(
        device_id="dev-a-linux",
        platform="linux",
        client_kind="linux-cli",
        hostname="gpu-alice",
        email="owner2@gmail.com",
        display_name="Alice",
        daily_buckets=[
            {
                "date": today,
                "model": "gpt-5-codex",
                "display_name": "GPT 5 Codex",
                "source": "CLI",
                "input_tokens": 10_000,
                "output_tokens": 5_000,
                "cache_read_tokens": 85_000,
                "total_tokens": 100_000,
                "cache_share": 0.8947,
                "responses": 5,
                "tool_calls": 10,
            }
        ],
        hourly_buckets=[
            {
                "bucket_start": hour_iso,
                "model": "gpt-5-codex",
                "display_name": "GPT 5 Codex",
                "source": "CLI",
                "input_tokens": 10_000,
                "output_tokens": 5_000,
                "cache_read_tokens": 85_000,
                "total_tokens": 100_000,
                "cache_share": 0.8947,
                "responses": 5,
                "tool_calls": 10,
            }
        ],
        daily_prompts=[{"date": today, "source": "CLI", "user_prompts": 2}],
        hourly_prompts=[{"bucket_start": hour_iso, "source": "CLI", "user_prompts": 2}],
    )
    p_b1 = make_payload(
        device_id="dev-b-mac",
        email="sub1@gmail.com",
        display_name="Bob",
        tier_name="Google AI Ultra",
        quota={
            "observed_at": now.isoformat(timespec="seconds"),
            "source": "live",
            "buckets": [
                {
                    "bucket_id": "gemini-5h",
                    "label": "Gemini Models",
                    "window": "5h",
                    "remaining_fraction": 0.35,
                    "reset_time": (now + timedelta(hours=2)).isoformat(timespec="seconds"),
                },
                {
                    "bucket_id": "gemini-weekly",
                    "label": "Gemini Models",
                    "window": "weekly",
                    "remaining_fraction": 0.80,
                    "reset_time": (now + timedelta(days=3)).isoformat(timespec="seconds"),
                },
            ],
        },
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 10_000,
                "output_tokens": 5_000,
                "cache_read_tokens": 585_000,
                "total_tokens": 600_000,
                "cache_share": 0.9832,
                "responses": 30,
                "tool_calls": 50,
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
                "cache_read_tokens": 585_000,
                "total_tokens": 600_000,
                "cache_share": 0.9832,
                "responses": 30,
                "tool_calls": 50,
            }
        ],
        daily_prompts=[{"date": today, "source": "App", "user_prompts": 10}],
        hourly_prompts=[{"bucket_start": hour_iso, "source": "App", "user_prompts": 10}],
    )

    for p in (p_a1, p_a2, p_b1):
        assert client.post("/api/v1/usage/push", json=p, headers=AUTH_HEADER).status_code == 200

    # Assign devices to their real users
    assert client.patch("/api/admin/devices/dev-a-mac", json={"user_id": alice_id}).status_code == 200
    assert client.patch("/api/admin/devices/dev-a-linux", json={"user_id": alice_id}).status_code == 200
    assert client.patch("/api/admin/devices/dev-b-mac", json={"user_id": bob_id}).status_code == 200

    return {
        "alice_id": alice_id,
        "bob_id": bob_id,
        "pool1_id": pool1_id,
        "pool2_id": pool2_id,
        "acc_o1": acc_o1,
        "acc_s1": acc_s1,
        "acc_o2": acc_o2,
    }


def test_dual_view_overview_5h_week_pool_aggregation_and_email_masking(client: TestClient):
    ids = _seed_decoupled_carpool(client)

    # Admin sees full group overview (dual view: users + pools)
    ov = client.get("/api/dashboard/overview?range=today&source=all").json()
    assert ov["overall"]["total_tokens"] == 1_000_000
    assert ov["overall"]["user_prompts"] == 24
    assert ov["fleet"]["user_count"] == 2
    assert ov["fleet"]["pool_count"] == 2
    assert ov["fleet"]["device_count"] == 3
    assert ov["fleet"]["unassigned_device_count"] == 0
    assert ov["fleet"]["unassigned_account_count"] == 0

    # User View: Bob (600k), Alice (400k across 2 devices & 2 pools!)
    users = ov["users"]
    assert [u["name"] for u in users] == ["Bob", "Alice"]
    assert users[0]["usage"]["total_tokens"] == 600_000
    assert users[1]["usage"]["total_tokens"] == 400_000
    assert users[1]["device_count"] == 2
    assert len(users[1]["pools"]) == 2

    # Per-pool AA cost split summed onto users:
    # Pool 1 ($250): Alice 300k/900k = $83.33, Bob 600k/900k = $166.67
    # Pool 2 ($250): Alice 100k/100k = $250.00
    # Total Alice = $333.33, Bob = $166.67 -> exact sum $500.00!
    assert ov["group"]["cost_source"] == "pools"
    assert ov["group"]["monthly_plan_cost"] == 500.0
    costs_by_user = {u["name"]: u["estimated_cost"] for u in users}
    assert costs_by_user["Alice"] == 333.33
    assert costs_by_user["Bob"] == 166.67
    assert round(sum(costs_by_user.values()), 2) == 500.0

    # Pool View: Pool 1 merges primary owner1 (300k) + family sub1 (600k) = 900k!
    pools = ov["pools"]
    assert [p["name"] for p in pools] == ["Ultra 1号车", "Ultra 2号车"]
    p1 = pools[0]
    assert p1["usage"]["total_tokens"] == 900_000
    assert p1["tokens_5h"] == 900_000
    assert p1["tokens_week"] == 900_000
    # 5h limit was 800k -> exceeded!
    assert p1["quota_5h"]["level"] == "exceeded"
    assert p1["quota_weekly"]["level"] == "ok"
    assert p1["live_quota"] is not None
    assert p1["live_quota"]["observed_from_email"] == "sub1@gmail.com"
    assert p1["live_quota"]["buckets"][0]["remaining_fraction"] == 0.35
    assert p1["live_quota"]["has_weekly_bucket"] is True
    assert p1["primary_account_email"] == "owner1@gmail.com"

    # Range = 5h works directly from hourly ledger!
    ov_5h = client.get("/api/dashboard/overview?range=5h").json()
    assert ov_5h["overall"]["total_tokens"] == 1_000_000
    assert ov_5h["series"]["unit"] == "hour"
    assert len(ov_5h["series"]["buckets"]) == 5

    # Range = week works!
    ov_wk = client.get("/api/dashboard/overview?range=week").json()
    assert ov_wk["overall"]["total_tokens"] == 1_000_000

    # Filter CLI source: Alice (100k + 100k = 200k), Bob (0)
    cli_ov = client.get("/api/dashboard/overview?range=today&source=CLI").json()
    assert cli_ov["overall"]["total_tokens"] == 200_000
    assert cli_ov["overall"]["user_prompts"] == 6

    # Pool detail drilldown
    pool_detail = client.get(f"/api/dashboard/pools/{ids['pool1_id']}?range=today").json()
    assert pool_detail["pool"]["name"] == "Ultra 1号车"
    assert pool_detail["overall"]["total_tokens"] == 900_000
    assert len(pool_detail["accounts"]) == 2
    assert len(pool_detail["user_breakdown"]) == 2

    # User detail drilldown (Alice spans 2 devices & 2 pools)
    user_detail = client.get(f"/api/dashboard/users/{ids['alice_id']}?range=today").json()
    assert user_detail["user"]["name"] == "Alice"
    assert user_detail["overall"]["total_tokens"] == 400_000
    assert len(user_detail["devices"]) == 2
    assert len(user_detail["pools"]) == 2

    # Invalid custom range -> 400
    bad = client.get("/api/dashboard/overview?range=custom&from=2026-11-30&to=2026-11-01")
    assert bad.status_code == 400
    assert "error" in bad.json()

    # Switch to regular viewer (Bob): only sees Pool 1, masked emails, co-sharers & % inside Pool 1!
    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    assert client.post("/api/auth/viewer-select", json={"user_id": ids["bob_id"]}).status_code == 200

    assert client.get("/api/dashboard/overview?range=today").status_code == 403
    assert client.get(f"/api/dashboard/users/{ids['alice_id']}?range=today").status_code == 403
    assert client.get(f"/api/dashboard/pools/{ids['pool2_id']}?range=today").status_code == 403

    bob_my = client.get("/api/dashboard/my?range=today&source=all").json()
    assert bob_my["user"]["name"] == "Bob"
    assert bob_my["user"]["subscribed_pool_count"] == 1
    assert bob_my["overall"]["total_tokens"] == 600_000
    assert len(bob_my["subscriptions"]) == 1
    sub1 = bob_my["subscriptions"][0]
    assert sub1["pool_id"] == ids["pool1_id"]
    assert sub1["pool_total_tokens"] == 900_000
    assert sub1["my_usage"]["total_tokens"] == 600_000
    assert abs(sub1["my_share"] - (600_000 / 900_000)) < 1e-4
    assert sub1["my_estimated_cost"] == 166.67
    assert sub1["live_quota"]["observed_from_account_id"] is None
    assert sub1["live_quota"]["observed_from_email"] is None
    assert sub1["live_quota"]["observed_from_device_id"] is None
    assert sub1["weekly_quota"]["observed_from_email"] is None
    assert [(p["user_name"], p["is_self"], p["usage"]["total_tokens"]) for p in sub1["participants"]] == [
        ("Bob", True, 600_000),
        ("Alice", False, 300_000),
    ]
    assert abs(sum(p["share"] for p in sub1["participants"]) - 1.0) < 1e-4
    assert len(bob_my["devices"]) == 1
    assert bob_my["devices"][0]["device_id"] == "dev-b-mac"
    assert bob_my["devices"][0]["account_email"] == "su***@gmail.com"

    # Bob opening his own Pool 1 detail gets stripped account identities, empty by_account, is_self=True, and only his own device
    bob_p1_det = client.get(f"/api/dashboard/pools/{ids['pool1_id']}?range=today").json()
    assert bob_p1_det["pool"]["primary_account_id"] is None
    assert bob_p1_det["pool"]["primary_account_email"] is None
    assert bob_p1_det["pool"]["live_quota"]["observed_from_account_id"] is None
    assert bob_p1_det["pool"]["live_quota"]["observed_from_email"] is None
    assert bob_p1_det["pool"]["live_quota"]["observed_from_device_id"] is None
    assert bob_p1_det["pool"]["weekly_quota"]["observed_from_email"] is None
    assert all(b["by_account"] == {} for b in bob_p1_det["series"]["buckets"])
    bob_wk_p = next(p for p in bob_p1_det["pool"]["weekly_quota"]["participants"] if p["user_name"] == "Bob")
    assert bob_wk_p["is_self"] is True
    assert [d["device_id"] for d in bob_p1_det["devices"]] == ["dev-b-mac"]
    assert bob_p1_det["accounts"] == []


def test_global_cost_fallback_and_weighted_mode(client: TestClient):
    today = date_offset(0)
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200

    u1 = client.post("/api/admin/users", json={"name": "HeavyOut"}).json()["id"]
    u2 = client.post("/api/admin/users", json={"name": "HeavyCache"}).json()["id"]

    p1 = make_payload(
        device_id="d1",
        email="u1@example.com",
        daily_buckets=[
            {
                "date": today,
                "model": "claude-opus",
                "display_name": "Claude Opus",
                "source": "App",
                "input_tokens": 50_000,
                "output_tokens": 50_000,
                "cache_read_tokens": 0,
                "total_tokens": 100_000,
                "cache_share": 0.0,
                "responses": 10,
                "tool_calls": 10,
            }
        ],
    )
    p2 = make_payload(
        device_id="d2",
        email="u2@example.com",
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-pro",
                "display_name": "Gemini Pro",
                "source": "App",
                "input_tokens": 10_000,
                "output_tokens": 0,
                "cache_read_tokens": 190_000,
                "total_tokens": 200_000,
                "cache_share": 0.95,
                "responses": 10,
                "tool_calls": 10,
            }
        ],
    )
    assert client.post("/api/v1/usage/push", json=p1, headers=AUTH_HEADER).status_code == 200
    assert client.post("/api/v1/usage/push", json=p2, headers=AUTH_HEADER).status_code == 200
    assert client.patch("/api/admin/devices/d1", json={"user_id": u1}).status_code == 200
    assert client.patch("/api/admin/devices/d2", json={"user_id": u2}).status_code == 200

    # Global plan cost $90 in weighted_usage mode -> HeavyOut bears much more than HeavyCache
    assert client.patch(
        "/api/admin/settings",
        json={"monthly_plan_cost": 90.0, "cost_currency": "USD", "cost_split_mode": "weighted_usage"},
    ).status_code == 200

    ov = client.get("/api/dashboard/overview?range=month").json()
    costs = {u["name"]: u["estimated_cost"] for u in ov["users"]}
    assert round(sum(costs.values()), 2) == 90.0
    assert costs["HeavyOut"] > costs["HeavyCache"]


def test_hidden_entities_standalone_and_mixed_currency_pool_invariants(client: TestClient):
    ids = _seed_decoupled_carpool(client)
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200

    # 1. Standalone account must NOT increment unassigned_account_count.
    client.post("/api/admin/accounts", json={"email": "solo@gmail.com", "role": "standalone"})
    ov_solo = client.get("/api/dashboard/overview?range=today").json()
    assert ov_solo["fleet"]["unassigned_account_count"] == 0

    # 2. Hiding user Bob must keep Pool 1 totals identical between overview and pool_detail even for admin!
    assert client.patch(f"/api/admin/users/{ids['bob_id']}", json={"is_hidden": True}).status_code == 200
    ov_hid_u = client.get("/api/dashboard/overview?range=today").json()
    p1_ov = next(p for p in ov_hid_u["pools"] if p["id"] == ids["pool1_id"])
    p1_det = client.get(f"/api/dashboard/pools/{ids['pool1_id']}?range=today").json()
    assert p1_ov["usage"]["total_tokens"] == p1_det["overall"]["total_tokens"] == 300_000
    assert p1_ov["tokens_5h"] == p1_det["pool"]["tokens_5h"] == 300_000
    assert [u["user_name"] for u in p1_det["user_breakdown"]] == ["Alice"]

    # Restore Bob
    assert client.patch(f"/api/admin/users/{ids['bob_id']}", json={"is_hidden": False}).status_code == 200

    # 3. Mixed currency pools (Pool 1 USD, Pool 2 CNY) must set cost_source = 'mixed_currency'.
    assert client.patch(f"/api/admin/pools/{ids['pool2_id']}", json={"cost_currency": "CNY"}).status_code == 200
    ov_mix = client.get("/api/dashboard/overview?range=today").json()
    assert ov_mix["group"]["cost_source"] == "mixed_currency"
    assert ov_mix["group"]["monthly_plan_cost"] is None

    # 4. Hiding Pool 2 must NOT leak owner2@gmail.com into unassigned_pool or non-admin personal/user views, while conserving total!
    assert client.patch(f"/api/admin/pools/{ids['pool2_id']}", json={"is_hidden": True}).status_code == 200

    ov_hp = client.get("/api/dashboard/overview?range=today").json()
    assert ov_hp["fleet"]["pool_count"] == 1
    assert ov_hp["fleet"]["unassigned_account_count"] == 0
    assert ov_hp["overall"]["total_tokens"] == 1_000_000
    assert ov_hp["pools"][0]["usage"]["total_tokens"] == 900_000
    assert ov_hp["unassigned_pool"]["usage"]["total_tokens"] == 100_000
    # Hidden pool account email must NOT be leaked inside unassigned_pool.accounts
    assert all(a["email"] is None or "owner2@" not in a["email"] for a in ov_hp["unassigned_pool"]["accounts"])
    assert any(a["id"] == -1 for a in ov_hp["unassigned_pool"]["accounts"])

    # Viewer (Alice) opening her own personal dashboard & detail must NOT see hidden Pool 2
    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    assert client.post("/api/auth/viewer-select", json={"user_id": ids["alice_id"]}).status_code == 200

    alice_my = client.get("/api/dashboard/my?range=today").json()
    assert alice_my["user"]["subscribed_pool_count"] == 1
    assert [s["pool_id"] for s in alice_my["subscriptions"]] == [ids["pool1_id"]]
    assert alice_my["unassigned_usage"]["total_tokens"] == 100_000

    alice_det = client.get(f"/api/dashboard/users/{ids['alice_id']}?range=today").json()
    assert alice_det["user"]["account_count"] == 2
    assert all(p["pool_id"] != ids["pool2_id"] for p in alice_det["pools"])
    assert client.get(f"/api/dashboard/pools/{ids['pool2_id']}?range=today").status_code == 403


def test_multi_subscription_pool_share_zero_usage_and_user_detail_parity(client: TestClient):
    """
    Verifies the multi-subscription carpool UX:
      - User A participates in Pool 1 (Ultra 20x, $200 USD) and Pool 2 (Ultra 5x, ¥720 CNY)
      - User B participates only in Pool 1
      - User C participates in Pool 2 (active) and Pool 3 (Ultra 5x idle pool, $100 USD, 0 usage via default_user_id)
    Users must see exact subscribed_pool_count and per-pool share (user_tokens / pool_total_tokens)
    consistently in both overview and user_detail, plus multi-currency AA & idle pool visibility.
    """
    now = datetime.now(TZ)
    today = now.date().isoformat()
    hour_iso = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200

    u_a = client.post("/api/admin/users", json={"name": "用户A", "color": "indigo"}).json()["id"]
    u_b = client.post("/api/admin/users", json={"name": "用户B", "color": "emerald"}).json()["id"]
    u_c = client.post("/api/admin/users", json={"name": "用户C", "color": "cyan"}).json()["id"]

    pool1 = client.post(
        "/api/admin/pools",
        json={"name": "Ultra20x 账号1", "plan_type": "ultra_20x", "monthly_cost": 200.0, "cost_currency": "USD"},
    ).json()["id"]
    pool2 = client.post(
        "/api/admin/pools",
        json={"name": "Ultra5x 账号2", "plan_type": "ultra_5x", "monthly_cost": 720.0, "cost_currency": "CNY"},
    ).json()["id"]
    pool3 = client.post(
        "/api/admin/pools",
        json={"name": "Ultra5x 闲置车", "plan_type": "ultra_5x", "monthly_cost": 100.0, "cost_currency": "USD"},
    ).json()["id"]

    # Accounts with default_user_id set so devices auto-claim under one-account-per-device
    client.post("/api/admin/accounts", json={"email": "a-p1@gmail.com", "role": "primary", "pool_id": pool1, "default_user_id": u_a})
    client.post("/api/admin/accounts", json={"email": "b-p1@gmail.com", "role": "family_member", "pool_id": pool1, "default_user_id": u_b})
    client.post("/api/admin/accounts", json={"email": "a-p2@gmail.com", "role": "primary", "pool_id": pool2, "default_user_id": u_a})
    client.post("/api/admin/accounts", json={"email": "c-p2@gmail.com", "role": "family_member", "pool_id": pool2, "default_user_id": u_c})
    client.post("/api/admin/accounts", json={"email": "c-p3@gmail.com", "role": "primary", "pool_id": pool3, "default_user_id": u_c})

    def push_tokens(dev_id: str, email: str, tokens: int) -> None:
        payload = make_payload(
            device_id=dev_id,
            email=email,
            tier_name="Google AI Ultra",
            daily_buckets=[
                {
                    "date": today,
                    "model": "gemini-2.5-pro",
                    "display_name": "Gemini 2.5 Pro",
                    "source": "App",
                    "input_tokens": tokens // 2,
                    "output_tokens": tokens // 4,
                    "cache_read_tokens": tokens - (tokens // 2) - (tokens // 4),
                    "total_tokens": tokens,
                    "cache_share": 0.33,
                    "responses": 10,
                    "tool_calls": 10,
                }
            ],
            hourly_buckets=[
                {
                    "bucket_start": hour_iso,
                    "model": "gemini-2.5-pro",
                    "display_name": "Gemini 2.5 Pro",
                    "source": "App",
                    "input_tokens": tokens // 2,
                    "output_tokens": tokens // 4,
                    "cache_read_tokens": tokens - (tokens // 2) - (tokens // 4),
                    "total_tokens": tokens,
                    "cache_share": 0.33,
                    "responses": 10,
                    "tool_calls": 10,
                }
            ],
        )
        assert client.post("/api/v1/usage/push", json=payload, headers=AUTH_HEADER).status_code == 200

    # Pool 1: A=600k (60%), B=400k (40%) -> Pool 1 total = 1,000k
    push_tokens("dev-a-p1", "a-p1@gmail.com", 600_000)
    push_tokens("dev-b-p1", "b-p1@gmail.com", 400_000)
    # Pool 2: A=400k (40%), C=600k (60%) -> Pool 2 total = 1,000k
    push_tokens("dev-a-p2", "a-p2@gmail.com", 400_000)
    push_tokens("dev-c-p2", "c-p2@gmail.com", 600_000)

    ov = client.get("/api/dashboard/overview?range=today").json()
    assert ov["fleet"]["unassigned_device_count"] == 0
    assert ov["group"]["cost_source"] == "mixed_currency"
    assert ov["group"]["monthly_plan_cost"] is None

    # Multi-currency group summary tracks total, allocated, unallocated, and idle_pool_count per currency
    by_cur = ov["group"]["costs_by_currency"]
    assert by_cur["USD"]["total"] == 300.0
    assert by_cur["USD"]["allocated"] == 200.0
    assert by_cur["USD"]["unallocated"] == 100.0
    assert by_cur["USD"]["pool_count"] == 2
    assert by_cur["USD"]["idle_pool_count"] == 1
    assert by_cur["CNY"]["total"] == 720.0
    assert by_cur["CNY"]["allocated"] == 720.0
    assert by_cur["CNY"]["unallocated"] == 0.0
    assert by_cur["CNY"]["idle_pool_count"] == 0

    users = {u["name"]: u for u in ov["users"]}
    # User A: 2 subscribed pools -> 60% of Pool 1 ($120 USD) + 40% of Pool 2 (¥288 CNY)
    assert users["用户A"]["subscribed_pool_count"] == 2
    a_pools = {p["pool_id"]: p for p in users["用户A"]["pools"]}
    assert a_pools[pool1]["pool_share"] == 0.6
    assert a_pools[pool1]["pool_total_tokens"] == 1_000_000
    assert a_pools[pool1]["estimated_cost"] == 120.0
    assert a_pools[pool1]["cost_currency"] == "USD"
    assert a_pools[pool2]["pool_share"] == 0.4
    assert a_pools[pool2]["estimated_cost"] == 288.0
    assert a_pools[pool2]["cost_currency"] == "CNY"
    assert users["用户A"]["estimated_costs_by_currency"] == {"USD": 120.0, "CNY": 288.0}

    # User B: 1 subscribed pool -> 40% of Pool 1 ($80 USD)
    assert users["用户B"]["subscribed_pool_count"] == 1
    assert len(users["用户B"]["pools"]) == 1
    assert users["用户B"]["pools"][0]["pool_share"] == 0.4
    assert users["用户B"]["estimated_costs_by_currency"] == {"USD": 80.0}

    # User C: 2 subscribed pools -> 60% of Pool 2 (¥432 CNY) + 0% of idle Pool 3 (bound via default_user_id)
    assert users["用户C"]["subscribed_pool_count"] == 2
    c_pools = {p["pool_id"]: p for p in users["用户C"]["pools"]}
    assert c_pools[pool2]["pool_share"] == 0.6
    assert c_pools[pool2]["estimated_cost"] == 432.0
    assert c_pools[pool3]["pool_share"] == 0.0
    assert c_pools[pool3]["total_tokens"] == 0
    assert c_pools[pool3]["estimated_cost"] is None
    assert users["用户C"]["estimated_costs_by_currency"] == {"CNY": 432.0}

    # Pool 3 shows User C as a bound 0-usage participant in both overview and pool_detail
    p3_ov = next(p for p in ov["pools"] if p["id"] == pool3)
    assert p3_ov["participant_count"] == 1
    assert p3_ov["active_participant_count"] == 0
    assert [b["user_name"] for b in p3_ov["user_breakdown"]] == ["用户C"]
    assert p3_ov["user_breakdown"][0]["share"] == 0.0

    p3_det = client.get(f"/api/dashboard/pools/{pool3}?range=today").json()
    assert p3_det["pool"]["participant_count"] == 1
    assert [b["user_name"] for b in p3_det["user_breakdown"]] == ["用户C"]

    # User detail must report the exact same subscribed_pool_count & pool_share as overview!
    for uid, name in ((u_a, "用户A"), (u_b, "用户B"), (u_c, "用户C")):
        det = client.get(f"/api/dashboard/users/{uid}?range=today").json()
        assert det["user"]["subscribed_pool_count"] == users[name]["subscribed_pool_count"]
        assert det["user"]["estimated_costs_by_currency"] == users[name]["estimated_costs_by_currency"]
        det_shares = {p["pool_id"]: p["pool_share"] for p in det["pools"]}
        ov_shares = {p["pool_id"]: p["pool_share"] for p in users[name]["pools"]}
        assert det_shares == ov_shares


def test_pool_bucket_level_live_quota_merge_and_tier_mismatch_detection(client: TestClient):
    now = datetime.now(TZ)
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200

    p_20x = client.post(
        "/api/admin/pools",
        json={"name": "20x 车", "plan_type": "ultra_20x"},
    ).json()["id"]
    p_5x = client.post(
        "/api/admin/pools",
        json={"name": "5x 车", "plan_type": "ultra_5x"},
    ).json()["id"]

    # Pool 20x gets 3 accounts: generic Ultra (OK), explicit Ultra 20x (OK), Pro (MISMATCH!)
    client.post("/api/admin/accounts", json={"email": "u-gen@gmail.com", "role": "primary", "pool_id": p_20x})
    client.post("/api/admin/accounts", json={"email": "u-20x@gmail.com", "role": "family_member", "pool_id": p_20x})
    client.post("/api/admin/accounts", json={"email": "u-pro@gmail.com", "role": "family_member", "pool_id": p_20x})
    # Pool 5x gets an explicit Ultra 20x account (MISMATCH!)
    client.post("/api/admin/accounts", json={"email": "wrong-20x@gmail.com", "role": "primary", "pool_id": p_5x})

    # Push partial/distinct quota buckets across u-gen and u-20x in the same pool:
    # u-gen (newer by 5m): Gemini 5h = 0.70
    # u-20x (older by 5m): Gemini 5h = 0.30 (diverges >25% within 30m -> mismatch_warning!) + Claude 5h = 0.25
    t_newer = now.isoformat(timespec="seconds")
    t_older = (now - timedelta(minutes=5)).isoformat(timespec="seconds")

    assert client.post(
        "/api/v1/usage/push",
        json=make_payload(
            device_id="dev-q-gen",
            email="u-gen@gmail.com",
            tier_id="g1-ultra-tier",
            tier_name="Google AI Ultra",
            quota={
                "observed_at": t_newer,
                "source": "live",
                "buckets": [
                    {"bucket_id": "gem-5h", "label": "Gemini Pro", "window": "5h", "remaining_fraction": 0.70, "reset_time": None},
                ],
            },
            daily_buckets=[],
            hourly_buckets=[],
        ),
        headers=AUTH_HEADER,
    ).status_code == 200

    assert client.post(
        "/api/v1/usage/push",
        json=make_payload(
            device_id="dev-q-20x",
            email="u-20x@gmail.com",
            tier_id="g1-ultra-20x-tier",
            tier_name="Google AI Ultra 20x",
            quota={
                "observed_at": t_older,
                "source": "live",
                "buckets": [
                    {"bucket_id": "gem-5h", "label": "Gemini Pro", "window": "5h", "remaining_fraction": 0.30, "reset_time": None},
                    {"bucket_id": "cla-5h", "label": "Claude", "window": "5h", "remaining_fraction": 0.25, "reset_time": None},
                ],
            },
            daily_buckets=[],
            hourly_buckets=[],
        ),
        headers=AUTH_HEADER,
    ).status_code == 200

    assert client.post(
        "/api/v1/usage/push",
        json=make_payload(
            device_id="dev-q-pro",
            email="u-pro@gmail.com",
            tier_id="g1-pro-tier",
            tier_name="Google AI Pro",
            daily_buckets=[],
            hourly_buckets=[],
        ),
        headers=AUTH_HEADER,
    ).status_code == 200

    assert client.post(
        "/api/v1/usage/push",
        json=make_payload(
            device_id="dev-q-wrong",
            email="wrong-20x@gmail.com",
            tier_id="g1-ultra-20x-tier",
            tier_name="Google AI Ultra 20x",
            daily_buckets=[],
            hourly_buckets=[],
        ),
        headers=AUTH_HEADER,
    ).status_code == 200

    ov = client.get("/api/dashboard/overview?range=today").json()
    assert ov["fleet"]["tier_mismatch_count"] == 2

    pools = {p["id"]: p for p in ov["pools"]}
    p20 = pools[p_20x]
    assert p20["tier_mismatch_count"] == 1
    # Merged buckets keep BOTH Gemini Pro (freshest = 0.70) and Claude (0.25), plus mismatch_warning!
    lq = p20["live_quota"]
    assert lq is not None
    assert lq["mismatch_warning"] is True
    assert lq["min_remaining_fraction"] == 0.25
    by_label = {b["label"]: b["remaining_fraction"] for b in lq["buckets"]}
    assert by_label == {"Gemini Pro": 0.70, "Claude": 0.25}

    p20_accs = {a["email"]: a for a in p20["accounts"]}
    assert p20_accs["u-gen@gmail.com"]["inferred_plan_type"] == "ultra"
    assert p20_accs["u-gen@gmail.com"]["tier_mismatch"] is False
    assert p20_accs["u-20x@gmail.com"]["inferred_plan_type"] == "ultra_20x"
    assert p20_accs["u-20x@gmail.com"]["tier_mismatch"] is False
    assert p20_accs["u-pro@gmail.com"]["inferred_plan_type"] == "pro"
    assert p20_accs["u-pro@gmail.com"]["tier_mismatch"] is True

    p5 = pools[p_5x]
    assert p5["tier_mismatch_count"] == 1
    assert p5["accounts"][0]["tier_mismatch"] is True

    # Admin APIs reflect the same mismatch flags
    admin_pools = {p["id"]: p for p in client.get("/api/admin/pools").json()["pools"]}
    assert admin_pools[p_20x]["tier_mismatch_count"] == 1
    assert admin_pools[p_5x]["tier_mismatch_count"] == 1
    admin_devs = {d["device_id"]: d for d in client.get("/api/admin/devices").json()["devices"]}
    assert admin_devs["dev-q-pro"]["tier_mismatch"] is True
    assert admin_devs["dev-q-gen"]["tier_mismatch"] is False


def test_pool_live_quota_prefers_canonical_summary_over_legacy_fallback(client: TestClient):
    now = datetime.now(TZ)
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200

    pool_id = client.post("/api/admin/pools", json={"name": "Ultra 主车", "plan_type": "ultra_20x"}).json()["id"]
    client.post("/api/admin/accounts", json={"email": "new-cli@gmail.com", "role": "primary", "pool_id": pool_id})
    client.post("/api/admin/accounts", json={"email": "old-cli@gmail.com", "role": "family_member", "pool_id": pool_id})

    # Upgraded client reports RetrieveUserQuotaSummary (weekly + 5h) 2 minutes ago
    assert client.post(
        "/api/v1/usage/push",
        json=make_payload(
            device_id="dev-new-cli",
            email="new-cli@gmail.com",
            quota={
                "observed_at": (now - timedelta(minutes=2)).isoformat(timespec="seconds"),
                "source": "quota_summary",
                "buckets": [
                    {
                        "bucket_id": "gemini-weekly",
                        "label": "Gemini Models",
                        "window": "weekly",
                        "remaining_fraction": 0.67,
                        "reset_time": (now + timedelta(days=3, hours=22)).isoformat(timespec="seconds"),
                    },
                    {
                        "bucket_id": "gemini-5h",
                        "label": "Gemini Models",
                        "window": "5h",
                        "remaining_fraction": 0.98,
                        "reset_time": (now + timedelta(hours=4, minutes=33)).isoformat(timespec="seconds"),
                    },
                    {
                        "bucket_id": "3p-weekly",
                        "label": "Claude and GPT models",
                        "window": "weekly",
                        "remaining_fraction": 0.64,
                        "reset_time": (now + timedelta(days=4, hours=10)).isoformat(timespec="seconds"),
                    },
                    {
                        "bucket_id": "3p-5h",
                        "label": "Claude and GPT models",
                        "window": "5h",
                        "remaining_fraction": 1.0,
                        "reset_time": None,
                    },
                ],
            },
            daily_buckets=[],
            hourly_buckets=[],
        ),
        headers=AUTH_HEADER,
    ).status_code == 200

    # Un-upgraded / fallback client pushes 5h-only fallback 1 minute later -> must NOT pollute canonical summary!
    assert client.post(
        "/api/v1/usage/push",
        json=make_payload(
            device_id="dev-old-cli",
            email="old-cli@gmail.com",
            quota={
                "observed_at": (now - timedelta(minutes=1)).isoformat(timespec="seconds"),
                "source": "model_configs_fallback",
                "buckets": [
                    {
                        "bucket_id": "orchestrator-neon-5h",
                        "label": "Orchestrator (Neon)",
                        "window": "5h",
                        "remaining_fraction": 0.99,
                        "reset_time": (now + timedelta(hours=4, minutes=35)).isoformat(timespec="seconds"),
                    },
                ],
            },
            daily_buckets=[],
            hourly_buckets=[],
        ),
        headers=AUTH_HEADER,
    ).status_code == 200

    ov = client.get("/api/dashboard/overview?range=today").json()
    lq = ov["pools"][0]["live_quota"]
    assert lq is not None
    assert lq["source"] == "quota_summary"
    assert lq["has_weekly_bucket"] is True
    assert lq["min_remaining_fraction"] == 0.64
    labels = {b["label"] for b in lq["buckets"]}
    assert labels == {"Gemini Models", "Claude and GPT models"}
    assert len(lq["buckets"]) == 4


def test_viewer_personal_dashboard_shows_all_participated_pools_and_cosharers_even_on_quiet_days(client: TestClient):
    today = date_offset(0)
    yesterday = date_offset(-1)
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200

    u_me = client.post("/api/admin/users", json={"name": "小陈", "color": "indigo"}).json()["id"]
    u_peer = client.post("/api/admin/users", json={"name": "小周", "color": "emerald"}).json()["id"]
    u_other = client.post("/api/admin/users", json={"name": "路人甲", "color": "coral"}).json()["id"]

    pool_a = client.post("/api/admin/pools", json={"name": "Ultra 车A", "plan_type": "ultra_20x", "monthly_cost": 200.0}).json()["id"]
    pool_b = client.post("/api/admin/pools", json={"name": "Pro 车B", "plan_type": "pro", "monthly_cost": 20.0}).json()["id"]
    pool_c = client.post("/api/admin/pools", json={"name": "别人的车C", "plan_type": "ultra"}).json()["id"]

    client.post("/api/admin/accounts", json={"email": "me-a@gmail.com", "role": "primary", "pool_id": pool_a, "default_user_id": u_me})
    client.post("/api/admin/accounts", json={"email": "peer-a@gmail.com", "role": "family_member", "pool_id": pool_a, "default_user_id": u_peer})
    client.post("/api/admin/accounts", json={"email": "me-b@gmail.com", "role": "primary", "pool_id": pool_b, "default_user_id": u_me})
    client.post("/api/admin/accounts", json={"email": "other-c@gmail.com", "role": "primary", "pool_id": pool_c, "default_user_id": u_other})

    def push(dev_id: str, email: str, day: str, tokens: int) -> None:
        assert client.post(
            "/api/v1/usage/push",
            json=make_payload(
                device_id=dev_id,
                email=email,
                daily_buckets=[
                    {
                        "date": day,
                        "model": "gemini-2.5-pro",
                        "display_name": "Gemini 2.5 Pro",
                        "source": "App",
                        "input_tokens": tokens // 2,
                        "output_tokens": tokens // 4,
                        "cache_read_tokens": tokens - tokens // 2 - tokens // 4,
                        "total_tokens": tokens,
                        "cache_share": 0.33,
                        "responses": 5,
                        "tool_calls": 5,
                    }
                ],
                hourly_buckets=[],
            ),
            headers=AUTH_HEADER,
        ).status_code == 200

    # Pool A: today me=250k (25%), peer=750k (75%)
    push("dev-me-a", "me-a@gmail.com", today, 250_000)
    push("dev-peer-a", "peer-a@gmail.com", today, 750_000)
    # Pool B: me used yesterday (100k), quiet today (0)
    push("dev-me-b", "me-b@gmail.com", yesterday, 100_000)
    # Pool C: completely unrelated user
    push("dev-other-c", "other-c@gmail.com", today, 500_000)

    # Log in as regular viewer and enter by existing username "小陈"
    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    assert client.post("/api/auth/viewer-select", json={"username": "小陈"}).status_code == 200

    my_today = client.get("/api/dashboard/my?range=today").json()
    assert my_today["user"]["subscribed_pool_count"] == 2
    assert my_today["overall"]["total_tokens"] == 250_000
    sub_by_id = {s["pool_id"]: s for s in my_today["subscriptions"]}
    # Sees ONLY Pool A and Pool B, NEVER Pool C!
    assert set(sub_by_id.keys()) == {pool_a, pool_b}
    assert sub_by_id[pool_a]["my_share"] == 0.25
    assert sub_by_id[pool_a]["my_estimated_cost"] == 50.0
    assert [(p["user_name"], p["is_self"], p["share"]) for p in sub_by_id[pool_a]["participants"]] == [
        ("小周", False, 0.75),
        ("小陈", True, 0.25),
    ]
    # Pool B stays visible on quiet day with 0% share
    assert sub_by_id[pool_b]["my_usage"]["total_tokens"] == 0
    assert sub_by_id[pool_b]["my_share"] == 0.0
    assert [p["user_name"] for p in sub_by_id[pool_b]["participants"]] == ["小陈"]


def test_weekly_quota_breakdown_segments_by_user_and_estimates_full_week_tokens_and_cost(client: TestClient):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Shanghai")
    now = datetime.now(tz)
    today = date_offset(0)
    obs = (now - timedelta(minutes=2)).isoformat(timespec="seconds")
    reset_wk_gem = (now + timedelta(days=3, hours=22)).isoformat(timespec="seconds")
    reset_wk_cg = (now + timedelta(days=4, hours=10)).isoformat(timespec="seconds")
    reset_5h = (now + timedelta(hours=4, minutes=30)).isoformat(timespec="seconds")

    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    u_a = client.post("/api/admin/users", json={"name": "小明", "color": "indigo"}).json()["id"]
    u_b = client.post("/api/admin/users", json={"name": "小红", "color": "coral"}).json()["id"]

    pool_id = client.post(
        "/api/admin/pools",
        json={"name": "Ultra 周限车", "plan_type": "ultra_20x", "monthly_cost": 250.0, "cost_currency": "USD"},
    ).json()["id"]
    pool_legacy_id = client.post(
        "/api/admin/pools",
        json={"name": "旧端5h车", "plan_type": "pro", "monthly_cost": 20.0, "cost_currency": "USD"},
    ).json()["id"]

    client.post("/api/admin/accounts", json={"email": "a-wk@gmail.com", "role": "primary", "pool_id": pool_id, "default_user_id": u_a})
    client.post("/api/admin/accounts", json={"email": "b-wk@gmail.com", "role": "family_member", "pool_id": pool_id, "default_user_id": u_b})
    client.post("/api/admin/accounts", json={"email": "a-old@gmail.com", "role": "primary", "pool_id": pool_legacy_id, "default_user_id": u_a})

    canonical_quota = {
        "observed_at": obs,
        "source": "quota_summary",
        "buckets": [
            {
                "bucket_id": "gemini:weekly",
                "label": "Gemini Models",
                "window": "weekly",
                "remaining_fraction": 0.67,  # 33% used
                "reset_time": reset_wk_gem,
            },
            {
                "bucket_id": "gemini:5h",
                "label": "Gemini Models",
                "window": "5h",
                "remaining_fraction": 0.98,
                "reset_time": reset_5h,
            },
            {
                "bucket_id": "claude_gpt:weekly",
                "label": "Claude and GPT models",
                "window": "weekly",
                "remaining_fraction": 0.64,  # 36% used
                "reset_time": reset_wk_cg,
            },
            {
                "bucket_id": "claude_gpt:5h",
                "label": "Claude and GPT models",
                "window": "5h",
                "remaining_fraction": 1.0,
                "reset_time": None,
            },
        ],
    }

    # User A: 330K Gemini 2.5 Pro + 540K Claude Sonnet 4.5
    p_a = make_payload(
        device_id="dev-a-wk",
        email="a-wk@gmail.com",
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 110_000,
                "output_tokens": 20_000,
                "cache_read_tokens": 200_000,
                "total_tokens": 330_000,
                "cache_share": 0.645,
                "responses": 10,
                "tool_calls": 10,
            },
            {
                "date": today,
                "model": "claude-sonnet-4-5",
                "display_name": "Claude Sonnet 4.5",
                "source": "App",
                "input_tokens": 200_000,
                "output_tokens": 40_000,
                "cache_read_tokens": 300_000,
                "total_tokens": 540_000,
                "cache_share": 0.6,
                "responses": 10,
                "tool_calls": 10,
            },
        ],
        hourly_buckets=[],
    )
    p_a["member"]["primary_account"]["quota"] = canonical_quota
    p_a["member"]["accounts"][0]["quota"] = canonical_quota
    assert client.post("/api/v1/usage/push", json=p_a, headers=AUTH_HEADER).status_code == 200

    # User B: 330K Gemini 2.5 Pro + 180K Claude Sonnet 4.5
    p_b = make_payload(
        device_id="dev-b-wk",
        email="b-wk@gmail.com",
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-pro",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 110_000,
                "output_tokens": 20_000,
                "cache_read_tokens": 200_000,
                "total_tokens": 330_000,
                "cache_share": 0.645,
                "responses": 10,
                "tool_calls": 10,
            },
            {
                "date": today,
                "model": "claude-sonnet-4-5",
                "display_name": "Claude Sonnet 4.5",
                "source": "App",
                "input_tokens": 60_000,
                "output_tokens": 20_000,
                "cache_read_tokens": 100_000,
                "total_tokens": 180_000,
                "cache_share": 0.625,
                "responses": 5,
                "tool_calls": 5,
            },
        ],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=p_b, headers=AUTH_HEADER).status_code == 200

    # Legacy 5h-only pool for User A
    legacy_quota = {
        "observed_at": obs,
        "buckets": [
            {"bucket_id": "gemini_pro", "label": "Gemini Pro", "window": "5h", "remaining_fraction": 0.99, "reset_time": reset_5h}
        ],
    }
    p_old = make_payload(
        device_id="dev-a-old",
        email="a-old@gmail.com",
        daily_buckets=[
            {
                "date": today,
                "model": "gemini-2.5-flash",
                "display_name": "Gemini 2.5 Flash",
                "source": "App",
                "input_tokens": 50_000,
                "output_tokens": 10_000,
                "cache_read_tokens": 40_000,
                "total_tokens": 100_000,
                "cache_share": 0.44,
                "responses": 3,
                "tool_calls": 2,
            }
        ],
        hourly_buckets=[],
    )
    p_old["member"]["primary_account"]["quota"] = legacy_quota
    p_old["member"]["accounts"][0]["quota"] = legacy_quota
    assert client.post("/api/v1/usage/push", json=p_old, headers=AUTH_HEADER).status_code == 200

    # Verify via regular viewer /api/dashboard/my
    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    assert client.post("/api/auth/viewer-select", json={"username": "小明"}).status_code == 200

    my = client.get("/api/dashboard/my?range=week").json()
    sub_by_id = {s["pool_id"]: s for s in my["subscriptions"]}
    wk = sub_by_id[pool_id]["weekly_quota"]

    assert wk["has_weekly_quota"] is True
    assert wk["weekly_subscription_cost"] == 58.33
    assert len(wk["buckets"]) == 2
    assert len(wk["five_hour_buckets"]) == 2

    by_label = {b["label"]: b for b in wk["buckets"]}
    gem = by_label["Gemini Models"]
    cg = by_label["Claude and GPT models"]

    # Gemini: 660k logged at 33% used -> 2,000,000 full week; A=50% of used (16.5% of week), B=50% of used (16.5% of week)
    assert gem["used_fraction"] == 0.33
    assert gem["cycle_tokens"] == 660_000
    assert gem["estimated_full_week_tokens"] == 2_000_000
    assert gem["estimated_full_week_api_cost_usd"] is not None and gem["estimated_full_week_api_cost_usd"] > 0
    gem_segs = {s["user_name"]: s for s in gem["segments"]}
    assert gem_segs["小明"]["share_of_used"] == 0.5
    assert gem_segs["小明"]["share_of_quota"] == 0.165
    assert gem_segs["小红"]["share_of_used"] == 0.5
    assert gem_segs["小红"]["share_of_quota"] == 0.165

    # Claude/GPT: 720k logged at 36% used -> 2,000,000 full week; A=75% of used (27% of week), B=25% of used (9% of week)
    assert cg["used_fraction"] == 0.36
    assert cg["cycle_tokens"] == 720_000
    assert cg["estimated_full_week_tokens"] == 2_000_000
    cg_segs = {s["user_name"]: s for s in cg["segments"]}
    assert cg_segs["小明"]["share_of_used"] == 0.75
    assert cg_segs["小明"]["share_of_quota"] == 0.27
    assert cg_segs["小红"]["share_of_used"] == 0.25
    assert cg_segs["小红"]["share_of_quota"] == 0.09

    # Combined full-week estimate: 2,000,000 + 2,000,000 = 4,000,000 tokens
    assert wk["cycle_total_tokens"] == 1_380_000
    assert wk["estimated_full_week_tokens"] == 4_000_000
    assert wk["is_partial_estimate"] is False
    assert wk["overall_used_fraction"] is wk["overall_remaining_fraction"] is None
    assert all(p["share_of_weekly_quota"] is None for p in wk["participants"])

    # Legacy 5h-only pool gracefully disables weekly extrapolation while retaining 5h buckets
    wk_old = sub_by_id[pool_legacy_id]["weekly_quota"]
    assert wk_old["has_weekly_quota"] is False
    assert wk_old["estimated_full_week_tokens"] is None
    assert wk_old["estimated_full_week_api_cost_usd"] is None
    assert len(wk_old["five_hour_buckets"]) == 1


def test_weekly_quota_decoupled_from_source_filter_and_handles_multidevice_boundary_and_cross_cycles(client: TestClient):
    """
    Regression coverage for P0-1, P0-2, P1-5, P1-6, P2-2, P2-3:
      1. source=CLI / source=App filter must NOT alter weekly_quota estimates, segments, or weekly AA.
      2. Multi-device boundary day: Device A has hourly on start_date while Device B only has daily -> Device B is NOT dropped.
      3. Cross-reset-day weekly buckets (Gemini reset 1d ago, Claude reset 5d ago) must NOT pull Gemini's
         pre-reset tokens from 3d ago into cycle_total_tokens (cycle_total_tokens <= estimated_full_week_tokens).
      4. Partial estimate sets effective_cost_per_million_tokens = None.
      5. All-expired pool returns min_remaining_fraction = None, and stale 7d-old dead quota_summary
         does not shadow an active 5h snapshot.
    """
    from app.pricing import classify_quota_family
    from app.tiers import infer_account_plan_type

    # P1-6 / P2-2 unit checks
    assert classify_quota_family("3p-weekly", "Third-Party") == "claude_gpt"
    assert classify_quota_family("third_party_models", None) == "claude_gpt"
    assert classify_quota_family("foo3pbar", None) == "other"
    assert infer_account_plan_type("g1-pro-tier", "Google AI Pro 5x") == "pro"
    assert infer_account_plan_type("promo-tier", "Production Plan") is None
    assert infer_account_plan_type("g1-ultra-tier", "Google AI Ultra 5x") == "ultra_5x"

    now = datetime.now(TZ)
    today = now.date().isoformat()
    yesterday = (now - timedelta(days=1)).date().isoformat()
    three_days_ago = (now - timedelta(days=3)).date().isoformat()
    five_days_ago = (now - timedelta(days=5)).date().isoformat()
    # Boundary hour on yesterday (after cycle_start for Gemini, which resets in 6d -> started 1d ago)
    # Use a fixed safe hour on yesterday & 5 days ago so hourly vs daily split is deterministic.
    yest_start_dt = (now - timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    yest_hour_after = yest_start_dt.isoformat(timespec="seconds")
    gem_reset_iso = (yest_start_dt + timedelta(days=7)).isoformat(timespec="seconds")  # cycle_start == yest_start_dt
    cg_reset_iso = (now + timedelta(days=2)).isoformat(timespec="seconds")  # cycle_start == now - 5 days

    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    u_a = client.post("/api/admin/users", json={"name": "边界A", "color": "indigo"}).json()["id"]
    u_b = client.post("/api/admin/users", json={"name": "边界B", "color": "emerald"}).json()["id"]

    pool_main = client.post(
        "/api/admin/pools",
        json={"name": "跨周期主池", "plan_type": "ultra_20x", "monthly_cost": 240.0, "cost_currency": "USD"},
    ).json()["id"]
    pool_partial = client.post(
        "/api/admin/pools",
        json={"name": "部分估算池", "plan_type": "ultra_5x", "monthly_cost": 120.0, "cost_currency": "USD"},
    ).json()["id"]
    pool_expired = client.post(
        "/api/admin/pools",
        json={"name": "全过期池", "plan_type": "pro"},
    ).json()["id"]

    client.post("/api/admin/accounts", json={"email": "main-a@gmail.com", "role": "primary", "pool_id": pool_main, "default_user_id": u_a})
    client.post("/api/admin/accounts", json={"email": "main-b@gmail.com", "role": "family_member", "pool_id": pool_main, "default_user_id": u_b})
    client.post("/api/admin/accounts", json={"email": "part-a@gmail.com", "role": "primary", "pool_id": pool_partial, "default_user_id": u_a})
    client.post("/api/admin/accounts", json={"email": "exp-old@gmail.com", "role": "primary", "pool_id": pool_expired, "default_user_id": u_a})
    client.post("/api/admin/accounts", json={"email": "exp-live5h@gmail.com", "role": "family_member", "pool_id": pool_expired, "default_user_id": u_b})

    def mk_daily(day: str, model: str, disp: str, source: str, tokens: int) -> dict:
        return {
            "date": day,
            "model": model,
            "display_name": disp,
            "source": source,
            "input_tokens": tokens // 2,
            "output_tokens": tokens // 4,
            "cache_read_tokens": tokens - (tokens // 2) - (tokens // 4),
            "total_tokens": tokens,
            "cache_share": 0.33,
            "responses": 5,
            "tool_calls": 5,
        }

    def mk_hourly(bucket_iso: str, model: str, disp: str, source: str, tokens: int) -> dict:
        b = mk_daily(today, model, disp, source, tokens)
        b.pop("date")
        b["bucket_start"] = bucket_iso
        return b

    # Device A (hourly + daily on boundary day `yesterday`, PLUS old-cycle Gemini 500k on `three_days_ago`, PLUS CLI Claude on `three_days_ago`):
    # - Gemini active cycle [yesterday_hour, now]: Device A has 100k (App, hourly on yesterday) + Device B has 100k (CLI, daily-only on yesterday) = 200k!
    # - Gemini pre-reset (3 days ago): Device A had 500k -> MUST NOT enter Gemini cycle_tokens OR pool cycle_total_tokens!
    # - Claude active cycle [5 days ago, now]: Device A has 300k (CLI, 3 days ago) + Device B has 100k (App, today) = 400k!
    p_main_a = make_payload(
        device_id="dev-main-a",
        email="main-a@gmail.com",
        quota={
            "observed_at": (now - timedelta(minutes=1)).isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [
                {
                    "bucket_id": "gemini:weekly",
                    "label": "Gemini Models",
                    "window": "weekly",
                    "remaining_fraction": 0.80,  # 20% used -> 200k / 0.20 = 1,000,000
                    "reset_time": gem_reset_iso,
                },
                {
                    "bucket_id": "3p-weekly",
                    "label": "Third-Party",
                    "window": "weekly",
                    "remaining_fraction": 0.60,  # 40% used -> 400k / 0.40 = 1,000,000
                    "reset_time": cg_reset_iso,
                },
            ],
        },
        daily_buckets=[
            mk_daily(three_days_ago, "gemini-2.5-pro", "Gemini 2.5 Pro", "App", 500_000),
            mk_daily(yesterday, "gemini-2.5-pro", "Gemini 2.5 Pro", "App", 100_000),
            mk_daily(three_days_ago, "claude-sonnet-4-5", "Claude Sonnet 4.5", "CLI", 300_000),
        ],
        hourly_buckets=[
            mk_hourly(yest_hour_after, "gemini-2.5-pro", "Gemini 2.5 Pro", "App", 100_000),
        ],
    )
    # Device B has ONLY daily rows on boundary day `yesterday` (no hourly rows at all!) + App Claude today.
    p_main_b = make_payload(
        device_id="dev-main-b",
        email="main-b@gmail.com",
        daily_buckets=[
            mk_daily(yesterday, "gemini-2.5-pro", "Gemini 2.5 Pro", "CLI", 100_000),
            mk_daily(today, "claude-sonnet-4-5", "Claude Sonnet 4.5", "App", 100_000),
        ],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=p_main_a, headers=AUTH_HEADER).status_code == 200
    assert client.post("/api/v1/usage/push", json=p_main_b, headers=AUTH_HEADER).status_code == 200

    # Pool Partial: Gemini 20% used (with tokens), Claude 0% used (no estimate) -> is_partial_estimate=True -> effective_cost_per_million_tokens=None!
    p_part = make_payload(
        device_id="dev-part-a",
        email="part-a@gmail.com",
        quota={
            "observed_at": (now - timedelta(minutes=1)).isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [
                {
                    "bucket_id": "gemini:weekly",
                    "label": "Gemini Models",
                    "window": "weekly",
                    "remaining_fraction": 0.80,
                    "reset_time": gem_reset_iso,
                },
                {
                    "bucket_id": "claude_gpt:weekly",
                    "label": "Claude and GPT models",
                    "window": "weekly",
                    "remaining_fraction": 1.0,
                    "reset_time": cg_reset_iso,
                },
            ],
        },
        daily_buckets=[mk_daily(today, "gemini-2.5-pro", "Gemini 2.5 Pro", "App", 200_000)],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=p_part, headers=AUTH_HEADER).status_code == 200

    # Pool Expired: dead 7d-old quota_summary (all expired) + fresh active 5h snapshot from another account -> must NOT be shadowed!
    p_exp_dead = make_payload(
        device_id="dev-exp-old",
        email="exp-old@gmail.com",
        quota={
            "observed_at": (now - timedelta(days=7)).isoformat(timespec="seconds"),
            "source": "quota_summary",
            "buckets": [
                {
                    "bucket_id": "gemini:weekly",
                    "label": "Gemini Models",
                    "window": "weekly",
                    "remaining_fraction": 0.10,
                    "reset_time": (now - timedelta(days=2)).isoformat(timespec="seconds"),
                },
            ],
        },
        daily_buckets=[],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=p_exp_dead, headers=AUTH_HEADER).status_code == 200

    # First check when ONLY the expired account exists -> min_remaining_fraction must be None (NOT 1.0)!
    ov_only_exp = client.get("/api/dashboard/overview?range=today").json()
    exp_pool_before = next(p for p in ov_only_exp["pools"] if p["id"] == pool_expired)
    assert exp_pool_before["live_quota"]["min_remaining_fraction"] is None

    # Now push a fresh active 5h snapshot on exp-live5h -> dead 7d canonical summary must not shadow it!
    p_exp_live = make_payload(
        device_id="dev-exp-live5h",
        email="exp-live5h@gmail.com",
        quota={
            "observed_at": (now - timedelta(minutes=2)).isoformat(timespec="seconds"),
            "source": "model_configs_fallback",
            "buckets": [
                {
                    "bucket_id": "gemini-5h",
                    "label": "Gemini Models",
                    "window": "5h",
                    "remaining_fraction": 0.75,
                    "reset_time": (now + timedelta(hours=3)).isoformat(timespec="seconds"),
                },
            ],
        },
        daily_buckets=[],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=p_exp_live, headers=AUTH_HEADER).status_code == 200

    # Check overview across source=all, source=CLI, source=App -> weekly_quota MUST stay 100% identical!
    ov_all = client.get("/api/dashboard/overview?range=7d&source=all").json()
    ov_cli = client.get("/api/dashboard/overview?range=7d&source=CLI").json()
    ov_app = client.get("/api/dashboard/overview?range=7d&source=App").json()

    wk_all = next(p for p in ov_all["pools"] if p["id"] == pool_main)["weekly_quota"]
    wk_cli = next(p for p in ov_cli["pools"] if p["id"] == pool_main)["weekly_quota"]
    wk_app = next(p for p in ov_app["pools"] if p["id"] == pool_main)["weekly_quota"]

    assert wk_cli["estimated_full_week_tokens"] == wk_all["estimated_full_week_tokens"] == 2_000_000
    assert wk_app["estimated_full_week_tokens"] == wk_all["estimated_full_week_tokens"]
    assert wk_cli["cycle_total_tokens"] == wk_app["cycle_total_tokens"] == wk_all["cycle_total_tokens"] == 600_000
    assert wk_all["cycle_total_tokens"] <= wk_all["estimated_full_week_tokens"]
    assert wk_cli["participants"] == wk_app["participants"] == wk_all["participants"]

    by_fam = {b["family"]: b for b in wk_all["buckets"]}
    # Multi-device boundary day: Device A (100k hourly) + Device B (100k daily-only) = 200k; pre-reset 500k excluded!
    assert by_fam["gemini"]["cycle_tokens"] == 200_000
    assert by_fam["gemini"]["estimated_full_week_tokens"] == 1_000_000
    gem_segs = {s["user_name"]: s["tokens"] for s in by_fam["gemini"]["segments"]}
    assert gem_segs == {"边界A": 100_000, "边界B": 100_000}
    # 3p bucket mapped to claude_gpt: Device A 300k CLI + Device B 100k App = 400k!
    assert by_fam["claude_gpt"]["cycle_tokens"] == 400_000
    assert by_fam["claude_gpt"]["estimated_full_week_tokens"] == 1_000_000

    # Partial estimate pool must have effective_cost_per_million_tokens == None
    wk_part = next(p for p in ov_all["pools"] if p["id"] == pool_partial)["weekly_quota"]
    assert wk_part["is_partial_estimate"] is True
    assert wk_part["effective_cost_per_million_tokens"] is None

    # Expired pool now surfaces active 5h snapshot (0.75) instead of dead 7d-old summary
    exp_pool_after = next(p for p in ov_all["pools"] if p["id"] == pool_expired)
    assert exp_pool_after["live_quota"]["min_remaining_fraction"] == 0.75

    # Viewer privacy check on range=all: Viewer B's earliest date is `yesterday`, NEVER `five_days_ago` or `three_days_ago`!
    p_old_other = make_payload(
        device_id="dev-other-ancient",
        email="ancient@gmail.com",
        daily_buckets=[mk_daily(five_days_ago, "gemini-2.5-pro", "Gemini 2.5 Pro", "App", 50_000)],
        hourly_buckets=[],
    )
    assert client.post("/api/v1/usage/push", json=p_old_other, headers=AUTH_HEADER).status_code == 200

    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    assert client.post("/api/auth/viewer-select", json={"user_id": u_b}).status_code == 200

    my_all = client.get("/api/dashboard/my?range=all").json()
    assert my_all["range"]["from"] == yesterday
    # Also verify source=CLI on /api/dashboard/my and /api/dashboard/pools/{id} keeps weekly_quota unchanged!
    my_cli = client.get("/api/dashboard/my?range=7d&source=CLI").json()
    my_main_wk = next(s for s in my_cli["subscriptions"] if s["pool_id"] == pool_main)["weekly_quota"]
    assert my_main_wk["cycle_total_tokens"] == 600_000
    assert my_main_wk["estimated_full_week_tokens"] == 2_000_000
    assert my_main_wk["observed_from_email"] is None

    pool_det_cli = client.get(f"/api/dashboard/pools/{pool_main}?range=7d&source=CLI").json()
    assert pool_det_cli["pool"]["primary_account_id"] is None
    assert pool_det_cli["pool"]["primary_account_email"] is None
    assert pool_det_cli["pool"]["live_quota"]["observed_from_account_id"] is None
    assert pool_det_cli["pool"]["live_quota"]["observed_from_email"] is None
    assert pool_det_cli["pool"]["live_quota"]["observed_from_device_id"] is None
    assert all(b["by_account"] == {} for b in pool_det_cli["series"]["buckets"])
    det_wk = pool_det_cli["pool"]["weekly_quota"]
    assert det_wk["cycle_total_tokens"] == 600_000
    assert det_wk["estimated_full_week_tokens"] == 2_000_000
    assert next(p for p in det_wk["participants"] if p["user_id"] == u_b)["is_self"] is True


def test_rolling_24h_range_across_endpoints(client: TestClient):
    now = datetime.now(TZ).replace(minute=0, second=0, microsecond=0)
    h_now = now.isoformat(timespec="seconds")
    h_20h_ago = (now - timedelta(hours=20)).isoformat(timespec="seconds")
    h_23h_ago = (now - timedelta(hours=23)).isoformat(timespec="seconds")
    h_24h_ago = (now - timedelta(hours=24)).isoformat(timespec="seconds")
    h_30h_ago = (now - timedelta(hours=30)).isoformat(timespec="seconds")

    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    uid = client.post("/api/admin/users", json={"name": "二十四小时", "color": "indigo"}).json()["id"]
    pid = client.post("/api/admin/pools", json={"name": "24h池", "plan_type": "ultra", "color": "indigo"}).json()["id"]
    client.post("/api/admin/accounts", json={"email": "u24@gmail.com", "role": "primary", "pool_id": pid})

    def mk_hourly(bucket_start: str, total: int) -> dict:
        return {
            "bucket_start": bucket_start,
            "model": "gemini-2.5-pro",
            "display_name": "Gemini 2.5 Pro",
            "source": "App",
            "input_tokens": total // 2,
            "output_tokens": total // 4,
            "cache_read_tokens": total - total // 2 - total // 4,
            "total_tokens": total,
            "cache_share": 0.33,
            "responses": 1,
            "tool_calls": 2,
        }

    payload = make_payload(
        device_id="dev-24h-1",
        email="u24@gmail.com",
        daily_buckets=[],
        hourly_buckets=[
            mk_hourly(h_30h_ago, 999_000),  # outside 24h
            mk_hourly(h_24h_ago, 500_000),  # exactly 24h ago -> outside 24-slot rolling window [now-23h, now]
            mk_hourly(h_23h_ago, 100_000),  # oldest included slot
            mk_hourly(h_20h_ago, 200_000),
            mk_hourly(h_now, 300_000),      # current slot
        ],
        hourly_prompts=[
            {"bucket_start": h_24h_ago, "source": "App", "user_prompts": 9},
            {"bucket_start": h_23h_ago, "source": "App", "user_prompts": 2},
            {"bucket_start": h_now, "source": "App", "user_prompts": 3},
        ],
    )
    assert client.post("/api/v1/usage/push", json=payload, headers=AUTH_HEADER).status_code == 200
    assert client.patch("/api/admin/devices/dev-24h-1", json={"user_id": uid}).status_code == 200

    ov = client.get("/api/dashboard/overview?range=24h").json()
    assert ov["range"]["key"] == "24h"
    assert ov["overall"]["total_tokens"] == 600_000
    assert ov["overall"]["user_prompts"] == 5
    assert ov["series"]["unit"] == "hour"
    assert len(ov["series"]["buckets"]) == 24
    assert ov["series"]["buckets"][0]["key"] == h_23h_ago
    assert ov["series"]["buckets"][0]["total_tokens"] == 100_000
    assert ov["series"]["buckets"][-1]["key"] == h_now
    assert ov["series"]["buckets"][-1]["is_current"] is True
    assert ov["series"]["buckets"][-1]["total_tokens"] == 300_000
    assert all(not b["is_future"] for b in ov["series"]["buckets"])

    pool_det = client.get(f"/api/dashboard/pools/{pid}?range=24h").json()
    assert pool_det["overall"]["total_tokens"] == 600_000
    assert len(pool_det["series"]["buckets"]) == 24

    user_det = client.get(f"/api/dashboard/users/{uid}?range=24h").json()
    assert user_det["overall"]["total_tokens"] == 600_000
    assert len(user_det["series"]["buckets"]) == 24

    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    assert client.post("/api/auth/viewer-select", json={"user_id": uid}).status_code == 200
    my_24h = client.get("/api/dashboard/my?range=24h").json()
    assert my_24h["range"]["key"] == "24h"
    assert my_24h["overall"]["total_tokens"] == 600_000
    assert len(my_24h["series"]["buckets"]) == 24


def test_user_pool_badge_weekly_quota_fields_parity(client: TestClient):
    now = datetime.now(TZ)
    today = date_offset(0)
    obs = (now - timedelta(minutes=2)).isoformat(timespec="seconds")
    reset_active = (now + timedelta(days=4)).isoformat(timespec="seconds")
    reset_expired = (now - timedelta(hours=2)).isoformat(timespec="seconds")

    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    u_active = client.post("/api/admin/users", json={"name": "主力", "color": "indigo"}).json()["id"]
    u_zero = client.post("/api/admin/users", json={"name": "零用量", "color": "sky"}).json()["id"]

    p_active = client.post(
        "/api/admin/pools",
        json={"name": "周限活跃池", "plan_type": "ultra_5x", "monthly_cost": 100.0, "cost_currency": "USD"},
    ).json()["id"]
    p_no_wk = client.post(
        "/api/admin/pools",
        json={"name": "无周限池", "plan_type": "pro", "monthly_cost": 20.0, "cost_currency": "USD"},
    ).json()["id"]
    p_expired = client.post(
        "/api/admin/pools",
        json={"name": "已过期周限池", "plan_type": "ultra", "monthly_cost": 50.0, "cost_currency": "USD"},
    ).json()["id"]

    client.post("/api/admin/accounts", json={"email": "act1@gmail.com", "role": "primary", "pool_id": p_active, "default_user_id": u_active})
    client.post("/api/admin/accounts", json={"email": "act2@gmail.com", "role": "family_member", "pool_id": p_active, "default_user_id": u_zero})
    client.post("/api/admin/accounts", json={"email": "nowk@gmail.com", "role": "primary", "pool_id": p_no_wk, "default_user_id": u_active})
    client.post("/api/admin/accounts", json={"email": "exp@gmail.com", "role": "primary", "pool_id": p_expired, "default_user_id": u_active})

    def push(dev: str, email: str, tok: int, quota: dict | None = None):
        payload = make_payload(
            device_id=dev,
            email=email,
            daily_buckets=[
                {
                    "date": today,
                    "model": "gemini-2.5-pro",
                    "display_name": "Gemini 2.5 Pro",
                    "source": "App",
                    "input_tokens": tok // 2,
                    "output_tokens": tok // 4,
                    "cache_read_tokens": tok - tok // 2 - tok // 4,
                    "total_tokens": tok,
                    "cache_share": 0.33,
                    "responses": 5,
                    "tool_calls": 5,
                }
            ],
            hourly_buckets=[],
        )
        if quota is not None:
            payload["member"]["primary_account"]["quota"] = quota
            payload["member"]["accounts"][0]["quota"] = quota
        assert client.post("/api/v1/usage/push", json=payload, headers=AUTH_HEADER).status_code == 200

    # Pool active: 10% used (90% remaining), u_active uses 100% of used -> weekly_quota_share == 0.1
    push(
        "dev-act-1",
        "act1@gmail.com",
        100_000,
        {
            "observed_at": obs,
            "source": "quota_summary",
            "buckets": [
                {
                    "bucket_id": "gemini:weekly",
                    "label": "Gemini Models",
                    "window": "weekly",
                    "remaining_fraction": 0.90,
                    "reset_time": reset_active,
                }
            ],
        },
    )
    # Pool without weekly quota (5h only)
    push(
        "dev-nowk",
        "nowk@gmail.com",
        50_000,
        {
            "observed_at": obs,
            "source": "live",
            "buckets": [
                {
                    "bucket_id": "gemini:5h",
                    "label": "Gemini Models",
                    "window": "5h",
                    "remaining_fraction": 0.80,
                    "reset_time": reset_active,
                }
            ],
        },
    )
    # Pool with expired weekly bucket
    push(
        "dev-exp",
        "exp@gmail.com",
        50_000,
        {
            "observed_at": obs,
            "source": "quota_summary",
            "buckets": [
                {
                    "bucket_id": "gemini:weekly",
                    "label": "Gemini Models",
                    "window": "weekly",
                    "remaining_fraction": 0.50,
                    "reset_time": reset_expired,
                }
            ],
        },
    )

    assert client.patch("/api/admin/devices/dev-act-1", json={"user_id": u_active}).status_code == 200
    assert client.patch("/api/admin/devices/dev-nowk", json={"user_id": u_active}).status_code == 200
    assert client.patch("/api/admin/devices/dev-exp", json={"user_id": u_active}).status_code == 200

    ov = client.get("/api/dashboard/overview?range=week").json()
    ov_users = {u["id"]: u for u in ov["users"]}

    for uid in (u_active, u_zero):
        ov_pools = {p["pool_id"]: p for p in ov_users[uid]["pools"]}
        det = client.get(f"/api/dashboard/users/{uid}?range=week").json()
        det_pools = {p["pool_id"]: p for p in det["pools"]}
        assert set(ov_pools.keys()) == set(det_pools.keys())
        for pid in ov_pools:
            for key in ("weekly_quota_share", "pool_weekly_used_fraction", "pool_weekly_remaining_fraction"):
                assert ov_pools[pid][key] == det_pools[pid][key]

    act_pools = {p["pool_id"]: p for p in ov_users[u_active]["pools"]}
    assert act_pools[p_active]["weekly_quota_share"] == pytest.approx(0.1, abs=1e-4)
    assert act_pools[p_active]["pool_weekly_used_fraction"] == pytest.approx(0.1, abs=1e-4)
    assert act_pools[p_active]["pool_weekly_remaining_fraction"] == pytest.approx(0.9, abs=1e-4)
    assert act_pools[p_no_wk]["weekly_quota_share"] is None
    assert act_pools[p_no_wk]["pool_weekly_used_fraction"] is None
    assert act_pools[p_no_wk]["pool_weekly_remaining_fraction"] is None
    assert act_pools[p_expired]["weekly_quota_share"] == 0.0
    assert act_pools[p_expired]["pool_weekly_used_fraction"] == 0.0
    assert act_pools[p_expired]["pool_weekly_remaining_fraction"] == 1.0

    zero_pools = {p["pool_id"]: p for p in ov_users[u_zero]["pools"]}
    assert zero_pools[p_active]["weekly_quota_share"] == 0.0
    assert zero_pools[p_active]["pool_weekly_used_fraction"] == pytest.approx(0.1, abs=1e-4)
    assert zero_pools[p_active]["pool_weekly_remaining_fraction"] == pytest.approx(0.9, abs=1e-4)




