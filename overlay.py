r"""A small always-on-top lozenge showing what the dictation app is doing.

Built on tkinter, which is in the standard library, so this adds no dependencies.

Two Windows details make or break it:

  - WS_EX_NOACTIVATE stops the lozenge taking keyboard focus. Without it our
    synthetic Ctrl+V would land in the lozenge instead of your document, which
    breaks the entire app rather than just looking untidy.
  - WS_EX_TRANSPARENT makes it click-through, so it can sit over your work
    without ever intercepting a mouse click.

Threading: tkinter is not thread-safe and must own the main thread, so the
dictation loop runs on a worker and communicates through a queue. Audio level is
passed as a plain float attribute rather than queued, because it updates every
few milliseconds and would swamp the queue; a float assignment is atomic under
the GIL, and a torn read would only mean one slightly wrong frame of animation.
"""

import base64
import ctypes
import ctypes.wintypes as wintypes
import io
import math
import queue
import threading
import time
import tkinter as tk
import tkinter.font as tkfont

# Any pixel painted this colour becomes a hole in the window. Chosen because
# nothing in the design uses it.
CHROMA_KEY = "#ff00fe"

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

BACKGROUND = "#1c1c1e"
TEXT = "#f2f2f7"
MUTED = "#8e8e93"

STATES = {
    "loading": {"colour": MUTED, "label": "Loading model", "dots": True},
    "recording": {"colour": "#ff453a", "label": "Listening", "meter": True},
    "transcribing": {"colour": "#ff9f0a", "label": "Transcribing", "dots": True},
    "done": {"colour": "#30d158", "label": "Pasted"},
    "error": {"colour": "#ff453a", "label": "Error"},
}

HEIGHT = 44
PADDING = 16
DOT_RADIUS = 5
FRAME_MS = 50

# A compact meter, right-aligned so it can never collide with the label however
# long the backend name is.
BAR_COUNT = 5
BAR_WIDTH = 2
BAR_GAP = 4
BAR_MAX_HEIGHT = 12
LABEL_GAP = 10
EMOJI_PX = 18

# Speech RMS sits around 0.02-0.1, so a linear meter spends its life in the
# bottom two bars and tells you nothing. Decibels are how audio meters are
# actually scaled. -48 dB is a quiet room, -12 dB is talking firmly into the mic.
LEVEL_FLOOR_DB = -48.0
LEVEL_CEIL_DB = -12.0


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]


MONITOR_DEFAULTTONEAREST = 2


def active_work_area():
    """Work area of the monitor holding the focused window, or None.

    The work area rather than the full bounds, so the lozenge sits above the
    taskbar wherever that monitor happens to keep it. Safe to call from here:
    the overlay is WS_EX_NOACTIVATE, so it never becomes the foreground window
    and can never report itself.
    """
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        work = info.rcWork
        return work.left, work.top, work.right, work.bottom
    except Exception:
        return None


