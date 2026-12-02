from __future__ import annotations

import re

_ULTRA_20X_RE = re.compile(r"(?<![0-9a-z])20x(?![0-9a-z])", re.IGNORECASE)
_ULTRA_5X_RE = re.compile(r"(?<![0-9a-z])5x(?![0-9a-z])", re.IGNORECASE)
_PRO_RE = re.compile(r"(?<![0-9a-z])pro(?![0-9a-z])", re.IGNORECASE)
_FREE_RE = re.compile(r"(?<![0-9a-z])(?:free|starter)(?![0-9a-z])", re.IGNORECASE)


def infer_account_plan_type(
    detected_tier_id: str | None,
    detected_tier_name: str | None,
) -> str | None:
    """
    Infer a normalized subscription plan type from observed GetUserStatus tier hints.
    Returns one of: 'ultra_20x', 'ultra_5x', 'ultra', 'pro', 'free', or None if unknown.
    """
    parts = [p.strip() for p in (detected_tier_id, detected_tier_name) if isinstance(p, str) and p.strip()]
    if not parts:
        return None
    combined = " ".join(parts).lower()

    if "ultra" in combined:
        if _ULTRA_20X_RE.search(combined):
            return "ultra_20x"
        if _ULTRA_5X_RE.search(combined):
            return "ultra_5x"
        return "ultra"
    if _PRO_RE.search(combined):
        return "pro"
    if _FREE_RE.search(combined):
        return "free"
    return None


def check_tier_mismatch(
    pool_plan_type: str | None,
    detected_tier_id: str | None,
    detected_tier_name: str | None,
) -> bool:
    """
    Return True when an account's observed tier clearly contradicts its subscription pool's plan_type.
    Generic 'ultra' observations do NOT trigger false positives against 'ultra_5x' or 'ultra_20x' pools
    because upstream GetUserStatus may omit the 5x/20x multiplier.
    """
    if not pool_plan_type or pool_plan_type == "custom":
        return False
    inferred = infer_account_plan_type(detected_tier_id, detected_tier_name)
    if inferred is None:
        return False

    if pool_plan_type in ("ultra_20x", "ultra_5x"):
        if inferred in (pool_plan_type, "ultra"):
            return False
        return True
    if pool_plan_type == "ultra":
        return inferred not in ("ultra", "ultra_5x", "ultra_20x")
    return inferred != pool_plan_type
