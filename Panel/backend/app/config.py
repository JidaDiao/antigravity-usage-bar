from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import secrets
from zoneinfo import ZoneInfo


APP_VERSION = "1.4.1"
DEFAULT_TIMEZONE = "Asia/Shanghai"


def _load_dotenv(env_file: Path) -> None:
    if not env_file.is_file():
        return
    try:
        content = env_file.read_text(encoding="utf-8")
    except OSError:
        return
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    db_path: Path
    static_dir: Path
    public_url: str
    timezone_name: str
    session_secret: str
    initial_viewer_password: str
    initial_admin_password: str
    initial_ingest_token: str
    session_ttl_seconds: int = 30 * 86400
    max_body_bytes: int = 2 * 1024 * 1024
    trust_proxy_headers: bool = True

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone_name)

    @property
    def push_endpoint_url(self) -> str:
        base = self.public_url.rstrip("/")
        return f"{base}/api/v1/usage/push"

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "Settings":
        backend_root = Path(__file__).resolve().parent.parent
        _load_dotenv(env_file or (backend_root / ".env"))

        default_db = backend_root / "data" / "usage.db"
        default_static = backend_root.parent / "frontend" / "dist"

        db_path = Path(os.environ.get("PANEL_DB_PATH", str(default_db))).expanduser()
        static_dir = Path(os.environ.get("PANEL_STATIC_DIR", str(default_static))).expanduser()
        public_url = os.environ.get("PANEL_PUBLIC_URL", "https://panel.example.com").strip().rstrip("/")
        if not public_url:
            public_url = "https://panel.example.com"

        session_secret = os.environ.get("PANEL_SESSION_SECRET", "").strip()
        if not session_secret:
            session_secret = secrets.token_hex(32)

        viewer_pw = os.environ.get("PANEL_VIEWER_PASSWORD", "").strip() or "antigravity-viewer"
        admin_pw = os.environ.get("PANEL_ADMIN_PASSWORD", "").strip() or "antigravity-admin"
        ingest_token = os.environ.get("PANEL_INGEST_TOKEN", "").strip() or secrets.token_urlsafe(24)

        ttl_raw = os.environ.get("PANEL_SESSION_TTL_SECONDS", "").strip()
        try:
            session_ttl = max(300, int(ttl_raw)) if ttl_raw else 30 * 86400
        except ValueError:
            session_ttl = 30 * 86400

        return cls(
            db_path=db_path,
            static_dir=static_dir,
            public_url=public_url,
            timezone_name=os.environ.get("PANEL_TZ", DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE,
            session_secret=session_secret,
            initial_viewer_password=viewer_pw,
            initial_admin_password=admin_pw,
            initial_ingest_token=ingest_token,
            session_ttl_seconds=session_ttl,
        )
