#!/usr/bin/env bash
set -euo pipefail
[[ $EUID -ne 0 ]] || { echo "Run as normal OpenSurround user"; exit 1; }
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
sudo -v
sudo install -d -o root -g root -m 0755 /usr/local/lib/opensurround
sudo install -o root -g root -m 0644 "$root/tools/system_energy.py" /usr/local/lib/opensurround/system_energy.py
sudo modprobe intel_rapl_msr || echo "Intel RAPL unavailable; system metrics only"
sudo tee /etc/systemd/system/opensurround-energy.service >/dev/null <<'EOF'
[Unit]
Description=OpenSurround system and energy sampler
After=systemd-modules-load.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 -I /usr/local/lib/opensurround/system_energy.py
StateDirectory=opensurround-energy
StateDirectoryMode=0755
RuntimeDirectory=opensurround-energy
RuntimeDirectoryMode=0755
UMask=0022
Restart=on-failure
RestartSec=10
Nice=10
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_UNIX
CapabilityBoundingSet=
[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable opensurround-energy.service
sudo systemctl restart opensurround-energy.service
sudo systemctl status opensurround-energy.service --no-pager
