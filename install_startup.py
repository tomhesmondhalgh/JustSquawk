r"""Add or remove a Startup shortcut so dictation is running when you log in.

    python install_startup.py            # install
    python install_startup.py --status   # check
    python install_startup.py --remove   # uninstall

Writes a shortcut to your own per-user Startup folder. No admin rights, no
registry keys, no scheduled task - and you can delete it from Explorer by hand if
you would rather not trust this script.

The shortcut launches pythonw.exe rather than python.exe, so there is no console
window. Output goes to flow.log instead, and the tray icon is how you interact
with it.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.resolve()
SHORTCUT_NAME = "JustSquawk.lnk"


def startup_dir():
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise SystemExit("APPDATA is not set; cannot locate the Startup folder.")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def pythonw():
    exe = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if not exe.exists():
        raise SystemExit(f"No pythonw.exe at {exe}. Is the venv intact?")
    return exe


def install(target):
    """Create the .lnk via PowerShell's WScript.Shell.

    Building a shortcut from Python means driving the IShellLink COM interface,
    which is a lot of ctypes for a one-off task. PowerShell already has a
    one-liner for it and is guaranteed present on Windows.
    """
    script = f"""
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut('{target}')
$lnk.TargetPath = '{pythonw()}'
$lnk.Arguments = 'flow.py'
$lnk.WorkingDirectory = '{ROOT}'
$lnk.Description = 'JustSquawk - local dictation hotkey'
$lnk.WindowStyle = 7
$lnk.Save()
"""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise SystemExit(f"Could not create the shortcut:\n{result.stderr.strip()}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    folder = startup_dir()
    target = folder / SHORTCUT_NAME

    if args.status:
        if target.exists():
            print(f"Installed: {target}")
            print(f"  launches: {pythonw()} flow.py")
            print(f"  working dir: {ROOT}")
        else:
            print(f"Not installed. Nothing at {target}")
        return

    if args.remove:
        if target.exists():
            target.unlink()
            print(f"Removed {target}")
        else:
            print(f"Nothing to remove at {target}")
        return

    if not folder.is_dir():
        raise SystemExit(f"Startup folder not found: {folder}")
    if target.exists():
        print(f"Replacing the existing shortcut at {target}")

    install(target)
    if not target.exists():
        raise SystemExit("PowerShell reported success but no shortcut appeared.")

    print(f"Installed {target}")
    print(f"  launches {pythonw().name} flow.py in {ROOT}")
    print("\nNo console window will appear - look for the microphone in the tray,")
    print("and check flow.log if it doesn't show up.")
    print("Remove it with: python install_startup.py --remove")
    print("Or just delete the shortcut from the Startup folder in Explorer.")


if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("Windows only.")
    main()
