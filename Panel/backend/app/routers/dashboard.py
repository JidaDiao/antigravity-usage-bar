from __future__ import annotations

import shlex
from urllib.parse import quote, urlencode
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.db import get_app_settings
from app.deps import get_runtime, require_admin, require_viewer
from app.queries import (
    build_overview,
    build_pool_detail,
    build_user_detail,
    build_viewer_personal_dashboard,
    user_participates_in_pool,
)
from app.security import SessionClaims


router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/overview")
def get_overview(
    request: Request,
    range_key: str = Query(default="today", alias="range"),
    source: str = Query(default="all"),
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    claims: SessionClaims = Depends(require_admin),
) -> dict[str, object]:
    runtime = get_runtime(request)
    try:
        with runtime.db.read_connection() as conn:
            return build_overview(
                conn,
                range_key=range_key,
                source_filter=source,
                from_date=from_date,
                to_date=to_date,
                is_admin=(claims.role == "admin"),
                tz=runtime.settings.timezone,
            )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/my")
def get_my_dashboard(
    request: Request,
    range_key: str = Query(default="today", alias="range"),
    source: str = Query(default="all"),
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    user_id: int | None = Query(default=None),
    claims: SessionClaims = Depends(require_viewer),
) -> dict[str, object]:
    if claims.role == "admin" and user_id is not None:
        target_user_id = user_id
    else:
        target_user_id = claims.user_id

    if target_user_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="请先选择或创建你的用户名",
        )

    runtime = get_runtime(request)
    try:
        with runtime.db.read_connection() as conn:
            payload = build_viewer_personal_dashboard(
                conn,
                user_id=target_user_id,
                range_key=range_key,
                source_filter=source,
                from_date=from_date,
                to_date=to_date,
                tz=runtime.settings.timezone,
            )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="当前用户不存在或已被隐藏，请重新选择用户名",
        )
    return payload


@router.get("/users/{user_id}")
@router.get("/members/{user_id}")
def get_user_detail(
    user_id: int,
    request: Request,
    range_key: str = Query(default="today", alias="range"),
    source: str = Query(default="all"),
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    claims: SessionClaims = Depends(require_viewer),
) -> dict[str, object]:
    if claims.role != "admin":
        if claims.user_id is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="请先选择或创建你的用户名")
        if claims.user_id != user_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="普通用户仅可查看自己的用量详情")

    runtime = get_runtime(request)
    try:
        with runtime.db.read_connection() as conn:
            detail = build_user_detail(
                conn,
                user_id=user_id,
                range_key=range_key,
                source_filter=source,
                from_date=from_date,
                to_date=to_date,
                is_admin=(claims.role == "admin"),
                tz=runtime.settings.timezone,
            )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该使用人")
    return detail


@router.get("/pools/{pool_id}")
def get_pool_detail(
    pool_id: int,
    request: Request,
    range_key: str = Query(default="today", alias="range"),
    source: str = Query(default="all"),
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    claims: SessionClaims = Depends(require_viewer),
) -> dict[str, object]:
    runtime = get_runtime(request)
    try:
        with runtime.db.read_connection() as conn:
            if claims.role != "admin":
                if claims.user_id is None:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="请先选择或创建你的用户名")
                if not user_participates_in_pool(conn, user_id=claims.user_id, pool_id=pool_id):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="仅可查看自己参与拼车的订阅",
                    )

            detail = build_pool_detail(
                conn,
                pool_id=pool_id,
                range_key=range_key,
                source_filter=source,
                from_date=from_date,
                to_date=to_date,
                is_admin=(claims.role == "admin"),
                viewer_user_id=claims.user_id if claims.role != "admin" else None,
                tz=runtime.settings.timezone,
            )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该主账号订阅池")

    if claims.role != "admin":
        # Strip other members' devices, account identities, and per-account series for regular viewers.
        detail["devices"] = [d for d in detail["devices"] if d["user_id"] == claims.user_id]
        detail["accounts"] = []
        detail["pool"]["primary_account_id"] = None
        detail["pool"]["primary_account_email"] = None
        for bucket in detail["series"]["buckets"]:
            bucket["by_account"] = {}
    return detail


@router.get("/setup-guide")
def get_setup_guide(
    request: Request,
    claims: SessionClaims = Depends(require_viewer),
) -> dict[str, object]:
    runtime = get_runtime(request)
    is_admin = claims.role == "admin"
    viewer_name: str | None = None
    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        expose = bool(settings_row["expose_group_token_to_viewers"])
        group_token = str(settings_row["group_ingest_token"])
        group_name = str(settings_row["group_name"])
        if claims.user_id is not None:
            urow = conn.execute(
                "SELECT name FROM users WHERE id = ? AND is_hidden = 0",
                (claims.user_id,),
            ).fetchone()
            if urow is not None:
                viewer_name = str(urow["name"])

    push_url = runtime.settings.push_endpoint_url
    token_visible = is_admin or expose
    token_for_cmd = group_token if token_visible else "<请向车主获取推送 Token>"

    import_uri: str | None = None
    if token_visible:
        params: list[tuple[str, str]] = [
            ("url", push_url),
            ("token", group_token),
            ("interval", "5"),
            ("enable", "1"),
            ("name", group_name),
        ]
        if viewer_name:
            params.append(("member", viewer_name))
        import_uri = "agy-sync://v1?" + urlencode(params, quote_via=quote)

    member_flag = f" --member={shlex.quote(viewer_name)}" if viewer_name else ""
    linux_cmd = (
        f"agy-usage sync config --enable --url {shlex.quote(push_url)} "
        f"--token {shlex.quote(token_for_cmd)} --interval 5{member_flag}"
    )
    linux_test_cmd = "agy-usage sync push"
    linux_import_cmd = (
        f"agy-usage sync import {shlex.quote(import_uri)} --push"
        if import_uri
        else f"{linux_cmd} && {linux_test_cmd}"
    )

    return {
        "group_name": group_name,
        "push_url": push_url,
        "protocol_version": 1,
        "recommended_interval_minutes": 5,
        "token_visible": token_visible,
        "group_token": group_token if token_visible else None,
        "import_uri": import_uri,
        "linux_import_command": linux_import_cmd,
        "linux_config_command": linux_cmd,
        "linux_push_command": linux_test_cmd,
    }
