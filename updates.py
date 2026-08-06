r"""Check GitHub for newer commits and pull them, from the tray.

The point is using this on more than one machine: change it on one, and the
other should be able to catch up without opening a terminal.

Deliberately conservative. It only ever fast-forwards, refuses to touch a
working tree with local modifications, and never updates without being asked.
Pulling code and restarting means running something you have not read on this
machine, so it is always an explicit choice.

config.json is gitignored, so an update never disturbs your own settings.
"""

import hashlib
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).parent
REQUIREMENTS = ROOT / "requirements.txt"

# Enough for a slow network, short enough that the tray menu never feels stuck.
GIT_TIMEOUT = 60
PIP_TIMEOUT = 600


def _git(*args, timeout=GIT_TIMEOUT):
    """Run git in the project directory. Returns (ok, output)."""
    try:
        result = subprocess.run(
            ["git", "-C", str(ROOT), *args],
            capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = (result.stdout + result.stderr).strip()
        return result.returncode == 0, output
    except FileNotFoundError:
        return False, "git is not installed"
    except subprocess.TimeoutExpired:
        return False, f"git timed out after {timeout}s"
    except OSError as exc:
        return False, str(exc)


def _requirements_hash():
    if not REQUIREMENTS.exists():
        return ""
    return hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()


class Updater:
    """Tracks how far behind the remote we are, and applies updates on request.

    All git work happens on a worker thread: the tray menu is drawn on the UI
    thread, and a network fetch there would freeze it.
    """

    def __init__(self, on_restart=None, interval_minutes=60):
        self.on_restart = on_restart
        self.interval = max(5, interval_minutes) * 60
        self.behind = 0
        self.message = "Not checked yet"
        self.busy = False
        self._lock = threading.Lock()
        self._stop = threading.Event()

    # ------------------------------------------------------------- state

    def describe(self):
        """One line for the tray menu."""
        if self.busy:
            return "Checking for updates…"
        if self.behind > 0:
            plural = "commit" if self.behind == 1 else "commits"
            return f"Update available — {self.behind} {plural}"
        return self.message

    def _read_state(self):
        ok, branch = _git("rev-parse", "--abbrev-ref", "HEAD")
        if not ok:
            return 0, "Not a git checkout"
        ok, _ = _git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        if not ok:
            return 0, "No GitHub remote set up"
        ok, count = _git("rev-list", "--count", "HEAD..@{u}")
        if not ok:
            return 0, "Could not compare with GitHub"
        try:
            behind = int(count.strip() or 0)
        except ValueError:
            behind = 0
        return behind, ("Up to date" if behind == 0 else "")

    # ------------------------------------------------------------- actions

    def check(self):
        """Fetch and update the counters. Safe to call from any thread."""
        with self._lock:
            if self.busy:
                return
            self.busy = True
        try:
            ok, output = _git("fetch", "--quiet")
            if not ok:
                self.behind, self.message = 0, f"Check failed: {output.splitlines()[0][:60]}"
                return
            self.behind, self.message = self._read_state()
        finally:
            self.busy = False

    def apply(self):
        """Fast-forward to the remote, reinstall if dependencies changed, and
        restart. Returns (ok, message)."""
        with self._lock:
            if self.busy:
                return False, "Busy"
            self.busy = True
        try:
            ok, dirty = _git("status", "--porcelain")
            if not ok:
                return False, f"Could not read the working tree: {dirty}"
            if dirty.strip():
                changed = len(dirty.strip().splitlines())
                return False, (f"{changed} local change(s) not committed - "
                               f"not updating. Commit or discard them first.")

            before = _requirements_hash()
            # Fast-forward only: if the histories have diverged, say so rather
            # than creating a merge commit nobody asked for.
            ok, output = _git("pull", "--ff-only")
            if not ok:
                return False, f"Pull failed: {output.splitlines()[0][:80]}"

            if _requirements_hash() != before:
                # The update added or changed a dependency, so the environment
                # needs to catch up before the new code runs.
                if not self._install_requirements():
                    return False, ("Updated, but installing new dependencies "
                                   "failed - run setup.ps1")

            if self.on_restart:
                threading.Thread(target=self.on_restart, daemon=True).start()
            return True, "Updated - restarting"
        finally:
            self.busy = False

    @staticmethod
    def _install_requirements():
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", str(REQUIREMENTS)],
                capture_output=True, text=True, timeout=PIP_TIMEOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode != 0:
                print(f"  ! pip install failed: {result.stderr.strip()[:200]}")
            return result.returncode == 0
        except Exception as exc:
            print(f"  ! pip install failed: {type(exc).__name__}: {exc}")
            return False

    # ------------------------------------------------------------- polling

    def start_background(self, check_on_start=True):
        def loop():
            if check_on_start:
                time.sleep(20)  # let the models finish loading first
                self.check()
                print(f"  updates: {self.describe()}")
            while not self._stop.wait(self.interval):
                self.check()

        threading.Thread(target=loop, daemon=True).start()

    def stop(self):
        self._stop.set()


def restart_process():
    """Relaunch with the same interpreter and arguments, then let the caller exit.

    sys.executable is the venv's pythonw even though a stub launcher spawned the
    real interpreter, so this keeps the virtual environment.
    """
    command = [sys.executable, str(ROOT / "flow.py"), *sys.argv[1:]]
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(command, cwd=str(ROOT), close_fds=True, creationflags=flags)
