"""User-level development channel updater. No sudo or dependency installation."""
import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler, Request
import base64

BRANCH = "feature/reference-platform-512"
CHANNELS = {"development": BRANCH, "main": "main"}

def selected_channel(root):
    value = git(root,"config","--local","--get","ows.updateChannel") if subprocess.run(["git","config","--local","--get","ows.updateChannel"],cwd=root,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode == 0 else "development"
    if value not in CHANNELS:
        raise ValueError("Invalid stored update channel")
    return value

def set_channel(root,channel):
    if channel not in CHANNELS:
        raise ValueError("Unknown update channel")
    if active():
        raise RuntimeError("Updater already running")
    clean(root)
    git(root,"config","--local","ows.updateChannel",channel)
    save({"state":"idle","channel":channel})
    return {"accepted":True,"channel":channel}
REMOTE = "https://github.com/sin7ek/OpenSurround.git"
SERVICES = ("opensurround-engine.service","opensurround-dashboard.service")
STATE = Path.home()/".local/state/opensurround/updater"

def command(root,*args,timeout=30):
    env = dict(os.environ,GIT_TERMINAL_PROMPT="0",GIT_CONFIG_NOSYSTEM="1")
    p=subprocess.run(args,cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=timeout)
    if p.returncode:
        raise RuntimeError(f"{args[0]} failed: {p.stdout[-4000:]}")
    return p.stdout.strip()

def git(root,*args,timeout=30):
    return command(root,"git",*args,timeout=timeout)

def clean(root):
    if git(root,"branch","--show-current")!=BRANCH:
        raise RuntimeError("Updater requires the configured development branch")
    if git(root,"remote","get-url","origin").rstrip("/") not in (REMOTE,REMOTE.removesuffix(".git")):
        raise RuntimeError("Unexpected origin URL")
    if git(root,"status","--porcelain","--untracked-files=no"):
        raise RuntimeError("Tracked local changes: commit or restore them manually")
    for marker in ("MERGE_HEAD","CHERRY_PICK_HEAD","rebase-merge","rebase-apply"):
        if (root/git(root,"rev-parse","--git-path",marker)).exists():
            raise RuntimeError("Git operation in progress")
    return git(root,"rev-parse","HEAD")

def save(data):
    STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd,tmp=tempfile.mkstemp(dir=STATE)
    try:
        with os.fdopen(fd,"w") as f:json.dump(data,f)
        os.replace(tmp,STATE/"status.json")
    finally:Path(tmp).unlink(missing_ok=True)

def status():
    try:return json.loads((STATE/"status.json").read_text())
    except (OSError,ValueError):return {"state":"idle"}

def active():
    unit = subprocess.run(["systemctl","--user","is-active","opensurround-update.service"],capture_output=True,text=True,timeout=3)
    if unit.stdout.strip() in ("active","activating","reloading","deactivating"):
        return True
    STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (STATE/"lock").open("a") as f:
        try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return True
        return False

def check(root):
    old=clean(root)
    channel=selected_channel(root)
    git(root,"-c","core.hooksPath=/dev/null","fetch","--no-tags",REMOTE,"refs/heads/"+CHANNELS[channel],timeout=60)
    target=git(root,"rev-parse","FETCH_HEAD")
    ancestry=subprocess.run(["git","merge-base","--is-ancestor",old,target],cwd=root).returncode
    if ancestry==1:
        return {"state":"blocked","channel":channel,"current":old,"target":target,"manual_required":True,"error":"Selected channel does not contain installed commit. Wait for integration; no automatic downgrade or history rewrite."}
    if ancestry!=0:
        raise RuntimeError("Cannot verify update ancestry")
    changed=git(root,"diff","--name-only",old,target).splitlines()
    blocked=any(p in ("pyproject.toml","uv.lock","poetry.lock") or p.startswith(("requirements","tools/install_")) for p in changed)
    return {"state":"available" if old!=target else "current","channel":channel,"current":old,"target":target,
            "manual_required":blocked,"changes":git(root,"log","--format=%h %s",old+".."+target,"-n","20")}

def start(root,action,target,host,port,password_file,socket):
    if action not in ("check","apply"):
        raise ValueError("Invalid action")
    if action=="apply" and (not isinstance(target,str) or not re.fullmatch("[0-9a-f]{40}",target)):
        raise ValueError("Check for updates first")
    if active():raise RuntimeError("Updater already running")
    # systemd transient unit survives dashboard restart; no shell expansion.
    command(root,"systemd-run","--user","--unit=opensurround-update","--collect",
            "--property=Type=exec","--property=RuntimeMaxSec=900",
            str(root/".venv/bin/python"),str(root/"tools/dashboard_updater.py"),
            action,"--root",str(root),"--target",target or "",
            "--host",host,"--port",str(port),"--password-file",str(password_file),
            "--socket",str(socket))
    return {"accepted":True}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise RuntimeError("Unexpected health-check redirect")

def health(root,host,port,password_file,socket):
    from engine_client import engine_request
    password=Path(password_file).read_text().rstrip("\n")
    auth="Basic "+base64.b64encode(("ows:"+password).encode()).decode()
    opener=build_opener(ProxyHandler({}),NoRedirect())
    deadline=time.monotonic()+35
    while time.monotonic()<deadline:
        try:
            for service in SERVICES:command(root,"systemctl","--user","is-active","--quiet",service)
            engine=engine_request(socket)
            with opener.open(Request(f"http://{host}:{port}/api/status",headers={"Authorization":auth}),timeout=5) as response:
                dashboard=json.loads(response.read(4*1024*1024))
            if engine.get("available") and dashboard.get("engine",{}).get("available"):
                return
        except Exception:time.sleep(1)
    raise RuntimeError("Engine/dashboard health check failed")

def apply(root,target,host,port,password_file,socket):
    info=check(root)
    old=info["current"]
    if info["target"]!=target:raise RuntimeError("Remote changed since check; check again")
    if info["manual_required"]:raise RuntimeError("Dependency or service installer changes require manual update")
    if old==target:return info
    from engine_client import engine_request
    if engine_request(socket).get("active"):raise RuntimeError("Stop audio first")
    # Test the exact reviewed commit in a detached worktree with existing dependencies.
    save({**info,"state":"testing"})
    with tempfile.TemporaryDirectory(prefix="ows-update-") as tmp:
        work=Path(tmp)/"candidate"
        git(root,"-c","core.hooksPath=/dev/null","worktree","add","--detach",str(work),target)
        try:
            env=dict(os.environ,PYTHONPATH=str(work/"src"))
            result=subprocess.run([str(root/".venv/bin/python"),"-m","pytest","-q"],cwd=work,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=240)
            if result.returncode:raise RuntimeError("Candidate tests failed: "+result.stdout[-6000:])
            command(work,str(root/".venv/bin/python"),"-m","compileall","-q","src","tools",timeout=60)
        finally:git(root,"worktree","remove","--force",str(work))
    if clean(root)!=old or selected_channel(root)!=info["channel"]:raise RuntimeError("Checkout or update channel changed during testing")
    if engine_request(socket).get("active"):raise RuntimeError("Audio started during update tests")
    # Reject any candidate path which would overwrite an untracked or ignored local file.
    for path in git(root,"diff","--name-only","--diff-filter=A",old,target).splitlines():
        if (root/path).exists() or (root/path).is_symlink():
            raise RuntimeError("Candidate would overwrite local file: "+path)
    save({**info,"state":"installing"})
    changed=False
    try:
        git(root,"-c","core.hooksPath=/dev/null","merge","--ff-only","--no-overwrite-ignore",target)
        changed=True
        command(root,"systemctl","--user","restart",*SERVICES,timeout=60)
        health(root,host,port,password_file,socket)
        return {**info,"state":"updated","current":target,"previous":old,"tests":result.stdout[-4000:]}
    except Exception as exc:
        if changed:
            save({**info,"state":"rolling_back","error":str(exc)})
            # No reset --hard: keep local/untracked configuration untouched.
            git(root,"-c","core.hooksPath=/dev/null","reset","--keep",old)
            command(root,"systemctl","--user","restart",*SERVICES,timeout=60)
            health(root,host,port,password_file,socket)
            return {**info,"state":"rolled_back","error":str(exc)}
        raise

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("check","apply"))
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--target",default="")
    parser.add_argument("--host",required=True)
    parser.add_argument("--port",type=int,required=True)
    parser.add_argument("--password-file",required=True)
    parser.add_argument("--socket",required=True)
    a=parser.parse_args()
    STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (STATE/"lock").open("a") as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        save({"state":"checking"})
        try:
            result=check(a.root) if a.action=="check" else apply(a.root,a.target,a.host,a.port,a.password_file,a.socket)
            save(result)
        except Exception as exc:
            save({"state":"failed","error":str(exc)})
            raise

if __name__=="__main__":main()
