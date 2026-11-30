from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import sqlite3
from zoneinfo import ZoneInfo

from app.db import pick_member_color
from app.schemas import RemoteUsagePushPayload


@dataclass(frozen=True)
class IngestResult:
    event_id: str
    device_id: str
    member_id: int
    duplicate: bool
    hourly_upserted: int
    daily_upserted: int


def _normalize_hour_bucket(raw_iso: str, tz: ZoneInfo) -> tuple[str, str]:
    parsed = datetime.fromisoformat(raw_iso.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    local = parsed.astimezone(tz).replace(minute=0, second=0, microsecond=0)
    return local.isoformat(timespec="seconds"), local.strftime("%Y-%m-%d")


def _next_member_color(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT COUNT(*) AS cnt FROM members").fetchone()
    count = int(row["cnt"]) if row else 0
    return pick_member_color(count)


def _create_member(
    conn: sqlite3.Connection,
    *,
    canonical_email: str | None,
    fallback_key: str | None,
    display_name: str | None,
    account_name: str | None,
    now_iso: str,
) -> int:
    color = _next_member_color(conn)
    cursor = conn.execute(
        """
        INSERT INTO members (
            canonical_email, fallback_key, display_name, custom_name, account_name,
            color, daily_token_limit, monthly_token_limit, is_hidden, created_at, updated_at
        ) VALUES (?, ?, ?, NULL, ?, ?, NULL, NULL, 0, ?, ?)
        """,
        (canonical_email, fallback_key, display_name, account_name, color, now_iso, now_iso),
    )
    return int(cursor.lastrowid)


def _resolve_member(
    conn: sqlite3.Connection,
    *,
    payload: RemoteUsagePushPayload,
    bound_member_id: int | None,
    now_iso: str,
) -> tuple[int, int | None, int]:
    """
    Resolve target member_id for this device.
    Returns (member_id, previous_member_id_if_changed, manual_member_override).
    """
    device_id = payload.device.device_id
    primary = payload.member.primary_account
    canonical_email = primary.email.lower() if primary is not None else None
    account_name = primary.name if primary is not None else None
    display_name = payload.member.display_name

    existing_device = conn.execute(
        "SELECT member_id, manual_member_override FROM devices WHERE device_id = ?",
        (device_id,),
    ).fetchone()

    previous_member_id = int(existing_device["member_id"]) if existing_device else None
    manual_override = int(existing_device["manual_member_override"]) if existing_device else 0

    if existing_device and manual_override:
        target_member_id = int(existing_device["member_id"])
        # Keep display metadata fresh without altering manual attribution.
        conn.execute(
            """
            UPDATE members
            SET display_name = COALESCE(?, display_name),
                account_name = COALESCE(?, account_name),
                updated_at = ?
            WHERE id = ?
            """,
            (display_name, account_name, now_iso, target_member_id),
        )
        return target_member_id, None, 1

    target_member_id: int | None = None

    if canonical_email:
        row = conn.execute(
            "SELECT id FROM members WHERE canonical_email = ?",
            (canonical_email,),
        ).fetchone()
        if row is not None:
            target_member_id = int(row["id"])
            conn.execute(
                """
                UPDATE members
                SET display_name = COALESCE(?, display_name),
                    account_name = COALESCE(?, account_name),
                    updated_at = ?
                WHERE id = ?
                """,
                (display_name, account_name, now_iso, target_member_id),
            )
        elif previous_member_id is not None:
            # Promote the device's existing unlinked member if it has no email yet
            # and no other devices conflict with a different email.
            prev_row = conn.execute(
                "SELECT id, canonical_email FROM members WHERE id = ?",
                (previous_member_id,),
            ).fetchone()
            other_devices = conn.execute(
                "SELECT COUNT(*) AS cnt FROM devices WHERE member_id = ? AND device_id != ?",
                (previous_member_id, device_id),
            ).fetchone()
            if prev_row is not None and prev_row["canonical_email"] is None and int(other_devices["cnt"]) == 0:
                target_member_id = previous_member_id
                conn.execute(
                    """
                    UPDATE members
                    SET canonical_email = ?,
                        fallback_key = NULL,
                        display_name = COALESCE(?, display_name),
                        account_name = COALESCE(?, account_name),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (canonical_email, display_name, account_name, now_iso, target_member_id),
                )
        if target_member_id is None:
            target_member_id = _create_member(
                conn,
                canonical_email=canonical_email,
                fallback_key=None,
                display_name=display_name,
                account_name=account_name,
                now_iso=now_iso,
            )
    elif bound_member_id is not None:
        bound_row = conn.execute("SELECT id FROM members WHERE id = ?", (bound_member_id,)).fetchone()
        if bound_row is not None:
            target_member_id = int(bound_row["id"])
            conn.execute(
                """
                UPDATE members
                SET display_name = COALESCE(?, display_name),
                    updated_at = ?
                WHERE id = ?
                """,
                (display_name, now_iso, target_member_id),
            )

    if target_member_id is None:
        if previous_member_id is not None:
            # Keep existing member association while offline/cached-empty.
            target_member_id = previous_member_id
            conn.execute(
                """
                UPDATE members
                SET display_name = COALESCE(?, display_name),
                    updated_at = ?
                WHERE id = ?
                """,
                (display_name, now_iso, target_member_id),
            )
        else:
            fallback_key = f"name:{display_name.lower()}" if display_name else f"device:{device_id}"
            row = conn.execute(
                "SELECT id FROM members WHERE fallback_key = ?",
                (fallback_key,),
            ).fetchone()
            if row is not None:
                target_member_id = int(row["id"])
                conn.execute(
                    """
                    UPDATE members
                    SET display_name = COALESCE(?, display_name),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (display_name, now_iso, target_member_id),
                )
            else:
                target_member_id = _create_member(
                    conn,
                    canonical_email=None,
                    fallback_key=fallback_key,
                    display_name=display_name,
                    account_name=None,
                    now_iso=now_iso,
                )

    changed_from = previous_member_id if (previous_member_id is not None and previous_member_id != target_member_id) else None
    return target_member_id, changed_from, 0


def _cleanup_orphaned_fallback_member(conn: sqlite3.Connection, member_id: int | None) -> None:
    if member_id is None:
        return
    row = conn.execute(
        """
        SELECT id, canonical_email, custom_name, daily_token_limit, monthly_token_limit
        FROM members
        WHERE id = ?
        """,
        (member_id,),
    ).fetchone()
    if row is None:
        return
    if row["canonical_email"] is not None or row["custom_name"] is not None:
        return
    if row["daily_token_limit"] is not None or row["monthly_token_limit"] is not None:
        return
    dev_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM devices WHERE member_id = ?", (member_id,)).fetchone()
    tok_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM push_tokens WHERE bound_member_id = ?", (member_id,)).fetchone()
    if int(dev_cnt["cnt"]) == 0 and int(tok_cnt["cnt"]) == 0:
        conn.execute("DELETE FROM members WHERE id = ?", (member_id,))


def ingest_usage_payload(
    conn: sqlite3.Connection,
    *,
    payload: RemoteUsagePushPayload,
    tz: ZoneInfo,
    token_label: str = "group",
    bound_member_id: int | None = None,
    now: datetime | None = None,
) -> IngestResult:
    current = (now or datetime.now(tz)).astimezone(tz)
    now_iso = current.isoformat(timespec="seconds")
    yesterday_str = (current.date() - timedelta(days=1)).isoformat()

    existing_event = conn.execute(
        "SELECT device_id, member_id FROM ingest_events WHERE event_id = ?",
        (payload.event_id,),
    ).fetchone()
    if existing_event is not None:
        return IngestResult(
            event_id=payload.event_id,
            device_id=str(existing_event["device_id"]),
            member_id=int(existing_event["member_id"] or 0),
            duplicate=True,
            hourly_upserted=0,
            daily_upserted=0,
        )

    member_id, changed_from_member_id, manual_override = _resolve_member(
        conn,
        payload=payload,
        bound_member_id=bound_member_id,
        now_iso=now_iso,
    )

    device = payload.device
    primary = payload.member.primary_account
    account_email = primary.email.lower() if primary is not None else None
    account_name = primary.name if primary is not None else None
    summary_json = json.dumps(
        payload.usage.summary.model_dump(by_alias=True),
        ensure_ascii=False,
        separators=(",", ":"),
    )

    conn.execute(
        """
        INSERT INTO devices (
            device_id, member_id, manual_member_override, label, hostname, platform,
            os_version, arch, client_kind, client_version, member_display_name,
            account_email, account_name, account_source, account_observed_at,
            last_sent_at, last_received_at, last_trigger, file_count, read_failures,
            last_summary_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(device_id) DO UPDATE SET
            member_id = excluded.member_id,
            manual_member_override = excluded.manual_member_override,
            label = excluded.label,
            hostname = excluded.hostname,
            platform = excluded.platform,
            os_version = excluded.os_version,
            arch = excluded.arch,
            client_kind = excluded.client_kind,
            client_version = excluded.client_version,
            member_display_name = excluded.member_display_name,
            account_email = COALESCE(excluded.account_email, devices.account_email),
            account_name = COALESCE(excluded.account_name, devices.account_name),
            account_source = excluded.account_source,
            account_observed_at = COALESCE(excluded.account_observed_at, devices.account_observed_at),
            last_sent_at = excluded.last_sent_at,
            last_received_at = excluded.last_received_at,
            last_trigger = excluded.last_trigger,
            file_count = excluded.file_count,
            read_failures = excluded.read_failures,
            last_summary_json = excluded.last_summary_json
        """,
        (
            device.device_id,
            member_id,
            manual_override,
            device.label,
            device.hostname,
            device.platform,
            device.os_version,
            device.arch,
            device.client_kind,
            device.client_version,
            payload.member.display_name,
            account_email,
            account_name,
            payload.member.account_source,
            payload.member.account_observed_at,
            payload.sent_at,
            now_iso,
            payload.trigger,
            payload.usage.file_count,
            payload.usage.read_failures,
            summary_json,
        ),
    )

    if changed_from_member_id is not None:
        _cleanup_orphaned_fallback_member(conn, changed_from_member_id)

    hourly_rows = []
    for bucket in payload.usage.buckets.hourly:
        norm_start, date_key = _normalize_hour_bucket(bucket.bucket_start, tz)
        model_key = bucket.model or ""
        total_tokens = bucket.input_tokens + bucket.output_tokens + bucket.cache_read_tokens
        hourly_rows.append(
            (
                device.device_id,
                norm_start,
                date_key,
                bucket.source,
                model_key,
                bucket.model,
                bucket.display_name,
                bucket.input_tokens,
                bucket.output_tokens,
                bucket.cache_read_tokens,
                total_tokens,
                bucket.responses,
                bucket.tool_calls,
            )
        )

    if hourly_rows:
        conn.executemany(
            """
            INSERT INTO usage_hourly (
                device_id, bucket_start, date_key, source, model_key, model, display_name,
                input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id, bucket_start, source, model_key) DO UPDATE SET
                date_key = excluded.date_key,
                model = excluded.model,
                display_name = excluded.display_name,
                input_tokens = excluded.input_tokens,
                output_tokens = excluded.output_tokens,
                cache_read_tokens = excluded.cache_read_tokens,
                total_tokens = excluded.total_tokens,
                responses = excluded.responses,
                tool_calls = excluded.tool_calls
            """,
            hourly_rows,
        )

    hourly_prompt_rows = []
    for bucket in payload.usage.buckets.hourly_prompts:
        norm_start, date_key = _normalize_hour_bucket(bucket.bucket_start, tz)
        hourly_prompt_rows.append(
            (device.device_id, norm_start, date_key, bucket.source, bucket.user_prompts)
        )

    if hourly_prompt_rows:
        conn.executemany(
            """
            INSERT INTO prompts_hourly (device_id, bucket_start, date_key, source, user_prompts)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(device_id, bucket_start, source) DO UPDATE SET
                date_key = excluded.date_key,
                user_prompts = excluded.user_prompts
            """,
            hourly_prompt_rows,
        )

    recent_daily_rows = []
    historical_daily_rows = []
    for bucket in payload.usage.buckets.daily:
        model_key = bucket.model or ""
        total_tokens = bucket.input_tokens + bucket.output_tokens + bucket.cache_read_tokens
        row_tuple = (
            device.device_id,
            bucket.date,
            bucket.source,
            model_key,
            bucket.model,
            bucket.display_name,
            bucket.input_tokens,
            bucket.output_tokens,
            bucket.cache_read_tokens,
            total_tokens,
            bucket.responses,
            bucket.tool_calls,
        )
        if bucket.date >= yesterday_str:
            recent_daily_rows.append(row_tuple)
        else:
            historical_daily_rows.append(row_tuple)

    if recent_daily_rows:
        conn.executemany(
            """
            INSERT INTO usage_daily (
                device_id, date, source, model_key, model, display_name,
                input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id, date, source, model_key) DO UPDATE SET
                model = excluded.model,
                display_name = excluded.display_name,
                input_tokens = excluded.input_tokens,
                output_tokens = excluded.output_tokens,
                cache_read_tokens = excluded.cache_read_tokens,
                total_tokens = excluded.total_tokens,
                responses = excluded.responses,
                tool_calls = excluded.tool_calls
            """,
            recent_daily_rows,
        )

    if historical_daily_rows:
        # Preserve the higher-total atomic snapshot for dates strictly before yesterday,
        # so local log cleanup on a member's machine never shrinks historical carpool totals.
        conn.executemany(
            """
            INSERT INTO usage_daily (
                device_id, date, source, model_key, model, display_name,
                input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id, date, source, model_key) DO UPDATE SET
                model = excluded.model,
                display_name = excluded.display_name,
                input_tokens = CASE
                    WHEN excluded.total_tokens >= usage_daily.total_tokens THEN excluded.input_tokens
                    ELSE usage_daily.input_tokens
                END,
                output_tokens = CASE
                    WHEN excluded.total_tokens >= usage_daily.total_tokens THEN excluded.output_tokens
                    ELSE usage_daily.output_tokens
                END,
                cache_read_tokens = CASE
                    WHEN excluded.total_tokens >= usage_daily.total_tokens THEN excluded.cache_read_tokens
                    ELSE usage_daily.cache_read_tokens
                END,
                total_tokens = CASE
                    WHEN excluded.total_tokens >= usage_daily.total_tokens THEN excluded.total_tokens
                    ELSE usage_daily.total_tokens
                END,
                responses = CASE
                    WHEN excluded.total_tokens > usage_daily.total_tokens THEN excluded.responses
                    WHEN excluded.total_tokens = usage_daily.total_tokens THEN MAX(usage_daily.responses, excluded.responses)
                    ELSE usage_daily.responses
                END,
                tool_calls = CASE
                    WHEN excluded.total_tokens > usage_daily.total_tokens THEN excluded.tool_calls
                    WHEN excluded.total_tokens = usage_daily.total_tokens THEN MAX(usage_daily.tool_calls, excluded.tool_calls)
                    ELSE usage_daily.tool_calls
                END
            """,
            historical_daily_rows,
        )

    recent_prompt_rows = []
    historical_prompt_rows = []
    for bucket in payload.usage.buckets.daily_prompts:
        row_tuple = (device.device_id, bucket.date, bucket.source, bucket.user_prompts)
        if bucket.date >= yesterday_str:
            recent_prompt_rows.append(row_tuple)
        else:
            historical_prompt_rows.append(row_tuple)

    if recent_prompt_rows:
        conn.executemany(
            """
            INSERT INTO prompts_daily (device_id, date, source, user_prompts)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(device_id, date, source) DO UPDATE SET
                user_prompts = excluded.user_prompts
            """,
            recent_prompt_rows,
        )

    if historical_prompt_rows:
        conn.executemany(
            """
            INSERT INTO prompts_daily (device_id, date, source, user_prompts)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(device_id, date, source) DO UPDATE SET
                user_prompts = MAX(prompts_daily.user_prompts, excluded.user_prompts)
            """,
            historical_prompt_rows,
        )

    conn.execute(
        """
        INSERT INTO ingest_events (
            event_id, device_id, member_id, trigger, sent_at, received_at, status, token_label
        ) VALUES (?, ?, ?, ?, ?, ?, 'ok', ?)
        """,
        (
            payload.event_id,
            device.device_id,
            member_id,
            payload.trigger,
            payload.sent_at,
            now_iso,
            token_label,
        ),
    )

    # Keep ingest_events bounded (retain newest 500 records).
    conn.execute(
        """
        DELETE FROM ingest_events
        WHERE event_id NOT IN (
            SELECT event_id FROM ingest_events ORDER BY received_at DESC LIMIT 500
        )
        """
    )

    return IngestResult(
        event_id=payload.event_id,
        device_id=device.device_id,
        member_id=member_id,
        duplicate=False,
        hourly_upserted=len(hourly_rows),
        daily_upserted=len(recent_daily_rows) + len(historical_daily_rows),
    )
