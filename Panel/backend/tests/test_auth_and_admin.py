from __future__ import annotations

import shlex
from fastapi.testclient import TestClient

from tests.conftest import make_payload


AUTH_HEADER = {"Authorization": "Bearer group-secret-token-789"}


def test_ingest_auth_rejects_missing_or_wrong_token_and_supports_user_bound_tokens(client: TestClient):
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

    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    owner = client.post("/api/admin/users", json={"name": "Owner"}).json()
    owner_user_id = owner["id"]

    created = client.post(
        "/api/admin/tokens",
        json={"name": "Owner Linux Token", "bound_user_id": owner_user_id},
    )
    assert created.status_code == 200
    user_token = created.json()["token"]
    token_id = created.json()["id"]
    assert created.json()["import_uri"].startswith("agy-sync://v1?")
    assert user_token in created.json()["import_uri"]
    assert "agy-usage sync import" in created.json()["linux_import_command"]

    # Push from an email-less device using the bound user token -> auto-attributed to owner_user_id!
    res = client.post(
        "/api/v1/usage/push",
        json=payload,
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert res.status_code == 200
    assert res.json()["user_id"] == owner_user_id

    # Revoke the token -> subsequent push must fail with 401.
    assert client.delete(f"/api/admin/tokens/{token_id}").status_code == 200
    res_revoked = client.post(
        "/api/v1/usage/push",
        json=make_payload(device_id="dev-tok-1"),
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert res_revoked.status_code == 401


def test_viewer_cannot_access_admin_and_password_change_invalidates_old_sessions(app):
    viewer_client = TestClient(app)
    admin_client = TestClient(app)

    assert viewer_client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    # Regular viewers cannot access admin overview or settings, and must pick/create a username first.
    assert viewer_client.get("/api/dashboard/overview").status_code == 403
    assert viewer_client.get("/api/dashboard/my").status_code == 403
    assert viewer_client.get("/api/admin/settings").status_code == 403
    assert viewer_client.get("/api/auth/viewer-users").status_code == 200

    assert admin_client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200
    assert admin_client.get("/api/admin/settings").status_code == 200

    patch = admin_client.patch("/api/admin/settings", json={"new_viewer_password": "new-viewer-999"})
    assert patch.status_code == 200
    assert admin_client.get("/api/admin/settings").status_code == 200
    assert viewer_client.get("/api/auth/viewer-users").status_code == 401

    assert viewer_client.post("/api/auth/login", json={"password": "new-viewer-999"}).status_code == 200
    assert viewer_client.get("/api/auth/viewer-users").status_code == 200


def test_viewer_self_create_select_switch_and_strict_privacy_isolation(app):
    admin_client = TestClient(app)
    viewer_client = TestClient(app)

    assert admin_client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    alice_id = admin_client.post("/api/admin/users", json={"name": "Alice", "color": "indigo"}).json()["id"]
    hidden_id = admin_client.post("/api/admin/users", json={"name": "SecretAdmin", "color": "slate"}).json()["id"]
    assert admin_client.patch(f"/api/admin/users/{hidden_id}", json={"is_hidden": True}).status_code == 200

    # 1. Viewer logs in with shared password -> no viewer_user bound yet
    login_res = viewer_client.post("/api/auth/login", json={"password": "viewer-pass-123"})
    assert login_res.status_code == 200
    assert login_res.json()["role"] == "viewer"
    assert login_res.json()["viewer_user"] is None

    # 2. Viewer directory returns only minimal non-hidden users (no emails/usage/devices)
    directory = viewer_client.get("/api/auth/viewer-users").json()["users"]
    assert [u["name"] for u in directory] == ["Alice"]
    assert set(directory[0].keys()) == {"id", "name", "color"}

    # 3. Hidden username cannot be selected or hijacked
    assert viewer_client.post("/api/auth/viewer-select", json={"username": "secretadmin"}).status_code == 403
    assert viewer_client.post("/api/auth/viewer-select", json={"user_id": hidden_id}).status_code == 404

    # 4. Viewer self-creates a brand-new user with ONLY a username
    created_res = viewer_client.post("/api/auth/viewer-select", json={"username": "  新拼友小李  "})
    assert created_res.status_code == 200
    created_body = created_res.json()
    assert created_body["created"] is True
    assert created_body["viewer_user"]["name"] == "新拼友小李"
    li_id = created_body["viewer_user"]["id"]

    # Session persists viewer_user across /api/auth/me and embeds member name in setup-guide
    me = viewer_client.get("/api/auth/me").json()
    assert me["authenticated"] is True
    assert me["role"] == "viewer"
    assert me["viewer_user"]["id"] == li_id
    guide = viewer_client.get("/api/dashboard/setup-guide").json()
    assert "member=" in guide["import_uri"]
    assert "--member" in guide["linux_config_command"]

    # Personal dashboard works for freshly created user (0 subscriptions, 0 tokens)
    my = viewer_client.get("/api/dashboard/my?range=today").json()
    assert my["user"]["id"] == li_id
    assert my["user"]["name"] == "新拼友小李"
    assert my["subscriptions"] == []
    assert my["overall"]["total_tokens"] == 0

    # Strict isolation: cannot access overview or Alice's user detail
    assert viewer_client.get("/api/dashboard/overview").status_code == 403
    assert viewer_client.get(f"/api/dashboard/users/{alice_id}").status_code == 403
    assert viewer_client.get(f"/api/dashboard/users/{li_id}").status_code == 200

    # 5. Re-entering an existing username (case-insensitive) logs into existing user without creating a duplicate
    clear_res = viewer_client.post("/api/auth/viewer-clear")
    assert clear_res.status_code == 200
    assert viewer_client.get("/api/auth/me").json()["viewer_user"] is None
    assert viewer_client.get("/api/dashboard/my").status_code == 403

    reenter = viewer_client.post("/api/auth/viewer-select", json={"username": "alice"})
    assert reenter.status_code == 200
    assert reenter.json()["created"] is False
    assert reenter.json()["viewer_user"]["id"] == alice_id

    # 6. If admin hides the currently selected user, /api/auth/me gracefully clears viewer_user and /my returns 404
    assert admin_client.patch(f"/api/admin/users/{alice_id}", json={"is_hidden": True}).status_code == 200
    assert viewer_client.get("/api/auth/me").json()["viewer_user"] is None
    assert viewer_client.get("/api/dashboard/my").status_code == 404


def test_admin_user_pool_account_device_lifecycle_and_token_rotation(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200

    u1 = client.post("/api/admin/users", json={"name": "老王", "color": "coral"}).json()["id"]
    u2 = client.post("/api/admin/users", json={"name": "临时重复"}).json()["id"]

    p1 = make_payload(device_id="dev-1", email="m1@example.com", display_name="M1")
    p2 = make_payload(device_id="dev-2", email="sub1@example.com", display_name="M2")
    assert client.post("/api/v1/usage/push", json=p1, headers=AUTH_HEADER).status_code == 200
    assert client.post("/api/v1/usage/push", json=p2, headers=AUTH_HEADER).status_code == 200

    assert client.patch("/api/admin/devices/dev-1", json={"user_id": u1}).status_code == 200
    assert client.patch("/api/admin/devices/dev-2", json={"user_id": u2}).status_code == 200

    # Merge u2 into u1 -> both devices now under u1!
    merge = client.post("/api/admin/users/merge", json={"source_user_id": u2, "target_user_id": u1})
    assert merge.status_code == 200
    assert merge.json()["moved_devices"] == 1

    # Create pool and assign both accounts (one primary, one family_member)
    accs = {a["email"]: a["id"] for a in client.get("/api/admin/accounts").json()["accounts"]}
    pool = client.post(
        "/api/admin/pools",
        json={"name": "主车 A", "plan_type": "ultra", "primary_account_id": accs["m1@example.com"]},
    ).json()
    pool_id = pool["id"]
    assert client.patch(
        f"/api/admin/accounts/{accs['sub1@example.com']}",
        json={"role": "family_member", "pool_id": pool_id},
    ).status_code == 200

    ov = client.get("/api/dashboard/overview?range=today").json()
    assert ov["fleet"]["user_count"] == 1
    assert ov["fleet"]["pool_count"] == 1
    assert ov["fleet"]["device_count"] == 2
    assert ov["users"][0]["name"] == "老王"
    assert ov["pools"][0]["usage"]["total_tokens"] == 166_000

    # Deleting pool detaches accounts safely without losing tokens!
    assert client.delete(f"/api/admin/pools/{pool_id}").status_code == 200
    ov_no_pool = client.get("/api/dashboard/overview?range=today").json()
    assert ov_no_pool["overall"]["total_tokens"] == 166_000
    assert ov_no_pool["unassigned_pool"]["usage"]["total_tokens"] == 166_000

    # Delete dev-2 -> cascades its usage rows!
    assert client.delete("/api/admin/devices/dev-2").status_code == 200
    ov_after = client.get("/api/dashboard/overview?range=today").json()
    assert ov_after["fleet"]["device_count"] == 1
    assert ov_after["overall"]["total_tokens"] == 83_000

    # Hide u1 -> hidden from overview!
    assert client.patch(f"/api/admin/users/{u1}", json={"is_hidden": True}).status_code == 200
    ov_hidden = client.get("/api/dashboard/overview?range=today").json()
    assert ov_hidden["fleet"]["user_count"] == 0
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

    events = client.get("/api/admin/events").json()["events"]
    assert len(events) >= 3


def test_login_rate_limiting_and_setup_guide_token_visibility(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456"}).status_code == 200
    assert client.patch("/api/admin/settings", json={"expose_group_token_to_viewers": False}).status_code == 200

    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    guide = client.get("/api/dashboard/setup-guide").json()
    assert guide["token_visible"] is False
    assert guide["group_token"] is None
    assert guide["import_uri"] is None
    assert guide["push_url"] == "https://panel.example.com/api/v1/usage/push"

    hit_429 = False
    for _ in range(15):
        r = client.post("/api/auth/login", json={"password": "wrong"})
        if r.status_code == 429:
            hit_429 = True
            break
    assert hit_429 is True


def test_pool_primary_account_consistency_and_account_delete_clears_device_email(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200

    a1 = client.post("/api/admin/accounts", json={"email": "owner1@example.com"}).json()["id"]
    a2 = client.post("/api/admin/accounts", json={"email": "owner2@example.com"}).json()["id"]

    pool_a = client.post("/api/admin/pools", json={"name": "Pool A", "primary_account_id": a1}).json()["id"]
    # Creating Pool B with a1 must clear Pool A's primary_account_id!
    pool_b = client.post("/api/admin/pools", json={"name": "Pool B", "primary_account_id": a1}).json()["id"]

    pools = {p["id"]: p for p in client.get("/api/admin/pools").json()["pools"]}
    assert pools[pool_a]["primary_account_id"] is None
    assert pools[pool_b]["primary_account_id"] == a1

    # Promote a2 to Pool B primary -> a1 must be demoted from 'primary' to 'family_member'!
    assert client.patch(f"/api/admin/pools/{pool_b}", json={"primary_account_id": a2}).status_code == 200
    accs = {a["id"]: a for a in client.get("/api/admin/accounts").json()["accounts"]}
    assert accs[a1]["role"] == "family_member"
    assert accs[a2]["role"] == "primary"

    # Clearing Pool B's primary_account must demote a2 and show primary_account_email=None in BOTH overview & detail!
    assert client.patch(f"/api/admin/pools/{pool_b}", json={"clear_primary_account": True}).status_code == 200
    accs2 = {a["id"]: a for a in client.get("/api/admin/accounts").json()["accounts"]}
    assert accs2[a2]["role"] == "family_member"
    ov = client.get("/api/dashboard/overview?range=today").json()
    pool_b_ov = next(p for p in ov["pools"] if p["id"] == pool_b)
    assert pool_b_ov["primary_account_email"] is None
    pool_b_det = client.get(f"/api/dashboard/pools/{pool_b}?range=today").json()
    assert pool_b_det["pool"]["primary_account_email"] is None

    # Deleting an observed account must clear devices.account_email so ghost emails disappear!
    p = make_payload(device_id="dev-del-acc", email="ghost@example.com")
    assert client.post("/api/v1/usage/push", json=p, headers=AUTH_HEADER).status_code == 200
    ghost_id = next(a["id"] for a in client.get("/api/admin/accounts").json()["accounts"] if a["email"] == "ghost@example.com")
    assert client.delete(f"/api/admin/accounts/{ghost_id}").status_code == 200

    admin_dev = next(d for d in client.get("/api/admin/devices").json()["devices"] if d["device_id"] == "dev-del-acc")
    assert admin_dev["observed_account_email"] is None
    assert admin_dev["account_email"] is None
    ov_after = client.get("/api/dashboard/overview?range=today").json()
    ov_dev = next(d for d in ov_after["devices"] if d["device_id"] == "dev-del-acc")
    assert ov_dev["account_email"] is None


def test_import_commands_are_shell_safe_and_directly_runnable(client: TestClient):
    assert client.post("/api/auth/login", json={"password": "admin-pass-456", "require_admin": True}).status_code == 200
    tricky_name = "Antigravity 拼车'看板 $USER & 组"
    assert client.patch("/api/admin/settings", json={"group_name": tricky_name}).status_code == 200

    guide = client.get("/api/dashboard/setup-guide").json()
    assert guide["import_uri"] is not None
    assert shlex.split(guide["linux_import_command"]) == [
        "agy-usage",
        "sync",
        "import",
        guide["import_uri"],
        "--push",
    ]
    assert "'" not in guide["import_uri"]

    created = client.post("/api/admin/tokens", json={"name": "SSH Devbox"}).json()
    assert shlex.split(created["linux_import_command"]) == [
        "agy-usage",
        "sync",
        "import",
        created["import_uri"],
        "--push",
    ]

    assert client.patch("/api/admin/settings", json={"expose_group_token_to_viewers": False}).status_code == 200
    assert client.post("/api/auth/logout").status_code == 200
    assert client.post("/api/auth/login", json={"password": "viewer-pass-123"}).status_code == 200
    hidden_guide = client.get("/api/dashboard/setup-guide").json()
    assert hidden_guide["import_uri"] is None
    assert hidden_guide["linux_import_command"] == (
        f"{hidden_guide['linux_config_command']} && {hidden_guide['linux_push_command']}"
    )
    assert shlex.split(hidden_guide["linux_config_command"]) == [
        "agy-usage",
        "sync",
        "config",
        "--enable",
        "--url",
        hidden_guide["push_url"],
        "--token",
        "<请向车主获取推送 Token>",
        "--interval",
        "5",
    ]


def test_viewer_select_clear_preserves_ttl_self_create_cap_and_dash_member_flag(app, monkeypatch):
    import time
    from app.routers import auth as auth_router
    from app.security import SESSION_COOKIE_NAME, create_session_cookie, parse_session_cookie

    runtime = app.state.runtime
    viewer_client = TestClient(app)

    # 1. Mint a viewer session cookie with only 600s remaining TTL (far less than default 30d).
    now_ts = int(time.time())
    short_ttl = 600
    original_exp = now_ts + short_ttl
    cookie_val = create_session_cookie(
        role="viewer",
        auth_version=1,
        secret=runtime.settings.session_secret,
        ttl_seconds=short_ttl,
        user_id=None,
        now=now_ts,
    )
    viewer_client.cookies.set(SESSION_COOKIE_NAME, cookie_val, domain="testserver.local", path="/")

    # Select / create a user whose name starts with '-' (regression for --member=... shell flag parsing).
    sel = viewer_client.post(
        "/api/auth/viewer-select",
        json={"username": "-dash-member", "create_if_missing": True},
    )
    assert sel.status_code == 200
    sel_cookie = sel.cookies.get(SESSION_COOKIE_NAME)
    sel_claims = parse_session_cookie(
        sel_cookie,
        secret=runtime.settings.session_secret,
        expected_auth_version=1,
    )
    assert sel_claims is not None
    assert sel_claims.user_id == sel.json()["viewer_user"]["id"]
    # TTL must stay close to original_exp (never reset back to +30 days!).
    assert abs(sel_claims.exp - original_exp) <= 5

    # Setup guide uses --member=... so dash-prefixed names are never parsed as separate CLI options.
    guide = viewer_client.get("/api/dashboard/setup-guide").json()
    assert "--member=-dash-member" in guide["linux_config_command"]
    tokens = shlex.split(guide["linux_config_command"])
    assert "--member=-dash-member" in tokens

    # viewer-clear must also preserve original_exp without extending session TTL.
    clr = viewer_client.post("/api/auth/viewer-clear")
    assert clr.status_code == 200
    clr_cookie = clr.cookies.get(SESSION_COOKIE_NAME)
    clr_claims = parse_session_cookie(
        clr_cookie,
        secret=runtime.settings.session_secret,
        expected_auth_version=1,
    )
    assert clr_claims is not None
    assert clr_claims.user_id is None
    assert abs(clr_claims.exp - original_exp) <= 5

    # 2. Enforce MAX_SELF_CREATED_USERS cap on viewer self-creation (HTTP 403).
    monkeypatch.setattr(auth_router, "MAX_SELF_CREATED_USERS", 1)
    capped = viewer_client.post(
        "/api/auth/viewer-select",
        json={"username": "overflow-user", "create_if_missing": True},
    )
    assert capped.status_code == 403


