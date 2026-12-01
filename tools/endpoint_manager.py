"""Replace a registered identity without changing channel routing."""
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from opensurround.config import load_config
from engine_client import engine_request

def atomic_write(path, content):
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"w") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)

def replacement_text(text, endpoint, new_id):
    if not isinstance(new_id,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",new_id):
        raise ValueError("Invalid client ID")
    if not isinstance(endpoint,str) or not re.fullmatch(r"[A-Za-z0-9_-]+",endpoint):
        raise ValueError("Invalid endpoint")
    pattern=r"(?m)^(\[endpoints\."+re.escape(endpoint)+r"\][^\n]*\n)([^\[]*)"
    matches=list(re.finditer(pattern,text))
    if len(matches)!=1:
        raise ValueError("Expected one explicit endpoint TOML section")
    m=matches[0]
    body,count=re.subn(r'(?m)^\s*match_client_id\s*=\s*"[^"\n]*"[^\n]*$',f'match_client_id = "{new_id}"',m[2])
    if count!=1:
        raise ValueError("Expected one quoted match_client_id")
    # Reset old hardware calibration.
    for key in ("gain_db","delay_ms"):
        body,n=re.subn(r"(?m)^\s*"+key+r"\s*=.*$",key+" = 0.0",body)
        if not n:
            body=body.rstrip()+"\n"+key+" = 0.0\n"
    return text[:m.start()]+m[1]+body.rstrip()+"\n\n"+text[m.end():]

def replace_endpoint(path, socket, endpoint, new_id):
    path=Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected regular local configuration")
    before=engine_request(socket)
    if before["active"]:
        raise RuntimeError("Stop audio first")
    if any(ep["client_id"]==new_id for ep in before["endpoints"]):
        raise ValueError("Client ID already assigned")
    original=path.read_text()
    modified=replacement_text(original,endpoint,new_id)
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"w") as f:f.write(modified)
        cfg=load_config(tmp)
        if not cfg.strict_client_ids:
            raise ValueError("Strict registration required")
    finally:
        Path(tmp).unlink(missing_ok=True)
    backup=path.with_name(path.name+".backup-"+str(time.time_ns()))
    atomic_write(backup,original)
    try:
        atomic_write(path,modified)
        subprocess.run(["systemctl","--user","restart","opensurround-engine.service"],check=True,timeout=20)
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            try:
                status=engine_request(socket)
                if any(ep["name"]==endpoint and ep["client_id"]==new_id for ep in status["endpoints"]):
                    return {"accepted":True,"backup":backup.name,"status":status}
            except (OSError,ValueError,RuntimeError):
                pass
            time.sleep(.25)
        raise RuntimeError("Replacement engine did not become ready")
    except Exception:
        atomic_write(path,original)
        subprocess.run(["systemctl","--user","restart","opensurround-engine.service"],check=True,timeout=20)
        raise
