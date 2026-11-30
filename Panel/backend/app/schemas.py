from __future__ import annotations

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _validate_iso8601(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("timestamp cannot be empty")
    try:
        datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"invalid ISO-8601 timestamp: {value}") from exc
    return cleaned


class AccountPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)

    @field_validator("name", "email")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("value cannot be empty")
        return cleaned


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
    accounts: list[AccountPayload] = Field(default_factory=list)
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

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    cache_share: float | None = Field(default=None, ge=0.0, le=1.0)
    responses: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    user_prompts: int = Field(ge=0)


class ModelMetricsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: str | None = Field(default=None, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    cache_share: float | None = Field(default=None, ge=0.0, le=1.0)
    responses: int = Field(ge=0)
    tool_calls: int = Field(ge=0)


class SourceMetricsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source: Literal["App", "CLI"]
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    cache_share: float | None = Field(default=None, ge=0.0, le=1.0)
    responses: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    user_prompts: int = Field(ge=0)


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
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    cache_share: float | None = Field(default=None, ge=0.0, le=1.0)
    responses: int = Field(ge=0)
    tool_calls: int = Field(ge=0)

    @field_validator("bucket_start")
    @classmethod
    def validate_bucket_start(cls, value: str) -> str:
        return _validate_iso8601(value)


class DailyBucketPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    date: str
    model: str | None = Field(default=None, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    source: Literal["App", "CLI"]
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    cache_share: float | None = Field(default=None, ge=0.0, le=1.0)
    responses: int = Field(ge=0)
    tool_calls: int = Field(ge=0)

    @field_validator("date")
    @classmethod
    def validate_date(cls, value: str) -> str:
        cleaned = value.strip()
        if not _DATE_RE.match(cleaned):
            raise ValueError(f"invalid YYYY-MM-DD date: {value}")
        datetime.strptime(cleaned, "%Y-%m-%d")
        return cleaned


class HourlyPromptBucketPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    bucket_start: str
    source: Literal["App", "CLI"]
    user_prompts: int = Field(ge=0)

    @field_validator("bucket_start")
    @classmethod
    def validate_bucket_start(cls, value: str) -> str:
        return _validate_iso8601(value)


class DailyPromptBucketPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    date: str
    source: Literal["App", "CLI"]
    user_prompts: int = Field(ge=0)

    @field_validator("date")
    @classmethod
    def validate_date(cls, value: str) -> str:
        cleaned = value.strip()
        if not _DATE_RE.match(cleaned):
            raise ValueError(f"invalid YYYY-MM-DD date: {value}")
        datetime.strptime(cleaned, "%Y-%m-%d")
        return cleaned


class UsageBucketsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    hourly_window_hours: int = Field(default=48, ge=1, le=720)
    daily_window_days: int = Field(default=90, ge=1, le=3650)
    hourly: list[HourlyBucketPayload] = Field(default_factory=list)
    daily: list[DailyBucketPayload] = Field(default_factory=list)
    hourly_prompts: list[HourlyPromptBucketPayload] = Field(default_factory=list)
    daily_prompts: list[DailyPromptBucketPayload] = Field(default_factory=list)


class UsageDataPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    generated_at: str
    file_count: int = Field(ge=0)
    read_failures: int = Field(ge=0)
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


class UpdateSettingsRequest(BaseModel):
    group_name: str | None = Field(default=None, min_length=1, max_length=80)
    monthly_plan_cost: float | None = Field(default=None, ge=0.0, le=1_000_000.0)
    clear_monthly_plan_cost: bool = False
    cost_currency: Literal["USD", "CNY"] | None = None
    cost_split_mode: Literal["total_tokens", "weighted_usage"] | None = None
    daily_member_token_limit: int | None = Field(default=None, ge=0)
    clear_daily_member_token_limit: bool = False
    monthly_member_token_limit: int | None = Field(default=None, ge=0)
    clear_monthly_member_token_limit: bool = False
    group_monthly_token_limit: int | None = Field(default=None, ge=0)
    clear_group_monthly_token_limit: bool = False
    online_threshold_minutes: int | None = Field(default=None, ge=1, le=1440)
    expose_group_token_to_viewers: bool | None = None
    new_viewer_password: str | None = Field(default=None, min_length=4, max_length=128)
    new_admin_password: str | None = Field(default=None, min_length=6, max_length=128)


class UpdateMemberRequest(BaseModel):
    custom_name: str | None = Field(default=None, max_length=80)
    clear_custom_name: bool = False
    color: str | None = Field(default=None, max_length=24)
    daily_token_limit: int | None = Field(default=None, ge=0)
    clear_daily_token_limit: bool = False
    monthly_token_limit: int | None = Field(default=None, ge=0)
    clear_monthly_token_limit: bool = False
    is_hidden: bool | None = None


class MergeMembersRequest(BaseModel):
    source_member_id: int
    target_member_id: int


class RebindDeviceRequest(BaseModel):
    member_id: int
    manual_override: bool = True


class CreatePushTokenRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    bound_member_id: int | None = None
