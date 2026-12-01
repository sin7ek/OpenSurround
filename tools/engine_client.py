"""Local IPC client for the persistent engine."""
import json
import socket
from pathlib import Path

def engine_request(path, action="status", **values):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(4)
        conn.connect(str(path))
        conn.sendall(json.dumps({"action": action, **values}).encode() + b"\n")
        with conn.makefile("rb") as f:
            raw = f.readline(262145)
    if not raw or len(raw) > 262144:
        raise RuntimeError("Invalid engine response")
    response = json.loads(raw)
    if not isinstance(response, dict):
        raise RuntimeError("Invalid engine response")
    if "error" in response:
        raise RuntimeError(response["error"])
    return response

def engine_status(path):
    try:
        return engine_request(path)
    except (OSError, ValueError, RuntimeError) as exc:
        return {"available": False, "error": str(exc)}
