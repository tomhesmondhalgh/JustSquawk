r"""Soft start and stop tones, generated rather than shipped as files.

winsound.Beep is harsh for three separate reasons: it is a square wave, it plays
at full volume, and it starts and stops instantly, which produces an audible
click at each edge. This module fixes all three - sine waves, a low default
volume, and a raised-cosine attack and release so the tone fades rather than
snaps.

The audio is generated rather than shipped, then written to two small WAVs in
the system temp directory. That indirection is forced: winsound refuses
SND_MEMORY together with SND_ASYNC, and playing from memory synchronously costs
over a second of overhead on this machine - long enough that the "you can speak
now" cue would arrive after you had started speaking. Playing an async file
returns in under 30 ms.

No dependency beyond the standard library.

Run this file directly to hear each option.
"""

import atexit
import io
import math
import os
import tempfile
import wave

RATE = 44100

# A perfect fifth, rising to start and falling to stop, low enough not to be
# piercing. Distinguishable without having to think about it.
LOW_HZ = 440.0    # A4
HIGH_HZ = 659.25  # E5

NOTE_MS = 55
GAP_MS = 8
ATTACK_MS = 10
RELEASE_MS = 38


def _note(freq, ms, volume):
    """One sine note with a smooth attack and release."""
    total = int(RATE * ms / 1000)
    attack = max(1, int(RATE * ATTACK_MS / 1000))
    release = max(1, int(RATE * RELEASE_MS / 1000))
    samples = []
    for i in range(total):
        if i < attack:
            env = 0.5 - 0.5 * math.cos(math.pi * i / attack)
        elif i > total - release:
            env = 0.5 - 0.5 * math.cos(math.pi * (total - i) / release)
        else:
            env = 1.0
        value = math.sin(2 * math.pi * freq * i / RATE) * env * volume
        samples.append(int(max(-1.0, min(1.0, value)) * 32767))
    return samples


def _silence(ms):
    return [0] * int(RATE * ms / 1000)


def _wav_bytes(samples):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(b"".join(
            int(s).to_bytes(2, "little", signed=True) for s in samples
        ))
    return buffer.getvalue()


def _build(volume):
    rising = _note(LOW_HZ, NOTE_MS, volume) + _silence(GAP_MS) + \
        _note(HIGH_HZ, NOTE_MS, volume)
    falling = _note(HIGH_HZ, NOTE_MS, volume) + _silence(GAP_MS) + \
        _note(LOW_HZ, NOTE_MS, volume)
    return {"start": _wav_bytes(rising), "stop": _wav_bytes(falling)}


_cache = {}
_files = {}
_warned = False


def _clips(volume):
    key = round(volume, 3)
    if key not in _cache:
        _cache[key] = _build(key)
    return _cache[key]


def _paths(volume):
    """Write the clips to temp files once, since async playback needs a file."""
    key = round(volume, 3)
    if key not in _files:
        folder = os.path.join(tempfile.gettempdir(), "justsquawk")
        os.makedirs(folder, exist_ok=True)
        written = {}
        for name, data in _clips(key).items():
            path = os.path.join(folder, f"{name}_{int(key * 100):03d}.wav")
            with open(path, "wb") as handle:
                handle.write(data)
            written[name] = path
        _files[key] = written
    return _files[key]


@atexit.register
def _cleanup():
    for written in _files.values():
        for path in written.values():
            try:
                os.remove(path)
            except OSError:
                pass


def play(which, style="soft", volume=0.25):
    """Play the start or stop cue. Never raises, returns promptly.

    style: soft   generated sine pair (default)
           beep   the old winsound.Beep square wave
           system unobtrusive Windows system sounds
           off    silence
    """
    global _warned
    if style == "off":
        return
    try:
        import winsound
    except ImportError:
        return

    try:
        if style == "beep":
            winsound.Beep(880 if which == "start" else 660, 40)
        elif style == "system":
            winsound.MessageBeep(
                winsound.MB_OK if which == "start" else winsound.MB_ICONASTERISK
            )
        else:
            winsound.PlaySound(
                _paths(volume)[which],
                winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
            )
    except Exception as exc:
        # Say so once. Silently swallowing this is how a broken cue went
        # unnoticed the first time.
        if not _warned:
            _warned = True
            print(f"  ! sound failed ({type(exc).__name__}: {exc}) - "
                  f'set "sound": "off" in config.json to stop trying')


if __name__ == "__main__":
    import time

    for style in ("soft", "system", "beep"):
        print(f"{style}: start ... stop")
        play("start", style)
        time.sleep(0.9)
        play("stop", style)
        time.sleep(1.2)

    print("\nsoft at different volumes")
    for volume in (0.12, 0.25, 0.5):
        print(f"  volume {volume}")
        play("start", "soft", volume)
        time.sleep(0.7)
        play("stop", "soft", volume)
        time.sleep(1.0)
