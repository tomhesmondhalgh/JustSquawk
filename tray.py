r"""System tray icon, so the app can run without a console window.

Uses pystray and Pillow. That is a deliberate exception to this project's
otherwise dependency-free approach: a Win32 tray icon needs a window class, a
window procedure and its own message loop, and hand-rolling that in ctypes is a
lot of fiddly code whose failure modes are an icon that won't disappear on exit
or a menu that won't dismiss. Note that neither package sits in the path that
touches your keystrokes or clipboard - that stays pure ctypes.

The icon colour mirrors the overlay so you can tell at a glance what it's doing.
"""

import os
import threading
from pathlib import Path

ROOT = Path(__file__).parent

COLOURS = {
    "idle": (110, 110, 118),
    "loading": (110, 110, 118),
    "recording": (255, 69, 58),
    "transcribing": (255, 159, 10),
    "paused": (70, 70, 76),
}


def _icon_image(state):
    """A microphone glyph, tinted by state. Drawn rather than shipped as a file
    so there is no binary asset to keep in step with the code."""
    from PIL import Image, ImageDraw

    size = 64
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    colour = COLOURS.get(state, COLOURS["idle"]) + (255,)

    # Capsule body
    draw.rounded_rectangle([22, 10, 42, 40], radius=10, fill=colour)
    # Stand and base
    draw.arc([16, 26, 48, 48], start=0, end=180, fill=colour, width=5)
    draw.line([32, 46, 32, 54], fill=colour, width=5)
    draw.line([22, 55, 42, 55], fill=colour, width=5)
    return image


class Tray:
    """Wraps pystray. run() blocks, so call it on its own thread."""

    def __init__(self, state, config, profiles_summary=""):
        self.state = state
        self.config = config
        self.profiles_summary = profiles_summary
        self.icon = None
        self._current = None
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- menu

    def _build_menu(self):
        import pystray

        def status_text(_):
            if self.state.shutdown.is_set():
                return "Shutting down"
            if self.state.paused.is_set():
                return "Paused"
            return self.state.status or "Ready"

        return pystray.Menu(
            pystray.MenuItem(status_text, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                self.profiles_summary or "No backends", None, enabled=False
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Pause dictation", self._toggle_pause,
                checked=lambda _: self.state.paused.is_set(),
            ),
            pystray.MenuItem("Open config.json", self._open_config),
            pystray.MenuItem("Open log", self._open_log),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._quit),
        )

    def _toggle_pause(self, *_):
        if self.state.paused.is_set():
            self.state.paused.clear()
            self.set_state("idle")
        else:
            self.state.paused.set()
            self.set_state("paused")

    def _open_config(self, *_):
        self._open(ROOT / "config.json")

    def _open_log(self, *_):
        path = ROOT / "flow.log"
        self._open(path if path.exists() else ROOT)

    @staticmethod
    def _open(path):
        try:
            os.startfile(str(path))
        except OSError as exc:
            print(f"  ! could not open {path}: {exc}")

    def _quit(self, *_):
        self.state.request_shutdown()
        self.stop()

    # ---------------------------------------------------------------- public

    def run(self):
        """Blocks until stop(). Safe to call on a daemon thread."""
        import pystray

        self.icon = pystray.Icon(
            "justsquawk",
            icon=_icon_image("idle"),
            title="JustSquawk - hold your hotkey to dictate",
            menu=self._build_menu(),
        )
        self._current = "idle"
        self.icon.run()

    def set_state(self, state, tooltip=None):
        """Safe from any thread. Only redraws when the colour actually changes,
        because recording updates arrive many times a second."""
        with self._lock:
            if self.icon is None:
                return
            if tooltip:
                try:
                    self.icon.title = tooltip[:127]  # Windows truncates past 128
                except Exception:
                    pass
            if state == self._current:
                return
            self._current = state
            try:
                self.icon.icon = _icon_image(state)
                self.icon.update_menu()
            except Exception:
                pass  # a cosmetic failure must never take the app down

    def stop(self):
        try:
            if self.icon is not None:
                self.icon.stop()
        except Exception:
            pass


class NullTray:
    """Stand-in when the tray is switched off, so flow.py needs no branches."""

    def run(self):
        pass

    def set_state(self, *a, **k):
        pass

    def stop(self):
        pass
