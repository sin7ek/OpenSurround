"""Cooperative, per-user Linux microphone lease shared by both applications."""
import fcntl
import os
import stat
from pathlib import Path


def default_lock_path():
    # Deliberately independent of the checkout, data directory and login session.
    return Path.home() / ".cache/opensurround/microphone.lock"


class MicrophoneLease:
    def __init__(self, path=None):
        path = Path(path) if path is not None else default_lock_path()
        fd = None
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise RuntimeError("Unsafe microphone lock file; check its ownership and permissions")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            if fd is not None:
                os.close(fd)
            raise RuntimeError("Microphone is in use by OpenSurround or OpenAcoustic Lab. Stop the other capture or live meter first.") from exc
        except OSError as exc:
            if fd is not None:
                os.close(fd)
            raise RuntimeError(f"Cannot acquire microphone lock: {exc}") from exc
        except BaseException:
            if fd is not None:
                os.close(fd)
            raise
        self.fd = fd

    def close(self):
        if self.fd is not None:
            fd, self.fd = self.fd, None
            # Closing releases flock. Never unlink the file: another process
            # may already have it open, resulting in two independent locks.
            os.close(fd)
