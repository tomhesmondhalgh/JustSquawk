r"""Diagnose a hotkey that isn't triggering.

Two parts:

  --auto   synthesises a Right Ctrl press and checks we detect it. This proves
           whether the detection mechanism works, with no human involved.

  (default) watches for real keypresses and reports the virtual-key code that
           actually arrives. Some keyboards and remapping utilities send
           something other than what the key is labelled.

    .\.venv\Scripts\python.exe keycheck.py --auto
    .\.venv\Scripts\python.exe keycheck.py
"""

import argparse
import ctypes
import json
import time
from pathlib import Path

import win_input

ROOT = Path(__file__).parent

# Names for the codes most likely to turn up, so output is readable.
VK_NAMES = {
    0x01: "LBUTTON", 0x02: "RBUTTON", 0x04: "MBUTTON",
    0x08: "BACKSPACE", 0x09: "TAB", 0x0D: "ENTER",
    0x10: "SHIFT (either)", 0x11: "CTRL (either)", 0x12: "ALT (either)",
    0x13: "PAUSE", 0x14: "CAPS_LOCK", 0x1B: "ESC", 0x20: "SPACE",
    0x25: "LEFT", 0x26: "UP", 0x27: "RIGHT", 0x28: "DOWN",
    0x5B: "LWIN", 0x5C: "RWIN", 0x5D: "MENU",
    0x90: "NUM_LOCK", 0x91: "SCROLL_LOCK",
    0xA0: "LEFT_SHIFT", 0xA1: "RIGHT_SHIFT",
    0xA2: "LEFT_CTRL", 0xA3: "RIGHT_CTRL",
    0xA4: "LEFT_ALT", 0xA5: "RIGHT_ALT (AltGr)",
}
for i in range(24):
    VK_NAMES[0x70 + i] = f"F{i + 1}"
for c in range(0x30, 0x5B):
    VK_NAMES.setdefault(c, chr(c))


def describe(code):
    return VK_NAMES.get(code, f"VK 0x{code:02X}")


def auto_test():
    print("--- automatic check: does detection work at all? ---")
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    configured = config.get("hotkey", "right_ctrl")
    vk = win_input.resolve_key(configured)
    print(f"config.json hotkey: {configured!r} -> 0x{vk:02X} ({describe(vk)})")

    if win_input.is_key_down(vk):
        print("  ! that key reads as already held down. Something is stuck -")
        print("    tap both Ctrl keys and re-run before trusting anything below.")

    # Synthesise the key ourselves and see whether the poll notices.
    print(f"\nSending a synthetic {describe(vk)} press...")
    seen = False
    try:
        array = (win_input.INPUT * 1)(win_input._key_event(vk, up=False))
        sent = ctypes.windll.user32.SendInput(1, array, ctypes.sizeof(win_input.INPUT))
        if sent != 1:
            print(f"  FAIL  SendInput refused the event (returned {sent})")
            return
        for _ in range(20):
            if win_input.is_key_down(vk):
                seen = True
                break
            time.sleep(0.01)
    finally:
        # Never leave a modifier stuck down.
        up = (win_input.INPUT * 1)(win_input._key_event(vk, up=True))
        ctypes.windll.user32.SendInput(1, up, ctypes.sizeof(win_input.INPUT))

    if seen:
        print("  PASS  detection works. The mechanism is fine, so the problem is")
        print("        either which key you're pressing, or the app not running.")
    else:
        print("  FAIL  we sent the key and did not detect it. The polling itself")
        print("        is broken on this machine, not your keyboard.")

    time.sleep(0.05)
    if win_input.is_key_down(vk):
        print("  ! key still reads as down after release - tap it manually.")


def hold(seconds):
    """Synthesise the configured hotkey held down, to drive a running flow.py
    without a human at the keyboard."""
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    vk = win_input.resolve_key(config.get("hotkey", "right_ctrl"))
    size = ctypes.sizeof(win_input.INPUT)
    print(f"Holding {describe(vk)} for {seconds}s...")
    try:
        down = (win_input.INPUT * 1)(win_input._key_event(vk, up=False))
        ctypes.windll.user32.SendInput(1, down, size)
        time.sleep(seconds)
    finally:
        up = (win_input.INPUT * 1)(win_input._key_event(vk, up=True))
        ctypes.windll.user32.SendInput(1, up, size)
    print("Released.")


def watch(seconds):
    print(f"\n--- live watch for {seconds}s ---")
    print("Press the key you want to use as the trigger. Press ESC to stop early.\n")
    down = set()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for code in range(0x01, 0xFF):
            if code in (0x01, 0x02, 0x04):  # ignore mouse buttons
                continue
            if win_input.is_key_down(code):
                if code not in down:
                    down.add(code)
                    print(f"  DOWN  0x{code:02X}  {describe(code)}")
                    if code == 0x1B:
                        print("\nESC - stopping.")
                        return
            elif code in down:
                down.discard(code)
        time.sleep(0.015)
    print("\nTime up.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--auto", action="store_true", help="automatic check only")
    ap.add_argument("--hold", type=float, metavar="SECONDS",
                    help="synthesise the hotkey held for this long, then exit")
    ap.add_argument("--seconds", type=int, default=30)
    args = ap.parse_args()

    if args.hold:
        hold(args.hold)
        return

    auto_test()
    if not args.auto:
        watch(args.seconds)


if __name__ == "__main__":
    main()
