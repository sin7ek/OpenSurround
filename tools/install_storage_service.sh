#!/usr/bin/env bash
# Optional SMART sampler. No privileged commands exposed to the WebUI.
set -euo pipefail
[[ $EUID -ne 0 ]] || { echo "Run as normal OpenSurround user"; exit 1; }
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
sudo -v
sudo test -x /usr/sbin/smartctl || { echo "Install smartmontools first"; exit 1; }
sudo install -d -o root -g root -m 0755 /usr/local/lib/opensurround
sudo install -o root -g root -m 0644 "$root/tools/system_energy.py" /usr/local/lib/opensurround/system_energy.py
sudo tee /etc/systemd/system/opensurround-storage.service >/dev/null <<'EOF'
[Unit]
Description=OpenSurround read-only SMART sampler
[Service]
Type=oneshot
RuntimeDirectory=opensurround-storage
RuntimeDirectoryPreserve=yes
RuntimeDirectoryMode=0755
UMask=0022
Nice=19
IOSchedulingClass=idle
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_UNIX
TimeoutStartSec=60
ExecStart=/usr/bin/python3 -I -c 'import sys; sys.path.insert(0,"/usr/local/lib/opensurround"); import system_energy as s; import json,time,os; from pathlib import Path; p=Path("/run/opensurround-storage/live.json"); t=p.with_suffix(".tmp"); t.write_text(json.dumps(dict(available=True,timestamp=int(time.time()),devices=s.storage_health()))); os.chmod(t,0o644); t.replace(p)'
EOF
sudo tee /etc/systemd/system/opensurround-storage.timer >/dev/null <<'EOF'
[Unit]
Description=Sample OpenSurround storage every five minutes
[Timer]
OnBootSec=30s
OnUnitInactiveSec=5min
[Install]
WantedBy=timers.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now opensurround-storage.timer
sudo systemctl start opensurround-storage.service
sudo systemctl restart opensurround-energy.service
