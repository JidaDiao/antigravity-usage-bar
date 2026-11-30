from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import uuid
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app


TZ = ZoneInfo("Asia/Shanghai")


@pytest.fixture()
def app_settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=tmp_path / "usage.db",
        static_dir=tmp_path / "dist",
        public_url="https://panel.example.com",
        timezone_name="Asia/Shanghai",
        session_secret="test-session-secret-0123456789abcdef",
        initial_viewer_password="viewer-pass-123",
        initial_admin_password="admin-pass-456",
        initial_ingest_token="group-secret-token-789",
        session_ttl_seconds=3600,
        max_body_bytes=2 * 1024 * 1024,
    )


@pytest.fixture()
def app(app_settings: Settings):
    return create_app(app_settings)


@pytest.fixture()
def client(app) -> TestClient:
    return TestClient(app)


def make_payload(
    *,
    device_id: str = "dev-mac-1",
    label: str | None = "MacBook Pro",
    hostname: str = "MacBook-Pro.local",
    platform: str = "macos",
    client_kind: str = "macos-app",
    display_name: str | None = "小明",
    email: str | None = "xiaoming@example.com",
    account_name: str | None = "Xiao Ming",
    account_source: str | None = None,
    tier_id: str | None = None,
    tier_name: str | None = None,
    quota: dict | None = None,
    event_id: str | None = None,
    trigger: str = "scheduled",
    now: datetime | None = None,
    daily_buckets: list[dict] | None = None,
    hourly_buckets: list[dict] | None = None,
    daily_prompts: list[dict] | None = None,
    hourly_prompts: list[dict] | None = None,
    all_summary_total: int | None = None,
) -> dict:
    current = (now or datetime.now(TZ)).astimezone(TZ)
    today_str = current.date().isoformat()
    hour_iso = current.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")

    if daily_buckets is None:
        daily_buckets = [
            {
                "date": today_str,
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 10_000,
                "output_tokens": 3_000,
                "cache_read_tokens": 70_000,
                "total_tokens": 83_000,
                "cache_share": 0.875,
                "responses": 15,
                "tool_calls": 35,
            }
        ]
    if hourly_buckets is None:
        hourly_buckets = [
            {
                "bucket_start": hour_iso,
                "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
                "display_name": "Gemini 2.5 Pro",
                "source": "App",
                "input_tokens": 10_000,
                "output_tokens": 3_000,
                "cache_read_tokens": 70_000,
                "total_tokens": 83_000,
                "cache_share": 0.875,
                "responses": 15,
                "tool_calls": 35,
            }
        ]
    if daily_prompts is None:
        daily_prompts = [{"date": today_str, "source": "App", "user_prompts": 5}]
    if hourly_prompts is None:
        hourly_prompts = [{"bucket_start": hour_iso, "source": "App", "user_prompts": 5}]

    total_inp = sum(b["input_tokens"] for b in daily_buckets)
    total_out = sum(b["output_tokens"] for b in daily_buckets)
    total_cache = sum(b["cache_read_tokens"] for b in daily_buckets)
    total_tok = all_summary_total if all_summary_total is not None else (total_inp + total_out + total_cache)
    total_resp = sum(b["responses"] for b in daily_buckets)
    total_tools = sum(b["tool_calls"] for b in daily_buckets)
    total_prompts = sum(p["user_prompts"] for p in daily_prompts)
    cache_share = (total_cache / (total_inp + total_cache)) if (total_inp + total_cache) > 0 else None

    overall = {
        "input_tokens": total_inp,
        "output_tokens": total_out,
        "cache_read_tokens": total_cache,
        "total_tokens": total_tok,
        "cache_share": cache_share,
        "responses": total_resp,
        "tool_calls": total_tools,
        "user_prompts": total_prompts,
    }
    range_summary = {"overall": overall, "models": [], "sources": []}

    primary: dict | None = None
    if email:
        primary = {"name": account_name or "User", "email": email}
        if tier_id:
            primary["tier_id"] = tier_id
        if tier_name:
            primary["tier_name"] = tier_name
        if quota is not None:
            primary["quota"] = quota
    resolved_source = account_source or ("live" if primary else "none")
    observed_at = current.isoformat(timespec="seconds") if primary else None

    return {
        "schema_version": 1,
        "event_id": event_id or str(uuid.uuid4()),
        "trigger": trigger,
        "sent_at": current.isoformat(timespec="seconds"),
        "timezone": "Asia/Shanghai",
        "device": {
            "device_id": device_id,
            "label": label,
            "hostname": hostname,
            "platform": platform,
            "os_version": "macOS 15.4" if platform == "macos" else "Ubuntu 24.04",
            "arch": "arm64" if platform == "macos" else "x86_64",
            "client_kind": client_kind,
            "client_version": "1.1.0",
        },
        "member": {
            "display_name": display_name,
            "primary_account": primary,
            "accounts": [primary] if primary else [],
            "account_source": resolved_source,
            "account_observed_at": observed_at,
        },
        "usage": {
            "generated_at": current.isoformat(timespec="seconds"),
            "file_count": 12,
            "read_failures": 0,
            "summary": {
                "today": range_summary,
                "7d": range_summary,
                "30d": range_summary,
                "all": range_summary,
            },
            "buckets": {
                "hourly_window_hours": 48,
                "daily_window_days": 90,
                "hourly": hourly_buckets,
                "daily": daily_buckets,
                "hourly_prompts": hourly_prompts,
                "daily_prompts": daily_prompts,
            },
        },
    }


def date_offset(days: int, now: datetime | None = None) -> str:
    current = (now or datetime.now(TZ)).astimezone(TZ)
    return (current.date() + timedelta(days=days)).isoformat()
