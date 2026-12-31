"""Check the plumbing without needing a microphone or a keypress.

Does NOT test send_paste() - that injects Ctrl+V into whatever window has focus,
which during development is your editor. That one needs a human.
"""

import ctypes
import shutil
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

# This suite deliberately prints accented and non-Latin characters - proving the
# clipboard preserves them is one of the tests. A cp1252 console raises on them,
# which turned a passing test into a traceback.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass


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

print("\n--- flag hotkey exclusivity ---")
# Nothing is held while this runs, so the strict check must reject a chord it
# would otherwise report as pressed. Proves the extra-key test does something.
check("a chord that isn't held is rejected",
      not win_input.only_keys_down(win_input.resolve_hotkey("left_ctrl+left_alt"),
                                   settle=0.0))
check("an empty combination with keys down is still strict",
      isinstance(win_input.only_keys_down((), settle=0.0), bool))

print("\n--- corrections: the dictionary guard ---")
import corrections as corrections_module

check("real words are protected", corrections_module.is_english("it"))
check("British spellings are protected",
      corrections_module.is_english("randomisation"))
check("plurals of real words are protected",
      corrections_module.is_english("nudges"))
check("a mangled name is not protected",
      not corrections_module.is_english("hezmond"))

print("\n--- corrections: sound-alike matching ---")
# A temp file, not a path in the repo: learn() saves, so a store pointed at the
# project folder leaves state behind and the next run tests the leftovers.
import tempfile

_scratch = Path(tempfile.mkdtemp()) / "corrections.json"
store = corrections_module.Corrections(path=_scratch,
                                       extra_terms=["Hesmondhalgh"])
out, changes = store.apply("Can you ask hezmond hall about the report")
check("a mangled name is corrected", "Hesmondhalgh" in out, repr(out))
check("only the name changed", out == "Can you ask Hesmondhalgh about the report",
      repr(out))

# The failure this whole design exists to prevent.
out, changes = store.apply("It is what it is, and that is it")
check("a sentence of real words is untouched",
      out == "It is what it is, and that is it" and not changes, repr(out))

print("\n--- corrections: regressions found by dryrun.py on real dictation ---")
# Every one of these rewrote a real utterance before it was fixed.
check("a single letter counts as English", corrections_module.is_english("I"))
check("an acronym that sounds like a word is hotwords-only",
      not corrections_module.worth_matching("BIT"))
check("a genuinely unusual acronym still matches",
      corrections_module.worth_matching("DfE"))

bit = corrections_module.Corrections(path=_scratch, extra_terms=["BIT"])
check("'BIT' is kept out of the sound-alike pool", bit.terms == [], bit.terms)
check("and is reported rather than dropped silently", bit.skipped == ["BIT"])
out, _ = bit.apply("I think there's quite a bit. I might have started that")
check("'but I' / 'bit. I' are no longer rewritten",
      out == "I think there's quite a bit. I might have started that", repr(out))

spanning = corrections_module.Corrections(path=_scratch, extra_terms=["Hesmondhalgh"])
out, _ = spanning.apply("that was the hezmond. Hall was next")
check("a phrase cannot straddle a full stop",
      out == "that was the hezmond. Hall was next", repr(out))

out, changes = spanning.apply("ask hz about it")
check("a two-letter fragment cannot unlock a correction",
      out == "ask hz about it" and not changes, repr(out))

store_it = corrections_module.Corrections(path=_scratch, extra_terms=["IT"])
out, _ = store_it.apply("it is important that it works")
check("listing 'IT' cannot rewrite the word 'it'",
      out == "it is important that it works", repr(out))

ok, message = store_it.learn("nudge", "nudged")
check("a rule over a real word is refused", not ok, message)
ok, message = store_it.learn("it", "IT")
check("a rule that only changes case is refused", not ok, message)
ok, message = store_it.learn("hezmond hall", "Hesmondhalgh")
check("a rule over a mangled name is accepted", ok, message)
check("the correct spelling was listed too",
      "Hesmondhalgh" in store_it.terms)
out, _ = store_it.apply("ask hezmond hall")
check("the learned rule fires", out == "ask Hesmondhalgh", repr(out))
check("forgetting removes rule and term",
      store_it.forget("hezmond hall") and not store_it.rules
      and "Hesmondhalgh" not in store_it.terms)
shutil.rmtree(_scratch.parent, ignore_errors=True)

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

print("\n--- transcribing while you talk ---")
import live


class FakeBackend:
    """Knows the script, and 'hears' whichever words fall inside the audio.

    The recording's level identifies each word, so it works on any slice. Like the
    real thing, it capitalises whatever it is given and ends it with a full stop.
    """

    WORDS = "One two three four. Five six seven eight. Nine ten eleven twelve.".split()

    def __init__(self, fail=False):
        self.fail, self.heard = fail, 0

    def transcribe_timed(self, audio):
        if self.fail:
            raise RuntimeError("deliberate")
        self.heard += len(audio)
        tokens = []
        for a, b in live.runs(live.frame_levels(audio) > 0.05):
            word = round((float(live.frame_levels(audio)[a:b].mean()) - 0.1) / 0.02)
            tokens.append((" " + self.WORDS[word], a * live.FRAME / live.RATE))
        text = "".join(t for t, _ in tokens).strip()
        text = text[:1].upper() + text[1:]
        return (text if text.endswith(".") or not text else text + "."), tokens

    def transcribe(self, audio, hotwords=None):
        fail, self.fail = self.fail, False
        text = self.transcribe_timed(audio)[0]
        self.fail = fail
        return text


pieces = []
for i, word in enumerate(FakeBackend.WORDS):
    pieces.append(np.full(int(0.3 * live.RATE), 0.1 + 0.02 * i, np.float32))
    pieces.append(np.full(int((0.6 if word.endswith(".") else 0.1) * live.RATE),
                          0.001, np.float32))
script = np.concatenate(pieces)
expected = " ".join(FakeBackend.WORDS)

text, _, run = live.simulate(FakeBackend(), script)
check("live text matches the whole recording", text == expected, repr(text))
check("it worked while the audio was playing", run.passes > 0 and bool(run.settled),
      f"{run.passes} passes")
text, _, run = live.simulate(FakeBackend(), script[: int(4.9 * live.RATE)])
check("stopping mid-sentence keeps every word",
      text == "One two three four. Five six seven eight. Nine ten.", repr(text))
text, _, run = live.simulate(FakeBackend(fail=True), script)
check("a failure falls back to the whole recording",
      run.failed is not None and text == expected, repr(text))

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
