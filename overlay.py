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

import ctypes
import math
import queue
import time
import tkinter as tk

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
BAR_COUNT = 14
FRAME_MS = 50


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

        self.queue = queue.Queue()
        self.level = 0.0          # written by the audio thread, read by Tk
        self._smoothed = 0.0
        self.state = None
        self._label_override = None
        self._hide_at = None
        self._stopping = False
        self._started = time.monotonic()

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-transparentcolor", CHROMA_KEY)
        self.root.configure(bg=CHROMA_KEY)

        self.canvas = tk.Canvas(
            self.root, width=self.width, height=HEIGHT,
            bg=CHROMA_KEY, highlightthickness=0, bd=0,
        )
        self.canvas.pack()
        self._place()
        self.root.update_idletasks()
        self._make_unclickable()
        self.root.after(FRAME_MS, self._tick)

    # ---------------------------------------------------------------- window

    def _place(self):
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        x = (screen_w - self.width) // 2
        y = screen_h - self.offset_y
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

        if self._hide_at and time.monotonic() > self._hide_at:
            self.state, self._hide_at = None, None

        if self.state is None:
            self.root.withdraw()
        else:
            # deiconify() on an overrideredirect window can drop topmost, so
            # reassert it every time we come back into view.
            self.root.deiconify()
            self.root.attributes("-topmost", True)
            self._draw()

        self.root.after(FRAME_MS, self._tick)

    def _draw(self):
        spec = STATES.get(self.state, {})
        colour = spec.get("colour", MUTED)
        label = self._label_override or spec.get("label", "")
        elapsed = time.monotonic() - self._started

        self.canvas.delete("all")
        _rounded_rect(self.canvas, 1, 1, self.width - 1, HEIGHT - 1,
                      HEIGHT // 2, fill=BACKGROUND, outline="#3a3a3c")

        # Status dot, breathing while recording so it reads as live.
        cx, cy = PADDING + DOT_RADIUS, HEIGHT / 2
        radius = DOT_RADIUS
        if spec.get("meter"):
            radius = DOT_RADIUS + 1.5 * math.sin(elapsed * 6)
        self.canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                                fill=colour, outline="")

        if spec.get("dots"):
            label += "." * (1 + int(elapsed * 3) % 3)

        text_x = cx + DOT_RADIUS + 10
        self.canvas.create_text(text_x, cy, text=label, anchor="w",
                                fill=TEXT, font=("Segoe UI", 10))

        if spec.get("meter"):
            self._draw_meter(text_x + 74, cy)

    def _draw_meter(self, x, cy):
        """Live input level, so a dead or muted mic is obvious immediately."""
        # Attack fast, release slow - matches how level meters are expected to move.
        target = min(1.0, self.level * 3.2)
        self._smoothed += (target - self._smoothed) * (0.5 if target > self._smoothed else 0.15)

        available = self.width - PADDING - x
        spacing = max(3.0, available / BAR_COUNT)
        for i in range(BAR_COUNT):
            fraction = (i + 1) / BAR_COUNT
            lit = self._smoothed >= fraction
            # Random jitter would look busier, but a truthful meter is more
            # useful than a decorative one.
            height = 4 + 12 * fraction
            bar_x = x + i * spacing
            self.canvas.create_line(
                bar_x, cy - height / 2, bar_x, cy + height / 2,
                width=2, capstyle=tk.ROUND,
                fill="#30d158" if lit and fraction < 0.8 else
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

    def run(self):
        pass

    def stop(self):
        pass


if __name__ == "__main__":
    # Manual visual check: cycles through every state.
    import threading

    overlay = Overlay({"overlay": True})

    def demo():
        for state, seconds in [("loading", 2), ("recording", 4),
                               ("transcribing", 2), ("done", 1.5)]:
            overlay.show(state)
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                overlay.level = abs(math.sin(time.monotonic() * 2)) * 0.3
                time.sleep(0.03)
        overlay.hide()
        time.sleep(1)
        overlay.stop()

    threading.Thread(target=demo, daemon=True).start()
    overlay.run()
