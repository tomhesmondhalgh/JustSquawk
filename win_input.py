"""Windows keyboard and clipboard access via ctypes - no third-party packages.

Deliberately dependency-free: this is the part that touches your keystrokes and
clipboard, so it should be short enough to read and audit in one sitting.

Three jobs:
  - is_key_down()      poll a key without installing a keyboard hook
  - get/set clipboard  so we can restore what you had before we pasted
  - send_paste()       synthesise Ctrl+V into whatever window has focus

Polling rather than a WH_KEYBOARD_LL hook is a deliberate choice: no hook means
no message loop, no admin rights, and no chance of us swallowing a keystroke the
foreground app needed. A 15 ms poll is far below human reaction time.
"""

import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ULONG_PTR isn't in ctypes.wintypes, and getting its width wrong silently
# corrupts the INPUT struct layout on 64-bit.
ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_V = 0x56
VK_C = 0x43

# Keys worth using as a push-to-talk trigger: ones that do nothing on their own.
VK_CODES = {
    "right_ctrl": 0xA3,
    "left_ctrl": 0xA2,
    "right_alt": 0xA5,
    "right_shift": 0xA1,
    "caps_lock": 0x14,
    "scroll_lock": 0x91,
    "pause": 0x13,
    "f13": 0x7C, "f14": 0x7D, "f15": 0x7E, "f16": 0x7F,
    "f17": 0x80, "f18": 0x81, "f19": 0x82, "f20": 0x83,
    "f21": 0x84, "f22": 0x85, "f23": 0x86, "f24": 0x87,
    # Modifiers, useful in pairs: two held together do nothing in any app, which
    # makes them safe for a toggle binding that fires on a single tap.
    "left_alt": 0xA4,
    "left_win": 0x5B, "right_win": 0x5C, "menu_key": 0x5D,
    # Only sensible as part of a combination - on their own these do something
    # in nearly every application.
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "space": 0x20, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "page_up": 0x21, "page_down": 0x22,
}


# --------------------------------------------------------------------------
# Keyboard polling
# --------------------------------------------------------------------------

user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short


def resolve_key(name):
    key = name.strip().lower().replace("-", "_")
    if key not in VK_CODES:
        raise ValueError(
            f"Unknown hotkey {name!r}. Choose one of: {', '.join(sorted(VK_CODES))}"
        )
    return VK_CODES[key]


def resolve_hotkey(name):
    """Accept a single key or a combination: 'right_ctrl' or 'left_ctrl+up'.

    Combinations matter for toggle bindings, where a single tap starts recording
    and could otherwise be triggered by brushing a key.
    """
    parts = [p for p in str(name).replace("-", "_").split("+") if p.strip()]
    if not parts:
        raise ValueError(f"Empty hotkey {name!r}")
    return tuple(resolve_key(p) for p in parts)


def is_key_down(vk):
    """True while the key is physically held. Top bit = currently down."""
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def are_keys_down(vks):
    """True only while every key in the combination is held."""
    return all(is_key_down(vk) for vk in vks)


# GetAsyncKeyState reports these whenever either side is down, so a left_ctrl
# binding also lights VK_CONTROL. Ignoring them is not a loophole: the specific
# left/right code is checked separately.
_AGGREGATE_MODIFIERS = frozenset({0x10, 0x11, 0x12})  # SHIFT, CONTROL, ALT


def only_keys_down(vks, settle=0.12):
    """True if this combination is held and nothing else is.

    are_keys_down means "at least these", which is right for push-to-talk but
    wrong for a chord like Ctrl+Alt: every Ctrl+Alt+letter shortcut in every
    application would match it. This is the strict version.

    The pause matters. Pressing Ctrl+Alt+T means holding two modifiers a few
    milliseconds before the letter arrives, so an immediate check sees a bare
    Ctrl+Alt and fires. Waiting lets the rest of the shortcut land first.
    """
    time.sleep(settle)
    if not are_keys_down(vks):
        return False
    allowed = set(vks) | _AGGREGATE_MODIFIERS
    # From 0x08 so mouse buttons are ignored - clicking to select the text you
    # are about to flag should not count against you.
    return not any(vk not in allowed and is_key_down(vk)
                   for vk in range(0x08, 0xFF))


# --------------------------------------------------------------------------
# Clipboard
# --------------------------------------------------------------------------

user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL


def _open_clipboard(attempts=10, delay=0.02):
    """The clipboard is a single shared system resource; another app may hold it."""
    for _ in range(attempts):
        if user32.OpenClipboard(None):
            return True
        time.sleep(delay)
    return False


def get_clipboard_text():
    """Current clipboard text, or None. Non-text contents read as None."""
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not _open_clipboard():
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


# Formats whose handle is not a memory block - bitmaps, palettes and metafiles
# are GDI objects and would need duplicating through GDI calls. Images are
# almost always accompanied by CF_DIB, which is a memory block, so skipping
# these still restores a picture in practice.
_GDI_FORMATS = {2, 3, 9, 14, 0x80}  # CF_BITMAP, CF_METAFILEPICT, CF_PALETTE,
                                    # CF_ENHMETAFILE, CF_OWNERDISPLAY

