"""Explicit host power controls. Never grant general sudo access."""
import subprocess

COMMANDS = {"reboot": ("/usr/bin/sudo", "-n", "/usr/bin/systemctl", "--no-block", "reboot"),
            "shutdown": ("/usr/bin/sudo", "-n", "/usr/bin/systemctl", "--no-block", "poweroff")}

def request_power(action, confirmation, *, authenticated, busy, pending):
    if not authenticated:
        raise RuntimeError("Host power requires authenticated dashboard controls")
    if action not in COMMANDS or confirmation != action:
        raise ValueError("Explicit power confirmation required")
    if busy or pending:
        raise RuntimeError("Host must be idle and no power action pending")
    result = subprocess.run(COMMANDS[action], capture_output=True, text=True, timeout=8)
    if result.returncode:
        raise RuntimeError("Power request rejected: " + (result.stderr.strip()[:400] or "check restricted sudo permissions"))
    return {"accepted": True, "action": action}
