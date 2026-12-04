#!/usr/bin/env bash
set -euo pipefail

PI_HOST="${1:-${CUTTER_PI_HOST:-}}"
if [[ -z "${PI_HOST}" ]]; then
  echo "Usage: $0 <user@host> [remote_dir]" >&2
  echo "   or: CUTTER_PI_HOST=pi@cutter.local $0" >&2
  exit 1
fi

REMOTE_DIR="${2:-headless-cutter}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "Syncing ${REPO_ROOT} -> ${PI_HOST}:~/${REMOTE_DIR} ..."
rsync -az --delete \
  --exclude '.git' \
  --exclude '.venv' \
  --exclude '__pycache__' \
  --exclude '.pytest_cache' \
  --exclude '*.egg-info' \
  --exclude 'designs' \
  "${REPO_ROOT}/" "${PI_HOST}:${REMOTE_DIR}/"

echo "Installing package in ${REMOTE_DIR}/.venv on ${PI_HOST} ..."
ssh "${PI_HOST}" "bash -lc '
  set -euo pipefail
  cd ~/${REMOTE_DIR}
  if [ ! -d .venv ]; then
    python3 -m venv .venv
  fi
  .venv/bin/pip install --upgrade pip >/dev/null
  .venv/bin/pip install --no-build-isolation -e . 2>/dev/null || .venv/bin/pip install -e .
  chmod +x deploy/install-pi-system.sh
'"

echo "Sync complete."
echo "If systemd is already installed, restart with:"
echo "  ssh -t ${PI_HOST} 'sudo systemctl restart cutterd'"
echo "For first-time udev + systemd setup, run:"
echo "  ssh -t ${PI_HOST} 'sudo ~/headless-cutter/deploy/install-pi-system.sh'"
