"""Run the native benchmark as a separate process with the Python lab's telemetry."""
import argparse
import json
from pathlib import Path
import subprocess
import time
from system_energy import read_live, test_energy, hardware_window


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path(__file__).resolve().parents[1]/"rust/target/release/opensurround-bench")
    parser.add_argument("--seconds", type=int, choices=(10,60,300), default=60)
    parser.add_argument("--endpoints", type=int, choices=range(1,7), default=4)
    parser.add_argument("--packet-us", type=int, choices=(1000,2500,3000,5000,7500), default=5000)
    parser.add_argument("--lead-ms", type=int, choices=(5,10,15,20,30,40,50,75,100,150,200), default=20)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.seconds*1_000_000 % args.packet_us:
        parser.error("Source requires whole packets")
    started = time.time()
    before = read_live()
    result = subprocess.run([str(args.binary.resolve()), "--seconds",str(args.seconds),
        "--endpoints",str(args.endpoints),"--packet-us",str(args.packet_us),
        "--lead-ms",str(args.lead_ms)],capture_output=True,text=True,check=True)
    finished = time.time()
    data = json.loads(result.stdout)
    for row in data["runs"]:
        row["system_energy"] = test_energy(before,read_live())
        row["hardware_telemetry"] = hardware_window(started,finished)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(data,indent=2,allow_nan=False)+"\n")
    print(json.dumps(data,indent=2,allow_nan=False))


if __name__ == "__main__":
    main()
