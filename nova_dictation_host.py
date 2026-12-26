"""Optional signed helper bridge. No network, shell, or parent identity sharing."""
from pathlib import Path
import json
import os
import stat
import subprocess
import sys
import tempfile
import time

NAME = "NOVA Dictation.app"
RULE = ('anchor apple generic and identifier "ai.cardinal.nova.dictation" '
        'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists')
STATUSES = {"ok", "cancelled", "timeout", "local_unavailable", "permission_denied",
            "microphone_unavailable", "no_speech"}
MAX_RESULT = 20000


def signed_helper(root):
    if sys.platform != "darwin":
        return None
    app = Path(root) / NAME
    if not app.is_dir() or app.is_symlink() or app.resolve().parent != Path(root).resolve():
        return None
    try:
        verification = subprocess.run(
            ["/usr/bin/codesign", "--verify", "--strict", "-R=" + RULE, str(app)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
        )
        if verification.returncode != 0:
            return None
        assessment = subprocess.run(
            ["/usr/sbin/spctl", "--assess", "--type", "execute", str(app)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
        )
        return app if assessment.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def load_result(session):
    file = session / "result.json"
    try:
        fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        return ("invalid", "")
    with os.fdopen(fd, "rb") as stream:
        meta = os.fstat(stream.fileno())
        if metadata_invalid(meta):
            return ("invalid", "")
        try:
            raw = stream.read(MAX_RESULT + 1)
            data = json.loads(raw)
        except (UnicodeError, ValueError):
            return ("invalid", "")
    if len(raw) > MAX_RESULT or not isinstance(data, dict):
        return ("invalid", "")
    status, text = data.get("status"), data.get("text")
    if not isinstance(status, str) or status not in STATUSES or not isinstance(text, str) or len(text) > 4000:
        return ("invalid", "")
    return (status, text.strip() if status == "ok" else "")


def metadata_invalid(meta):
    return not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or (
        meta.st_mode & 0o077 != 0 or meta.st_size > MAX_RESULT)


class NativeSession:
    def __init__(self, app):
        self.temp = tempfile.TemporaryDirectory(prefix="nova-dictation-")
        self.directory = Path(self.temp.name).resolve()
        self.process = None
        self.started = time.monotonic()
        try:
            self.process = subprocess.Popen(
                ["/usr/bin/open", "-n", "-W", "-a", str(app), "--args", str(self.directory)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError:
            self.temp.cleanup()
            raise

    def recording(self):
        try:
            meta = (self.directory / "recording").lstat()
            return not metadata_invalid(meta) and meta.st_size == 0
        except OSError:
            return False

    def poll(self):
        result = load_result(self.directory)
        if result is not None:
            return result
        if self.process.poll() is not None:
            return ("unavailable", "")
        if time.monotonic() - self.started > 48:
            return ("timeout", "")
        return None

    def cancel(self):
        # Leaving the 0700 directory in place until exit lets a launched
        # helper observe cancellation even while an OS consent dialog is open.
        try:
            fd = os.open(self.directory / "cancel", os.O_WRONLY | os.O_CREAT |
                         os.O_EXCL | os.O_NOFOLLOW, 0o600)
            os.close(fd)
        except OSError:
            pass

    def close(self):
        self.cancel()
        # If no result yet, keep cancellation visible until the helper exits.
        # A daemon reaper ensures closing the UI does not block the window.
        import threading

        def reap(process=self.process, temp=self.temp):
            try:
                process.wait(timeout=55)
            except subprocess.TimeoutExpired:
                process.terminate()
            finally:
                temp.cleanup()

        threading.Thread(target=reap, daemon=True).start()
