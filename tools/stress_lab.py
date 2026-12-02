"""Run local realtime stress benchmarks without physical endpoints."""
import argparse
import asyncio
import dataclasses
import json
import os
import time
import uuid
from pathlib import Path
from opensurround.stress import StressConfig, run_stress
from system_energy import read_live, test_energy

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds",type=int,default=60)
    parser.add_argument("--channels",type=int,default=8)
    parser.add_argument("--buffer-ms",type=int,default=500)
    parser.add_argument("--delay-ms",type=int,default=0)
    parser.add_argument("--delay-every",type=int,default=100)
    parser.add_argument("--output",type=Path,default=Path.home()/".local/share/opensurround/stress")
    args = parser.parse_args()
    config = StressConfig(args.seconds,args.channels,args.buffer_ms,args.delay_ms,args.delay_every)
    args.output.mkdir(parents=True,exist_ok=True)
    before = read_live()
    started = time.time()
    result = asyncio.run(run_stress(config,lambda point:print(json.dumps(point),flush=True)))
    result.update(config=dataclasses.asdict(config),started=started,finished=time.time(),system_energy=test_energy(before,read_live()))
    target = args.output/(uuid.uuid4().hex+".json")
    tmp = target.with_suffix(".tmp")
    with tmp.open("x") as f:
        json.dump(result,f,indent=2,allow_nan=False)
    os.replace(tmp,target)
    print(json.dumps({"result":str(target),"state":result["state"],"qualified":result["qualified"]}),flush=True)
    return 0 if result["qualified"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
