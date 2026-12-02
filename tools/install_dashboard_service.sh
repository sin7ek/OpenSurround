#!/usr/bin/env bash
set -euo pipefail
umask 077
if [[ $EUID -eq 0 ]]; then
    echo "Run as your normal OpenSurround user, not root." >&2
    exit 1
fi
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
host="${1:-192.168.1.158}"
config="$root/configs/8ch-local.toml"
secret_dir="$HOME/.config/opensurround"
secret="$secret_dir/dashboard.password"
unit_dir="$HOME/.config/systemd/user"
unit="$unit_dir/opensurround-dashboard.service"
if [[ ! -f "$config" || ! -x "$root/.venv/bin/python" ]]; then
    echo "Missing local configuration or virtual environment." >&2
    exit 1
fi
# Explicit private IPv4 address; no wildcard binds.
"$root/.venv/bin/python" - "$host" <<'PY'
import ipaddress, sys
ip = ipaddress.IPv4Address(sys.argv[1])
if not any(ip in ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
    raise SystemExit("Specify a private LAN IPv4 address")
PY
# Avoid interpolating systemd specifiers or shell-sensitive paths.
for path in "$root" "$HOME"; do
    if [[ ! "$path" =~ ^/[a-zA-Z0-9_./-]+$ ]]; then
        echo "Unsupported checkout or home path: $path" >&2
        exit 1
    fi
done
mkdir -p "$secret_dir" "$unit_dir"
chmod 700 "$secret_dir"
if [[ ! -e "$secret" ]]; then
    read -rsp "New dashboard password (at least 16 characters): " password
    echo
    read -rsp "Repeat password: " confirm
    echo
    if [[ ${#password} -lt 16 || ${#password} -gt 4096 || "$password" != "$confirm" ]]; then
        echo "Passwords must match and be 16–4096 characters." >&2
        exit 1
    fi
    (set -o noclobber; printf '%s\n' "$password" > "$secret")
    unset password confirm
fi
if [[ ! -f "$secret" || -L "$secret" || ! -O "$secret" ]]; then
    echo "Expected a regular password file owned by the current user." >&2
    exit 1
fi
chmod 600 "$secret"
if [[ $(wc -c < "$secret") -lt 16 ]]; then
    echo "Existing password file is too short." >&2
    exit 1
fi
# Refuse to replace an unmanaged manual dashboard that is still listening.
if ! systemctl --user is-active --quiet opensurround-dashboard.service; then
    if [[ -n $(ss -ltnH '( sport = :8098 )') ]]; then
        echo "Port 8098 already in use. Stop the manually started dashboard first." >&2
        exit 1
    fi
fi
cat > "$unit" <<EOF
[Unit]
Description=OpenSurround local dashboard
StartLimitIntervalSec=0

[Service]
Type=simple
WorkingDirectory=$root
ExecStart=$root/.venv/bin/python $root/tools/endpoint_dashboard.py --config $config --log $root/opensurround-resilience-v2.log --host $host --port 8098 --enable-tests --password-file $secret
Restart=on-failure
RestartSec=5
KillMode=control-group
KillSignal=SIGINT
TimeoutStopSec=15
UMask=0077
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=default.target
EOF
# User service continues after logout and starts at boot.
sudo loginctl enable-linger "$(id -un)"
systemctl --user daemon-reload
systemctl --user enable opensurround-dashboard.service
systemctl --user restart opensurround-dashboard.service
sleep 1
systemctl --user status opensurround-dashboard.service --no-pager
echo "Dashboard: http://$host:8098 (user: ows)"
