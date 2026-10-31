#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
if [[ "$(id -u)" == 0 ]]; then
  echo "Run as your normal WSL user; the installer asks for sudo only when needed." >&2
  exit 1
fi
echo "This installs/replaces only /etc/systemd/system/gitlab-autofix.service."
echo "It also enables your systemd user manager at boot for per-job cgroups."
read -r -p "Continue? [y/N] " reply
[[ "$reply" =~ ^[Yy] ]] || exit 0
tmp=$(mktemp /tmp/opencode/gitlab-autofix-unit.XXXXXX)
trap 'rm -f -- "$tmp"' EXIT
uv run autofix service-template > "$tmp"
sudo loginctl enable-linger "$USER"
sudo install -m 0644 "$tmp" /etc/systemd/system/gitlab-autofix.service
sudo systemctl daemon-reload
sudo systemctl enable --now gitlab-autofix.service
echo "Service installed. To reload changed .env settings: sudo systemctl restart gitlab-autofix"
echo "Logs: journalctl -u gitlab-autofix -f"
