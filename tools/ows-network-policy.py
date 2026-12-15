#!/usr/bin/python3 -I
"""Reference AP packet access policy. Install as root-owned executable."""
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

STATE = Path("/etc/opensurround/network.json")
NFT = "/usr/sbin/nft"
TABLE = "ows_access"
MAC = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")


def nft(*args, data=None, check=True):
    return subprocess.run([NFT, *args], input=data, text=True, capture_output=True, check=check, timeout=10)

def load():
    d = json.loads(STATE.read_text())
    if not isinstance(d["macs"], list) or not all(isinstance(m, str) and MAC.fullmatch(m) for m in d["macs"]):
        raise ValueError("Invalid MAC registry")
    if type(d["internet"]) is not bool:
        raise ValueError("Invalid internet setting")
    d.setdefault("native_rtp", False)
    if type(d["native_rtp"]) is not bool:
        raise ValueError("Invalid native RTP setting")
    return d

def save(d):
    STATE.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=STATE.parent, delete=False) as f:
        json.dump(d, f)
        name = f.name
    os.replace(name, STATE)

def rules(d):
    macs = ", ".join(sorted(set(d["macs"])))
    elements = f"elements = {{ {macs} }};" if macs else ""
    # Optional forwarding is IPv4 public Internet only, not the home LAN.
    forward_drop = 'iifname "wlp2s0" counter drop\n  oifname "wlp2s0" counter drop' if not d["internet"] else """
  iifname "wlp2s0" meta nfproto ipv6 counter drop
  iifname "wlp2s0" ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16, 100.64.0.0/10, 224.0.0.0/4 } counter drop
  iifname "wlp2s0" oifname != "enp3s0" counter drop
"""

    native = 'iifname "wlp2s0" ip daddr 10.77.0.1 udp dport 5005 counter return' if d.get("native_rtp", False) else ""
    return f"""table inet {TABLE} {{
 set approved {{ type ether_addr; {elements} }}
 set discovery {{ type ifname; flags timeout; }}
 chain input {{
  type filter hook input priority -10; policy accept;
  ip daddr 10.77.0.1 tcp dport {{ 8927, 8938 }} iifname != "wlp2s0" limit rate 3/minute log prefix "OWS non-AP denied: "
  ip daddr 10.77.0.1 tcp dport {{ 8927, 8938 }} iifname != "wlp2s0" counter drop
  iifname "wlp2s0" iifname @discovery udp dport 67 return
  iifname "wlp2s0" ether saddr != @approved limit rate 3/minute log prefix "OWS MAC denied: "
  iifname "wlp2s0" ether saddr != @approved counter drop
  iifname "wlp2s0" udp dport {{ 53, 67 }} return
  iifname "wlp2s0" tcp dport 53 return
  iifname "wlp2s0" ip daddr 10.77.0.1 tcp dport {{ 8927, 8938 }} return
  ip daddr 10.77.0.1 udp dport 5005 iifname != "wlp2s0" counter drop
  {native}
  iifname "wlp2s0" counter drop
 }}
 chain forward {{
  type filter hook forward priority -10; policy accept;
  iifname "wlp2s0" ether saddr != @approved counter drop
  {forward_drop}
  oifname "wlp2s0" ct state != {{ established, related }} counter drop
 }}
}}
"""

def apply(d):
    exists = nft("list", "table", "inet", TABLE, check=False).returncode == 0
    batch = (f"delete table inet {TABLE}\n" if exists else "") + rules(d)
    nft("-c", "-f", "-", data=batch)
    nft("-f", "-", data=batch)

def main():
    if os.geteuid() != 0 or len(sys.argv) != 2:
        raise SystemExit("Root and one fixed action required")
    with open("/run/ows-network-policy.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        execute(sys.argv[1])

def execute(action):
    if action == "init":
        if not STATE.exists():
            macs = sys.stdin.read(4096).strip().lower().split()
            if not macs or len(macs) > 64 or not all(MAC.fullmatch(m) for m in macs):
                raise ValueError("Initial MAC list must contain 1–64 valid MAC addresses")
            save({"macs": sorted(set(macs)), "internet": False})
        apply(load())
    elif action == "apply":
        apply(load())
    elif action == "disable":
        nft("delete", "table", "inet", TABLE, check=False)
    elif action == "status":
        d = load()
        result = nft("list", "table", "inet", TABLE, check=False)
        discovery = nft("list", "set", "inet", TABLE, "discovery", check=False)
        print(json.dumps({**d, "active": result.returncode == 0,
                          "discovery": discovery.returncode == 0 and "wlp2s0" in discovery.stdout}))
    elif action == "discover":
        # Reopening resets the timer. Timeout is enforced by the kernel.
        nft("flush", "set", "inet", TABLE, "discovery")
        nft("add", "element", "inet", TABLE, "discovery", "{", "wlp2s0", "timeout", "120s", "}")
    elif action == "close":
        nft("flush", "set", "inet", TABLE, "discovery")
    elif action in ("approve", "revoke", "internet-on", "internet-off", "native-on", "native-off"):
        d = load()
        if action in ("approve", "revoke"):
            mac = sys.stdin.readline(64).strip().lower()
            if not MAC.fullmatch(mac):
                raise ValueError("Invalid MAC")
            if action == "approve":
                d["macs"] = sorted(set(d["macs"]) | {mac})
                if len(d["macs"]) > 64:
                    raise ValueError("Registry supports at most 64 MAC addresses")
            else:
                d["macs"] = [m for m in d["macs"] if m != mac]
        elif action in ("native-on", "native-off"):
            d["native_rtp"] = action == "native-on"
        else:
            d["internet"] = action == "internet-on"
        apply(d)
        save(d)
    else:
        raise SystemExit("Unknown action")

if __name__ == "__main__":
    main()
