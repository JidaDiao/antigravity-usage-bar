#!/usr/bin/env bash
set -euo pipefail

# Usage:
#   PANEL_SSH_TARGET=root@your-server.example.com PANEL_DOMAIN=panel.example.com ./Panel/deploy/deploy.sh
# Optional:
#   PANEL_REMOTE_DIR=/opt/antigravity-panel

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PANEL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
SSH_TARGET="${PANEL_SSH_TARGET:?Please set PANEL_SSH_TARGET, e.g. root@your-server-ip}"
DOMAIN="${PANEL_DOMAIN:?Please set PANEL_DOMAIN, e.g. panel.example.com}"
REMOTE_DIR="${PANEL_REMOTE_DIR:-/opt/antigravity-panel}"

echo "==> Building frontend production bundle..."
(cd "$PANEL_DIR/frontend" && npm run build)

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
tar -czf "$TARBALL" -C "$STAGE_DIR" backend frontend deploy

echo "==> Uploading bundle to $SSH_TARGET:$REMOTE_DIR..."
scp "$TARBALL" "$SSH_TARGET:/tmp/antigravity-panel.tar.gz"

echo "==> Installing and restarting antigravity-panel on remote host..."
ssh "$SSH_TARGET" bash -s -- "$REMOTE_DIR" "$DOMAIN" <<'REMOTE'
set -euo pipefail
REMOTE_DIR="$1"
DOMAIN="$2"

id -u agypanel >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin agypanel
mkdir -p "$REMOTE_DIR/data" /var/www/certbot

rm -rf "$REMOTE_DIR/backend/app" "$REMOTE_DIR/frontend/dist"
tar -xzf /tmp/antigravity-panel.tar.gz -C "$REMOTE_DIR"
rm -f /tmp/antigravity-panel.tar.gz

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

cp "$REMOTE_DIR/deploy/antigravity-panel.service" /etc/systemd/system/antigravity-panel.service
systemctl daemon-reload
systemctl enable --now antigravity-panel.service
systemctl restart antigravity-panel.service

sleep 1
curl -fsS http://127.0.0.1:9095/api/v1/health
echo ""
REMOTE

echo "==> Done! Verify https://$DOMAIN/api/v1/health"
