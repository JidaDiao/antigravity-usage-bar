from __future__ import annotations

import base64
from collections import OrderedDict, deque
from dataclasses import dataclass
import hashlib
import hmac
import json
import secrets
from threading import Lock
import time


SESSION_COOKIE_NAME = "agy_panel_session"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    if not password or not encoded:
        return False
    parts = encoded.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    actual = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=len(expected),
    )
    return hmac.compare_digest(actual, expected)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_token(prefix: str = "agy_") -> str:
    return f"{prefix}{secrets.token_urlsafe(24)}"


def token_preview(token: str) -> str:
    cleaned = token.strip()
    if len(cleaned) <= 10:
        return cleaned[:4] + "…"
    return f"{cleaned[:8]}…{cleaned[-4:]}"


def constant_time_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


@dataclass(frozen=True)
class SessionClaims:
    role: str
    exp: int
    ver: int
    user_id: int | None = None


def create_session_cookie(
    *,
    role: str,
    auth_version: int,
    secret: str,
    ttl_seconds: int,
    user_id: int | None = None,
    now: int | None = None,
) -> str:
    current = int(time.time()) if now is None else now
    payload: dict[str, object] = {"role": role, "exp": current + ttl_seconds, "ver": auth_version}
    if user_id is not None:
        payload["uid"] = int(user_id)
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signature = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(signature)}"


def parse_session_cookie(
    cookie_value: str | None,
    *,
    secret: str,
    expected_auth_version: int,
    now: int | None = None,
) -> SessionClaims | None:
    if not cookie_value or "." not in cookie_value:
        return None
    parts = cookie_value.split(".", 1)
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts
    expected_sig = _b64url_encode(
        hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(sig_b64, expected_sig):
        return None
    try:
        raw = json.loads(_b64url_decode(payload_b64))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    role = raw.get("role")
    exp = raw.get("exp")
    ver = raw.get("ver")
    raw_uid = raw.get("uid")
    if role not in ("viewer", "admin") or type(exp) is not int or type(ver) is not int:
        return None
    if raw_uid is not None and (type(raw_uid) is not int or raw_uid <= 0):
        return None
    current = int(time.time()) if now is None else now
    if exp <= current or ver != expected_auth_version:
        return None
    return SessionClaims(role=role, exp=exp, ver=ver, user_id=raw_uid)


def mask_email(email: str | None) -> str | None:
    if not email:
        return None
    cleaned = email.strip()
    if "@" not in cleaned:
        return "***"
    local, domain = cleaned.split("@", 1)
    if len(local) <= 1:
        masked_local = "***"
    elif len(local) == 2:
        masked_local = f"{local[0]}***"
    else:
        masked_local = f"{local[:2]}***"
    return f"{masked_local}@{domain}"


def extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token if token else None


class RateLimiter:
    """Lightweight in-memory sliding-window rate limiter keyed by client IP or device."""

    def __init__(
        self,
        *,
        max_requests: int,
        window_seconds: int,
        max_keys: int = 10_000,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_keys = max(1, int(max_keys))
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = Lock()
        self._last_gc = time.monotonic()

    def _prune_expired(self, cutoff: float) -> None:
        stale = [k for k, q in self._buckets.items() if not q or q[-1] <= cutoff]
        for k in stale:
            del self._buckets[k]

    def allow(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            if now - self._last_gc > max(60, self.window_seconds):
                self._prune_expired(cutoff)
                self._last_gc = now

            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self.max_keys:
                    self._prune_expired(cutoff)
                    self._last_gc = now
                while len(self._buckets) >= self.max_keys:
                    self._buckets.popitem(last=False)
                bucket = deque()
                self._buckets[key] = bucket
            else:
                self._buckets.move_to_end(key)

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(bucket[0] + self.window_seconds - now) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
