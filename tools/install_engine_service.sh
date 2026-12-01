#!/usr/bin/env bash
set -euo pipefail
umask 077
[[ $EUID -ne 0 ]] || { echo "Run as normal OpenSurround user"; exit 1; }
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
[[ "$root" =~ ^/[a-zA-Z0-9_./-]+$ ]] || exit 1
[[ -x "$root/.venv/bin/python" && -f "$root/configs/8ch-local.toml" ]] || { echo "Missing venv or config"; exit 1; }
"$root/.venv/bin/python" -c 'from opensurround.config import load_config; from opensurround.engine import Engine; import sys; c=load_config(sys.argv[1]); Engine(c,None)' "$root/configs/8ch-local.toml"
if ! systemctl --user is-active --quiet opensurround-engine.service; then
    [[ -z $(ss -ltnH '( sport = :8927 )') ]] || { echo "Stop current audio test first"; exit 1; }
fi
mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/opensurround-engine.service" <<EOF
[Unit]
Description=OpenSurround persistent audio engine
StartLimitIntervalSec=0

[Service]
Type=simple
WorkingDirectory=$root
RuntimeDirectory=opensurround
RuntimeDirectoryMode=0700
ExecStart=$root/.venv/bin/python -m opensurround.engine --config $root/configs/8ch-local.toml --socket %t/opensurround/engine.sock
Restart=on-failure
RestartSec=5
TimeoutStopSec=15
UMask=0077
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now opensurround-engine.service
systemctl --user restart opensurround-dashboard.service
systemctl --user status opensurround-engine.service --no-pager
