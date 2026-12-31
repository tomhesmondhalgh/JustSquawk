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
import time
from pathlib import Path

import paths

ROOT = paths.DATA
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


PARROT = "\U0001F99C"
ICON_STYLES = ("microphone", "parrot")


def _microphone_image(state):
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


def _parrot_image(state):
    """The parrot, with a small state dot in the corner.

    A colour emoji cannot be tinted, so the state is shown beside it rather than
    through it. The glyph fills the whole canvas and the dot overlaps its corner:
    a tray icon is drawn at about 16 px, so any space given to the dot is taken
    directly out of the only thing that has to be recognisable.

    Returns None if the emoji font is unavailable, so the caller can fall back.
    """
    try:
        from PIL import Image, ImageDraw, ImageFont

        size = 64
        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))

        # Rendered oversized then cropped to its own ink, so the glyph fills the
        # canvas rather than sitting inside the font's generous line box.
        glyph = Image.new("RGBA", (size * 2, size * 2), (0, 0, 0, 0))
        font = ImageFont.truetype("seguiemj.ttf", 96)
        ImageDraw.Draw(glyph).text((4, 4), PARROT, font=font, embedded_color=True)
        box = glyph.getbbox()
        if not box:
            return None
        glyph = glyph.crop(box)
        glyph.thumbnail((size, size), Image.LANCZOS)
        image.paste(glyph, ((size - glyph.width) // 2,
                            (size - glyph.height) // 2), glyph)

        # Small, and allowed to sit over the parrot: legibility of the bird
        # matters more than the dot having room to itself.
        colour = COLOURS.get(state, COLOURS["idle"]) + (255,)
        draw = ImageDraw.Draw(image)
        draw.ellipse([size - 22, size - 22, size - 1, size - 1],
                     fill=colour, outline=(20, 20, 22, 255), width=3)
        return image
    except Exception:
        return None


def _icon_image(state, style="microphone"):
    if style == "parrot":
        parrot = _parrot_image(state)
        if parrot is not None:
            return parrot
    return _microphone_image(state)


class Tray:
    """Wraps pystray. run() blocks, so call it on its own thread."""

    def __init__(self, state, config, profiles_summary="", on_device_change=None,
                 updater=None, on_restart=None):
        self.state = state
        self.config = config
        self.profiles_summary = profiles_summary
        self.on_device_change = on_device_change
        self.updater = updater
        self.on_restart = on_restart
        self.icon_style = (config.get("tray_icon", "microphone")
                           if config.get("tray_icon") in ICON_STYLES
                           else "microphone")
        self.icon = None
        self._current = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------- appearance

    def _set_icon_style(self, style):
        """Swap the tray glyph and remember it. Takes effect immediately - no
        restart, since the icon is redrawn on every state change anyway."""
        def action(*_):
            self.icon_style = style
            self.config["tray_icon"] = style
            save_setting("tray_icon", style)
            with self._lock:
                state = self._current or "idle"
                self._current = None  # force a redraw rather than a no-op
            self.set_state(state)
            print(f"  tray icon: {style}")
        return action

    def _icon_items(self):
        """Radio buttons rather than a checkbox: with two named choices you can
        see which one you are on without deducing it from a tick."""
        import pystray

        labels = {"microphone": "Microphone", "parrot": "Parrot"}
        return tuple(
            pystray.MenuItem(
                labels[style], self._set_icon_style(style),
                checked=(lambda s: (lambda _: self.icon_style == s))(style),
                radio=True)
            for style in ICON_STYLES
        )

    # ------------------------------------------------------------- updates

    def _can_update(self, _=None):
        return self.updater is not None

    def _update_status(self, _=None):
        if self.updater is None:
            return "Updates unavailable"
        return self.updater.status_line()

    def _install_visible(self, _=None):
        """Install only appears when there is genuinely something to install,
        rather than one item that silently means different things."""
        return self.updater is not None and self.updater.can_install()

    def _install_label(self, _=None):
        return self.updater.install_label() if self.updater else ""

    def _auto_update_on(self, _=None):
        return self.updater is not None and self.updater.auto_install

    def _toggle_auto_update(self, *_):
        if self.updater is None:
            return
        self.updater.auto_install = not self.updater.auto_install
        self.config["auto_update"] = self.updater.auto_install
        save_setting("auto_update", self.updater.auto_install)
        print(f"  automatic updates: "
              f"{'on' if self.updater.auto_install else 'off'}")
        self._refresh()

    def _stuck(self, _=None):
        """Only offered once updating has actually failed. Shown unprompted it
        would be an invitation to discard your own work for no reason."""
        return self.updater is not None and self.updater.stuck

    def _reset_clicked(self, *_):
        if self.updater is None:
            return

        def work():
            self._refresh()
            ok, message = self.updater.recover()
            print(f"  update: {message}")
            self.notify(message, "Reset" if ok else "Reset failed")
            self._refresh()
            if ok and self.on_restart:
                time.sleep(1.5)
                self.on_restart()

        threading.Thread(target=work, daemon=True).start()

    def _refresh(self):
        try:
            if self.icon is not None:
                self.icon.update_menu()
        except Exception:
            pass

    def _check_clicked(self, *_):
        """Runs on a thread: a network fetch on the menu's thread freezes the
        tray until it returns."""
        if self.updater is None:
            return

        def work():
            self._refresh()  # show "checking…" straight away
            self.updater.check(announce=True)
            print(f"  {self.updater.status_line()}")
            self._refresh()

        threading.Thread(target=work, daemon=True).start()

    def _install_clicked(self, *_):
        if self.updater is None:
            return

        def work():
            self._refresh()
            ok, message = self.updater.install()
            print(f"  update: {message}")
            self.notify(message, "Updated" if ok else "Update failed")
            self._refresh()
            if ok and self.on_restart:
                time.sleep(1.5)  # let the notification be seen before we vanish
                self.on_restart()

        threading.Thread(target=work, daemon=True).start()

    def notify(self, message, title=None):
        """A Windows notification. The tray has no other way to say anything:
        under pythonw.exe there is no console for print() to reach."""
        try:
            if self.icon is not None:
                self.icon.notify(message, title or "JustSquawk")
        except Exception:
            pass  # notifications are unavailable in some sessions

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

    def _recent_items(self):
        """Items for the Recent submenu, rebuilt every time the menu opens.

        pystray calls this because the Menu was constructed with a single
        callable; a Menu built from fixed items would freeze whatever existed
        at startup.
        """
        import pystray

        entries = self._recent()
        if not entries:
            return (pystray.MenuItem("Nothing yet", None, enabled=False),)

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
        return tuple(items)

    # --------------------------------------------------------- corrections

    def _correction_items(self):
        """Everything it has learned, each click deleting one.

        This is how an over-correction gets fixed: the rule that did it is named
        here, and removing it is one click rather than an edit to a JSON file.
        """
        import pystray

        store = getattr(self.state, "corrections", None)
        if store is None:
            return (pystray.MenuItem("Not loaded yet", None, enabled=False),)
        if not store.rules:
            return (pystray.MenuItem(
                "Nothing learned yet - select a mistake and press the flag key",
                None, enabled=False),)

        def forget(wrong):
            def action(*_):
                if store.forget(wrong):
                    print(f"  forgot correction: {wrong}")
            return action

        items = []
        for wrong, right in sorted(store.rules.items()):
            label = f"{wrong} → {right}"
            if len(label) > 52:
                label = label[:51] + "…"
            items.append(pystray.MenuItem(label, forget(wrong)))
        items.append(pystray.Menu.SEPARATOR)
        items.append(pystray.MenuItem("Click one to forget it", None,
                                      enabled=False))
        return tuple(items)

    def _has_corrections(self, _=None):
        store = getattr(self.state, "corrections", None)
        return bool(store is not None and (store.rules or store.terms))

    # ------------------------------------------------------------- devices

    def _device_items(self):
        import pystray
        import sounddevice as sd

        try:
            devices = sd.query_devices()
            default_index = sd.default.device[0]
        except Exception as exc:
            return (pystray.MenuItem(f"Unavailable: {exc}", None, enabled=False),)

        items = []

        def chooser(index):
            def action(*_):
                # Check it actually works before saving: not every host API
                # accepts 16 kHz mono, and a picker that offers a device which
                # then fails to open is worse than no picker.
                if self.on_device_change and not self.on_device_change(index):
                    return
                self.config["input_device"] = index
                save_setting("input_device", index)
                name = ("system default" if index is None
                        else sd.query_devices(index)["name"])
                print(f"  microphone set to {name}")
            return action

        def is_chosen(index):
            return lambda _: self.config.get("input_device") == index

        items.append(pystray.MenuItem("System default", chooser(None),
                                      checked=is_chosen(None), radio=True))

        # Show one host API's view rather than all of them. The same microphone
        # appears under MME, DirectSound, WASAPI and WDM-KS, and MME is the one
        # measured to accept the 16 kHz mono capture this app uses - WASAPI
        # rejects that rate on at least one microphone here.
        candidates = [(i, d) for i, d in enumerate(devices)
                      if d["max_input_channels"] >= 1]
        preferred = [(i, d) for i, d in candidates
                     if "mme" in sd.query_hostapis(d["hostapi"])["name"].lower()]
        if preferred:
            candidates = preferred

        seen = set()
        for index, device in candidates:
            name = device["name"].strip()
            lowered = name.lower()
            # Not microphones: loopbacks, the null mapper, and output devices
            # that report input channels under some drivers.
            if any(junk in lowered for junk in (
                    "sound mapper", "stereo mix", "pc speaker",
                    "primary sound capture", "wave out", "output")):
                continue
            # MME truncates names to 31 characters, so the same device can
            # appear twice spelled differently. Compare on the truncated form.
            key = lowered[:28]
            if key in seen:
                continue
            seen.add(key)
            marker = " (default)" if index == default_index else ""
            items.append(pystray.MenuItem(
                f"{name}{marker}", chooser(index),
                checked=is_chosen(index), radio=True))
        return tuple(items)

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
            # A submenu only exists when the action IS a Menu; handing pystray a
            # callable makes an ordinary clickable item instead. Menu(callable)
            # is how it takes dynamic contents, rebuilt each time it opens.
            pystray.MenuItem("Recent", pystray.Menu(self._recent_items)),
            pystray.MenuItem("Microphone", pystray.Menu(self._device_items)),
            pystray.MenuItem("Icon", pystray.Menu(self._icon_items)),
            pystray.MenuItem("Corrections",
                             pystray.Menu(self._correction_items),
                             visible=self._has_corrections),
            pystray.Menu.SEPARATOR,
            # Hidden unless the config has fallen behind what ships.
            pystray.MenuItem(self._config_sync_text, self._config_sync_clicked,
                             visible=self._config_stale),
            pystray.MenuItem("Open config.json", self._open_config),
            pystray.MenuItem("Open log", self._open_log),
            pystray.Menu.SEPARATOR,
            # Status is a label, not a button: one item that means "check"
            # sometimes and "install" other times is impossible to predict.
            # None of it applies to the installed app, which has no updater.
            pystray.MenuItem(self._update_status, None, enabled=False,
                             visible=self._can_update),
            pystray.MenuItem("Update automatically", self._toggle_auto_update,
                             checked=self._auto_update_on,
                             visible=self._can_update),
            pystray.MenuItem("Check for updates now", self._check_clicked,
                             visible=self._can_update),
            pystray.MenuItem(self._install_label, self._install_clicked,
                             visible=self._install_visible),
            # The way out of a copy that cannot fast-forward. Hidden until that
            # has actually happened.
            pystray.MenuItem("Reset to the GitHub version", self._reset_clicked,
                             visible=self._stuck),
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

    # ------------------------------------------------------------- config

    def _config_stale(self, _=None):
        """Only show the sync item when there is actually something to sync."""
        import config_sync
        return bool(config_sync.missing_keys()
                    or config_sync.profiles_differ())

    def _config_sync_text(self, _=None):
        import config_sync
        missing = len(config_sync.missing_keys())
        if config_sync.profiles_differ():
            return (f"Update settings & hotkeys ({missing} new)" if missing
                    else "Update hotkeys to shipped defaults")
        return f"Add {missing} new setting(s)"

    def _config_sync_clicked(self, *_):
        """Bring config.json up to date and restart so it takes effect.

        Replaces hotkey profiles too: a stale profile list is exactly the case
        this exists for, and the shipped ones are what the menu offers.
        """
        import config_sync

        def work():
            added, error = config_sync.sync(include_profiles=True)
            if error:
                print(f"  ! could not update config.json: {error}")
                return
            print(f"  config.json updated: {', '.join(added) or 'no changes'}")
            if added and self.on_restart:
                self.on_restart()

        threading.Thread(target=work, daemon=True).start()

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
            icon=_icon_image("idle", self.icon_style),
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
                self.icon.icon = _icon_image(state, self.icon_style)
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

    def notify(self, message, title=None):
        print(f"  {title or 'JustSquawk'}: {message}")

    def stop(self):
        pass
