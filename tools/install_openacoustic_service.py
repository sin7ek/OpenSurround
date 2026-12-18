#!/usr/bin/env python3
"""Install an independent OpenAcoustic Lab systemd user unit (Linux)."""
import argparse
import ipaddress
import os
from pathlib import Path
import subprocess
import sys
import tempfile

UNIT = "openacoustic-lab.service"
MARKER = "# Managed by OpenAcoustic Lab install_openacoustic_service.py\n"


def unit_arg(value):
    value = str(value)
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Control characters in service arguments are not supported")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def build_unit(checkout, python, host, port, password_file, data_dir, ha_config_file):
    if host != "localhost":
        addr = ipaddress.IPv4Address(host)
        if not (addr.is_loopback or any(addr in ipaddress.IPv4Network(net) for net in
                                       ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))):
            raise ValueError("Use loopback or an explicit private LAN IPv4 address")
    if not 1024 <= port <= 65535:
        raise ValueError("Use a non-privileged TCP port (1024–65535)")
    args = (python, checkout / "tools/openacoustic.py", "--host", host, "--port", port,
            "--password-file", password_file, "--data-dir", data_dir,
            "--ha-config-file", ha_config_file)
    # WorkingDirectory is a path directive, not an ExecStart argument.
    # systemd treats quotes there as literal path characters.
    workdir = str(checkout).replace("%", "%%")
    if workdir != workdir.rstrip() or any(ord(c) < 32 or ord(c) == 127 for c in workdir):
        raise ValueError("Unsupported checkout path")
    # ':' disables environment expansion in ExecStart (including literal $).
    return MARKER + f"""[Unit]
Description=OpenAcoustic Lab measurement server
StartLimitIntervalSec=0

[Service]
Type=simple
WorkingDirectory={workdir}
ExecStart=:{' '.join(unit_arg(arg) for arg in args)}
Restart=on-failure
RestartSec=5s
TimeoutStopSec=15s
KillMode=control-group
NoNewPrivileges=true
UMask=0077

[Install]
WantedBy=default.target
"""


def install_unit(path, contents):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or (path.exists() and not path.read_text().startswith(MARKER)):
        raise ValueError(f"Refusing to overwrite an unmanaged unit: {path}")
    if path.exists() and path.read_text() == contents:
        return
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".openacoustic-")
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(contents)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    home = Path.home()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--password-file", type=Path, default=home/".config/opensurround/dashboard.password")
    parser.add_argument("--data-dir", type=Path, default=home/".local/share/opensurround/acoustic")
    parser.add_argument("--ha-config-file", type=Path, default=home/".config/opensurround/acoustic-ha.json")
    parser.add_argument("--enable-now", action="store_true", help="Enable and start the installed user unit")
    args = parser.parse_args()
    if os.getuid() == 0:
        parser.error("Run as the normal OpenSurround user, never with sudo")
    checkout = Path(__file__).resolve().parents[1]
    password_file = args.password_file.expanduser().absolute()
    try:
        with password_file.open(encoding="utf-8") as secret:
            if os.fstat(secret.fileno()).st_mode & 0o077:
                raise ValueError("Password file must be private (chmod 600)")
            if not 16 <= len(secret.read(4097).rstrip("\n")) <= 4096:
                raise ValueError("Dashboard password length must be 16–4096 characters")
        # Do not resolve the interpreter symlink: venv identity must survive.
        contents = build_unit(checkout, Path(sys.executable).absolute(), args.host, args.port,
                              password_file, args.data_dir.expanduser().absolute(),
                              args.ha_config_file.expanduser().absolute())
        config_home = Path(os.environ.get("XDG_CONFIG_HOME") or home/".config")
        path = config_home / "systemd/user" / UNIT
        install_unit(path, contents)
        print(f"Installed {path}", flush=True)
        if args.enable_now:
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
            subprocess.run(["systemctl", "--user", "enable", "--now", UNIT], check=True)
        else:
            print(f"To start: systemctl --user daemon-reload && systemctl --user enable --now {UNIT}")
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