def emoji_photo(character, pixels):
    """A colour emoji as a Tk image, or None if it can't be rendered.

    Drawn with Pillow rather than handed to Tk directly: Tk renders text through
    the platform's monochrome path, so an emoji arrives as a flat outline. Pillow
    reads the colour layers out of Segoe UI Emoji. Encoded as PNG because Tk 8.6
    reads PNG natively, which avoids depending on PIL.ImageTk.
    """
    try:
        from PIL import Image, ImageDraw, ImageFont

        font = ImageFont.truetype("seguiemj.ttf", pixels)
        image = Image.new("RGBA", (pixels + 8, pixels + 8), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.text((0, 0), character, font=font, embedded_color=True)
        image = image.crop(image.getbbox() or (0, 0, pixels, pixels))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return tk.PhotoImage(data=base64.b64encode(buffer.getvalue()))
    except Exception:
        return None


def level_fraction(rms):
    """Map a raw RMS amplitude to 0..1 on a decibel scale."""
    if rms <= 1e-7:
        return 0.0
    db = 20.0 * math.log10(rms)
    span = LEVEL_CEIL_DB - LEVEL_FLOOR_DB
    return max(0.0, min(1.0, (db - LEVEL_FLOOR_DB) / span))


def _rounded_rect(canvas, x1, y1, x2, y2, radius, **kwargs):
    """tkinter has no rounded rectangle; a smoothed polygon is the usual trick."""
    points = [
        x1 + radius, y1, x2 - radius, y1, x2, y1,
        x2, y1 + radius, x2, y2 - radius, x2, y2,
        x2 - radius, y2, x1 + radius, y2, x1, y2,
        x1, y2 - radius, x1, y1 + radius, x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


class Overlay:
    def __init__(self, config=None):
        config = config or {}
        self.offset_y = config.get("overlay_offset_y", 130)
        self.width = config.get("overlay_width", 260)
        self.enabled = config.get("overlay", True)
        self.follow_focus = config.get("overlay_follow_focus", True)
        self.emoji_char = config.get("overlay_emoji", "\U0001F99C")

        self.queue = queue.Queue()
        self.asks = queue.Queue()  # dialog requests from the dictation thread
        self.level = 0.0          # written by the audio thread, read by Tk
        self._smoothed = 0.0
        self.state = None
        self._label_override = None
        self._hide_at = None
        self._stopping = False
        self._visible = False
        self._started = time.monotonic()

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-transparentcolor", CHROMA_KEY)
        self.root.configure(bg=CHROMA_KEY)

        # A real font object, so label widths can be measured rather than guessed.
        self.font = tkfont.Font(family="Segoe UI", size=10)
        self.canvas = tk.Canvas(
            self.root, width=self.width, height=HEIGHT,
            bg=CHROMA_KEY, highlightthickness=0, bd=0,
        )
        self.canvas.pack()
        # Held on the instance: Tk keeps only a weak reference to images, and a
        # collected PhotoImage silently draws nothing.
        self.emoji = emoji_photo(self.emoji_char, EMOJI_PX) if self.emoji_char else None
        self._place()
        self.root.update_idletasks()
        self._make_unclickable()
        self.root.after(FRAME_MS, self._tick)

    # ---------------------------------------------------------------- window

    def _place(self):
        """Centre the lozenge near the bottom of whichever screen you're on."""
        area = active_work_area() if self.follow_focus else None
        if area:
            left, top, right, bottom = area
            x = left + (right - left - self.width) // 2
            y = bottom - self.offset_y
        else:
            x = (self.root.winfo_screenwidth() - self.width) // 2
            y = self.root.winfo_screenheight() - self.offset_y
        self.root.geometry(f"{self.width}x{HEIGHT}+{x}+{y}")

    def _hwnd(self):
        # For an overrideredirect window there is no frame, so winfo_id() is the
        # top-level handle. wm_frame() is the reliable answer when there is one.
        try:
            handle = int(self.root.wm_frame(), 16)
            if handle:
                return handle
        except (ValueError, tk.TclError):
            pass
        return self.root.winfo_id()

    def _make_unclickable(self):
        """Never steal focus, never intercept clicks."""
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            setter = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            getter = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            hwnd = self._hwnd()
            current = getter(hwnd, GWL_EXSTYLE)
            setter(hwnd, GWL_EXSTYLE, current | WS_EX_TRANSPARENT
                   | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED)
        except Exception as exc:
            # A visible-but-clickable lozenge is worse than none, because it can
            # swallow the paste. Say so loudly rather than degrading silently.
            print(f"  ! overlay could not be made click-through ({exc}); "
                  f"set \"overlay\": false in config.json if it misbehaves")

    # ---------------------------------------------------------------- public

    def show(self, state, label=None, hide_after=None):
        """Safe to call from any thread."""
        if self.enabled:
            self.queue.put((state, label, hide_after))

    def hide(self):
        if self.enabled:
            self.queue.put((None, None, None))

    def ask(self, question, subject, initial="", timeout=120):
        """Ask for one line of text. Blocks the caller until answered or closed.

        Called from the dictation thread, but every Tk call has to happen on the
        thread that owns the interpreter, so the request is queued and the answer
        comes back through an Event.

        Returns the string, or None if cancelled, closed or timed out.
        """
        if not self.enabled:
            return None
        answered = threading.Event()
        box = {}

        def deliver(value):
            box["value"] = value
            answered.set()

        self.asks.put((question, subject, initial, deliver))
        if not answered.wait(timeout):
            return None
        return box.get("value")

    def _open_dialog(self, question, subject, initial, deliver):
        """A small focusable window. Deliberately not the lozenge, which is
        WS_EX_NOACTIVATE and so could never receive a keystroke."""
        dialog = tk.Toplevel(self.root)
        dialog.title("JustSquawk")
        dialog.configure(bg=BACKGROUND)
        dialog.resizable(False, False)
        dialog.attributes("-topmost", True)

        wrap = 420
        tk.Label(dialog, text=question, bg=BACKGROUND, fg=TEXT,
                 font=("Segoe UI", 10, "bold"), wraplength=wrap,
                 justify="left").pack(anchor="w", padx=16, pady=(16, 4))
        tk.Label(dialog, text=f"heard: “{subject}”", bg=BACKGROUND, fg=MUTED,
                 font=("Segoe UI", 9), wraplength=wrap,
                 justify="left").pack(anchor="w", padx=16, pady=(0, 10))

        entry = tk.Entry(dialog, width=48, font=("Segoe UI", 11),
                         bg="#2c2c2e", fg=TEXT, insertbackground=TEXT,
                         relief="flat", highlightthickness=1,
                         highlightbackground="#3a3a3c", highlightcolor="#0a84ff")
        entry.insert(0, initial)
        entry.pack(fill="x", padx=16)
        entry.select_range(0, "end")

        buttons = tk.Frame(dialog, bg=BACKGROUND)
        buttons.pack(fill="x", padx=16, pady=14)

        done = {"sent": False}

        def finish(value):
            # Closing and clicking Cancel can both fire; the waiting thread must
            # be released exactly once.
            if done["sent"]:
                return
            done["sent"] = True
            deliver(value)
            try:
                dialog.destroy()
            except tk.TclError:
                pass

        tk.Button(buttons, text="Cancel", command=lambda: finish(None),
                  bg="#2c2c2e", fg=TEXT, relief="flat", padx=14, pady=4,
                  activebackground="#3a3a3c", activeforeground=TEXT,
                  ).pack(side="right")
        tk.Button(buttons, text="Learn", command=lambda: finish(entry.get()),
                  bg="#0a84ff", fg="#ffffff", relief="flat", padx=14, pady=4,
                  activebackground="#0a84ff", activeforeground="#ffffff",
                  ).pack(side="right", padx=(0, 8))

        dialog.bind("<Return>", lambda _: finish(entry.get()))
        dialog.bind("<Escape>", lambda _: finish(None))
        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(None))

        # Centre on the active monitor rather than the primary one.
        dialog.update_idletasks()
        area = active_work_area()
        width, height = dialog.winfo_width(), dialog.winfo_height()
        if area:
            left, top, right, bottom = area
            x = left + (right - left - width) // 2
            y = top + (bottom - top - height) // 3
        else:
            x = (dialog.winfo_screenwidth() - width) // 2
            y = (dialog.winfo_screenheight() - height) // 3
        dialog.geometry(f"+{x}+{y}")

        dialog.lift()
        dialog.focus_force()
        entry.focus_set()

    def run(self):
        """Blocks. Must be called on the main thread."""
        self.root.mainloop()

    def stop(self):
        """Safe from any thread: the Tk loop notices the flag and quits itself.
        Calling root.quit() directly from a worker would be poking Tcl from the
        wrong thread."""
        self._stopping = True

    # ---------------------------------------------------------------- drawing

    def _tick(self):
        if self._stopping:
            self.root.quit()
            return
        try:
            while True:
                state, label, hide_after = self.queue.get_nowait()
                self.state = state
                self._label_override = label
                self._hide_at = (time.monotonic() + hide_after) if hide_after else None
        except queue.Empty:
            pass

        try:
            while True:
                self._open_dialog(*self.asks.get_nowait())
        except queue.Empty:
            pass

        if self._hide_at and time.monotonic() > self._hide_at:
            self.state, self._hide_at = None, None

        if self.state is None:
            self.root.withdraw()
            self._visible = False
        else:
            if not self._visible:
                # Work out the screen only as it appears. Doing it every frame
                # would make it chase the mouse around mid-utterance.
                self._place()
                self._visible = True
            # deiconify() on an overrideredirect window can drop topmost, so
            # reassert it every time we come back into view.
            self.root.deiconify()
            self.root.attributes("-topmost", True)
            self._draw()

        self.root.after(FRAME_MS, self._tick)

    def _fit(self, text, max_px):
        """Trim a label to fit, so a long backend name can't run under the meter."""
        if max_px <= 0:
            return ""
        if self.font.measure(text) <= max_px:
            return text
        while text and self.font.measure(text + "…") > max_px:
            text = text[:-1]
        return text + "…"

    def _draw(self):
        spec = STATES.get(self.state, {})
        colour = spec.get("colour", MUTED)
        label = self._label_override or spec.get("label", "")
        elapsed = time.monotonic() - self._started

        self.canvas.delete("all")
        _rounded_rect(self.canvas, 1, 1, self.width - 1, HEIGHT - 1,
                      HEIGHT // 2, fill=BACKGROUND, outline="#3a3a3c")

        cy = HEIGHT / 2
        left = PADDING
        if self.emoji is not None:
            self.canvas.create_image(left, cy, image=self.emoji, anchor="w")
            left += EMOJI_PX + 8

        # Status dot, breathing while recording so it reads as live.
        cx = left + DOT_RADIUS
        radius = DOT_RADIUS
        if spec.get("meter"):
            radius = DOT_RADIUS + 1.5 * math.sin(elapsed * 6)
        self.canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                                fill=colour, outline="")

        if spec.get("dots"):
            label += "." * (1 + int(elapsed * 3) % 3)

        # Reserve the meter's space first, then give the label whatever is left.
        text_x = cx + DOT_RADIUS + 10
        right_edge = self.width - PADDING
        if spec.get("meter"):
            meter_width = BAR_COUNT * BAR_WIDTH + (BAR_COUNT - 1) * BAR_GAP
            meter_x = right_edge - meter_width
            self._draw_meter(meter_x, cy)
            available = meter_x - LABEL_GAP - text_x
        else:
            available = right_edge - text_x

        self.canvas.create_text(text_x, cy, text=self._fit(label, available),
                                anchor="w", fill=TEXT, font=self.font)

    def _draw_meter(self, x, cy):
        """Live input level, so a dead or muted mic is obvious immediately."""
        # Attack fast, release slow - matches how level meters are expected to move.
        target = level_fraction(self.level)
        self._smoothed += (target - self._smoothed) * (0.5 if target > self._smoothed else 0.15)

        for i in range(BAR_COUNT):
            fraction = (i + 1) / BAR_COUNT
            lit = self._smoothed >= fraction
            height = 4 + (BAR_MAX_HEIGHT - 4) * fraction
            bar_x = x + i * (BAR_WIDTH + BAR_GAP) + BAR_WIDTH / 2
            self.canvas.create_line(
                bar_x, cy - height / 2, bar_x, cy + height / 2,
                width=BAR_WIDTH, capstyle=tk.ROUND,
                fill="#30d158" if lit and fraction < 0.9 else
                     ("#ff453a" if lit else "#3a3a3c"),
            )


class NullOverlay:
    """Stand-in when the overlay is switched off, so flow.py needs no branches."""

    enabled = False
    level = 0.0

    def show(self, *a, **k):
        pass

    def hide(self):
        pass

    def ask(self, *a, **k):
        """No Tk loop without the overlay, so there is nowhere to draw a prompt."""
        print("  ! flagging a correction needs the overlay "
              "(\"overlay\": true in config.json)")
        return None

    def run(self):
        pass

    def stop(self):
        pass


if __name__ == "__main__":
    # Manual visual check: cycles through every state.
    import threading

    overlay = Overlay({"overlay": True})

    def demo():
        # The longest labels the app can actually produce, so the demo shows
        # whether text and meter collide rather than a best case.
        steps = [
            ("loading", None, 2),
            ("recording", "Listening · parakeet", 4),
            ("recording", "Tap to stop · parakeet", 4),
            ("transcribing", "Transcribing · parakeet", 2),
            ("done", "Pasted · parakeet", 1.5),
        ]
        for state, label, seconds in steps:
            overlay.show(state, label=label)
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                # Sweep the whole level range so every bar lights in turn.
                overlay.level = 0.005 + abs(math.sin(time.monotonic())) * 0.25
                time.sleep(0.03)
        overlay.hide()
        time.sleep(1)
        overlay.stop()

    threading.Thread(target=demo, daemon=True).start()
    overlay.run()
