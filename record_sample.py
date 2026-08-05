"""Record voice samples for benchmarking, reading the fixed passages in passages/.

Reading a known passage means benchmark.py can score word error rate against it,
so model choice is based on measured accuracy rather than impressions.

    python record_sample.py            # record both passages
    python record_sample.py --list     # show input devices
    python record_sample.py --device 3 # use a specific input device
"""

import argparse
import sys
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd

ROOT = Path(__file__).parent
PASSAGES = ROOT / "passages"
SAMPLES = ROOT / "samples"
RATE = 16000  # what Whisper expects; resampling later would only lose fidelity


def list_devices():
    print(sd.query_devices())
    print(f"\nDefault input: {sd.query_devices(kind='input')['name']}")


def record_one(name, text, device):
    print("\n" + "=" * 70)
    print(f"PASSAGE: {name}")
    print("=" * 70)
    print(f"\n{text}\n")
    print("Read it at your normal dictation pace - don't over-enunciate,")
    print("we want to measure how the models cope with how you actually talk.")
    input("Press Enter to START recording... ")

    chunks = []

    def callback(indata, frames, time_info, status):
        if status:
            print(status, file=sys.stderr)
        chunks.append(indata.copy())

    stream = sd.InputStream(
        samplerate=RATE, channels=1, dtype="int16", device=device, callback=callback
    )
    with stream:
        print(">>> RECORDING - press Enter when you've finished reading.")
        input()

    audio = np.concatenate(chunks) if chunks else np.zeros((0, 1), dtype="int16")
    duration = len(audio) / RATE

    SAMPLES.mkdir(exist_ok=True)
    out = SAMPLES / f"{name}.wav"
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(audio.tobytes())

    peak = int(np.abs(audio).max()) if len(audio) else 0
    print(f"Saved {out.name} - {duration:.1f}s, peak level {peak / 32768:.0%}")
    if peak < 3000:
        print("  WARNING: that's very quiet. Check the right mic is selected.")
    elif peak > 32000:
        print("  WARNING: clipping. Move back from the mic or lower input gain.")
    return duration


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="list input devices and exit")
    ap.add_argument("--device", type=int, default=None, help="input device index")
    ap.add_argument("--only", help="record just one passage, e.g. short")
    args = ap.parse_args()

    if args.list:
        list_devices()
        return

    names = [args.only] if args.only else ["short", "long"]
    for name in names:
        path = PASSAGES / f"{name}.txt"
        if not path.exists():
            sys.exit(f"No passage file at {path}")
        record_one(name, path.read_text(encoding="utf-8").strip(), args.device)

    print("\nAll samples recorded. Next: python benchmark.py")


if __name__ == "__main__":
    main()
