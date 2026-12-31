r"""Check GitHub for newer commits and pull them.

The point is using this on more than one machine, and sharing it with people who
will not be reading the source: change it in one place, and every copy should
catch up without anyone opening a terminal.

By default it installs updates on its own, but only while nothing is happening -
no recording, no transcription, and a few minutes since the last utterance.
Restarting costs about ten seconds of model loading, which is invisible between
sessions and maddening mid-sentence. Set "auto_update": false to be asked first.

It only ever fast-forwards, and refuses when the incoming commits would overwrite
a file edited here. When that leaves a copy stuck, recover() exists to reset it
to whatever GitHub has, stashing local work rather than destroying it - otherwise
the only way out is a terminal, which for most people means no more updates ever.

config.json is gitignored, so neither path ever disturbs your own settings.

Every operation records why it ended as it did, because under pythonw.exe there
is no console: if the tray cannot say what happened, nothing can.
"""

import hashlib
import subprocess
import sys
import threading
import time
from pathlib import Path

import paths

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
                 notify=None, auto_install=True, is_idle=None):
        self.root = Path(root)
        self.on_restart = on_restart
        self.notify = notify or (lambda message, title=None: None)
        self.interval = max(5, interval_minutes) * 60
        self.auto_install = auto_install
        # Returns True when a restart would go unnoticed. Without one, automatic
        # updating would be free to interrupt someone mid-dictation.
        self.is_idle = is_idle or (lambda: True)

        self.behind = 0
        self.checked_at = None
        self.problem = None      # why checking or updating could not proceed
        self.busy = None         # "checking" / "updating" while in progress
        self.stuck = False       # this copy cannot fast-forward without help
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
            if self.auto_install:
                return f"Updates: {self.behind} new {plural}, installing when idle"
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
            # Downloading the repo as a ZIP gives you the code but no .git, and
            # no amount of retrying will ever fix that. Say so specifically:
            # "no remote" reads like a setting you could change.
            ok, _ = _git(self.root, "rev-parse", "--git-dir")
            if not ok:
                self.problem, self.behind = "not a git clone", 0
                self.auto_install = False
                if announce:
                    self.notify("This folder was copied rather than cloned, so it "
                                "can't update itself. Clone the repo with git to "
                                "get updates.", "Can't update")
                return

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
                self.stuck = True
                return False, (
                    f"{len(clashing)} file(s) changed here would be overwritten "
                    f"by the update:\n{', '.join(clashing[:4])}\n"
                    f"Use \"Reset to the GitHub version\" to get unstuck.")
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
                self.stuck = True
                lowered = output.lower()
                if "fast-forward" in lowered or "diverg" in lowered:
                    return False, ("This copy has commits that GitHub doesn't, so "
                                   "it can't fast-forward.\nUse \"Reset to the "
                                   "GitHub version\" to get unstuck.")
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
            self.behind, self.problem, self.stuck = 0, None, False
            self.checked_at = time.monotonic()
            self._write_stamp(head)
            return True, f"Updated to {head or 'the latest version'}.\nRestarting…"
        finally:
            self.busy = None

    # ------------------------------------------------------------- recovery

    def recover(self):
        """Discard whatever is blocking the update and match GitHub exactly.

        The alternative for anyone without a terminal is that their copy simply
        stops updating forever, which is the worse failure - so this exists, and
        it is deliberately not subtle about what it does.

        Local work is stashed rather than deleted: `git stash list` still holds
        it afterwards, so a wrong click is recoverable. config.json is gitignored
        and is not touched by either the stash or the reset.
        """
        with self._lock:
            if self.busy:
                return False, "Something else is already running."
            self.busy = "updating"
        try:
            print("  update: resetting to the GitHub version")
            ok, dirty = _git(self.root, "status", "--porcelain", strip=False)
            stashed = False
            if ok and dirty.strip():
                ok, output = _git(self.root, "stash", "push", "--include-untracked",
                                  "-m", "JustSquawk: before reset to GitHub")
                stashed = ok
                print(f"  update: stash {'saved' if ok else 'failed'}: "
                      f"{output.splitlines()[0] if output else ''}")

            ok, output = _git(self.root, "fetch", "--quiet")
            if not ok:
                self.problem = "check failed"
                first = output.splitlines()[0] if output else "unknown error"
                return False, f"Could not reach GitHub.\n{first[:120]}"

            requirements = self.root / "requirements.txt"
            before = (hashlib.sha256(requirements.read_bytes()).hexdigest()
                      if requirements.exists() else "")

            ok, output = _git(self.root, "reset", "--hard", "@{u}")
            if not ok:
                print("  update: reset failed")
                for line in output.splitlines():
                    print(f"    | {line}")
                self.problem = "reset failed"
                return False, f"Could not reset.\n{output.splitlines()[0][:160] if output else ''}"

            after = (hashlib.sha256(requirements.read_bytes()).hexdigest()
                     if requirements.exists() else "")
            if after != before and not self._install_requirements(requirements):
                self.problem = "dependencies need installing"
                return False, ("Reset, but new dependencies failed to install. "
                               "Run setup.ps1 in the project folder.")

            ok, head = _git(self.root, "log", "-1", "--format=%h %s")
            self.behind, self.problem, self.stuck = 0, None, False
            self.checked_at = time.monotonic()
            self._write_stamp(head)
            kept = ("\nYour local changes are saved in git stash."
                    if stashed else "")
            return True, f"Reset to {head or 'the GitHub version'}.{kept}\nRestarting…"
        finally:
            self.busy = None

    # ------------------------------------------------------------- reporting

    def _stamp_path(self):
        return self.root / ".update_stamp"

    def _write_stamp(self, head):
        """Leave a note for the process that replaces this one.

        Only the new process can honestly say what is running, and it is the one
        the user is left looking at - the old one is already gone by the time
        anyone reads a notification from it.
        """
        try:
            self._stamp_path().write_text(head or "", encoding="utf-8")
        except OSError:
            pass

    def announce_update(self):
        """Confirm, on the next launch, that the update actually took."""
        stamp = self._stamp_path()
        try:
            head = stamp.read_text(encoding="utf-8").strip()
        except OSError:
            return
        try:
            stamp.unlink()
        except OSError:
            pass
        if head:
            print(f"  update: now running {head}")
            self.notify(f"Now running {head}", "JustSquawk updated")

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

    # How often idleness is reconsidered. Short, because the useful moment is
    # whenever you happen to stop typing, and checking a timestamp is free.
    TICK = 60

    def start_background(self, check_on_start=True):
        def loop():
            # Wait before saying anything: the tray icon is still being created,
            # and a notification sent before it exists goes nowhere.
            if self._stop.wait(15):
                return
            self.announce_update()
            if check_on_start:
                self._scheduled_check()
            due = time.monotonic() + self.interval
            while not self._stop.wait(self.TICK):
                if time.monotonic() >= due:
                    self._scheduled_check()
                    due = time.monotonic() + self.interval
                self._auto_install()

        threading.Thread(target=loop, daemon=True).start()

    def _scheduled_check(self):
        self.check()
        print(f"  {self.status_line()}")
        if not self.behind:
            return
        plural = "commit" if self.behind == 1 else "commits"
        if self.auto_install:
            # Said once, when it is found, rather than again on every tick.
            self.notify(f"{self.behind} new {plural} available.\n"
                        f"Installing once you've stopped dictating.",
                        "Update on the way")
            self._auto_install()
        else:
            self.notify(f"{self.behind} new {plural} available.\n"
                        f"Tray menu → Install to update.",
                        "Update available")

    def _auto_install(self):
        """Install unattended, but only into a genuine lull."""
        if not (self.auto_install and self.behind and self.busy is None):
            return
        try:
            if not self.is_idle():
                return
        except Exception:
            return  # a broken idle check must never trigger a restart

        ok, message = self.install()
        print(f"  update: {message}")
        self.notify(message, "Updating" if ok else "Update failed")
        if ok and self.on_restart:
            time.sleep(1.5)  # let the notification be read before we vanish
            self.on_restart()
        elif not ok:
            # One failure means every subsequent tick would fail identically.
            # Retrying each minute would just be a notification every minute.
            self.auto_install = False
            print("  update: automatic updating off after a failure - "
                  "use the tray menu")

    def stop(self):
        self._stop.set()


def restart_process():
    """Relaunch with the same interpreter and arguments, then let the caller exit.

    sys.executable is the venv's pythonw even though a stub launcher spawned the
    real interpreter, so this keeps the virtual environment.
    """
    command = [sys.executable, *([] if paths.INSTALLED else [str(ROOT / "flow.py")]),
               *sys.argv[1:]]
    flags = 0
    if hasattr(subprocess, "DETACHED_PROCESS"):
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(command, cwd=str(ROOT), close_fds=True, creationflags=flags)
