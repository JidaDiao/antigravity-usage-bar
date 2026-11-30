from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import make_payload


AUTH_HEADER = {"Authorization": "Bearer group-secret-token-789"}


def test_ingest_auth_rejects_missing_or_wrong_token_and_supports_member_tokens(client: TestClient):
    payload = make_payload(device_id="dev-tok-1", email=None, display_name=None)

    assert client.post("/api/v1/usage/push", json=payload).status_code == 401
    assert (
        client.post(
            "/api/v1/usage/push",
            json=payload,
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 401
    )

    # Seed one member with group token, then log in as admin and mint a bound per-member token.
    seed = make_payload(device_id="dev-owner", email="owner@example.com", display_name="Owner")
    r_seed = client.post("/api/v1/usage/push", json=seed, headers=AUTH_HEADER)
    owner_member_id = r_seed.json()["member_id"]

    assert client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200
    created = client.post(
        "/api/admin/tokens",
        json={"name": "Owner Linux Token", "bound_member_id": owner_member_id},
    )
    assert created.status_code == 200
    member_token = created.json()["token"]
    token_id = created.json()["id"]
    assert created.json()["import_uri"].startswith("agy-sync://v1?")
    assert member_token in created.json()["import_uri"]
    assert "agy-usage sync import" in created.json()["linux_import_command"]

    # Push from an email-less device using the bound member token -> attributed to owner_member_id!
    res = client.post(
        "/api/v1/usage/push",
        json=payload,
        headers={"Authorization": f"Bearer {member_token}"},
    )
    assert res.status_code == 200
    assert res.json()["member_id"] == owner_member_id

    # Revoke the token -> subsequent push must fail with 401.
    assert client.delete(f"/api/admin/tokens/{token_id}").status_code == 200
    res_revoked = client.post(
        "/api/v1/usage/push",
        json=make_payload(device_id="dev-tok-1"),
        headers={"Authorization": f"Bearer {member_token}"},
    )
    assert res_revoked.status_code == 401


def test_viewer_cannot_access_admin_and_password_change_invalidates_old_sessions(app):
    viewer_client = TestClient(app)
    admin_client = TestClient(app)

    assert viewer_client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    assert viewer_client.get("/api/dashboard/overview").status_code == 200
    assert viewer_client.get("/api/admin/settings").status_code == 403

    assert admin_client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200
    assert admin_client.get("/api/admin/settings").status_code == 200

    # Admin updates viewer password -> old viewer session must immediately return 401,
    # while admin stays authenticated via refreshed cookie!
    patch = admin_client.patch("/api/admin/settings", json={"new_viewer_password": "new-viewer-999"})
    assert patch.status_code == 200
    assert admin_client.get("/api/admin/settings").status_code == 200
    assert viewer_client.get("/api/dashboard/overview").status_code == 401

    # Viewer can sign in with new password.
    assert viewer_client.post("/api/auth/login", json={"password": "new-viewer-999"}).status_code == 200
    assert viewer_client.get("/api/dashboard/overview").status_code == 200


def test_admin_member_merge_hide_device_delete_and_group_token_rotation(client: TestClient):
    p1 = make_payload(device_id="dev-1", email="m1@example.com", display_name="M1")
    p2 = make_payload(device_id="dev-2", email=None, display_name="Unlinked Box")
    r1 = client.post("/api/v1/usage/push", json=p1, headers=AUTH_HEADER)
    r2 = client.post("/api/v1/usage/push", json=p2, headers=AUTH_HEADER)
    m1_id = r1.json()["member_id"]
    m2_id = r2.json()["member_id"]
    assert m1_id != m2_id

    assert client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200

    # Rename M1 and merge M2 into M1.
    assert client.patch(f"/api/admin/members/{m1_id}", json={"custom_name": "老王", "color": "coral"}).status_code == 200
    merge = client.post("/api/admin/members/merge", json={"source_member_id": m2_id, "target_member_id": m1_id})
    assert merge.status_code == 200
    assert merge.json()["moved_devices"] == 1

    ov = client.get("/api/dashboard/overview?range=today").json()
    assert ov["fleet"]["member_count"] == 1
    assert ov["fleet"]["device_count"] == 2
    assert ov["members"][0]["name"] == "老王"
    assert ov["members"][0]["color"] == "coral"
    assert ov["overall"]["total_tokens"] == 166_000

    # Delete dev-2 -> cascades its usage rows!
    assert client.delete("/api/admin/devices/dev-2").status_code == 200
    ov_after = client.get("/api/dashboard/overview?range=today").json()
    assert ov_after["fleet"]["device_count"] == 1
    assert ov_after["overall"]["total_tokens"] == 83_000

    # Hide M1 -> hidden from overview!
    assert client.patch(f"/api/admin/members/{m1_id}", json={"is_hidden": True}).status_code == 200
    ov_hidden = client.get("/api/dashboard/overview?range=today").json()
    assert ov_hidden["fleet"]["member_count"] == 0
    assert ov_hidden["overall"]["total_tokens"] == 0

    # Rotate group token -> old token fails, new token succeeds.
    rot = client.post("/api/admin/tokens/rotate-group")
    assert rot.status_code == 200
    new_tok = rot.json()["group_token"]
    assert client.post("/api/v1/usage/push", json=make_payload(), headers=AUTH_HEADER).status_code == 401
    assert (
        client.post(
            "/api/v1/usage/push",
            json=make_payload(),
            headers={"Authorization": f"Bearer {new_tok}"},
        ).status_code
        == 200
    )

    # Events audit log works.
    events = client.get("/api/admin/events").json()["events"]
    assert len(events) >= 3


def test_login_rate_limiting_and_setup_guide_token_visibility(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200
    # Hide group token from viewers.
    assert client.patch("/api/admin/settings", json={"expose_group_token_to_viewers": False}).status_code == 200

    # Viewer sees masked setup guide (token_visible = False).
    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    guide = client.get("/api/dashboard/setup-guide").json()
    assert guide["token_visible"] is False
    assert guide["group_token"] is None
    assert guide["import_uri"] is None
    assert guide["push_url"] == "https://panel.example.com/api/v1/usage/push"

    # Trigger login rate limit (10 attempts per 5m).
    hit_429 = False
    for _ in range(15):
        r = client.post("/api/auth/login", json={"password": "wrong"})
        if r.status_code == 429:
            hit_429 = True
            break
    assert hit_429 is True
