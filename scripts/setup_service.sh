#!/usr/bin/env bash
set -euo pipefail

# Creates and enables a systemd service for Kittybox.
# Defaults assume this script is run from within the repository.

SERVICE_NAME="kittybox"
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${SUDO_USER:-${USER}}"
PYTHON_BIN=""

usage() {
  cat <<'EOF'
Usage: sudo bash scripts/setup_service.sh [options]

Options:
  --service-name NAME   systemd service name (default: kittybox)
  --app-dir PATH        app working directory (default: repo root)
  --user USER           Linux user to run the app (default: invoking user)
  --python PATH         python executable to run app.py
  -h, --help            show this help

Notes:
  - If --python is omitted, script prefers APP_DIR/.venv/bin/python, then python3 on PATH.
  - This script writes /etc/systemd/system/<service-name>.service and enables it at boot.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --service-name)
      SERVICE_NAME="$2"
      shift 2
      ;;
    --app-dir)
      APP_DIR="$2"
      shift 2
      ;;
    --user)
      RUN_USER="$2"
      shift 2
      ;;
    --python)
      PYTHON_BIN="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage
      exit 1
      ;;
  esac
done

if [[ $EUID -ne 0 ]]; then
  echo "Please run as root (use sudo)." >&2
  exit 1
fi

if [[ ! -d "$APP_DIR" ]]; then
  echo "App directory does not exist: $APP_DIR" >&2
  exit 1
fi

if [[ ! -f "$APP_DIR/app.py" ]]; then
  echo "app.py not found in: $APP_DIR" >&2
  exit 1
fi

if ! id "$RUN_USER" >/dev/null 2>&1; then
  echo "Run user does not exist: $RUN_USER" >&2
  exit 1
fi

if [[ -z "$PYTHON_BIN" ]]; then
  if [[ -x "$APP_DIR/.venv/bin/python" ]]; then
    PYTHON_BIN="$APP_DIR/.venv/bin/python"
  else
    if ! command -v python3 >/dev/null 2>&1; then
      echo "python3 not found and no --python provided." >&2
      exit 1
    fi
    PYTHON_BIN="$(command -v python3)"
  fi
fi

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Python executable is not executable: $PYTHON_BIN" >&2
  exit 1
fi

SERVICE_PATH="/etc/systemd/system/${SERVICE_NAME}.service"

cat > "$SERVICE_PATH" <<EOF
[Unit]
Description=Kittybox Cat TV Flask Service
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$RUN_USER
Group=$RUN_USER
WorkingDirectory=$APP_DIR
Environment=PYTHONUNBUFFERED=1
ExecStart=$PYTHON_BIN $APP_DIR/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable "$SERVICE_NAME"
systemctl restart "$SERVICE_NAME"

echo "Service installed and started: $SERVICE_NAME"
echo "Check status: sudo systemctl status $SERVICE_NAME"
echo "View logs:    sudo journalctl -u $SERVICE_NAME -f"
