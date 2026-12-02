from __future__ import annotations

from dataclasses import dataclass
import re

_THIRD_PARTY_3P_RE = re.compile(r"(?<![a-z0-9])3p(?![a-z0-9])")


@dataclass(frozen=True)
class ModelApiPricing:
    """Reference public API pricing in USD per 1,000,000 tokens."""

    input_per_m: float
    output_per_m: float
    cache_read_per_m: float


def classify_quota_family(model_id: str | None, display_name: str | None = None) -> str:
    """Map a logged model identifier or display name into Antigravity's canonical quota families."""
    probe = f"{model_id or ''} {display_name or ''}".lower()
    if any(tok in probe for tok in ("gemini", "argon", "carbon", "neon", "hydrogen", "orchestrator")):
        return "gemini"
    if (
        any(tok in probe for tok in ("claude", "gpt", "codex", "openai", "third-party", "third_party"))
        or _THIRD_PARTY_3P_RE.search(probe) is not None
        or probe.startswith(("o1", "o3", "o4"))
        or any(tok in probe for tok in (" o1", " o3", " o4", "-o1", "-o3", "-o4"))
    ):
        return "claude_gpt"
    return "other"


def quota_bucket_family(label: str | None, bucket_id: str | None = None) -> str:
    """Map a live quota bucket label/id into its canonical quota family."""
    return classify_quota_family(bucket_id, label)


def lookup_model_api_pricing(model_id: str | None, display_name: str | None = None) -> ModelApiPricing:
    """
    Return reference public API pricing (USD / 1M tokens) for estimating equivalent API spend.
    Prices reflect published standard tier rates for input, output, and cached-input reads.
    """
    probe = f"{model_id or ''} {display_name or ''}".lower()

    # Anthropic Claude family
    if "claude" in probe:
        if "opus" in probe:
            # Claude Opus 4.5 / 4.6 ($5 / $25 / $0.50); Opus 4 / 4.1 / 3 ($15 / $75 / $1.50)
            if any(ver in probe for ver in ("4.5", "4-5", "4.6", "4-6", "4.7", "4-7")):
                return ModelApiPricing(input_per_m=5.0, output_per_m=25.0, cache_read_per_m=0.50)
            return ModelApiPricing(input_per_m=15.0, output_per_m=75.0, cache_read_per_m=1.50)
        if "haiku" in probe:
            if any(ver in probe for ver in ("4.5", "4-5", "4.6", "4-6")):
                return ModelApiPricing(input_per_m=1.0, output_per_m=5.0, cache_read_per_m=0.10)
            return ModelApiPricing(input_per_m=0.80, output_per_m=4.0, cache_read_per_m=0.08)
        # Default Claude Sonnet (3.5 / 3.7 / 4 / 4.5 / 4.6)
        return ModelApiPricing(input_per_m=3.0, output_per_m=15.0, cache_read_per_m=0.30)

    # Google Gemini family
    if any(tok in probe for tok in ("gemini", "argon", "carbon", "neon", "hydrogen", "orchestrator")):
        if "flash-lite" in probe or "flash lite" in probe:
            return ModelApiPricing(input_per_m=0.10, output_per_m=0.40, cache_read_per_m=0.025)
        if "flash" in probe:
            if any(ver in probe for ver in ("2.0", "2-0")):
                return ModelApiPricing(input_per_m=0.10, output_per_m=0.40, cache_read_per_m=0.025)
            # Gemini 2.5 / 3 Flash
            return ModelApiPricing(input_per_m=0.30, output_per_m=2.50, cache_read_per_m=0.075)
        if any(ver in probe for ver in ("3-pro", "3.0-pro", "3.1-pro", "3 pro", "3.0 pro", "3.1 pro")):
            return ModelApiPricing(input_per_m=2.0, output_per_m=12.0, cache_read_per_m=0.20)
        # Default Gemini Pro (2.5 Pro)
        return ModelApiPricing(input_per_m=1.25, output_per_m=10.0, cache_read_per_m=0.3125)

    # OpenAI GPT / o-series / Codex family
    if (
        any(tok in probe for tok in ("gpt", "codex", "openai"))
        or probe.startswith(("o1", "o3", "o4"))
        or any(tok in probe for tok in (" o1", " o3", " o4", "-o1", "-o3", "-o4"))
    ):
        if "nano" in probe:
            return ModelApiPricing(input_per_m=0.05, output_per_m=0.40, cache_read_per_m=0.005)
        if "mini" in probe:
            if "o4" in probe:
                return ModelApiPricing(input_per_m=1.10, output_per_m=4.40, cache_read_per_m=0.275)
            return ModelApiPricing(input_per_m=0.25, output_per_m=2.0, cache_read_per_m=0.025)
        if "gpt-5" in probe or "gpt 5" in probe or "codex" in probe:
            return ModelApiPricing(input_per_m=1.25, output_per_m=10.0, cache_read_per_m=0.125)
        if "gpt-4.1" in probe or "gpt 4.1" in probe or "o3" in probe:
            return ModelApiPricing(input_per_m=2.0, output_per_m=8.0, cache_read_per_m=0.50)
        if "o1" in probe:
            return ModelApiPricing(input_per_m=15.0, output_per_m=60.0, cache_read_per_m=7.50)
        return ModelApiPricing(input_per_m=2.50, output_per_m=10.0, cache_read_per_m=1.25)

    # Generic conservative fallback for unknown models
    return ModelApiPricing(input_per_m=2.0, output_per_m=10.0, cache_read_per_m=0.25)


def estimate_api_cost_usd(
    model_id: str | None,
    display_name: str | None,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
) -> float:
    pricing = lookup_model_api_pricing(model_id, display_name)
    return (
        max(0, int(input_tokens)) * pricing.input_per_m
        + max(0, int(output_tokens)) * pricing.output_per_m
        + max(0, int(cache_read_tokens)) * pricing.cache_read_per_m
    ) / 1_000_000.0
