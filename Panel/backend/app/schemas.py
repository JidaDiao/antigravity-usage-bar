from __future__ import annotations

from datetime import date, datetime, timedelta
import math
import re
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+$")
_MIN_VALID_DATE = date(2020, 1, 1)
_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
_MAX_SAFE_INT = 10**15
NonNegBoundedInt = Annotated[int, Field(ge=0, le=_MAX_SAFE_INT)]


def _max_valid_date() -> date:
    return datetime.now(_SHANGHAI_TZ).date() + timedelta(days=2)


def _validate_date_str(value: str) -> str:
    cleaned = value.strip()
    if not _DATE_RE.match(cleaned):
        raise ValueError(f"invalid YYYY-MM-DD date: {value}")
    parsed = date.fromisoformat(cleaned)
    max_date = _max_valid_date()
    if parsed < _MIN_VALID_DATE or parsed > max_date:
        raise ValueError(f"date out of allowed range [{_MIN_VALID_DATE}, {max_date}]: {cleaned}")
    return cleaned


def _validate_bucket_start_iso(value: str) -> str:
    cleaned = _validate_iso8601(value)
    parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_SHANGHAI_TZ)
    bucket_date = parsed.astimezone(_SHANGHAI_TZ).date()
    max_date = _max_valid_date()
    if bucket_date < _MIN_VALID_DATE or bucket_date > max_date:
        raise ValueError(
            f"bucket_start date out of allowed range [{_MIN_VALID_DATE}, {max_date}]: {cleaned}"
        )
    return cleaned


def _validate_iso8601(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("timestamp cannot be empty")
    try:
        datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"invalid ISO-8601 timestamp: {value}") from exc
    return cleaned


def _try_clean_iso8601(value: Any, *, max_length: int = 64) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_length:
        return None
    try:
        datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        return None
    return cleaned


