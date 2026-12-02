"""Read-only AP and TCP diagnostics; run on Linux, optionally with sudo for iw."""
import argparse
import json
import re
import subprocess
import time

def command(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT)

def stations(interface):
    try:
        output = command("iw", "dev", interface, "station", "dump")
    except (OSError, subprocess.CalledProcessError):
        output = command("sudo", "-n", "iw", "dev", interface, "station", "dump")
    result = {}
    for block in re.split(r"(?m)^Station ", output)[1:]:
        mac = block.split()[0]
        fields = {}
        for line in block.splitlines()[1:]:
            if ":" in line:
                key, value = line.strip().split(":", 1)
                fields[key] = value.strip()
        if fields.get("associated") != "yes" or fields.get("authorized") != "yes":
            continue
        result[mac] = fields
    return result

def number(fields, key):
    return int(fields[key].split()[0])

def delta(before, after):
    result = []
    for mac, fields in after.items():
        row = {"mac": mac, "signal": fields.get("signal"), "signal_avg": fields.get("signal avg"),
               "tx_bitrate": fields.get("tx bitrate"), "rx_bitrate": fields.get("rx bitrate")}
        old = before.get(mac)
        if old is not None and old.get("associated at") == fields.get("associated at"):
            try:
                keys = ("tx packets", "tx retries", "tx failed")
                counts = [number(fields,k)-number(old,k) for k in keys]
                if min(counts) >= 0:
                    packets, retries, failed = counts
                    row.update(tx_packets=packets, tx_retries=retries, tx_failed=failed,
                               retries_per_tx=round(retries/packets, 5) if packets else None,
                               failed_per_tx=round(failed/packets, 5) if packets else None)
            except (KeyError, ValueError):
                pass
        result.append(row)
    return result

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--interface", default="wlp2s0")
    p.add_argument("--port", type=int, default=8927)
    p.add_argument("--seconds", type=float, default=60)
    a = p.parse_args()
    if a.seconds <= 0 or not 1 <= a.port <= 65535:
        p.error("positive duration and valid port required")
    before = stations(a.interface)
    start = time.monotonic()
    time.sleep(a.seconds)
    after = stations(a.interface)
    print(json.dumps({"elapsed_s": time.monotonic()-start, "nodes": delta(before, after),
                      "disappeared": sorted(before.keys()-after.keys()),
                      "tcp_snapshot": command("ss", "-tin", f"( sport = :{a.port} )")}, indent=2))

if __name__ == "__main__":
    main()
