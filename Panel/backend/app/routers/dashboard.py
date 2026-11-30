from __future__ import annotations

from urllib.parse import quote, urlencode
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.db import get_app_settings
from app.deps import get_runtime, require_viewer
from app.queries import build_overview, build_pool_detail, build_user_detail
from app.security import SessionClaims


router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/overview")
def get_overview(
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
            detail = build_pool_detail(
                conn,
                pool_id=pool_id,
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
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该主账号订阅池")
    return detail


@router.get("/setup-guide")
def get_setup_guide(
    request: Request,
    claims: SessionClaims = Depends(require_viewer),
) -> dict[str, object]:
    runtime = get_runtime(request)
    is_admin = claims.role == "admin"
    with runtime.db.read_connection() as conn:
        settings_row = get_app_settings(conn)
        expose = bool(settings_row["expose_group_token_to_viewers"])
        group_token = str(settings_row["group_ingest_token"])
        group_name = str(settings_row["group_name"])

    push_url = runtime.settings.push_endpoint_url
    token_visible = is_admin or expose
    token_for_cmd = group_token if token_visible else "<请向车主获取推送 Token>"

    import_uri: str | None = None
    if token_visible:
        import_uri = "agy-sync://v1?" + urlencode(
            [
                ("url", push_url),
                ("token", group_token),
                ("interval", "5"),
                ("enable", "1"),
                ("name", group_name),
            ],
            quote_via=quote,
        )

    linux_import_cmd = (
        f"agy-usage sync import '{import_uri}' --push"
        if import_uri
        else f"agy-usage sync config --enable --url {push_url} --token '{token_for_cmd}' --interval 5 && agy-usage sync push"
    )
    linux_cmd = (
        f"agy-usage sync config --enable --url {push_url} "
        f"--token '{token_for_cmd}' --interval 5"
    )
    linux_test_cmd = "agy-usage sync push"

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