def _parse_iso_for_compare(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def _try_clean_optional_str(value: Any, *, max_length: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return cleaned[:max_length]


class AccountQuotaBucketPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bucket_id: str = Field(min_length=1, max_length=128)
    label: str = Field(min_length=1, max_length=128)
    window: str = Field(default="unknown", min_length=1, max_length=32)
    remaining_fraction: float = Field(ge=0.0, le=1.0)
    reset_time: str | None = Field(default=None, max_length=64)

    @field_validator("bucket_id", "label", "window")
    @classmethod
    def strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field cannot be empty")
        return cleaned

    @field_validator("reset_time")
    @classmethod
    def validate_reset_time(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _try_clean_iso8601(value, max_length=64)


class AccountQuotaSnapshotPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    observed_at: str
    source: str = Field(default="live", max_length=32)
    buckets: list[AccountQuotaBucketPayload] = Field(default_factory=list, max_length=64)

    @field_validator("observed_at")
    @classmethod
    def validate_observed_at(cls, value: str) -> str:
        return _validate_iso8601(value)


class AccountPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    tier_id: str | None = Field(default=None, max_length=128)
    tier_name: str | None = Field(default=None, max_length=128)
    quota: AccountQuotaSnapshotPayload | None = None

    @field_validator("name", "email")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("value cannot be empty")
        return cleaned

    @field_validator("tier_id", "tier_name", mode="before")
    @classmethod
    def normalize_optional(cls, value: Any) -> str | None:
        # Optional tier hints must degrade gracefully and never reject a token push.
        return _try_clean_optional_str(value, max_length=128)

    @field_validator("quota", mode="before")
    @classmethod
    def coerce_quota_gracefully(cls, value: Any) -> Any:
        """
        Best-effort sanitization of optional local quota snapshots.
        Any unexpected field shape degrades to None (or drops invalid buckets) so token ingestion never fails with 422.
        """
        if value is None or isinstance(value, AccountQuotaSnapshotPayload):
            return value
        if not isinstance(value, dict):
            return None

        observed_at = _try_clean_iso8601(value.get("observed_at"), max_length=64)
        raw_buckets = value.get("buckets")
        if observed_at is None or not isinstance(raw_buckets, list):
            return None

        source = _try_clean_optional_str(value.get("source"), max_length=32) or "live"
        merged: list[dict[str, Any]] = []
        idx_by_key: dict[tuple[str, str], int] = {}

        for item in raw_buckets:
            if not isinstance(item, dict):
                continue
            bucket_id = _try_clean_optional_str(item.get("bucket_id"), max_length=128)
            label = _try_clean_optional_str(item.get("label"), max_length=128)
            window = _try_clean_optional_str(item.get("window"), max_length=32) or "unknown"
            frac = item.get("remaining_fraction")
            if not bucket_id or not label or not isinstance(frac, (int, float)) or isinstance(frac, bool):
                continue
            if not math.isfinite(frac):
                continue
            clamped = round(min(max(float(frac), 0.0), 1.0), 4)
            reset_time = _try_clean_iso8601(item.get("reset_time"), max_length=64)

            key = (bucket_id, window)
            if key in idx_by_key:
                existing = merged[idx_by_key[key]]
                existing["remaining_fraction"] = min(existing["remaining_fraction"], clamped)
                if reset_time:
                    if not existing["reset_time"]:
                        existing["reset_time"] = reset_time
                    else:
                        new_dt = _parse_iso_for_compare(reset_time)
                        old_dt = _parse_iso_for_compare(existing["reset_time"])
                        if new_dt is not None and old_dt is not None:
                            if new_dt < old_dt:
                                existing["reset_time"] = reset_time
                        elif reset_time < existing["reset_time"]:
                            existing["reset_time"] = reset_time
            elif len(merged) < 64:
                idx_by_key[key] = len(merged)
                merged.append(
                    {
                        "bucket_id": bucket_id,
                        "label": label,
                        "window": window,
                        "remaining_fraction": clamped,
                        "reset_time": reset_time,
                    }
                )

        if not merged:
            return None
        return {
            "observed_at": observed_at,
            "source": source,
            "buckets": merged,
        }


class DevicePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    device_id: str = Field(min_length=1, max_length=128)
    label: str | None = Field(default=None, max_length=128)
    hostname: str = Field(min_length=1, max_length=255)
    platform: str = Field(min_length=1, max_length=32)
    os_version: str = Field(min_length=1, max_length=128)
    arch: str = Field(min_length=1, max_length=64)
    client_kind: str = Field(min_length=1, max_length=64)
    client_version: str = Field(min_length=1, max_length=64)

    @field_validator("device_id", "hostname", "platform", "os_version", "arch", "client_kind", "client_version")
    @classmethod
    def strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("field cannot be empty")
        return cleaned

    @field_validator("label")
    @classmethod
    def normalize_label(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class MemberPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    display_name: str | None = Field(default=None, max_length=128)
    primary_account: AccountPayload | None = None
    accounts: list[AccountPayload] = Field(default_factory=list, max_length=32)
    account_source: Literal["live", "cached", "none"] = "none"
    account_observed_at: str | None = None

    @field_validator("display_name")
    @classmethod
    def normalize_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("account_observed_at")
    @classmethod
    def validate_observed_at(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_iso8601(value)


class OverallMetricsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    input_tokens: NonNegBoundedInt
    output_tokens: NonNegBoundedInt
    cache_read_tokens: NonNegBoundedInt
    total_tokens: NonNegBoundedInt
    cache_share: float | None = Field(default=None, ge=0.0, le=1.0)
    responses: NonNegBoundedInt
    tool_calls: NonNegBoundedInt
    user_prompts: NonNegBoundedInt


class ModelMetricsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: str | None = Field(default=None, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    input_tokens: NonNegBoundedInt
    output_tokens: NonNegBoundedInt
    cache_read_tokens: NonNegBoundedInt
    total_tokens: NonNegBoundedInt
    cache_share: float | None = Field(default=None, ge=0.0, le=1.0)
    responses: NonNegBoundedInt
    tool_calls: NonNegBoundedInt


class SourceMetricsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source: Literal["App", "CLI"]
    input_tokens: NonNegBoundedInt
    output_tokens: NonNegBoundedInt
    cache_read_tokens: NonNegBoundedInt
    total_tokens: NonNegBoundedInt
    cache_share: float | None = Field(default=None, ge=0.0, le=1.0)
    responses: NonNegBoundedInt
    tool_calls: NonNegBoundedInt
    user_prompts: NonNegBoundedInt


class RangeSummaryPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    overall: OverallMetricsPayload
    models: list[ModelMetricsPayload] = Field(default_factory=list)
    sources: list[SourceMetricsPayload] = Field(default_factory=list)


class SummaryCollectionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    today: RangeSummaryPayload
    week: RangeSummaryPayload = Field(alias="7d")
    month: RangeSummaryPayload = Field(alias="30d")
    all: RangeSummaryPayload


class HourlyBucketPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bucket_start: str
    model: str | None = Field(default=None, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    source: Literal["App", "CLI"]
    input_tokens: NonNegBoundedInt
    output_tokens: NonNegBoundedInt
    cache_read_tokens: NonNegBoundedInt
    total_tokens: NonNegBoundedInt
    cache_share: float | None = Field(default=None, ge=0.0, le=1.0)
    responses: NonNegBoundedInt
    tool_calls: NonNegBoundedInt

    @field_validator("bucket_start")
    @classmethod
    def validate_bucket_start(cls, value: str) -> str:
        return _validate_bucket_start_iso(value)


class DailyBucketPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    date: str
    model: str | None = Field(default=None, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    source: Literal["App", "CLI"]
    input_tokens: NonNegBoundedInt
    output_tokens: NonNegBoundedInt
    cache_read_tokens: NonNegBoundedInt
    total_tokens: NonNegBoundedInt
    cache_share: float | None = Field(default=None, ge=0.0, le=1.0)
    responses: NonNegBoundedInt
    tool_calls: NonNegBoundedInt

    @field_validator("date")
    @classmethod
    def validate_date(cls, value: str) -> str:
        return _validate_date_str(value)


class HourlyPromptBucketPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bucket_start: str
    source: Literal["App", "CLI"]
    user_prompts: NonNegBoundedInt

    @field_validator("bucket_start")
    @classmethod
    def validate_bucket_start(cls, value: str) -> str:
        return _validate_bucket_start_iso(value)


class DailyPromptBucketPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    date: str
    source: Literal["App", "CLI"]
    user_prompts: NonNegBoundedInt

    @field_validator("date")
    @classmethod
    def validate_date(cls, value: str) -> str:
        return _validate_date_str(value)


class UsageBucketsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    hourly_window_hours: int = Field(default=48, ge=1, le=720)
    daily_window_days: int = Field(default=90, ge=1, le=3650)
    hourly: list[HourlyBucketPayload] = Field(default_factory=list, max_length=2000)
    daily: list[DailyBucketPayload] = Field(default_factory=list, max_length=5000)
    hourly_prompts: list[HourlyPromptBucketPayload] = Field(default_factory=list, max_length=2000)
    daily_prompts: list[DailyPromptBucketPayload] = Field(default_factory=list, max_length=5000)


class UsageDataPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    generated_at: str
    file_count: NonNegBoundedInt
    read_failures: NonNegBoundedInt
    summary: SummaryCollectionPayload
    buckets: UsageBucketsPayload

    @field_validator("generated_at")
    @classmethod
    def validate_generated_at(cls, value: str) -> str:
        return _validate_iso8601(value)


class RemoteUsagePushPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: int
    event_id: str = Field(min_length=1, max_length=128)
    trigger: Literal["startup", "scheduled", "manual", "test"]
    sent_at: str
    timezone: str = Field(default="Asia/Shanghai", max_length=64)
    device: DevicePayload
    member: MemberPayload
    usage: UsageDataPayload

    @field_validator("schema_version")
    @classmethod
    def validate_schema_version(cls, value: int) -> int:
        if value != 1:
            raise ValueError(f"unsupported schema_version: {value} (expected 1)")
        return value

    @field_validator("sent_at")
    @classmethod
    def validate_sent_at(cls, value: str) -> str:
        return _validate_iso8601(value)


# --- Admin & Auth Request Schemas ---


class LoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    require_admin: bool = False


class ViewerSelectRequest(BaseModel):
    user_id: int | None = Field(default=None, ge=1)
    username: str | None = Field(default=None, max_length=80)
    create_if_missing: bool = True

    @field_validator("username")
    @classmethod
    def strip_username(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("用户名不能为空")
        return cleaned


class UpdateSettingsRequest(BaseModel):
    group_name: str | None = Field(default=None, min_length=1, max_length=80)
    monthly_plan_cost: float | None = Field(default=None, ge=0.0, le=1_000_000.0)
    clear_monthly_plan_cost: bool = False
    cost_currency: Literal["USD", "CNY"] | None = None
    cost_split_mode: Literal["total_tokens", "weighted_usage"] | None = None
    daily_member_token_limit: NonNegBoundedInt | None = None
    clear_daily_member_token_limit: bool = False
    monthly_member_token_limit: NonNegBoundedInt | None = None
    clear_monthly_member_token_limit: bool = False
    group_monthly_token_limit: NonNegBoundedInt | None = None
    clear_group_monthly_token_limit: bool = False
    online_threshold_minutes: int | None = Field(default=None, ge=1, le=1440)
    expose_group_token_to_viewers: bool | None = None
    guard_enabled: bool | None = None
    guard_policy_ttl_seconds: int | None = Field(default=None, ge=60, le=86400)
    guard_fast_sync_ratio: float | None = Field(default=None, ge=0.5, le=1.0)
    guard_fast_sync_interval_seconds: int | None = Field(default=None, ge=15, le=300)
    guard_fail_mode: Literal["open", "closed"] | None = None
    new_viewer_password: str | None = Field(default=None, min_length=4, max_length=128)
    new_admin_password: str | None = Field(default=None, min_length=6, max_length=128)


class CreateUserRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    color: str | None = Field(default=None, max_length=24)
    daily_token_limit: NonNegBoundedInt | None = None
    monthly_token_limit: NonNegBoundedInt | None = None
    note: str | None = Field(default=None, max_length=240)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name cannot be empty")
        return cleaned


class UpdateUserRequest(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    # Compatibility alias for legacy custom_name clients
    custom_name: str | None = Field(default=None, max_length=80)
    color: str | None = Field(default=None, max_length=24)
    daily_token_limit: NonNegBoundedInt | None = None
    clear_daily_token_limit: bool = False
    monthly_token_limit: NonNegBoundedInt | None = None
    clear_monthly_token_limit: bool = False
    is_hidden: bool | None = None
    note: str | None = Field(default=None, max_length=240)
    clear_note: bool = False


class MergeUsersRequest(BaseModel):
    source_user_id: int | None = None
    target_user_id: int | None = None
    # Compatibility aliases
    source_member_id: int | None = None
    target_member_id: int | None = None

    def resolved_pair(self) -> tuple[int, int]:
        src = self.source_user_id if self.source_user_id is not None else self.source_member_id
        dst = self.target_user_id if self.target_user_id is not None else self.target_member_id
        if src is None or dst is None:
            raise ValueError("source_user_id and target_user_id are required")
        return src, dst


PoolPlanTypeLiteral = Literal["ultra_20x", "ultra_5x", "ultra", "pro", "free", "custom"]


class CreatePoolRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    plan_type: PoolPlanTypeLiteral = "ultra"
    primary_account_id: int | None = None
    color: str | None = Field(default=None, max_length=24)
    monthly_cost: float | None = Field(default=None, ge=0.0, le=1_000_000.0)
    cost_currency: Literal["USD", "CNY"] = "USD"
    cost_split_mode: Literal["total_tokens", "weighted_usage"] = "total_tokens"
    window_5h_token_limit: NonNegBoundedInt | None = None
    weekly_token_limit: NonNegBoundedInt | None = None
    monthly_token_limit: NonNegBoundedInt | None = None
    note: str | None = Field(default=None, max_length=240)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("pool name cannot be empty")
        return cleaned


class UpdatePoolRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    plan_type: PoolPlanTypeLiteral | None = None
    primary_account_id: int | None = None
    clear_primary_account: bool = False
    color: str | None = Field(default=None, max_length=24)
    monthly_cost: float | None = Field(default=None, ge=0.0, le=1_000_000.0)
    clear_monthly_cost: bool = False
    cost_currency: Literal["USD", "CNY"] | None = None
    cost_split_mode: Literal["total_tokens", "weighted_usage"] | None = None
    window_5h_token_limit: NonNegBoundedInt | None = None
    clear_window_5h_token_limit: bool = False
    weekly_token_limit: NonNegBoundedInt | None = None
    clear_weekly_token_limit: bool = False
    monthly_token_limit: NonNegBoundedInt | None = None
    clear_monthly_token_limit: bool = False
    is_hidden: bool | None = None
    note: str | None = Field(default=None, max_length=240)
    clear_note: bool = False


class CreateAccountRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    label: str | None = Field(default=None, max_length=80)
    role: Literal["primary", "family_member", "standalone", "unknown"] = "unknown"
    pool_id: int | None = None
    default_user_id: int | None = None

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("邮箱格式无效")
        return cleaned


class UpdateAccountRequest(BaseModel):
    label: str | None = Field(default=None, max_length=80)
    clear_label: bool = False
    role: Literal["primary", "family_member", "standalone", "unknown"] | None = None
    pool_id: int | None = None
    clear_pool: bool = False
    default_user_id: int | None = None
    clear_default_user: bool = False


class UpdateDeviceRequest(BaseModel):
    user_id: int | None = None
    clear_user: bool = False
    # Compatibility alias
    member_id: int | None = None
    custom_label: str | None = Field(default=None, max_length=128)
    clear_custom_label: bool = False
    manual_account_id: int | None = None
    clear_manual_account: bool = False
    history_mode: Literal["future_only", "backfill_unassigned", "reassign_all"] = "future_only"
    apply_history_mode: bool = False


class CreatePushTokenRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    bound_user_id: int | None = None
    # Compatibility alias
    bound_member_id: int | None = None

    def resolved_bound_user_id(self) -> int | None:
        return self.bound_user_id if self.bound_user_id is not None else self.bound_member_id


QuotaRuleScopeLiteral = Literal["device", "user", "account", "pool", "user_pool"]
QuotaRuleWindowLiteral = Literal["5h", "today", "week", "month"]
QuotaRuleMetricLiteral = Literal["total_tokens", "weighted_usage"]
QuotaRuleActionLiteral = Literal["warn", "block"]


class CreateQuotaRuleRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scope_type: QuotaRuleScopeLiteral
    device_id: str | None = Field(default=None, max_length=128)
    user_id: int | None = Field(default=None, ge=1)
    account_id: int | None = Field(default=None, ge=1)
    pool_id: int | None = Field(default=None, ge=1)
    window_kind: QuotaRuleWindowLiteral
    metric: QuotaRuleMetricLiteral = "total_tokens"
    limit_value: int = Field(ge=1, le=_MAX_SAFE_INT)
    warn_ratio: float = Field(default=0.8, gt=0.0, le=1.0)
    action: QuotaRuleActionLiteral = "warn"
    enabled: bool = True
    note: str | None = Field(default=None, max_length=240)

    @field_validator("name")
    @classmethod
    def strip_rule_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("规则名称不能为空")
        return cleaned

    @model_validator(mode="after")
    def validate_scope_targets(self) -> "CreateQuotaRuleRequest":
        s = self.scope_type
        if s == "device":
            if not self.device_id or not self.device_id.strip():
                raise ValueError("device 规则必须指定 device_id")
            self.device_id = self.device_id.strip()
            self.user_id = None
            self.account_id = None
            self.pool_id = None
        elif s == "user":
            if self.user_id is None:
                raise ValueError("user 规则必须指定 user_id")
            self.device_id = None
            self.account_id = None
            self.pool_id = None
        elif s == "account":
            if self.account_id is None:
                raise ValueError("account 规则必须指定 account_id")
            self.device_id = None
            self.user_id = None
            self.pool_id = None
        elif s == "pool":
            if self.pool_id is None:
                raise ValueError("pool 规则必须指定 pool_id")
            self.device_id = None
            self.user_id = None
            self.account_id = None
        elif s == "user_pool":
            if self.user_id is None or self.pool_id is None:
                raise ValueError("user_pool 规则必须同时指定 user_id 和 pool_id")
            self.device_id = None
            self.account_id = None
        return self


class UpdateQuotaRuleRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    window_kind: QuotaRuleWindowLiteral | None = None
    metric: QuotaRuleMetricLiteral | None = None
    limit_value: int | None = Field(default=None, ge=1, le=_MAX_SAFE_INT)
    warn_ratio: float | None = Field(default=None, gt=0.0, le=1.0)
    action: QuotaRuleActionLiteral | None = None
    enabled: bool | None = None
    note: str | None = Field(default=None, max_length=240)
    clear_note: bool = False

    @field_validator("name")
    @classmethod
    def strip_optional_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("规则名称不能为空")
        return cleaned
