#!/usr/bin/env bash
set -euo pipefail
if [[ $EUID -eq 0 ]]; then
    echo "Run as the normal OpenSurround user." >&2; exit 1
fi
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
user="$(id -un)"
[[ "$user" =~ ^[a-z_][a-z0-9_-]*$ ]] || exit 1
command -v nft >/dev/null || [[ -x /usr/sbin/nft ]] || { echo "Install nftables first (sudo apt install nftables)."; exit 1; }
ip -4 addr show dev wlp2s0 | grep -q '10\.77\.0\.1/24' || { echo "Expected reference AP address on wlp2s0"; exit 1; }
nmcli -g GENERAL.CONNECTION device show wlp2s0 | grep -Fxq OpenSurround || { echo "Expected active OpenSurround AP profile"; exit 1; }
ip -4 addr show dev enp3s0 | grep -q 'inet ' || { echo "Ethernet uplink required for recovery"; exit 1; }
if [[ -n $(ss -ltnH '( sport = :8927 )') ]]; then
    echo "Stop the audio test before applying network policy."; exit 1
fi
echo "Apply reference AP filtering: locally supplied registered MACs, no routed Internet by default."
echo "This does not change NetworkManager, SSID, WPA password or Ethernet."
sudo -v
sudo install -o root -g root -m 0755 "$root/tools/ows-network-policy.py" /usr/local/sbin/ows-network-policy
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cat > "$tmp/ows-network-policy.service" <<'EOF'
[Unit]
Description=OpenSurround AP access filter
After=nftables.service
Before=NetworkManager.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/ows-network-policy apply
ExecStop=/usr/local/sbin/ows-network-policy disable
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
# Fixed commands only; no permission to edit executable, firewall, or sudo configuration.
printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/ows-network-policy status, /usr/local/sbin/ows-network-policy discover, /usr/local/sbin/ows-network-policy close, /usr/local/sbin/ows-network-policy approve, /usr/local/sbin/ows-network-policy revoke, /usr/local/sbin/ows-network-policy internet-on, /usr/local/sbin/ows-network-policy internet-off, /usr/local/sbin/ows-network-policy native-on, /usr/local/sbin/ows-network-policy native-off\n' "$user" > "$tmp/sudoers"
sudo visudo -cf "$tmp/sudoers"
if ! sudo test -f /etc/opensurround/network.json; then
    if [[ $# -lt 1 || $# -gt 64 ]]; then
        echo "Supply the approved endpoint MAC addresses as arguments." >&2; exit 1
    fi
    for mac in "$@"; do
        [[ "$mac" =~ ^([[:xdigit:]]{2}:){5}[[:xdigit:]]{2}$ ]] || { echo "Invalid MAC: $mac" >&2; exit 1; }
    done
    printf '%s\n' "$@" | sudo /usr/local/sbin/ows-network-policy init
else
    sudo /usr/local/sbin/ows-network-policy apply
fi
sudo install -o root -g root -m 0644 "$tmp/ows-network-policy.service" /etc/systemd/system/ows-network-policy.service
sudo install -o root -g root -m 0440 "$tmp/sudoers" /etc/sudoers.d/ows-network-policy
sudo systemctl daemon-reload
sudo systemctl enable --now ows-network-policy.service
sudo -n /usr/local/sbin/ows-network-policy status
echo "Emergency rollback over Ethernet: sudo systemctl disable --now ows-network-policy.service; sudo /usr/local/sbin/ows-network-policy disable"
