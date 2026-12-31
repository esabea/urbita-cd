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
if systemctl is-active --quiet urbita-cd.service urbita-cd-executor.socket urbita-cd-executor.service; then
  echo "Stop existing agent explicitly before upgrading"; exit 1
fi
if ! id urbita-cd >/dev/null 2>&1; then
  useradd --system --user-group --no-create-home --shell /usr/sbin/nologin urbita-cd
fi
if id -nG urbita-cd | tr ' ' '\n' | grep -Eq '^(docker|sudo|wheel)$'; then
  echo "Remove privileged memberships before installation"; exit 1
fi
python3 -I - "$target" <<'PY'
import os, stat, sys
from pathlib import Path
target = Path(sys.argv[1])
for path in (*reversed(target.parents), target, target / "agent"):
    if os.path.lexists(path):
        st = path.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid or st.st_mode & 0o022:
            raise SystemExit("Unsafe installation directory")
for path in (target, target / "agent"):
    if any((path / name).is_symlink() for name in ("__init__.py", "__pycache__")):
        raise SystemExit("Unsafe Python installation")
PY
[[ ! -L /etc/urbita-cd && $(stat -c '%u:%a' /etc/urbita-cd) == 0:700 ]] || {
  echo "Require a root-owned 0700 configuration directory"; exit 1
}
for file in discovery.env executor.env; do
  path=/etc/urbita-cd/$file
  [[ -f "$path" && ! -L "$path" && $(stat -c '%u:%a' "$path") == 0:600 ]] || {
    echo "Provision root-owned mode 0600 $file before installing"; exit 1
  }
done
install -d -o root -g root -m 0755 "$target" "$target/agent"
install -o root -g root -m 0644 "$source_dir"/agent/*.py "$target/agent/"
for unit in urbita-cd.service urbita-cd-executor.socket urbita-cd-executor.service; do
  sed "s|@INSTALL_DIR@|$target|g" "$source_dir/deploy/$unit" > "/etc/systemd/system/$unit"
  chmod 0644 "/etc/systemd/system/$unit"
done
systemctl daemon-reload
echo "Installed. Services remain stopped."
