"""Worker process; replaces itself with the actual test executable."""
import argparse
import os
import sys
from pathlib import Path

def main():
    p = argparse.ArgumentParser()
    p.add_argument("kind", choices=("audio", "devicefit"))
    p.add_argument("--config", required=True)
    p.add_argument("--cycles", type=int, required=True)
    p.add_argument("--wav", type=Path, required=True)
    p.add_argument("--port", type=int, required=True)
    a = p.parse_args()
    root = Path(__file__).resolve().parents[1]
    if a.kind == "audio":
        from make_test_wav_8ch import generate
        generate(a.wav, a.cycles)
        print("Test WAV generated:", a.wav, flush=True)
        os.execv(sys.executable, [sys.executable, "-m", "opensurround.cli", str(a.wav), "-c", a.config, "-v"])
    else:
        os.execv(sys.executable, [sys.executable, str(root / "tools/devicefit_snapshot.py"), "--seconds", "60", "--port", str(a.port)])

if __name__ == "__main__":
    main()
