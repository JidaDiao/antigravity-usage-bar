from __future__ import annotations

from datetime import datetime
import time
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.config import APP_VERSION
from app.db import get_app_settings, pick_member_color
from app.deps import get_client_ip, get_runtime, is_https_request, require_viewer, resolve_session
from app.schemas import LoginRequest, ViewerSelectRequest
from app.security import SESSION_COOKIE_NAME, SessionClaims, create_session_cookie, verify_password


router = APIRouter(prefix="/api/auth", tags=["auth"])
MAX_SELF_CREATED_USERS = 200


def _serialize_viewer_user(row) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "name": str(row["name"]),
        "color": str(row["color"]),
    }


def _set_session_cookie(
    response: Response,
    *,
    request: Request,
    runtime,
    role: str,
    auth_version: int,
    user_id: int | None = None,
    ttl_seconds: int | None = None,
) -> None:
    effective_ttl = (
        runtime.settings.session_ttl_seconds
        if ttl_seconds is None
        else max(1, int(ttl_seconds))
    )
    cookie_value = create_session_cookie(
        role=role,
        auth_version=auth_version,
        secret=runtime.settings.session_secret,
        ttl_seconds=effective_ttl,
        user_id=user_id,
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=cookie_value,
        max_age=effective_ttl,
        httponly=True,
        secure=is_https_request(request),
        samesite="lax",
        path="/",
    )


@router.get("/me")
def get_me(request: Request) -> dict[str, object]:
    runtime = get_runtime(request)
    claims = resolve_session(request)
    viewer_user: dict[str, object] | None = None
    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        group_name = str(settings_row["group_name"])
        if claims is not None and claims.user_id is not None:
            urow = conn.execute(
                "SELECT id, name, color FROM users WHERE id = ? AND is_hidden = 0",
                (claims.user_id,),
            ).fetchone()
            if urow is not None:
                viewer_user = _serialize_viewer_user(urow)
    return {
        "authenticated": claims is not None,
        "role": claims.role if claims else None,
        "viewer_user": viewer_user,
        "group_name": group_name,
        "version": APP_VERSION,
    }


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response) -> dict[str, object]:
    runtime = get_runtime(request)
    client_ip = get_client_ip(request)
    allowed, retry_after = runtime.login_limiter.allow(f"login:{client_ip}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"尝试过于频繁，请 {retry_after} 秒后再试",
            headers={"Retry-After": str(retry_after)},
        )

    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        admin_hash = str(settings_row["admin_password_hash"])
        viewer_hash = str(settings_row["viewer_password_hash"])
        auth_version = int(settings_row["auth_version"])
        group_name = str(settings_row["group_name"])

    role: str | None = None
    if verify_password(body.password, admin_hash):
        role = "admin"
    elif not body.require_admin and verify_password(body.password, viewer_hash):
        role = "viewer"

    if role is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="管理员密码错误" if body.require_admin else "访问密码错误",
        )

    _set_session_cookie(
        response,
        request=request,
        runtime=runtime,
        role=role,
        auth_version=auth_version,
        user_id=None,
    )
    return {
        "authenticated": True,
        "role": role,
        "viewer_user": None,
        "group_name": group_name,
    }


@router.get("/viewer-users")
def list_viewer_users(
    request: Request,
    _: SessionClaims = Depends(require_viewer),
) -> dict[str, object]:
    """Minimal directory of visible user names for viewer identity selection (no usage/email/device leakage)."""
    runtime = get_runtime(request)
    with runtime.db.read_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, color FROM users WHERE is_hidden = 0 ORDER BY LOWER(name) ASC, id ASC"
        ).fetchall()
    return {"users": [_serialize_viewer_user(r) for r in rows]}


@router.post("/viewer-select")
def select_or_create_viewer_user(
    body: ViewerSelectRequest,
    request: Request,
    response: Response,
    claims: SessionClaims = Depends(require_viewer),
) -> dict[str, object]:
    if body.user_id is None and body.username is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请选择已有用户名或输入新用户名",
        )

    runtime = get_runtime(request)
    now_iso = datetime.now(runtime.settings.timezone).isoformat(timespec="seconds")
    created = False

    with runtime.db.write_connection() as conn:
        settings_row = get_app_settings(conn)
        auth_version = int(settings_row["auth_version"])

        target_row = None
        if body.user_id is not None:
            target_row = conn.execute(
                "SELECT id, name, color FROM users WHERE id = ? AND is_hidden = 0",
                (body.user_id,),
            ).fetchone()
            if target_row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="未找到该用户，可能已被移除或隐藏",
                )
        else:
            assert body.username is not None
            matched = conn.execute(
                """
                SELECT id, name, color, is_hidden
                FROM users
                WHERE LOWER(TRIM(name)) = LOWER(?)
                ORDER BY id ASC
                LIMIT 1
                """,
                (body.username,),
            ).fetchone()
            if matched is not None:
                if bool(matched["is_hidden"]):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="该用户名当前不可用，请联系车主处理",
                    )
                target_row = matched
            elif not body.create_if_missing:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="未找到该用户名，你可以直接创建新用户",
                )
            else:
                client_ip = get_client_ip(request)
                allowed, retry_after = runtime.login_limiter.allow(f"viewer_create:{client_ip}")
                if not allowed:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=f"创建用户过于频繁，请 {retry_after} 秒后再试",
                        headers={"Retry-After": str(retry_after)},
                    )
                cnt_row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
                total_users = int(cnt_row["cnt"]) if cnt_row else 0
                if total_users >= MAX_SELF_CREATED_USERS:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="成员数量已达上限，请联系车主添加",
                    )
                color = pick_member_color(total_users)
                cursor = conn.execute(
                    """
                    INSERT INTO users (name, color, daily_token_limit, monthly_token_limit, is_hidden, note, created_at, updated_at)
                    VALUES (?, ?, NULL, NULL, 0, NULL, ?, ?)
                    """,
                    (body.username, color, now_iso, now_iso),
                )
                uid = int(cursor.lastrowid)
                target_row = conn.execute(
                    "SELECT id, name, color FROM users WHERE id = ?",
                    (uid,),
                ).fetchone()
                created = True

    assert target_row is not None
    viewer_user = _serialize_viewer_user(target_row)
    remaining_ttl = max(1, claims.exp - int(time.time()))
    _set_session_cookie(
        response,
        request=request,
        runtime=runtime,
        role=claims.role,
        auth_version=auth_version,
        user_id=int(target_row["id"]),
        ttl_seconds=remaining_ttl,
    )
    return {
        "authenticated": True,
        "role": claims.role,
        "viewer_user": viewer_user,
        "created": created,
    }


@router.post("/viewer-clear")
def clear_viewer_user(
    request: Request,
    response: Response,
    claims: SessionClaims = Depends(require_viewer),
) -> dict[str, object]:
    runtime = get_runtime(request)
    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        auth_version = int(settings_row["auth_version"])
    remaining_ttl = max(1, claims.exp - int(time.time()))
    _set_session_cookie(
        response,
        request=request,
        runtime=runtime,
        role=claims.role,
        auth_version=auth_version,
        user_id=None,
        ttl_seconds=remaining_ttl,
    )
    return {"ok": True, "viewer_user": None}


@router.post("/logout")
def logout(request: Request, response: Response) -> dict[str, object]:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=is_https_request(request),
        samesite="lax",
    )
    return {"ok": True}
