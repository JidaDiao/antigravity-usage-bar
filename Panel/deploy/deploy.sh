#!/usr/bin/env bash
set -euo pipefail

# Usage:
#   PANEL_SSH_TARGET=root@your-server.example.com PANEL_DOMAIN=panel.example.com ./Panel/deploy/deploy.sh
# Or store PANEL_SSH_TARGET, PANEL_DOMAIN (and optional PANEL_SSH_PASSWORD / PANEL_REMOTE_DIR)
# in the gitignored project .env file, then simply run:
#   ./Panel/deploy/deploy.sh
# Optional:
#   PANEL_REMOTE_DIR=/opt/antigravity-panel
#   PANEL_SKIP_BUILD=1   # reuse existing Panel/frontend/dist

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PANEL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$PANEL_DIR/.." && pwd)"

load_env_file() {
  local env_file="$1"
  [ -f "$env_file" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in
      ''|\#*) continue ;;
    esac
    [[ "$line" == *=* ]] || continue
    local key="${line%%=*}"
    local val="${line#*=}"
    key="${key#"${key%%[![:space:]]*}"}"
    key="${key%"${key##*[![:space:]]}"}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    # Strip matching single or double quotes around value.
    if [[ "$val" =~ ^\"(.*)\"$ ]] || [[ "$val" =~ ^\'(.*)\'$ ]]; then
      val="${BASH_REMATCH[1]}"
    fi
    # Respect variables already explicitly set in the environment.
    if [ -z "${!key+x}" ]; then
      export "$key=$val"
    fi
  done < "$env_file"
}

load_env_file "$SCRIPT_DIR/.env"
load_env_file "$PANEL_DIR/.env"
load_env_file "$REPO_ROOT/.env"

SSH_TARGET="${PANEL_SSH_TARGET:?Please set PANEL_SSH_TARGET, e.g. root@your-server-ip}"
DOMAIN="${PANEL_DOMAIN:?Please set PANEL_DOMAIN, e.g. panel.example.com}"
REMOTE_DIR="${PANEL_REMOTE_DIR:-/opt/antigravity-panel}"
SSH_OPTS=(-o StrictHostKeyChecking=accept-new -o ConnectTimeout=15)

run_ssh() {
  if [ -n "${PANEL_SSH_PASSWORD:-}" ]; then
    command -v sshpass >/dev/null 2>&1 || {
      echo "Error: PANEL_SSH_PASSWORD is set but sshpass is not installed." >&2
      exit 1
    }
    SSHPASS="$PANEL_SSH_PASSWORD" sshpass -e ssh "${SSH_OPTS[@]}" \
      -o PubkeyAuthentication=no \
      -o PreferredAuthentications=password,keyboard-interactive \
      "$@"
  else
    ssh "${SSH_OPTS[@]}" "$@"
  fi
}

if [ "${PANEL_SKIP_BUILD:-0}" != "1" ]; then
  echo "==> Building frontend production bundle..."
  (cd "$PANEL_DIR/frontend" && npm run build)
elif [ ! -d "$PANEL_DIR/frontend/dist" ]; then
  echo "Error: PANEL_SKIP_BUILD=1 but $PANEL_DIR/frontend/dist does not exist." >&2
  exit 1
fi

echo "==> Packaging backend + frontend static dist..."
STAGE_DIR="$(mktemp -d)"
trap 'rm -rf "$STAGE_DIR"' EXIT

mkdir -p "$STAGE_DIR/backend" "$STAGE_DIR/frontend" "$STAGE_DIR/deploy"
cp -R "$PANEL_DIR/backend/app" "$STAGE_DIR/backend/app"
cp "$PANEL_DIR/backend/requirements.txt" "$STAGE_DIR/backend/requirements.txt"
cp -R "$PANEL_DIR/frontend/dist" "$STAGE_DIR/frontend/dist"
cp "$PANEL_DIR/deploy/antigravity-panel.service" "$STAGE_DIR/deploy/antigravity-panel.service"
cp "$PANEL_DIR/deploy/nginx-panel.conf.example" "$STAGE_DIR/deploy/nginx-panel.conf.example"

TARBALL="$STAGE_DIR/antigravity-panel.tar.gz"
COPYFILE_DISABLE=1 tar -czf "$TARBALL" -C "$STAGE_DIR" backend frontend deploy

echo "==> Uploading and installing antigravity-panel on $SSH_TARGET:$REMOTE_DIR..."
{
  cat <<'REMOTE_HEAD'
set -euo pipefail
REMOTE_DIR="$1"
DOMAIN="$2"
WORK_DIR="$(mktemp -d)"
chmod 0700 "$WORK_DIR"
TAR_TMP="$WORK_DIR/antigravity-panel.tar.gz"
trap 'rm -rf "$WORK_DIR"' EXIT

base64 -d <<'TARBALL_EOF' > "$TAR_TMP"
REMOTE_HEAD
  base64 < "$TARBALL"
  printf '\n'
  cat <<'REMOTE_TAIL'
TARBALL_EOF

id -u agypanel >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin agypanel
mkdir -p "$REMOTE_DIR/data" /var/www/certbot

if [ -f "$REMOTE_DIR/data/usage.db" ]; then
  BACKUP_PATH="$REMOTE_DIR/data/usage.db.bak-$(date +%Y%m%d-%H%M%S)"
  python3 - "$REMOTE_DIR/data/usage.db" "$BACKUP_PATH" <<'PY'
import sqlite3, sys
src_path, dst_path = sys.argv[1:3]
src = sqlite3.connect(src_path)
dst = sqlite3.connect(dst_path)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
PY
  chmod 0600 "$BACKUP_PATH"
  echo "==> Backed up database to $BACKUP_PATH"
fi

rm -rf "$REMOTE_DIR/backend/app" "$REMOTE_DIR/frontend/dist"
tar --warning=no-unknown-keyword -xzf "$TAR_TMP" -C "$REMOTE_DIR"
rm -rf "$WORK_DIR"

if [ ! -d "$REMOTE_DIR/venv" ]; then
  python3 -m venv "$REMOTE_DIR/venv"
fi
if ! "$REMOTE_DIR/venv/bin/pip" install --quiet --timeout 20 -r "$REMOTE_DIR/backend/requirements.txt"; then
  "$REMOTE_DIR/venv/bin/pip" install --quiet --timeout 25 -i https://pypi.tuna.tsinghua.edu.cn/simple -r "$REMOTE_DIR/backend/requirements.txt"
fi

if [ ! -f "$REMOTE_DIR/.env" ]; then
  python3 - "$REMOTE_DIR/.env" "$REMOTE_DIR/data/usage.db" "$REMOTE_DIR/frontend/dist" "$DOMAIN" <<'PY'
import os, secrets, sys
env_path, db_path, static_dir, domain = sys.argv[1:5]
lines = [
    f"PANEL_DB_PATH={db_path}",
    f"PANEL_STATIC_DIR={static_dir}",
    f"PANEL_PUBLIC_URL=https://{domain}",
    "PANEL_TZ=Asia/Shanghai",
    f"PANEL_SESSION_SECRET={secrets.token_hex(32)}",
    f"PANEL_VIEWER_PASSWORD={secrets.token_urlsafe(12)}",
    f"PANEL_ADMIN_PASSWORD={secrets.token_urlsafe(16)}",
    f"PANEL_INGEST_TOKEN=agy_{secrets.token_urlsafe(24)}",
]
fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    fh.write("\n".join(lines) + "\n")
PY
fi

chown -R agypanel:agypanel "$REMOTE_DIR"
chmod 0700 "$REMOTE_DIR/data"
chmod 0600 "$REMOTE_DIR/.env"

python3 - "$REMOTE_DIR/deploy/antigravity-panel.service" /etc/systemd/system/antigravity-panel.service "$REMOTE_DIR" <<'PY'
import pathlib, sys
src, dst, remote_dir = sys.argv[1:4]
content = pathlib.Path(src).read_text(encoding="utf-8")
rendered = content.replace("/opt/antigravity-panel", remote_dir.rstrip("/"))
pathlib.Path(dst).write_text(rendered, encoding="utf-8")
PY
chmod 0644 /etc/systemd/system/antigravity-panel.service

systemctl daemon-reload
systemctl enable --now antigravity-panel.service
systemctl restart antigravity-panel.service

HEALTH_OK=0
for _ in $(seq 1 15); do
  if curl -fsS http://127.0.0.1:9095/api/v1/health; then
    echo ""
    HEALTH_OK=1
    break
  fi
  sleep 0.5
done
if [ "$HEALTH_OK" != "1" ]; then
  echo "Health check failed after restart" >&2
  journalctl -u antigravity-panel -n 20 --no-pager >&2 || true
  exit 1
fi
REMOTE_TAIL
} | run_ssh "$SSH_TARGET" "bash -s -- $(printf '%q' "$REMOTE_DIR") $(printf '%q' "$DOMAIN")"

echo "==> Done! Verify https://$DOMAIN/api/v1/health"
