#!/usr/bin/env bash
# Install code and unit only; never start the agent automatically.
set -euo pipefail
[[ $EUID == 0 ]] || { echo "Run as root"; exit 1; }
target=${1:?Specify absolute installation directory}
[[ "$target" =~ ^/opt/([a-zA-Z0-9_-]+/)*urbita-cd$ ]] || { echo "Invalid installation directory"; exit 1; }
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
[[ "$source_dir" != "$target" ]] || { echo "Use a separate checkout"; exit 1; }
command -v python3 >/dev/null
command -v docker >/dev/null
getent group docker >/dev/null
if systemctl is-active --quiet urbita-cd.service; then
  echo "Stop existing agent explicitly before upgrading"; exit 1
fi
if ! id urbita-cd >/dev/null 2>&1; then
  useradd --system --user-group --no-create-home --shell /usr/sbin/nologin urbita-cd
fi
install -d -o root -g root -m 0755 "$target" "$target/agent"
install -o root -g root -m 0644 "$source_dir"/agent/*.py "$target/agent/"
install -d -o root -g root -m 0700 /etc/urbita-cd
if [[ ! -e /etc/urbita-cd/agent.env ]]; then
  install -o root -g root -m 0600 "$source_dir/deploy/agent.env.example" /etc/urbita-cd/agent.env
fi
sed "s|@INSTALL_DIR@|$target|g" "$source_dir/deploy/urbita-cd.service" > /etc/systemd/system/urbita-cd.service
chmod 0644 /etc/systemd/system/urbita-cd.service
systemctl daemon-reload
echo "Installed but not enabled or started. Configure credentials and verify permissions first."
