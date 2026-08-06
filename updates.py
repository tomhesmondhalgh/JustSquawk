r"""Check GitHub for newer commits and pull them, from the tray.

The point is using this on more than one machine: change it on one, and the
other should be able to catch up without opening a terminal.

Deliberately conservative. It only ever fast-forwards, refuses to touch a
working tree with local modifications, and never updates without being asked.
Pulling code and restarting means running something you have not read on this
machine, so it is always an explicit choice.

config.json is gitignored, so an update never disturbs your own settings.

Every operation records why it ended as it did, because under pythonw.exe there
is no console: if the tray cannot say what happened, nothing can.
"""

import hashlib
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).parent

# Enough for a slow network, short enough that the tray menu never feels stuck.
GIT_TIMEOUT = 60
PIP_TIMEOUT = 600

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _git(root, *args, timeout=GIT_TIMEOUT, strip=True):
    """Run git in a directory. Returns (ok, output).

    strip=False matters for `status --porcelain`, whose lines are "XY path" -
    an unstaged edit begins with a space, so stripping the output removes the
    first character of the first filename.
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, timeout=timeout,
            creationflags=NO_WINDOW,
        )
        output = result.stdout + result.stderr
        return result.returncode == 0, (output.strip() if strip else output)
    except FileNotFoundError:
        return False, "git is not installed"
    except subprocess.TimeoutExpired:
        return False, f"git timed out after {timeout}s"
    except OSError as exc:
        return False, str(exc)


def _ago(seconds):
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    return f"{int(seconds // 86400)}d ago"


class Updater:
    """Tracks how far behind the remote we are, and applies updates on request.

    All git work happens on a worker thread: the tray menu is drawn on the UI
    thread, and a network fetch there would freeze it.
    """

    def __init__(self, root=ROOT, on_restart=None, interval_minutes=60,
                 notify=None):
        self.root = Path(root)
        self.on_restart = on_restart
        self.notify = notify or (lambda message, title=None: None)
        self.interval = max(5, interval_minutes) * 60

        self.behind = 0
        self.checked_at = None
        self.problem = None      # why checking or updating could not proceed
        self.busy = None         # "checking" / "updating" while in progress
        self._lock = threading.Lock()
        self._stop = threading.Event()

    # ------------------------------------------------------------- state

    def status_line(self):
        """The disabled line at the top of the update section."""
        if self.busy == "checking":
            return "Updates: checking…"
        if self.busy == "updating":
            return "Updates: installing…"
        if self.problem:
            return f"Updates: {self.problem}"
        if self.checked_at is None:
            return "Updates: not checked yet"
        age = _ago(time.monotonic() - self.checked_at)
        if self.behind:
            plural = "commit" if self.behind == 1 else "commits"
            return f"Updates: {self.behind} new {plural} ({age})"
        return f"Updates: up to date ({age})"

    def install_label(self):
        plural = "commit" if self.behind == 1 else "commits"
        return f"Install {self.behind} {plural} and restart"

    def can_install(self):
        return bool(self.behind) and self.busy is None

    # ------------------------------------------------------------- checking

    def check(self, announce=False):
        """Fetch and update the counters. Safe to call from any thread."""
        with self._lock:
            if self.busy:
                return
            self.busy = "checking"
        try:
            ok, output = _git(self.root, "rev-parse", "--abbrev-ref",
                              "--symbolic-full-name", "@{u}")
            if not ok:
                self.problem, self.behind = "no GitHub remote set up", 0
                if announce:
                    self.notify("This copy isn't linked to GitHub, so it can't "
                                "check for updates.", "No remote")
                return

            ok, output = _git(self.root, "fetch", "--quiet")
            if not ok:
                first = output.splitlines()[0] if output else "unknown error"
                self.problem, self.behind = "check failed", 0
                if announce:
                    self.notify(f"Could not reach GitHub.\n{first[:120]}",
                                "Check failed")
                return

            ok, count = _git(self.root, "rev-list", "--count", "HEAD..@{u}")
            self.behind = int(count.strip() or 0) if ok and count.strip().isdigit() else 0
            self.problem = None
            self.checked_at = time.monotonic()

            if announce:
                if self.behind:
                    plural = "commit" if self.behind == 1 else "commits"
                    self.notify(f"{self.behind} new {plural} available.\n"
                                f"Choose Install to update and restart.",
                                "Update available")
                else:
                    self.notify("You're on the latest version.", "Up to date")
        finally:
            self.busy = None

    # ------------------------------------------------------------- applying

    def install(self):
        """Fast-forward, reinstall dependencies if needed, restart.

        Returns (ok, message); the message is always shown to the user.
        """
        with self._lock:
            if self.busy:
                return False, "Something else is already running."
            self.busy = "updating"
        try:
            print(f"  update: installing, from {self.root}")
            ok, head = _git(self.root, "log", "-1", "--format=%h %s")
            print(f"  update: currently at {head}")
            ok, dirty = _git(self.root, "status", "--porcelain", strip=False)
            if not ok:
                self.problem = "cannot read the working tree"
                return False, f"Could not read the working tree.\n{dirty[:120]}"

            # Only files the update would actually overwrite matter. Refusing on
            # any modification at all is stricter than git itself, and blocks
            # updates over edits that have nothing to do with what is incoming.
            # Porcelain lines are "XY path"; an unstaged edit begins with a
            # space, so never strip before slicing.
            modified = {line[3:].strip().strip('"')
                        for line in dirty.splitlines() if line.strip()}
            ok, incoming = _git(self.root, "diff", "--name-only", "HEAD..@{u}")
            arriving = {line.strip() for line in incoming.splitlines() if line.strip()}
            clashing = sorted(modified & arriving)
            if clashing:
                self.problem = f"{len(clashing)} local change(s) block updating"
                return False, (
                    f"{len(clashing)} file(s) changed here would be overwritten "
                    f"by the update:\n{', '.join(clashing[:4])}\n"
                    f"Commit or discard them, then try again.")
            if modified:
                print(f"  update: {len(modified)} unrelated local change(s), "
                      f"continuing: {', '.join(sorted(modified)[:5])}")

            requirements = self.root / "requirements.txt"
            before = (hashlib.sha256(requirements.read_bytes()).hexdigest()
                      if requirements.exists() else "")

            # Fast-forward only: a diverged history should stop, not silently
            # produce a merge commit.
            ok, output = _git(self.root, "pull", "--ff-only")
            if not ok:
                # The whole of git's complaint goes to flow.log: the tray can
                # only show a line, and a truncated message is often the one
                # thing that would have explained the failure.
                print("  update: git pull --ff-only failed")
                for line in output.splitlines():
                    print(f"    | {line}")
                self.problem = "pull failed"
                lowered = output.lower()
                if "fast-forward" in lowered or "diverg" in lowered:
                    return False, ("This copy has commits that GitHub doesn't, so "
                                   "it can't fast-forward. Push or discard them "
                                   "first.\nSee Open log for details.")
                # git leads with "hint:" lines; the fatal/error line is the one
                # that actually says what went wrong.
                lines = [line for line in output.splitlines() if line.strip()]
                reason = next((line for line in lines
                               if line.startswith(("fatal:", "error:"))),
                              lines[0] if lines else "unknown error")
                return False, f"Could not pull.\n{reason[:160]}\nSee Open log for details."

            after = (hashlib.sha256(requirements.read_bytes()).hexdigest()
                     if requirements.exists() else "")
            if after != before:
                if not self._install_requirements(requirements):
                    self.problem = "dependencies need installing"
                    return False, ("Updated, but new dependencies failed to "
                                   "install. Run setup.ps1 in the project folder.")

            ok, head = _git(self.root, "log", "-1", "--format=%h %s")
            self.behind, self.problem = 0, None
            self.checked_at = time.monotonic()
            return True, f"Updated to {head or 'the latest version'}.\nRestarting…"
        finally:
            self.busy = None

    def _install_requirements(self, requirements):
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", str(requirements)],
                capture_output=True, text=True, timeout=PIP_TIMEOUT,
                creationflags=NO_WINDOW,
            )
            if result.returncode != 0:
                print(f"  ! pip install failed: {result.stderr.strip()[:300]}")
            return result.returncode == 0
        except Exception as exc:
            print(f"  ! pip install failed: {type(exc).__name__}: {exc}")
            return False

    # ------------------------------------------------------------- polling

    def start_background(self, check_on_start=True):
        def loop():
            if check_on_start:
                time.sleep(15)  # let the models finish loading first
                self.check()
                print(f"  {self.status_line()}")
                # Only interrupt for something actionable.
                if self.behind:
                    plural = "commit" if self.behind == 1 else "commits"
                    self.notify(f"{self.behind} new {plural} available.\n"
                                f"Tray menu → Install to update.",
                                "Update available")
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
