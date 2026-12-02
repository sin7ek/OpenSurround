import argparse
import asyncio
import json
from opensurround.protocol_lab import run_loopback

def main():
    parser=argparse.ArgumentParser(description="Isolated authenticated Sendspin SDK loopback")
    parser.add_argument("--endpoints",type=int,default=4,choices=range(1,5))
    parser.add_argument("--render-mode",choices=("prerender","live","buffered"),default="prerender")
    args=parser.parse_args()
    result=asyncio.run(run_loopback(args.endpoints,args.render_mode))
    print(json.dumps(result,indent=2,allow_nan=False))
    return 0 if result["qualified"] else 1

if __name__=="__main__":
    raise SystemExit(main())
