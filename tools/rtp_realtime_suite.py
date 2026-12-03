"""Finite localhost realtime playout qualification; no physical audio."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import time
import shutil
from system_energy import read_live, test_energy, hardware_window

ROOT = Path(__file__).resolve().parents[1]
def run(binary, endpoints, seconds, packet_us, lead_ms, base_port, *, cpu_list=None, rt_priority=None):
    before = read_live()
    started = time.time()
    origin = int(subprocess.check_output([str(binary),"now"],text=True)) + 3_000_000_000
    sender = f"127.0.0.1:{base_port}"
    targets = [f"127.0.0.1:{base_port+i+1}" for i in range(endpoints)]
    processes = []
    prefix = []
    if cpu_list is not None:
        prefix += ["taskset", "-c", cpu_list]
    if rt_priority is not None:
        prefix += ["chrt", "-r", str(rt_priority)]
    with tempfile.TemporaryDirectory() as tmp:
        files = []
        def launch(args):
            f = open(Path(tmp)/f"{len(files)}.log","w+")
            files.append(f)
            p = subprocess.Popen([*prefix,str(binary),*map(str,args)],stdout=f,stderr=subprocess.STDOUT)
            processes.append(p)
            return p
        try:
            for i,target in enumerate(targets):
                launch(["receive",target,origin,seconds,packet_us,sender,lead_ms,i+1])
            launch(["send",sender,origin,seconds,packet_us,*targets])
            deadline = time.monotonic()+seconds+15
            for p in processes:
                p.wait(timeout=max(0.1,deadline-time.monotonic()))
            rows=[]
            for p,f in zip(processes,files):
                f.seek(0)
                data=f.read()
                try:
                    row=json.loads(data)
                except ValueError:
                    row={"error":data[-4000:],"qualified":False}
                row["exit_code"]=p.returncode
                rows.append(row)
        finally:
            for p in processes:
                if p.poll() is None: p.kill()
            for p in processes: p.wait()
            for f in files: f.close()
    finished=time.time()
    tx=rows[-1]
    rx=rows[:-1]
    qualified=(tx.get("exit_code")==0 and tx.get("sent_packets")==endpoints*seconds*1_000_000//packet_us
               and all(r.get("qualified") is True and r["exit_code"]==0 for r in rx))
    return dict(qualified=qualified,mode="realtime_playout",implementation="rust",
                binary=binary.name,cpu_list=cpu_list,rt_priority=rt_priority,
                channels=endpoints*2,source_seconds=seconds,packet_us=packet_us,lead_ms=lead_ms,
                sender=tx,endpoints=rx,started=started,finished=finished,
                system_energy=test_energy(before,read_live()),hardware_telemetry=hardware_window(started,finished),
                scope="Independent localhost UDP processes, shared monotonic clock, userspace hash sink; not physical audio")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary",type=Path,default=None)
    p.add_argument("--engine",choices=("v1","v2"),default="v1")
    p.add_argument("--cpu-list",help="Optional taskset CPU list for all native processes")
    p.add_argument("--rt-priority",type=int,choices=range(1,11),help="Opt-in SCHED_RR priority; requires permission")
    p.add_argument("--endpoints",type=int,choices=range(1,7),default=6)
    p.add_argument("--seconds",type=int,choices=(10,60,300),default=60)
    p.add_argument("--packet-us",type=int,choices=(1000,2500,3000,5000,7500),default=2500)
    p.add_argument("--lead-ms",type=int,default=20)
    p.add_argument("--base-port",type=int,default=25100)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    if not 1<=a.lead_ms<=200 or not 1024<=a.base_port<=65529 or a.seconds*1_000_000%a.packet_us:
        p.error("Invalid latency, port range, or incomplete packet")
    if a.cpu_list is not None and not shutil.which("taskset"):
        p.error("taskset unavailable")
    if a.rt_priority is not None and not shutil.which("chrt"):
        p.error("chrt unavailable")
    binary=a.binary or ROOT/"rust/target/release"/("realtime_lab_v2" if a.engine=="v2" else "realtime_lab")
    row=run(binary.resolve(),a.endpoints,a.seconds,a.packet_us,a.lead_ms,a.base_port,cpu_list=a.cpu_list,rt_priority=a.rt_priority)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(row,indent=2,allow_nan=False)+"\n")
    print(json.dumps(row,indent=2,allow_nan=False))
    if not row["qualified"]: raise SystemExit(1)
if __name__=="__main__": main()
