from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import sqlite3
from zoneinfo import ZoneInfo

from app.schemas import AccountPayload, RemoteUsagePushPayload


class DeviceOwnershipError(PermissionError):
    """Raised when a bound personal push token attempts to push or replay another user's device."""


@dataclass(frozen=True)
class IngestResult:
    event_id: str
    device_id: str
    user_id: int | None
    account_id: int | None
    duplicate: bool
    hourly_upserted: int
    daily_upserted: int
    stale: bool = False


def _normalize_hour_bucket(raw_iso: str, tz: ZoneInfo) -> tuple[str, str]:
    parsed = datetime.fromisoformat(raw_iso.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    local = parsed.astimezone(tz).replace(minute=0, second=0, microsecond=0)
    return local.isoformat(timespec="seconds"), local.strftime("%Y-%m-%d")


def _normalize_iso_timestamp(raw_iso: str | None, tz: ZoneInfo) -> str | None:
    if not raw_iso:
        return None
    try:
        parsed = datetime.fromisoformat(raw_iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz).isoformat(timespec="seconds")


def _parse_iso_datetime(raw_iso: str | None, tz: ZoneInfo) -> datetime | None:
    if not raw_iso:
        return None
    try:
        parsed = datetime.fromisoformat(raw_iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def _quota_dict_has_weekly(raw_dict: object) -> bool:
    if not isinstance(raw_dict, dict):
        return False
    buckets = raw_dict.get("buckets")
    if isinstance(buckets, list):
        return any(isinstance(b, dict) and b.get("window") == "weekly" for b in buckets)
    return False


def _canonicalize_legacy_bucket_label(raw_label: str) -> str:
    low = raw_label.lower()
    if any(tok in low for tok in ("gemini", "argon", "carbon", "neon", "hydrogen", "orchestrator")):
        return "Gemini Models"
    if any(tok in low for tok in ("claude", "gpt", "codex", "openai")):
        return "Claude and GPT models"
    return raw_label


def _unexpired_weekly_buckets(
    raw_dict: object,
    *,
    ref_dt: datetime,
    observed_dt: datetime,
    tz: ZoneInfo,
) -> list[dict[str, object]]:
    if not isinstance(raw_dict, dict):
        return []
    buckets = raw_dict.get("buckets")
    if not isinstance(buckets, list):
        return []
    weekly_obs_dt = _parse_iso_datetime(
        str(raw_dict.get("weekly_observed_at") or "") or None,
        tz,
    ) or observed_dt
    kept: list[dict[str, object]] = []
    for item in buckets:
        if not isinstance(item, dict) or item.get("window") != "weekly":
            continue
        reset_raw = item.get("reset_time")
        reset_dt = _parse_iso_datetime(reset_raw, tz) if isinstance(reset_raw, str) else None
        if reset_dt is not None:
            if reset_dt > ref_dt:
                kept.append(dict(item))
        elif (ref_dt - weekly_obs_dt) <= timedelta(hours=24):
            kept.append(dict(item))
    return kept


def _merge_non_weekly_buckets(
    incoming_buckets: list[dict[str, object]],
    *,
    normalize_legacy: bool,
    tz: ZoneInfo,
) -> list[dict[str, object]]:
    """Extract and deduplicate non-weekly buckets from incoming snapshot (normalizing legacy labels if needed)."""
    by_key: dict[tuple[str, str], tuple[dict[str, object], datetime | None]] = {}
    for item in incoming_buckets:
        if not isinstance(item, dict) or item.get("window") == "weekly":
            continue
        bucket = dict(item)
        if normalize_legacy and isinstance(bucket.get("label"), str):
            bucket["label"] = _canonicalize_legacy_bucket_label(str(bucket["label"]))
        label = str(bucket.get("label") or "Models")
        window = str(bucket.get("window") or "unknown")
        reset_raw = bucket.get("reset_time")
        reset_dt = _parse_iso_datetime(reset_raw, tz) if isinstance(reset_raw, str) else None
        key = (label, window)
        if key not in by_key:
            by_key[key] = (bucket, reset_dt)
        else:
            prev_b, prev_dt = by_key[key]
            prev_frac = prev_b.get("remaining_fraction")
            cur_frac = bucket.get("remaining_fraction")
            merged_b = dict(prev_b)
            if isinstance(prev_frac, (int, float)) and isinstance(cur_frac, (int, float)):
                merged_b["remaining_fraction"] = min(float(prev_frac), float(cur_frac))
            merged_dt = prev_dt
            if reset_dt is not None and (prev_dt is None or reset_dt < prev_dt):
                merged_b["reset_time"] = bucket.get("reset_time")
                merged_dt = reset_dt
            by_key[key] = (merged_b, merged_dt)
    return [pair[0] for pair in by_key.values()]


def _resolve_account_quota_update(
    *,
    existing_json: str | None,
    existing_observed_at: str | None,
    incoming_dict: dict[str, object],
    incoming_observed_at: str,
    tz: ZoneInfo,
) -> tuple[dict[str, object], str] | None:
    """
    Decide whether to accept, reject, or merge an incoming live quota snapshot.
    - Returns `(final_quota_dict, final_observed_at)` when the stored quota should be updated.
    - Returns `None` when the existing stored quota should be kept unchanged.
    """
    if not existing_json or not existing_observed_at:
        return incoming_dict, incoming_observed_at

    existing_dt = _parse_iso_datetime(existing_observed_at, tz)
    incoming_dt = _parse_iso_datetime(incoming_observed_at, tz)
    if existing_dt is None or incoming_dt is None:
        return (incoming_dict, incoming_observed_at) if incoming_observed_at >= existing_observed_at else None

    try:
        existing_parsed = json.loads(existing_json)
    except json.JSONDecodeError:
        existing_parsed = None
    if not isinstance(existing_parsed, dict):
        return (incoming_dict, incoming_observed_at) if incoming_dt >= existing_dt else None

    existing_weekly = _quota_dict_has_weekly(existing_parsed)
    incoming_weekly = _quota_dict_has_weekly(incoming_dict)

    if existing_weekly and not incoming_weekly:
        unexpired_weekly = _unexpired_weekly_buckets(
            existing_parsed,
            ref_dt=incoming_dt,
            observed_dt=existing_dt,
            tz=tz,
        )
        if unexpired_weekly:
            # Reject stale 5h-only snapshots older than existing observation.
            if incoming_dt < existing_dt:
                return None
            # Merge: preserve unexpired weekly buckets while updating 5h / non-weekly buckets from incoming.
            existing_source = str(existing_parsed.get("source") or "quota_summary")
            incoming_source = str(incoming_dict.get("source") or "")
            raw_incoming_buckets = incoming_dict.get("buckets")
            incoming_list = raw_incoming_buckets if isinstance(raw_incoming_buckets, list) else []
            merged_non_weekly = _merge_non_weekly_buckets(
                incoming_list,
                normalize_legacy=(existing_source == "quota_summary" and incoming_source != "quota_summary"),
                tz=tz,
            )
            final_observed_at = incoming_observed_at if incoming_dt >= existing_dt else existing_observed_at
            weekly_obs_at = str(existing_parsed.get("weekly_observed_at") or existing_observed_at)
            merged_dict: dict[str, object] = {
                "observed_at": final_observed_at,
                "weekly_observed_at": weekly_obs_at,
                "source": existing_source,
                "buckets": [*unexpired_weekly, *merged_non_weekly],
            }
            return merged_dict, final_observed_at
        # All existing weekly buckets have expired -> allow incoming snapshot if not older.
        return (incoming_dict, incoming_observed_at) if incoming_dt >= existing_dt else None

    if incoming_weekly and not existing_weekly:
        # Upgrade legacy 5h-only snapshot as long as the weekly snapshot is not older than 1 hour behind it.
        if (existing_dt - incoming_dt) <= timedelta(hours=1):
            return incoming_dict, incoming_observed_at
        return None

    return (incoming_dict, incoming_observed_at) if incoming_dt >= existing_dt else None


def _should_replace_account_quota(
    *,
    existing_json: str | None,
    existing_observed_at: str | None,
    incoming_dict: dict[str, object],
    incoming_observed_at: str,
    tz: ZoneInfo,
) -> bool:
    """Compatibility helper indicating whether an incoming snapshot updates the stored quota."""
    return (
        _resolve_account_quota_update(
            existing_json=existing_json,
            existing_observed_at=existing_observed_at,
            incoming_dict=incoming_dict,
            incoming_observed_at=incoming_observed_at,
            tz=tz,
        )
        is not None
    )


def _upsert_observed_accounts(
    conn: sqlite3.Connection,
    *,
    payload: RemoteUsagePushPayload,
    tz: ZoneInfo,
    now_iso: str,
) -> int | None:
    """
    Auto-discover accounts into the decoupled `accounts` table without creating or mutating `users`.
    Returns the account_id for `payload.member.primary_account` if present.
    """
    device_id = payload.device.device_id
    is_live = payload.member.account_source == "live"
    observed_at = (
        _normalize_iso_timestamp(payload.member.account_observed_at, tz)
        or _normalize_iso_timestamp(payload.sent_at, tz)
        or now_iso
    )

    candidates: list[AccountPayload] = []
    seen_emails: set[str] = set()
    if payload.member.primary_account is not None:
        primary_email = payload.member.primary_account.email.strip().lower()
        candidates.append(payload.member.primary_account)
        seen_emails.add(primary_email)
    else:
        primary_email = None

    for acc in payload.member.accounts:
        em = acc.email.strip().lower()
        if em not in seen_emails:
            candidates.append(acc)
            seen_emails.add(em)

    now_dt = _parse_iso_datetime(now_iso, tz) or datetime.now(tz)
    max_quota_obs_dt = now_dt + timedelta(minutes=5)

    primary_account_id: int | None = None
    for acc in candidates:
        em = acc.email.strip().lower()
        has_live_quota = is_live and acc.quota is not None and len(acc.quota.buckets) > 0
        if has_live_quota and acc.quota is not None:
            parsed_obs_dt = _parse_iso_datetime(acc.quota.observed_at, tz)
            clamped_obs_dt = min(parsed_obs_dt, max_quota_obs_dt) if parsed_obs_dt is not None else now_dt
            quota_observed_at: str | None = clamped_obs_dt.isoformat(timespec="seconds")
        else:
            quota_observed_at = None

        if has_live_quota and acc.quota is not None and quota_observed_at is not None:
            quota_dict = acc.quota.model_dump()
            quota_dict["observed_at"] = quota_observed_at
            existing_row = conn.execute(
                "SELECT last_quota_json, quota_observed_at FROM accounts WHERE email = ?",
                (em,),
            ).fetchone()
            if existing_row is None:
                resolved_update: tuple[dict[str, object], str] | None = (quota_dict, quota_observed_at)
            else:
                resolved_update = _resolve_account_quota_update(
                    existing_json=str(existing_row["last_quota_json"])
                    if existing_row["last_quota_json"] is not None
                    else None,
                    existing_observed_at=str(existing_row["quota_observed_at"])
                    if existing_row["quota_observed_at"] is not None
                    else None,
                    incoming_dict=quota_dict,
                    incoming_observed_at=quota_observed_at,
                    tz=tz,
                )
            if resolved_update is not None:
                final_quota_dict, final_obs_at = resolved_update
                quota_json: str | None = json.dumps(final_quota_dict, ensure_ascii=False, separators=(",", ":"))
                quota_observed_at = final_obs_at
                quota_device_id: str | None = device_id
            else:
                quota_json = None
                quota_observed_at = None
                quota_device_id = None
        else:
            quota_json = None
            quota_observed_at = None
            quota_device_id = None

        conn.execute(
            """
            INSERT INTO accounts (
                email, account_name, label, role, pool_id, default_user_id,
                detected_tier_id, detected_tier_name, last_quota_json,
                quota_observed_at, quota_observed_device_id,
                first_seen_at, last_seen_at, created_at, updated_at
            ) VALUES (?, ?, NULL, 'unknown', NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(email) DO UPDATE SET
                account_name = COALESCE(excluded.account_name, accounts.account_name),
                detected_tier_id = COALESCE(excluded.detected_tier_id, accounts.detected_tier_id),
                detected_tier_name = COALESCE(excluded.detected_tier_name, accounts.detected_tier_name),
                last_quota_json = CASE
                    WHEN excluded.quota_observed_at IS NOT NULL THEN excluded.last_quota_json
                    ELSE accounts.last_quota_json
                END,
                quota_observed_at = CASE
                    WHEN excluded.quota_observed_at IS NOT NULL THEN excluded.quota_observed_at
                    ELSE accounts.quota_observed_at
                END,
                quota_observed_device_id = CASE
                    WHEN excluded.quota_observed_at IS NOT NULL THEN excluded.quota_observed_device_id
                    ELSE accounts.quota_observed_device_id
                END,
                last_seen_at = CASE
                    WHEN excluded.last_seen_at > accounts.last_seen_at THEN excluded.last_seen_at
                    ELSE accounts.last_seen_at
                END,
                updated_at = excluded.updated_at
            """,
            (
                em,
                acc.name,
                acc.tier_id,
                acc.tier_name,
                quota_json,
                quota_observed_at,
                quota_device_id,
                observed_at,
                observed_at,
                now_iso,
                now_iso,
            ),
        )
        if primary_email is not None and em == primary_email:
            row = conn.execute("SELECT id FROM accounts WHERE email = ?", (em,)).fetchone()
            if row is not None:
                primary_account_id = int(row["id"])

    return primary_account_id


def _reconcile_integer_distribution(
    existing: dict[int, int],
    target_total: int,
    preferred_account_id: int,
) -> dict[int, int]:
    """Adjust an integer split across accounts so sum(result.values()) == target_total and all values >= 0."""
    clean = {k: max(0, int(v)) for k, v in existing.items() if int(v) > 0}
    if target_total <= 0:
        return {}
    current_sum = sum(clean.values())
    if current_sum == target_total:
        return clean
    if current_sum == 0:
        return {preferred_account_id: target_total}
    if target_total > current_sum:
        clean[preferred_account_id] = clean.get(preferred_account_id, 0) + (target_total - current_sum)
        return clean
    if len(clean) == 1:
        sole_key = next(iter(clean.keys()))
        return {sole_key: target_total}

    # Proportional largest-remainder downscale when local logs shrink on a multi-account bucket.
    raw = {k: (v * target_total) / current_sum for k, v in clean.items()}
    floored = {k: int(val) for k, val in raw.items()}
    remainder = target_total - sum(floored.values())
    order = sorted(
        clean.keys(),
        key=lambda k: (raw[k] - floored[k], clean[k], 1 if k == preferred_account_id else 0, -k),
        reverse=True,
    )
    for idx in range(min(remainder, len(order))):
        floored[order[idx]] += 1
    return {k: v for k, v in floored.items() if v > 0}


def _apply_usage_ledger_bucket(
    conn: sqlite3.Connection,
    *,
    is_hourly: bool,
    device_id: str,
    time_key: str,
    date_key: str | None,
    source: str,
    model_key: str,
    model: str | None,
    display_name: str,
    prev: tuple[int, int, int, int, int],
    new: tuple[int, int, int, int, int],
    effective_account_id: int,
) -> None:
    """
    Maintain strict conservation: SUM_over_accounts(account_usage_*) == usage_* for every field.
    prev / new tuples are (input_tokens, output_tokens, cache_read_tokens, responses, tool_calls).
    """
    deltas = tuple(new[i] - prev[i] for i in range(5))
    if all(d == 0 for d in deltas):
        return

    table = "account_usage_hourly" if is_hourly else "account_usage_daily"
    time_col = "bucket_start" if is_hourly else "date"

    if all(d >= 0 for d in deltas):
        d_inp, d_out, d_cache, d_resp, d_tools = deltas
        d_tot = d_inp + d_out + d_cache
        if is_hourly:
            conn.execute(
                """
                INSERT INTO account_usage_hourly (
                    device_id, account_id, bucket_start, date_key, source, model_key, model, display_name,
                    input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id, account_id, bucket_start, source, model_key) DO UPDATE SET
                    date_key = excluded.date_key,
                    model = excluded.model,
                    display_name = excluded.display_name,
                    input_tokens = account_usage_hourly.input_tokens + excluded.input_tokens,
                    output_tokens = account_usage_hourly.output_tokens + excluded.output_tokens,
                    cache_read_tokens = account_usage_hourly.cache_read_tokens + excluded.cache_read_tokens,
                    total_tokens = account_usage_hourly.total_tokens + excluded.total_tokens,
                    responses = account_usage_hourly.responses + excluded.responses,
                    tool_calls = account_usage_hourly.tool_calls + excluded.tool_calls
                """,
                (
                    device_id,
                    effective_account_id,
                    time_key,
                    date_key,
                    source,
                    model_key,
                    model,
                    display_name,
                    d_inp,
                    d_out,
                    d_cache,
                    d_tot,
                    d_resp,
                    d_tools,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO account_usage_daily (
                    device_id, account_id, date, source, model_key, model, display_name,
                    input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id, account_id, date, source, model_key) DO UPDATE SET
                    model = excluded.model,
                    display_name = excluded.display_name,
                    input_tokens = account_usage_daily.input_tokens + excluded.input_tokens,
                    output_tokens = account_usage_daily.output_tokens + excluded.output_tokens,
                    cache_read_tokens = account_usage_daily.cache_read_tokens + excluded.cache_read_tokens,
                    total_tokens = account_usage_daily.total_tokens + excluded.total_tokens,
                    responses = account_usage_daily.responses + excluded.responses,
                    tool_calls = account_usage_daily.tool_calls + excluded.tool_calls
                """,
                (
                    device_id,
                    effective_account_id,
                    time_key,
                    source,
                    model_key,
                    model,
                    display_name,
                    d_inp,
                    d_out,
                    d_cache,
                    d_tot,
                    d_resp,
                    d_tools,
                ),
            )
        return

    # Shrinkage / non-monotonic correction path: reconcile existing ledger rows to match authoritative `new`.
    rows = conn.execute(
        f"""
        SELECT account_id, input_tokens, output_tokens, cache_read_tokens, responses, tool_calls
        FROM {table}
        WHERE device_id = ? AND {time_col} = ? AND source = ? AND model_key = ?
        """,
        (device_id, time_key, source, model_key),
    ).fetchall()

    existing_cols: list[dict[int, int]] = [{}, {}, {}, {}, {}]
    for r in rows:
        aid = int(r["account_id"])
        existing_cols[0][aid] = int(r["input_tokens"])
        existing_cols[1][aid] = int(r["output_tokens"])
        existing_cols[2][aid] = int(r["cache_read_tokens"])
        existing_cols[3][aid] = int(r["responses"])
        existing_cols[4][aid] = int(r["tool_calls"])

    reconciled = [
        _reconcile_integer_distribution(existing_cols[idx], new[idx], effective_account_id)
        for idx in range(5)
    ]
    all_account_ids = sorted({aid for col in reconciled for aid in col.keys()})

    conn.execute(
        f"DELETE FROM {table} WHERE device_id = ? AND {time_col} = ? AND source = ? AND model_key = ?",
        (device_id, time_key, source, model_key),
    )

    for aid in all_account_ids:
        inp = reconciled[0].get(aid, 0)
        outp = reconciled[1].get(aid, 0)
        cache = reconciled[2].get(aid, 0)
        resp = reconciled[3].get(aid, 0)
        tools = reconciled[4].get(aid, 0)
        tot = inp + outp + cache
        if tot == 0 and resp == 0 and tools == 0:
            continue
        if is_hourly:
            conn.execute(
                """
                INSERT INTO account_usage_hourly (
                    device_id, account_id, bucket_start, date_key, source, model_key, model, display_name,
                    input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    device_id, aid, time_key, date_key, source, model_key, model, display_name,
                    inp, outp, cache, tot, resp, tools,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO account_usage_daily (
                    device_id, account_id, date, source, model_key, model, display_name,
                    input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    device_id, aid, time_key, source, model_key, model, display_name,
                    inp, outp, cache, tot, resp, tools,
                ),
            )


def _apply_prompt_ledger_bucket(
    conn: sqlite3.Connection,
    *,
    is_hourly: bool,
    device_id: str,
    time_key: str,
    date_key: str | None,
    source: str,
    prev_prompts: int,
    new_prompts: int,
    effective_account_id: int,
) -> None:
    delta = new_prompts - prev_prompts
    if delta == 0:
        return

    table = "account_prompts_hourly" if is_hourly else "account_prompts_daily"
    time_col = "bucket_start" if is_hourly else "date"

    if delta > 0:
        if is_hourly:
            conn.execute(
                """
                INSERT INTO account_prompts_hourly (device_id, account_id, bucket_start, date_key, source, user_prompts)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id, account_id, bucket_start, source) DO UPDATE SET
                    date_key = excluded.date_key,
                    user_prompts = account_prompts_hourly.user_prompts + excluded.user_prompts
                """,
                (device_id, effective_account_id, time_key, date_key, source, delta),
            )
        else:
            conn.execute(
                """
                INSERT INTO account_prompts_daily (device_id, account_id, date, source, user_prompts)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(device_id, account_id, date, source) DO UPDATE SET
                    user_prompts = account_prompts_daily.user_prompts + excluded.user_prompts
                """,
                (device_id, effective_account_id, time_key, source, delta),
            )
        return

    rows = conn.execute(
        f"SELECT account_id, user_prompts FROM {table} WHERE device_id = ? AND {time_col} = ? AND source = ?",
        (device_id, time_key, source),
    ).fetchall()
    existing = {int(r["account_id"]): int(r["user_prompts"]) for r in rows}
    reconciled = _reconcile_integer_distribution(existing, new_prompts, effective_account_id)
    conn.execute(
        f"DELETE FROM {table} WHERE device_id = ? AND {time_col} = ? AND source = ?",
        (device_id, time_key, source),
    )
    for aid, val in reconciled.items():
        if val <= 0:
            continue
        if is_hourly:
            conn.execute(
                """
                INSERT INTO account_prompts_hourly (device_id, account_id, bucket_start, date_key, source, user_prompts)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (device_id, aid, time_key, date_key, source, val),
            )
        else:
            conn.execute(
                """
                INSERT INTO account_prompts_daily (device_id, account_id, date, source, user_prompts)
                VALUES (?, ?, ?, ?, ?)
                """,
                (device_id, aid, time_key, source, val),
            )


def reattribute_device_account_history(
    conn: sqlite3.Connection,
    *,
    device_id: str,
    target_account_id: int,
    history_mode: str,
) -> int:
    """
    Reattribute a device's historical account ledger entries:
      - future_only: leave history untouched
      - backfill_unassigned: merge account_id=0 rows into target_account_id
      - reassign_all: rebuild all ledger rows for this device from usage_*/prompts_* under target_account_id
    Returns approximate count of affected daily+hourly usage rows.
    """
    if history_mode == "future_only":
        return 0

    if history_mode == "backfill_unassigned":
        if target_account_id <= 0:
            return 0
        c1 = conn.execute(
            """
            INSERT INTO account_usage_hourly (
                device_id, account_id, bucket_start, date_key, source, model_key, model, display_name,
                input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            )
            SELECT device_id, ?, bucket_start, date_key, source, model_key, model, display_name,
                   input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            FROM account_usage_hourly
            WHERE device_id = ? AND account_id = 0
            ON CONFLICT(device_id, account_id, bucket_start, source, model_key) DO UPDATE SET
                date_key = excluded.date_key,
                model = excluded.model,
                display_name = excluded.display_name,
                input_tokens = account_usage_hourly.input_tokens + excluded.input_tokens,
                output_tokens = account_usage_hourly.output_tokens + excluded.output_tokens,
                cache_read_tokens = account_usage_hourly.cache_read_tokens + excluded.cache_read_tokens,
                total_tokens = account_usage_hourly.total_tokens + excluded.total_tokens,
                responses = account_usage_hourly.responses + excluded.responses,
                tool_calls = account_usage_hourly.tool_calls + excluded.tool_calls
            """,
            (target_account_id, device_id),
        ).rowcount
        conn.execute("DELETE FROM account_usage_hourly WHERE device_id = ? AND account_id = 0", (device_id,))

        c2 = conn.execute(
            """
            INSERT INTO account_usage_daily (
                device_id, account_id, date, source, model_key, model, display_name,
                input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            )
            SELECT device_id, ?, date, source, model_key, model, display_name,
                   input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            FROM account_usage_daily
            WHERE device_id = ? AND account_id = 0
            ON CONFLICT(device_id, account_id, date, source, model_key) DO UPDATE SET
                model = excluded.model,
                display_name = excluded.display_name,
                input_tokens = account_usage_daily.input_tokens + excluded.input_tokens,
                output_tokens = account_usage_daily.output_tokens + excluded.output_tokens,
                cache_read_tokens = account_usage_daily.cache_read_tokens + excluded.cache_read_tokens,
                total_tokens = account_usage_daily.total_tokens + excluded.total_tokens,
                responses = account_usage_daily.responses + excluded.responses,
                tool_calls = account_usage_daily.tool_calls + excluded.tool_calls
            """,
            (target_account_id, device_id),
        ).rowcount
        conn.execute("DELETE FROM account_usage_daily WHERE device_id = ? AND account_id = 0", (device_id,))

        conn.execute(
            """
            INSERT INTO account_prompts_hourly (device_id, account_id, bucket_start, date_key, source, user_prompts)
            SELECT device_id, ?, bucket_start, date_key, source, user_prompts
            FROM account_prompts_hourly
            WHERE device_id = ? AND account_id = 0
            ON CONFLICT(device_id, account_id, bucket_start, source) DO UPDATE SET
                user_prompts = account_prompts_hourly.user_prompts + excluded.user_prompts
            """,
            (target_account_id, device_id),
        )
        conn.execute("DELETE FROM account_prompts_hourly WHERE device_id = ? AND account_id = 0", (device_id,))

        conn.execute(
            """
            INSERT INTO account_prompts_daily (device_id, account_id, date, source, user_prompts)
            SELECT device_id, ?, date, source, user_prompts
            FROM account_prompts_daily
            WHERE device_id = ? AND account_id = 0
            ON CONFLICT(device_id, account_id, date, source) DO UPDATE SET
                user_prompts = account_prompts_daily.user_prompts + excluded.user_prompts
            """,
            (target_account_id, device_id),
        )
        conn.execute("DELETE FROM account_prompts_daily WHERE device_id = ? AND account_id = 0", (device_id,))
        return max(0, c1) + max(0, c2)

    if history_mode == "reassign_all":
        conn.execute("DELETE FROM account_usage_hourly WHERE device_id = ?", (device_id,))
        conn.execute("DELETE FROM account_usage_daily WHERE device_id = ?", (device_id,))
        conn.execute("DELETE FROM account_prompts_hourly WHERE device_id = ?", (device_id,))
        conn.execute("DELETE FROM account_prompts_daily WHERE device_id = ?", (device_id,))

        c1 = conn.execute(
            """
            INSERT INTO account_usage_hourly (
                device_id, account_id, bucket_start, date_key, source, model_key, model, display_name,
                input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            )
            SELECT device_id, ?, bucket_start, date_key, source, model_key, model, display_name,
                   input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            FROM usage_hourly
            WHERE device_id = ?
            """,
            (target_account_id, device_id),
        ).rowcount
        c2 = conn.execute(
            """
            INSERT INTO account_usage_daily (
                device_id, account_id, date, source, model_key, model, display_name,
                input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            )
            SELECT device_id, ?, date, source, model_key, model, display_name,
                   input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            FROM usage_daily
            WHERE device_id = ?
            """,
            (target_account_id, device_id),
        ).rowcount
        conn.execute(
            """
            INSERT INTO account_prompts_hourly (device_id, account_id, bucket_start, date_key, source, user_prompts)
            SELECT device_id, ?, bucket_start, date_key, source, user_prompts
            FROM prompts_hourly
            WHERE device_id = ?
            """,
            (target_account_id, device_id),
        )
        conn.execute(
            """
            INSERT INTO account_prompts_daily (device_id, account_id, date, source, user_prompts)
            SELECT device_id, ?, date, source, user_prompts
            FROM prompts_daily
            WHERE device_id = ?
            """,
            (target_account_id, device_id),
        )
        return max(0, c1) + max(0, c2)

    raise ValueError(f"unsupported history_mode: {history_mode}")


def ingest_usage_payload(
    conn: sqlite3.Connection,
    *,
    payload: RemoteUsagePushPayload,
    tz: ZoneInfo,
    token_label: str = "group",
    bound_user_id: int | None = None,
    now: datetime | None = None,
) -> IngestResult:
    current = (now or datetime.now(tz)).astimezone(tz)
    now_iso = current.isoformat(timespec="seconds")
    yesterday_str = (current.date() - timedelta(days=1)).isoformat()

    existing_event = conn.execute(
        "SELECT device_id, user_id, account_id FROM ingest_events WHERE event_id = ?",
        (payload.event_id,),
    ).fetchone()
    if existing_event is not None:
        if bound_user_id is not None:
            if str(existing_event["device_id"]) != payload.device.device_id:
                raise DeviceOwnershipError("token is not authorized for this device")
            ev_user_id = int(existing_event["user_id"]) if existing_event["user_id"] is not None else None
            if ev_user_id is not None and ev_user_id != bound_user_id:
                raise DeviceOwnershipError("token is not authorized for this device")
            dev_owner = conn.execute(
                "SELECT user_id FROM devices WHERE device_id = ?",
                (str(existing_event["device_id"]),),
            ).fetchone()
            if (
                dev_owner is not None
                and dev_owner["user_id"] is not None
                and int(dev_owner["user_id"]) != bound_user_id
            ):
                raise DeviceOwnershipError("token is not authorized for this device")
        return IngestResult(
            event_id=payload.event_id,
            device_id=str(existing_event["device_id"]),
            user_id=int(existing_event["user_id"]) if existing_event["user_id"] is not None else None,
            account_id=int(existing_event["account_id"]) if existing_event["account_id"] is not None else None,
            duplicate=True,
            hourly_upserted=0,
            daily_upserted=0,
        )

    device = payload.device
    primary = payload.member.primary_account
    account_email = primary.email.strip().lower() if primary is not None else None
    account_name = primary.name if primary is not None else None

    # 1. Check device ownership & out-of-order staleness BEFORE mutating accounts/devices.
    existing_device = conn.execute(
        "SELECT user_id, observed_account_id, manual_account_id, last_usage_generated_at FROM devices WHERE device_id = ?",
        (device.device_id,),
    ).fetchone()
    if bound_user_id is not None and existing_device is not None:
        existing_dev_user_id = int(existing_device["user_id"]) if existing_device["user_id"] is not None else None
        if existing_dev_user_id is not None and existing_dev_user_id != bound_user_id:
            raise DeviceOwnershipError("token is not authorized for this device")

    max_gen_dt = current + timedelta(minutes=5)
    raw_incoming_gen_dt = _parse_iso_datetime(payload.usage.generated_at, tz)
    incoming_gen_dt = min(raw_incoming_gen_dt, max_gen_dt) if raw_incoming_gen_dt is not None else None
    clamped_generated_at = (
        incoming_gen_dt.isoformat(timespec="seconds")
        if incoming_gen_dt is not None
        else payload.usage.generated_at
    )
    raw_prev_gen_dt = (
        _parse_iso_datetime(existing_device["last_usage_generated_at"], tz)
        if existing_device is not None
        else None
    )
    prev_gen_dt = min(raw_prev_gen_dt, max_gen_dt) if raw_prev_gen_dt is not None else None
    is_stale = (
        existing_device is not None
        and prev_gen_dt is not None
        and incoming_gen_dt is not None
        and incoming_gen_dt < prev_gen_dt
    )
    if is_stale:
        # Clock-rollback guard: if incoming bucket totals strictly exceed stored DB totals
        # for the covered window, allow ingest instead of silently discarding as stale_ignored.
        if payload.usage.buckets.daily:
            min_date = min(b.date for b in payload.usage.buckets.daily)
            incoming_daily_tot = sum(
                b.input_tokens + b.output_tokens + b.cache_read_tokens
                for b in payload.usage.buckets.daily
            )
            stored_row = conn.execute(
                "SELECT COALESCE(SUM(total_tokens), 0) AS tot FROM usage_daily WHERE device_id = ? AND date >= ?",
                (device.device_id, min_date),
            ).fetchone()
            stored_daily_tot = int(stored_row["tot"]) if stored_row is not None else 0
            if incoming_daily_tot > stored_daily_tot:
                is_stale = False
        elif payload.usage.buckets.hourly:
            min_bucket = min(_normalize_hour_bucket(b.bucket_start, tz)[0] for b in payload.usage.buckets.hourly)
            incoming_hourly_tot = sum(
                b.input_tokens + b.output_tokens + b.cache_read_tokens
                for b in payload.usage.buckets.hourly
            )
            stored_row = conn.execute(
                "SELECT COALESCE(SUM(total_tokens), 0) AS tot FROM usage_hourly WHERE device_id = ? AND bucket_start >= ?",
                (device.device_id, min_bucket),
            ).fetchone()
            stored_hourly_tot = int(stored_row["tot"]) if stored_row is not None else 0
            if incoming_hourly_tot > stored_hourly_tot:
                is_stale = False

    if is_stale:
        assert existing_device is not None
        # Stale out-of-order snapshots keep existing device ownership & account metadata untouched.
        user_id = int(existing_device["user_id"]) if existing_device["user_id"] is not None else None
        prev_obs_acc = (
            int(existing_device["observed_account_id"])
            if existing_device["observed_account_id"] is not None
            else None
        )
        manual_acc = (
            int(existing_device["manual_account_id"])
            if existing_device["manual_account_id"] is not None
            else None
        )
        stored_observed_acc = prev_obs_acc
        should_auto_backfill_unassigned = False
        effective_account_id = manual_acc if manual_acc is not None else (stored_observed_acc or 0)
    else:
        # 2. Auto-discover accounts (never auto-creates or mutates users).
        observed_account_id = _upsert_observed_accounts(conn, payload=payload, tz=tz, now_iso=now_iso)

        resolved_bound_user_id: int | None = None
        if bound_user_id is not None:
            u_row = conn.execute("SELECT id FROM users WHERE id = ?", (bound_user_id,)).fetchone()
            if u_row is not None:
                resolved_bound_user_id = int(u_row["id"])

        should_auto_backfill_unassigned = False
        if existing_device is not None:
            user_id = int(existing_device["user_id"]) if existing_device["user_id"] is not None else None
            # Only fill user_id if still unassigned AND a bound personal token was used.
            if user_id is None and resolved_bound_user_id is not None:
                user_id = resolved_bound_user_id
            prev_obs_acc = (
                int(existing_device["observed_account_id"])
                if existing_device["observed_account_id"] is not None
                else None
            )
            manual_acc = (
                int(existing_device["manual_account_id"])
                if existing_device["manual_account_id"] is not None
                else None
            )
            # Keep previously observed account if current push has no account (e.g. daemon temporarily stopped).
            stored_observed_acc = observed_account_id if observed_account_id is not None else prev_obs_acc
            # Under one-account-per-device usage, seamlessly backfill prior account_id=0 history
            # when a device observes its first real account.
            if prev_obs_acc is None and manual_acc is None and observed_account_id is not None:
                should_auto_backfill_unassigned = True
        else:
            user_id = resolved_bound_user_id
            manual_acc = None
            stored_observed_acc = observed_account_id

        effective_account_id = manual_acc if manual_acc is not None else (stored_observed_acc or 0)

        # If the device is still unassigned and its effective account has a configured default_user_id,
        # automatically bind the device to that user so pre-registered accounts need zero manual claiming.
        if user_id is None and effective_account_id > 0:
            acc_owner = conn.execute(
                """
                SELECT a.default_user_id
                FROM accounts a
                JOIN users u ON u.id = a.default_user_id
                WHERE a.id = ?
                """,
                (effective_account_id,),
            ).fetchone()
            if acc_owner is not None and acc_owner["default_user_id"] is not None:
                user_id = int(acc_owner["default_user_id"])

    summary_json = json.dumps(
        payload.usage.summary.model_dump(by_alias=True),
        ensure_ascii=False,
        separators=(",", ":"),
    )

    if is_stale:
        # Reject out-of-order stale snapshots from overwriting newer hourly/recent-daily counts.
        # Keep device heartbeat fresh and allow strictly higher-total historical backfill (< yesterday).
        conn.execute(
            "UPDATE devices SET last_received_at = ? WHERE device_id = ?",
            (now_iso, device.device_id),
        )
        daily_count = 0
        for bucket in payload.usage.buckets.daily:
            if bucket.date >= yesterday_str:
                continue
            model_key = bucket.model or ""
            inc_vals = (
                bucket.input_tokens,
                bucket.output_tokens,
                bucket.cache_read_tokens,
                bucket.responses,
                bucket.tool_calls,
            )
            inc_tot = inc_vals[0] + inc_vals[1] + inc_vals[2]
            prev_row = conn.execute(
                """
                SELECT input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
                FROM usage_daily
                WHERE device_id = ? AND date = ? AND source = ? AND model_key = ?
                """,
                (device.device_id, bucket.date, bucket.source, model_key),
            ).fetchone()
            if prev_row is None:
                prev_vals = (0, 0, 0, 0, 0)
                auth_vals = inc_vals
            else:
                prev_vals = (
                    int(prev_row["input_tokens"]),
                    int(prev_row["output_tokens"]),
                    int(prev_row["cache_read_tokens"]),
                    int(prev_row["responses"]),
                    int(prev_row["tool_calls"]),
                )
                prev_tot = int(prev_row["total_tokens"])
                if inc_tot <= prev_tot:
                    continue
                auth_vals = inc_vals
            auth_tot = auth_vals[0] + auth_vals[1] + auth_vals[2]
            conn.execute(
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
                (
                    device.device_id,
                    bucket.date,
                    bucket.source,
                    model_key,
                    bucket.model,
                    bucket.display_name,
                    auth_vals[0],
                    auth_vals[1],
                    auth_vals[2],
                    auth_tot,
                    auth_vals[3],
                    auth_vals[4],
                ),
            )
            _apply_usage_ledger_bucket(
                conn,
                is_hourly=False,
                device_id=device.device_id,
                time_key=bucket.date,
                date_key=None,
                source=bucket.source,
                model_key=model_key,
                model=bucket.model,
                display_name=bucket.display_name,
                prev=prev_vals,
                new=auth_vals,
                effective_account_id=effective_account_id,
            )
            daily_count += 1

        for bucket in payload.usage.buckets.daily_prompts:
            if bucket.date >= yesterday_str:
                continue
            prev_row = conn.execute(
                "SELECT user_prompts FROM prompts_daily WHERE device_id = ? AND date = ? AND source = ?",
                (device.device_id, bucket.date, bucket.source),
            ).fetchone()
            prev_prompts = int(prev_row["user_prompts"]) if prev_row is not None else 0
            if bucket.user_prompts <= prev_prompts:
                continue
            conn.execute(
                """
                INSERT INTO prompts_daily (device_id, date, source, user_prompts)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(device_id, date, source) DO UPDATE SET
                    user_prompts = excluded.user_prompts
                """,
                (device.device_id, bucket.date, bucket.source, bucket.user_prompts),
            )
            _apply_prompt_ledger_bucket(
                conn,
                is_hourly=False,
                device_id=device.device_id,
                time_key=bucket.date,
                date_key=None,
                source=bucket.source,
                prev_prompts=prev_prompts,
                new_prompts=bucket.user_prompts,
                effective_account_id=effective_account_id,
            )

        conn.execute(
            """
            INSERT INTO ingest_events (
                event_id, device_id, user_id, account_id, trigger, sent_at, received_at, status, token_label
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'stale_ignored', ?)
            """,
            (
                payload.event_id,
                device.device_id,
                user_id,
                effective_account_id if effective_account_id > 0 else None,
                payload.trigger,
                payload.sent_at,
                now_iso,
                token_label,
            ),
        )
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
            user_id=user_id,
            account_id=effective_account_id if effective_account_id > 0 else None,
            duplicate=False,
            hourly_upserted=0,
            daily_upserted=daily_count,
            stale=True,
        )

    conn.execute(
        """
        INSERT INTO devices (
            device_id, user_id, observed_account_id, manual_account_id, custom_label,
            label, hostname, platform, os_version, arch, client_kind, client_version,
            member_display_name, account_email, account_name, account_source,
            account_observed_at, last_sent_at, last_received_at, last_trigger,
            file_count, read_failures, last_summary_json, last_usage_generated_at
        ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(device_id) DO UPDATE SET
            user_id = excluded.user_id,
            observed_account_id = excluded.observed_account_id,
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
            last_summary_json = excluded.last_summary_json,
            last_usage_generated_at = excluded.last_usage_generated_at
        """,
        (
            device.device_id,
            user_id,
            stored_observed_acc,
            manual_acc,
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
            clamped_generated_at,
        ),
    )

    # Note: future Phase 2 per-request unattributed buckets should opt out of automatic backfill.
    if should_auto_backfill_unassigned and effective_account_id > 0:
        reattribute_device_account_history(
            conn,
            device_id=device.device_id,
            target_account_id=effective_account_id,
            history_mode="backfill_unassigned",
        )

    # 3. Hourly usage snapshots + delta ledger attribution.
    hourly_count = 0
    for bucket in payload.usage.buckets.hourly:
        norm_start, date_key = _normalize_hour_bucket(bucket.bucket_start, tz)
        model_key = bucket.model or ""
        new_vals = (
            bucket.input_tokens,
            bucket.output_tokens,
            bucket.cache_read_tokens,
            bucket.responses,
            bucket.tool_calls,
        )
        new_tot = new_vals[0] + new_vals[1] + new_vals[2]

        prev_row = conn.execute(
            """
            SELECT input_tokens, output_tokens, cache_read_tokens, responses, tool_calls
            FROM usage_hourly
            WHERE device_id = ? AND bucket_start = ? AND source = ? AND model_key = ?
            """,
            (device.device_id, norm_start, bucket.source, model_key),
        ).fetchone()
        prev_vals = (
            (
                int(prev_row["input_tokens"]),
                int(prev_row["output_tokens"]),
                int(prev_row["cache_read_tokens"]),
                int(prev_row["responses"]),
                int(prev_row["tool_calls"]),
            )
            if prev_row is not None
            else (0, 0, 0, 0, 0)
        )
        if prev_row is not None and prev_vals == new_vals:
            continue

        conn.execute(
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
            (
                device.device_id,
                norm_start,
                date_key,
                bucket.source,
                model_key,
                bucket.model,
                bucket.display_name,
                new_vals[0],
                new_vals[1],
                new_vals[2],
                new_tot,
                new_vals[3],
                new_vals[4],
            ),
        )
        _apply_usage_ledger_bucket(
            conn,
            is_hourly=True,
            device_id=device.device_id,
            time_key=norm_start,
            date_key=date_key,
            source=bucket.source,
            model_key=model_key,
            model=bucket.model,
            display_name=bucket.display_name,
            prev=prev_vals,
            new=new_vals,
            effective_account_id=effective_account_id,
        )
        hourly_count += 1

    # 4. Hourly prompt snapshots + delta ledger attribution.
    for bucket in payload.usage.buckets.hourly_prompts:
        norm_start, date_key = _normalize_hour_bucket(bucket.bucket_start, tz)
        prev_row = conn.execute(
            "SELECT user_prompts FROM prompts_hourly WHERE device_id = ? AND bucket_start = ? AND source = ?",
            (device.device_id, norm_start, bucket.source),
        ).fetchone()
        prev_prompts = int(prev_row["user_prompts"]) if prev_row is not None else 0
        new_prompts = bucket.user_prompts
        if prev_row is not None and prev_prompts == new_prompts:
            continue

        conn.execute(
            """
            INSERT INTO prompts_hourly (device_id, bucket_start, date_key, source, user_prompts)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(device_id, bucket_start, source) DO UPDATE SET
                date_key = excluded.date_key,
                user_prompts = excluded.user_prompts
            """,
            (device.device_id, norm_start, date_key, bucket.source, new_prompts),
        )
        _apply_prompt_ledger_bucket(
            conn,
            is_hourly=True,
            device_id=device.device_id,
            time_key=norm_start,
            date_key=date_key,
            source=bucket.source,
            prev_prompts=prev_prompts,
            new_prompts=new_prompts,
            effective_account_id=effective_account_id,
        )

    # 5. Daily usage snapshots (recent overwrite / historical peak-preservation) + delta ledger.
    daily_count = 0
    for bucket in payload.usage.buckets.daily:
        model_key = bucket.model or ""
        inc_vals = (
            bucket.input_tokens,
            bucket.output_tokens,
            bucket.cache_read_tokens,
            bucket.responses,
            bucket.tool_calls,
        )
        inc_tot = inc_vals[0] + inc_vals[1] + inc_vals[2]

        prev_row = conn.execute(
            """
            SELECT input_tokens, output_tokens, cache_read_tokens, total_tokens, responses, tool_calls
            FROM usage_daily
            WHERE device_id = ? AND date = ? AND source = ? AND model_key = ?
            """,
            (device.device_id, bucket.date, bucket.source, model_key),
        ).fetchone()

        if prev_row is None:
            prev_vals = (0, 0, 0, 0, 0)
            auth_vals = inc_vals
        else:
            prev_vals = (
                int(prev_row["input_tokens"]),
                int(prev_row["output_tokens"]),
                int(prev_row["cache_read_tokens"]),
                int(prev_row["responses"]),
                int(prev_row["tool_calls"]),
            )
            prev_tot = int(prev_row["total_tokens"])
            if bucket.date >= yesterday_str:
                auth_vals = inc_vals
            else:
                # Preserve the higher-total atomic snapshot for dates strictly before yesterday.
                if inc_tot > prev_tot:
                    auth_vals = inc_vals
                elif inc_tot == prev_tot:
                    auth_vals = (
                        inc_vals[0],
                        inc_vals[1],
                        inc_vals[2],
                        max(prev_vals[3], inc_vals[3]),
                        max(prev_vals[4], inc_vals[4]),
                    )
                else:
                    auth_vals = prev_vals

        if prev_row is not None and prev_vals == auth_vals:
            continue

        auth_tot = auth_vals[0] + auth_vals[1] + auth_vals[2]
        conn.execute(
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
            (
                device.device_id,
                bucket.date,
                bucket.source,
                model_key,
                bucket.model,
                bucket.display_name,
                auth_vals[0],
                auth_vals[1],
                auth_vals[2],
                auth_tot,
                auth_vals[3],
                auth_vals[4],
            ),
        )
        _apply_usage_ledger_bucket(
            conn,
            is_hourly=False,
            device_id=device.device_id,
            time_key=bucket.date,
            date_key=None,
            source=bucket.source,
            model_key=model_key,
            model=bucket.model,
            display_name=bucket.display_name,
            prev=prev_vals,
            new=auth_vals,
            effective_account_id=effective_account_id,
        )
        daily_count += 1

    # 6. Daily prompt snapshots + delta ledger.
    for bucket in payload.usage.buckets.daily_prompts:
        prev_row = conn.execute(
            "SELECT user_prompts FROM prompts_daily WHERE device_id = ? AND date = ? AND source = ?",
            (device.device_id, bucket.date, bucket.source),
        ).fetchone()
        prev_prompts = int(prev_row["user_prompts"]) if prev_row is not None else 0
        if bucket.date >= yesterday_str:
            auth_prompts = bucket.user_prompts
        else:
            auth_prompts = max(prev_prompts, bucket.user_prompts)
        if prev_row is not None and prev_prompts == auth_prompts:
            continue

        conn.execute(
            """
            INSERT INTO prompts_daily (device_id, date, source, user_prompts)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(device_id, date, source) DO UPDATE SET
                user_prompts = excluded.user_prompts
            """,
            (device.device_id, bucket.date, bucket.source, auth_prompts),
        )
        _apply_prompt_ledger_bucket(
            conn,
            is_hourly=False,
            device_id=device.device_id,
            time_key=bucket.date,
            date_key=None,
            source=bucket.source,
            prev_prompts=prev_prompts,
            new_prompts=auth_prompts,
            effective_account_id=effective_account_id,
        )

    # 7. Audit log.
    conn.execute(
        """
        INSERT INTO ingest_events (
            event_id, device_id, user_id, account_id, trigger, sent_at, received_at, status, token_label
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'ok', ?)
        """,
        (
            payload.event_id,
            device.device_id,
            user_id,
            effective_account_id if effective_account_id > 0 else None,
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
        user_id=user_id,
        account_id=effective_account_id if effective_account_id > 0 else None,
        duplicate=False,
        hourly_upserted=hourly_count,
        daily_upserted=daily_count,
    )
