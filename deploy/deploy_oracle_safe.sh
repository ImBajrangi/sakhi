#!/usr/bin/env bash
# Safe 1-command co-host deployment onto Oracle Cloud Always-Free ARM/AMD alongside 24/7 YouTube streaming.
# Never touches /etc/live-studio, systemd live-stream@* units, or any active ffmpeg process!
set -euo pipefail

if [ "$#" -lt 2 ]; then
  echo "Usage: bash deploy/deploy_oracle_safe.sh ubuntu@<VM_IP> /path/to/<ssh_key>.key"
  exit 1
fi

REMOTE="$1"
KEY="$2"
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
REMOTE_DIR="/opt/aether-agent-sandbox"

echo "[1/4] Packing agent sandbox (excluding .env, data, .venv, workspace)..."
tar -czf /tmp/aether_agent.tar.gz -C "$APP_DIR" \
  Dockerfile docker-compose.yml requirements.txt .env.example app

echo "[2/4] Uploading to $REMOTE:$REMOTE_DIR..."
ssh -i "$KEY" -o StrictHostKeyChecking=accept-new "$REMOTE" "sudo mkdir -p $REMOTE_DIR/sandbox_workspace $REMOTE_DIR/data && sudo chown -R \$USER:\$USER $REMOTE_DIR"
scp -i "$KEY" /tmp/aether_agent.tar.gz "$REMOTE:$REMOTE_DIR/bundle.tar.gz"
rm -f /tmp/aether_agent.tar.gz

echo "[3/4] Installing Docker if missing & building strictly capped 1-OCPU / 1.5GB container..."
ssh -i "$KEY" "$REMOTE" "bash -s" <<'REMOTE_SH'
set -euo pipefail
cd /opt/aether-agent-sandbox
tar -xzf bundle.tar.gz && rm -f bundle.tar.gz
if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
fi
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER" || true
fi
sudo docker compose up -d --build
sudo docker ps --filter name=aether-agent-sandbox
REMOTE_SH

echo "[4/4] Done! Open the GUI securely via SSH tunnel (no open public firewall port!):"
echo "  ssh -N -L 8787:127.0.0.1:8787 -i \"$KEY\" \"$REMOTE\""
echo "  Then browse: http://127.0.0.1:8787"
