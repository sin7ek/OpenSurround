#!/usr/bin/env bash
set -euo pipefail
umask 077
[[ $EUID -ne 0 ]] || { echo "Run as the normal OpenSurround user."; exit 1; }
user="$(id -un)"
iface="${1:-}"
[[ "$user" =~ ^[a-z_][a-z0-9_-]*$ && "$iface" =~ ^[a-zA-Z0-9_-]{1,15}$ ]] || { echo "Usage: bash tools/install_host_power.sh ETHERNET_INTERFACE"; exit 1; }
[[ -d "/sys/class/net/$iface/device" && ! -d "/sys/class/net/$iface/wireless" ]] || { echo "Choose a physical wired network interface."; exit 1; }
[[ -x /usr/bin/systemctl && -x /usr/bin/sudo ]] || exit 1
sudo -v
if [[ ! -x /usr/sbin/ethtool ]]; then
    sudo apt-get install -y ethtool
fi
sudo /usr/sbin/ethtool "$iface" | grep -Eq 'Supports Wake-on: [a-z]*g' || { echo "Magic packet wake not supported."; exit 1; }
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
printf '%s ALL=(root) NOPASSWD: /usr/bin/systemctl --no-block reboot, /usr/bin/systemctl --no-block poweroff\n' "$user" > "$tmp/sudoers"
sudo visudo -cf "$tmp/sudoers"
cat > "$tmp/opensurround-wol.service" <<EOF
[Unit]
Description=Enable Wake-on-LAN for OpenSurround
Requires=sys-subsystem-net-devices-$iface.device
After=sys-subsystem-net-devices-$iface.device network.target

[Service]
Type=oneshot
ExecStart=/usr/sbin/ethtool -s $iface wol g
RemainAfterExit=yes
ExecStop=/usr/sbin/ethtool -s $iface wol g

[Install]
WantedBy=multi-user.target
EOF
# NetworkManager can reset WoL on reconnect. Persist it in the active wired profile.
if command -v nmcli >/dev/null && systemctl is-active --quiet NetworkManager; then
    profile="$(nmcli -g GENERAL.CON-UUID device show "$iface")"
    if [[ "$profile" =~ ^[a-fA-F0-9-]{36}$ ]]; then
        sudo nmcli connection modify uuid "$profile" 802-3-ethernet.wake-on-lan magic
    fi
fi
sudo install -o root -g root -m 0440 "$tmp/sudoers" /etc/sudoers.d/opensurround-power
sudo install -o root -g root -m 0644 "$tmp/opensurround-wol.service" /etc/systemd/system/opensurround-wol.service
sudo systemctl daemon-reload
sudo systemctl enable opensurround-wol.service
sudo systemctl restart opensurround-wol.service
sudo /usr/sbin/ethtool "$iface" | grep -i wake
echo "Home Assistant Wake-on-LAN MAC: $(cat "/sys/class/net/$iface/address")"
ip -4 addr show dev "$iface"
echo "Power permissions installed; validate reboot and shutdown/WoL manually. No power action was executed."
