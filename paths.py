"""Where things live, for a folder of scripts and for the installed app alike.

APP   what ships with the program. Read-only once installed.
DATA  what is yours: settings, corrections, logs, recordings. The same folder when
      running from source, but kept apart when installed, so that installing a new
      version or uninstalling never touches it.
"""

import os
import shutil
import sys
from pathlib import Path

INSTALLED = bool(getattr(sys, "frozen", False))
APP = Path(__file__).resolve().parent


def _data():
    if not INSTALLED:
        return APP
    folder = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "JustSquawk"
    folder.mkdir(parents=True, exist_ok=True)
    config = folder / "config.json"
    if not config.exists():
        shutil.copyfile(APP / "config.example.json", config)
    return folder


DATA = _data()
