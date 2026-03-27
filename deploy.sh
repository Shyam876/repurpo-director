#!/bin/bash
# Deploy script for repurpo-director on a fresh AWS GPU instance (Ubuntu 22.04 DLAMI)
# Usage: bash deploy.sh
# Run this once on the instance after SSH-ing in.
set -e

REPO_URL="${REPO_URL:-}"  # set via env or edit below
DIRECTOR_DIR="/opt/repurpo-director"

echo "=== repurpo-director deploy ==="

# ── 1. System packages ────────────────────────────────────────────────────────
echo "[1/6] Installing system packages..."
sudo apt-get update -q
sudo apt-get install -y python3.11 python3.11-dev python3-pip curl git

sudo update-alternatives --install /usr/bin/python python /usr/bin/python3.11 1
sudo update-alternatives --install /usr/bin/pip pip /usr/bin/pip3 1

# ── 2. Clone / update repo ────────────────────────────────────────────────────
echo "[2/6] Fetching application code..."
if [ -d "$DIRECTOR_DIR/.git" ]; then
  cd "$DIRECTOR_DIR"
  git pull
else
  if [ -z "$REPO_URL" ]; then
    echo "ERROR: Set REPO_URL or clone the repo to $DIRECTOR_DIR manually, then re-run."
    exit 1
  fi
  sudo git clone "$REPO_URL" "$DIRECTOR_DIR"
  cd "$DIRECTOR_DIR"
fi

# ── 3. Python dependencies ────────────────────────────────────────────────────
echo "[3/6] Installing Python dependencies..."
pip install --no-cache-dir -r requirements.txt
pip install --no-cache-dir vllm

# ── 4. Environment file ───────────────────────────────────────────────────────
echo "[4/6] Checking .env..."
if [ ! -f "$DIRECTOR_DIR/.env" ]; then
  cp "$DIRECTOR_DIR/.env.example" "$DIRECTOR_DIR/.env"
  echo "WARNING: .env created from .env.example — edit $DIRECTOR_DIR/.env before starting."
  echo "         Set DIRECTOR_API_KEY to a strong secret."
  exit 1
fi

# ── 5. Permissions ────────────────────────────────────────────────────────────
echo "[5/6] Setting permissions..."
chmod +x "$DIRECTOR_DIR/start.sh"

# ── 6. Security group reminder ────────────────────────────────────────────────
echo "[6/6] Reminder: AWS security group"
echo "  - Port 8080 open to your main app's IP only"
echo "  - Port 8000 must NOT be open externally (vLLM binds localhost only)"

echo ""
echo "=== Deploy complete ==="
echo "Start the service with:"
echo "  cd $DIRECTOR_DIR && ./start.sh"
echo ""
echo "Or to run as a background process with logs:"
echo "  nohup ./start.sh > /var/log/repurpo-director.log 2>&1 &"
