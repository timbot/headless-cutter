#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo: sudo $0" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SERVICE_USER="${CUTTER_USER:-${SUDO_USER:-$(stat -c '%U' "${INSTALL_DIR}")}}"

echo "[1/4] Installing udev rules for Silhouette cutters (VID 3844 & 0b4d)..."
install -m 0644 "${SCRIPT_DIR}/99-silhouette.rules" /etc/udev/rules.d/99-silhouette.rules
udevadm control --reload-rules
udevadm trigger --subsystem-match=usb --action=change
udevadm settle

echo "[2/4] Ensuring user '${SERVICE_USER}' is in group 'lp'..."
usermod -aG lp "${SERVICE_USER}"

echo "[3/4] Installing systemd unit cutterd.service (user=${SERVICE_USER}, dir=${INSTALL_DIR})..."
sed \
  -e "s|__USER__|${SERVICE_USER}|g" \
  -e "s|__INSTALL_DIR__|${INSTALL_DIR}|g" \
  "${SCRIPT_DIR}/cutterd.service" > /etc/systemd/system/cutterd.service
chmod 0644 /etc/systemd/system/cutterd.service
systemctl daemon-reload
systemctl enable cutterd.service

echo "[4/4] Starting cutterd.service..."
systemctl restart cutterd.service
sleep 3
systemctl --no-pager --full status cutterd.service || true

echo ""
echo "Done! Test with: curl -s http://localhost:8765/status | python3 -m json.tool"
