from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import date_offset, make_payload


AUTH_HEADER = {"Authorization": "Bearer group-secret-token-789"}


def _seed_carpool(client: TestClient) -> None:
    today = date_offset(0)
    # Member A (heavy output generator, App + CLI)
    p_a = make_payload(
        device_id="dev-a-1",
        email="alice@gmail.com",
        display_name="Alice",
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
        daily_prompts=[
            {"date": today, "source": "App", "user_prompts": 8},
            {"date": today, "source": "CLI", "user_prompts": 4},
        ],
    )
    # Member B (heavy cache reader)
    p_b = make_payload(
        device_id="dev-b-1",
        email="bob@gmail.com",
        display_name="Bob",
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
        daily_prompts=[{"date": today, "source": "App", "user_prompts": 10}],
    )
    # Member C (small usage)
    p_c = make_payload(
        device_id="dev-c-1",
        email="c@gmail.com",
        display_name="Charlie",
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
        daily_prompts=[{"date": today, "source": "CLI", "user_prompts": 2}],
    )
    for payload in (p_a, p_b, p_c):
        assert client.post("/api/v1/usage/push", json=payload, headers=AUTH_HEADER).status_code == 200


def test_overview_ranking_source_filter_email_masking_and_series(client: TestClient):
    _seed_carpool(client)

    # Viewer login: emails must be masked!
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    ov = client.get("/api/dashboard/overview?range=today&source=all").json()
    assert ov["overall"]["total_tokens"] == 1_000_000
    assert ov["overall"]["user_prompts"] == 24
    assert ov["series"]["unit"] == "hour"
    assert len(ov["series"]["buckets"]) == 24

    # Ranked by total_tokens: Bob (600k), Alice (300k), Charlie (100k).
    names = [m["name"] for m in ov["members"]]
    assert names == ["Bob", "Alice", "Charlie"]
    assert ov["members"][0]["email"] == "bo***@gmail.com"
    assert ov["members"][1]["email"] == "al***@gmail.com"
    assert ov["members"][2]["email"] == "***@gmail.com"
    assert abs(ov["members"][0]["share"] - 0.6) < 1e-6

    # Filter by CLI source: Alice (100k) + Charlie (100k) = 200k.
    cli_ov = client.get("/api/dashboard/overview?range=today&source=CLI").json()
    assert cli_ov["overall"]["total_tokens"] == 200_000
    assert cli_ov["overall"]["user_prompts"] == 6

    # Admin login: sees full unmasked emails!
    assert client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200
    admin_ov = client.get("/api/dashboard/overview?range=today").json()
    assert admin_ov["members"][0]["email"] == "bob@gmail.com"
    assert admin_ov["members"][1]["email"] == "alice@gmail.com"


def test_aa_cost_split_modes_and_quota_alerts(client: TestClient):
    _seed_carpool(client)
    assert client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200

    # Configure $100/mo plan cost (total_tokens mode) + daily limit 500k + group limit 900k.
    res = client.patch(
        "/api/admin/settings",
        json={
            "monthly_plan_cost": 100.0,
            "cost_currency": "USD",
            "cost_split_mode": "total_tokens",
            "daily_member_token_limit": 500_000,
            "group_monthly_token_limit": 900_000,
        },
    )
    assert res.status_code == 200

    ov = client.get("/api/dashboard/overview?range=month").json()
    # Exact sum == $100.00: Bob 60%, Alice 30%, Charlie 10%
    costs = {m["name"]: m["estimated_cost"] for m in ov["members"]}
    assert costs == {"Bob": 60.0, "Alice": 30.0, "Charlie": 10.0}
    assert round(sum(costs.values()), 2) == 100.0

    # Quota alerts: Bob (600k / 500k) exceeded, Alice (300k / 500k) ok, group (1M / 900k) exceeded.
    by_name = {m["name"]: m for m in ov["members"]}
    assert by_name["Bob"]["daily_quota"]["level"] == "exceeded"
    assert by_name["Alice"]["daily_quota"]["level"] == "ok"
    assert ov["group"]["group_monthly_quota"]["level"] == "exceeded"

    # Switch to weighted_usage mode: Alice (heavy output) should now bear much larger cost share than Bob!
    res_w = client.patch("/api/admin/settings", json={"cost_split_mode": "weighted_usage"})
    assert res_w.status_code == 200
    ov_w = client.get("/api/dashboard/overview?range=month").json()
    costs_w = {m["name"]: m["estimated_cost"] for m in ov_w["members"]}
    assert round(sum(costs_w.values()), 2) == 100.0
    assert costs_w["Alice"] > costs_w["Bob"]


def test_member_detail_and_custom_range_validation(client: TestClient):
    _seed_carpool(client)
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    ov = client.get("/api/dashboard/overview?range=today").json()
    alice_id = next(m["id"] for m in ov["members"] if m["name"] == "Alice")

    detail = client.get(f"/api/dashboard/members/{alice_id}?range=today").json()
    assert detail["member"]["name"] == "Alice"
    assert detail["overall"]["total_tokens"] == 300_000
    assert len(detail["devices"]) == 1
    assert len(detail["models"]) == 2
    assert len(detail["sources"]) == 2

    # Invalid custom range -> 400
    bad = client.get("/api/dashboard/overview?range=custom&from=2026-11-30&to=2026-11-01")
    assert bad.status_code == 400
    assert "error" in bad.json()