user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
user32.EnumClipboardFormats.restype = wintypes.UINT
kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t


def snapshot_clipboard(max_bytes=16 * 1024 * 1024):
    """Copy every restorable clipboard format, not just the text.

    Saving only text meant that dictating while an image or a file was on the
    clipboard destroyed it: we would overwrite the clipboard and then have
    nothing to put back.

    Capped in total size because reading a format can force a delayed-render
    owner to produce it, and a large spreadsheet selection can be enormous.
    """
    if not _open_clipboard():
        return None
    try:
        saved, total = [], 0
        fmt = 0
        while True:
            fmt = user32.EnumClipboardFormats(fmt)
            if not fmt:
                break
            if fmt in _GDI_FORMATS:
                continue
            try:
                handle = user32.GetClipboardData(fmt)
                if not handle:
                    continue
                size = kernel32.GlobalSize(handle)
                if not size or total + size > max_bytes:
                    continue
                pointer = kernel32.GlobalLock(handle)
                if not pointer:
                    continue
                try:
                    saved.append((fmt, ctypes.string_at(pointer, size)))
                    total += size
                finally:
                    kernel32.GlobalUnlock(handle)
            except OSError:
                continue  # one awkward format shouldn't lose the rest
        return saved
    finally:
        user32.CloseClipboard()


def restore_clipboard(saved):
    """Put a snapshot back. Returns True if anything was restored."""
    if not saved:
        return False
    if not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        restored = 0
        for fmt, data in saved:
            handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
            if not handle:
                continue
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                continue
            ctypes.memmove(pointer, data, len(data))
            kernel32.GlobalUnlock(handle)
            # On success the system owns the block - do not free it.
            if user32.SetClipboardData(fmt, handle):
                restored += 1
        return restored > 0
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text):
    if not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        buffer = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(buffer)
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            return False
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return False
        try:
            ctypes.memmove(pointer, buffer, size)
        finally:
            kernel32.GlobalUnlock(handle)
        # On success the system takes ownership of the block - do not free it.
        return bool(user32.SetClipboardData(CF_UNICODETEXT, handle))
    finally:
        user32.CloseClipboard()


# --------------------------------------------------------------------------
# Synthetic keystrokes
# --------------------------------------------------------------------------

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG), ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD),
    ]


class INPUT(ctypes.Structure):
    class _UNION(ctypes.Union):
        # All three members are declared so sizeof(INPUT) matches what SendInput
        # expects. Declaring only the keyboard member gives a struct that is too
        # small and every call fails.
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT


def _key_event(vk, up):
    event = INPUT(type=INPUT_KEYBOARD)
    event.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP if up else 0,
                          time=0, dwExtraInfo=0)
    return event


def send_paste():
    """Send Ctrl+V to the focused window. Returns True if all events went through."""
    return _send([
        _key_event(VK_CONTROL, up=False),
        _key_event(VK_V, up=False),
        _key_event(VK_V, up=True),
        _key_event(VK_CONTROL, up=True),
    ])


def _send(events):
    array = (INPUT * len(events))(*events)
    return user32.SendInput(len(events), array, ctypes.sizeof(INPUT)) == len(events)


def read_selection(settle=0.12):
    """Whatever is selected in the focused window, via Ctrl+C. None if nothing.

    There is no way to read another application's selection directly - the
    clipboard is the only channel Windows offers - so this borrows it and puts
    it back. Every format is saved, not just text, because someone flagging a
    mistranscription may well have an image on the clipboard.

    The delay is unavoidable: the target app handles Ctrl+C asynchronously, and
    reading too soon returns whatever was on the clipboard beforehand. To tell a
    successful empty copy from a slow one, the clipboard is emptied first, so
    anything present afterwards must have come from the application.
    """
    saved = snapshot_clipboard()
    try:
        if _open_clipboard():
            try:
                user32.EmptyClipboard()
            finally:
                user32.CloseClipboard()

        if not _send([
            _key_event(VK_CONTROL, up=False),
            _key_event(VK_C, up=False),
            _key_event(VK_C, up=True),
            _key_event(VK_CONTROL, up=True),
        ]):
            return None

        deadline = time.monotonic() + settle
        text = None
        while time.monotonic() < deadline:
            time.sleep(0.02)
            text = get_clipboard_text()
            if text:
                break
        return text or None
    finally:
        restore_clipboard(saved)


def foreground_window():
    """Handle of the window that will receive our paste, or 0."""
    return user32.GetForegroundWindow()


def window_title(hwnd):
    if not hwnd:
        return ""
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buffer, 256)
    return buffer.value


def wait_for_key_release(vks, timeout=5.0):
    """Let the physical keys come up before we synthesise our own modifiers,
    otherwise a still-held Ctrl can combine with what we send."""
    if isinstance(vks, int):
        vks = (vks,)
    deadline = time.monotonic() + timeout
    while any(is_key_down(vk) for vk in vks) and time.monotonic() < deadline:
        time.sleep(0.01)
