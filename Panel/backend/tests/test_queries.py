from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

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

    # Switch to viewer: emails must be masked!
    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200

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
    # Live quota snapshot propagated from sub1 onto Pool 1, email masked for viewer!
    assert p1["live_quota"] is not None
    assert p1["live_quota"]["observed_from_email"] == "su***@gmail.com"
    assert p1["live_quota"]["buckets"][0]["remaining_fraction"] == 0.35
    assert p1["primary_account_email"] == "ow***@gmail.com"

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

    # 4. Hiding Pool 2 must NOT leak owner2@gmail.com into unassigned_pool or non-admin user_detail, while conserving total!
    assert client.patch(f"/api/admin/pools/{ids['pool2_id']}", json={"is_hidden": True}).status_code == 200
    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200

    ov_hp = client.get("/api/dashboard/overview?range=today").json()
    assert ov_hp["fleet"]["pool_count"] == 1
    assert ov_hp["fleet"]["unassigned_account_count"] == 0
    assert ov_hp["overall"]["total_tokens"] == 1_000_000
    assert ov_hp["pools"][0]["usage"]["total_tokens"] == 900_000
    assert ov_hp["unassigned_pool"]["usage"]["total_tokens"] == 100_000
    # Hidden pool account email must NOT be leaked inside unassigned_pool.accounts
    assert all(a["email"] is None or "ow***" not in a["email"] for a in ov_hp["unassigned_pool"]["accounts"])
    assert any(a["id"] == -1 for a in ov_hp["unassigned_pool"]["accounts"])

    # Viewer opening Alice's user_detail must NOT see hidden Pool 2's ID (which would 404 on click).
    alice_det = client.get(f"/api/dashboard/users/{ids['alice_id']}?range=today").json()
    assert alice_det["user"]["account_count"] == 2
    assert all(p["pool_id"] != ids["pool2_id"] for p in alice_det["pools"])
    assert client.get(f"/api/dashboard/pools/{ids['pool2_id']}?range=today").status_code == 404
