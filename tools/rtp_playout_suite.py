"""Run deterministic native playout experiments; does not drive physical audio."""
import argparse
import json
from pathlib import Path
import subprocess

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path(__file__).resolve().parents[1]/"rust/target/release/playout_lab")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    runs = []
    for packet in (1000,2500,3000,5000,7500):
        for lead in (5,10,15,20,40):
            for delay, loss, interval, spike in ((2,0,0,0),(2,0,100,10),(2,0,100,50),(2,100,0,0)):
                cmd=[str(args.binary.resolve()),"--seconds","60","--packet-us",str(packet),
                     "--lead-ms",str(lead),"--delay-ms",str(delay),"--loss-every",str(loss),
                     "--spike-every",str(interval),"--spike-ms",str(spike)]
                p=subprocess.run(cmd,capture_output=True,text=True,timeout=120)
                try:
                    row=json.loads(p.stdout)
                    row["exit_code"]=p.returncode
                    row["experiment_passed"]=p.returncode==0 and row.get("experiment_passed") is True
                except ValueError:
                    row=dict(experiment_passed=False,error=p.stderr,exit_code=p.returncode,
                             packet_us=packet,lead_ms=lead,delay_ms=delay,loss_every=loss,
                             spike_every=interval,spike_ms=spike)
                runs.append(row)
                print(f"{len(runs)}/100: {packet} us / {lead} ms: experiment={row['experiment_passed']}",flush=True)
    result=dict(mode="virtual_playout_suite",experiment_passed=all(r["experiment_passed"] for r in runs),
                scope="Deterministic virtual event clock; no physical audio",runs=runs)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    if not result["experiment_passed"]:
        raise SystemExit(1)

if __name__=="__main__":
    main()
