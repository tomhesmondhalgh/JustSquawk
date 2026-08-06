"""Check the plumbing without needing a microphone or a keypress.

Does NOT test send_paste() - that injects Ctrl+V into whatever window has focus,
which during development is your editor. That one needs a human.
"""

import ctypes
import sys
import wave
from pathlib import Path

import numpy as np

import backends as backends_module
import cleanup
import win_input
from flow import load_config, resolve_profiles

ROOT = Path(__file__).parent
passed, failed = [], []


def check(name, condition, detail=""):
    (passed if condition else failed).append(name)
    print(f"  {'PASS' if condition else 'FAIL'}  {name}{'  ' + detail if detail else ''}")


print("--- struct layout ---")
size = ctypes.sizeof(win_input.INPUT)
# 64-bit INPUT is 4 bytes of type, 4 of padding, then a 32-byte union.
check("sizeof(INPUT) is 40", size == 40, f"got {size}")

print("\n--- config ---")
config = load_config(ROOT / "config.json")
check("config parses", isinstance(config, dict))
check("comment keys stripped", not any(k.startswith("_comment") for k in config))
try:
    vk = win_input.resolve_key(config["hotkey"])
    check("hotkey resolves", True, f"{config['hotkey']} = 0x{vk:02X}")
except ValueError as exc:
    check("hotkey resolves", False, str(exc))
try:
    win_input.resolve_key("banana")
    check("unknown hotkey rejected", False, "no error raised")
except ValueError:
    check("unknown hotkey rejected", True)

print("\n--- cleanup ---")
out = cleanup.clean("um so the number is uh five",
                    fillers=["um", "uh"], replacements={})
check("fillers stripped, 'number' intact", out == "So the number is five ", repr(out))

out = cleanup.clean("please send me the pdf", fillers=[],
                    replacements={"pdf": "PDF"})
check("replacement applied", out == "Please send me the PDF ", repr(out))

out = cleanup.clean("hello   there  , world", fillers=[], replacements={})
check("whitespace tidied", out == "Hello there, world ", repr(out))

check("empty input stays empty", cleanup.clean("", fillers=["um"]) == "")
check("filler-only input collapses", cleanup.clean("um uh", fillers=["um", "uh"]) == "")

print("\n--- clipboard round trip ---")
if not win_input.user32.IsClipboardFormatAvailable(win_input.CF_UNICODETEXT):
    # Could be an image or file list; our text-only restore would destroy it.
    print("  SKIP  clipboard holds non-text content, not touching it")
else:
    original = win_input.get_clipboard_text()
    probe = "justsquawk-selftest-é—✓"  # accents, em dash, tick
    ok = win_input.set_clipboard_text(probe)
    back = win_input.get_clipboard_text()
    check("clipboard write+read preserves unicode", ok and back == probe, repr(back))
    if original is not None:
        win_input.set_clipboard_text(original)
        check("original clipboard restored", win_input.get_clipboard_text() == original)

print("\n--- clipboard: non-text content survives a dictation ---")
# The bug this covers: saving only text meant an image or file on the clipboard
# was destroyed the first time you dictated.
CF_HDROP_LIKE = 49500  # a private format, safe to register and use as a stand-in
fmt = win_input.user32.RegisterClipboardFormatW("JustSquawkSelfTest")
if not fmt:
    print("  SKIP  could not register a test clipboard format")
else:
    original = win_input.snapshot_clipboard()
    payload = b"\x00\x01\x02binary-not-text\xff\xfe"
    if not win_input._open_clipboard():
        print("  SKIP  clipboard busy")
    else:
        try:
            win_input.user32.EmptyClipboard()
            handle = win_input.kernel32.GlobalAlloc(win_input.GMEM_MOVEABLE, len(payload))
            ptr = win_input.kernel32.GlobalLock(handle)
            ctypes.memmove(ptr, payload, len(payload))
            win_input.kernel32.GlobalUnlock(handle)
            win_input.user32.SetClipboardData(fmt, handle)
        finally:
            win_input.user32.CloseClipboard()

        snap = win_input.snapshot_clipboard()
        check("snapshot captures a non-text format",
              any(f == fmt for f, _ in (snap or [])), f"{len(snap or [])} formats")

        win_input.set_clipboard_text("dictated text replaces it")
        check("text write clears the other format",
              not any(f == fmt for f, _ in (win_input.snapshot_clipboard() or [])))

        win_input.restore_clipboard(snap)
        after = win_input.snapshot_clipboard() or []
        restored = next((d for f, d in after if f == fmt), None)
        check("restore brings the non-text format back", restored == payload,
              repr(restored))

    if original:
        win_input.restore_clipboard(original)

print("\n--- profiles ---")
profiles = config.get("profiles", [])
check("profiles declared", bool(profiles), f"{len(profiles)} found")
seen_keys = [p.get("hotkey") for p in profiles]
check("no duplicate hotkeys across profiles", len(seen_keys) == len(set(seen_keys)),
      str(seen_keys))
check("no profile bound to right_shift (FilterKeys hazard)",
      "right_shift" not in seen_keys)
for profile in profiles:
    kind = profile.get("backend")
    check(f"backend {kind!r} is registered", kind in backends_module.REGISTRY)

print("\n--- transcription path (each configured backend) ---")
sample = ROOT / "samples" / "tts.wav"
if not sample.exists():
    print("  SKIP  no samples/tts.wav")
else:
    with wave.open(str(sample), "rb") as w:
        frames = w.readframes(w.getnframes())
        rate = w.getframerate()
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if rate != 16000:  # crude nearest-sample resample, fine for a smoke test
        idx = (np.arange(int(len(audio) * 16000 / rate)) * rate / 16000).astype(int)
        audio = audio[np.clip(idx, 0, len(audio) - 1)]

    defaults = {k: config[k] for k in
                ("model", "cpu_threads", "compute_type", "beam_size", "vad")
                if k in config}
    for profile in profiles:
        label = profile.get("label", profile.get("backend"))
        backend, error = backends_module.build(profile, defaults)
        if backend is None:
            check(f"{label} loads", False, error)
            continue
        text = backend.transcribe(audio, hotwords=" ".join(config.get("vocabulary", [])))
        check(f"{label} transcribes", "draft report" in text.lower(), repr(text))
        del backend

print(f"\n{len(passed)} passed, {len(failed)} failed")
if failed:
    print("Failed: " + ", ".join(failed))
sys.exit(1 if failed else 0)
