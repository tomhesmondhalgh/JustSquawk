r"""System tray icon, so the app can run without a console window.

Uses pystray and Pillow. That is a deliberate exception to this project's
otherwise dependency-free approach: a Win32 tray icon needs a window class, a
window procedure and its own message loop, and hand-rolling that in ctypes is a
lot of fiddly code whose failure modes are an icon that won't disappear on exit
or a menu that won't dismiss. Note that neither package sits in the path that
touches your keystrokes or clipboard - that stays pure ctypes.

The icon colour mirrors the overlay so you can tell at a glance what it's doing.
"""

import json
import os
import threading
from pathlib import Path

ROOT = Path(__file__).parent
LOG = ROOT / "dictation_log.jsonl"
RECENT_COUNT = 5
RECENT_CHARS = 48

COLOURS = {
    "idle": (110, 110, 118),
    "loading": (110, 110, 118),
    "recording": (255, 69, 58),
    "transcribing": (255, 159, 10),
    "paused": (70, 70, 76),
}


def save_setting(key, value, path=None):
    """Persist one setting to config.json, keeping the _comment keys intact.

    Loads the raw file rather than the parsed config, so the explanatory
    comments survive a write from the tray menu.
    """
    path = Path(path or ROOT / "config.json")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
        raw[key] = value
        path.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
        return True
    except (OSError, json.JSONDecodeError) as exc:
        print(f"  ! could not save {key} to config.json: {exc}")
        return False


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

    def __init__(self, state, config, profiles_summary="", on_device_change=None):
        self.state = state
        self.config = config
        self.profiles_summary = profiles_summary
        self.on_device_change = on_device_change
        self.icon = None
        self._current = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------- recent

    @staticmethod
    def _recent():
        """Last few transcripts, newest first. Read fresh each time the menu
        opens, so it reflects what just happened."""
        if not LOG.exists():
            return []
        try:
            lines = LOG.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in reversed(lines):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            text = (row.get("text") or "").strip()
            if text:
                out.append(text)
            if len(out) >= RECENT_COUNT:
                break
        return out

    def _recent_menu(self):
        import pystray

        entries = self._recent()
        if not entries:
            return pystray.Menu(
                pystray.MenuItem("Nothing yet", None, enabled=False))

        def copier(text):
            def action(*_):
                import win_input
                if win_input.set_clipboard_text(text):
                    print(f"  copied to clipboard: {text[:60]}")
            return action

        items = []
        for text in entries:
            label = text if len(text) <= RECENT_CHARS else text[:RECENT_CHARS - 1] + "…"
            items.append(pystray.MenuItem(label.replace("\n", " "), copier(text)))
        return pystray.Menu(*items)

    # ------------------------------------------------------------- devices

    def _device_menu(self):
        import pystray
        import sounddevice as sd

        try:
            devices = sd.query_devices()
            default_index = sd.default.device[0]
        except Exception as exc:
            return pystray.Menu(
                pystray.MenuItem(f"Unavailable: {exc}", None, enabled=False))

        items = []

        def chooser(index):
            def action(*_):
                self.config["input_device"] = index
                save_setting("input_device", index)
                if self.on_device_change:
                    self.on_device_change(index)
                name = "system default" if index is None else sd.query_devices(index)["name"]
                print(f"  microphone set to {name}")
            return action

        def is_chosen(index):
            return lambda _: self.config.get("input_device") == index

        items.append(pystray.MenuItem("System default", chooser(None),
                                      checked=is_chosen(None), radio=True))
        seen = set()
        for index, device in enumerate(devices):
            if device["max_input_channels"] < 1:
                continue
            # One entry per physical microphone: the same device appears under
            # MME, DirectSound and WASAPI, which would be three identical lines.
            name = device["name"]
            if name in seen:
                continue
            seen.add(name)
            marker = " (default)" if index == default_index else ""
            items.append(pystray.MenuItem(
                f"{name}{marker}", chooser(index),
                checked=is_chosen(index), radio=True))
        return pystray.Menu(*items)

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
            # Callables, not fixed menus: pystray re-evaluates them each time the
            # menu opens, so the list is current rather than whatever existed at
            # startup.
            pystray.MenuItem("Recent", self._recent_menu),
            pystray.MenuItem("Microphone", self._device_menu),
            pystray.Menu.SEPARATOR,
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
