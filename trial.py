r"""Which model, and how long will I wait? Measured on this PC, with your voice.

    python record_sample.py     # first: read the two passages aloud
    python trial.py

Compares, on every recording in samples/ that has a matching passage:

  parakeet, whole   how JustSquawk used to work
  parakeet, live    transcribing while you talk, as it works now
  nano              Cohere Transcribe 2 Nano (~490 MB download on first run)

"Wait" is from finishing speaking to having the text. The live row plays each
recording in at talking speed, so it takes as long as the recording does.
Transcripts are printed because the error rate ignores punctuation.
"""

import argparse
import sys
import time
import wave
from pathlib import Path

import numpy as np

import backends
import live
import wer

ROOT = Path(__file__).parent


def load(path):
    with wave.open(str(path), "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
            return None
        data = w.readframes(w.getnframes())
    return np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0


def whole(backend, audio):
    began = time.perf_counter()
    text = backend.transcribe(audio)
    return text, time.perf_counter() - began


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-nano", action="store_true", help="skip the Nano download")
    args = ap.parse_args()

    clips = []
    for path in sorted((ROOT / "samples").glob("*.wav")):
        passage = ROOT / "passages" / f"{path.stem}.txt"
        audio = load(path) if passage.exists() and path.stem != "tts" else None
        if audio is not None:
            clips.append((path.stem, audio, passage.read_text(encoding="utf-8")))
    if not clips:
        sys.exit("No recordings to test. Run record_sample.py first.")

    kinds = ["parakeet"] if args.no_nano else ["parakeet", "nano"]
    results = []
    for kind in kinds:
        print(f"Loading {kind}...")
        backend, error = backends.build({"backend": kind})
        if error:
            print(f"  could not load: {error}")
            continue
        backend.warm()
        for name, audio, passage in clips:
            print(f"  {name} ({len(audio) / live.RATE:.0f}s)...")
            text, wait = whole(backend, audio)
            label = kind if kind == "nano" else f"{kind}, whole"
            results.append((name, label, wait, text, passage))
            if backend.transcribe_timed:
                text, wait, run = live.simulate(backend, audio)
                note = " (FAILED, fell back)" if run.failed else ""
                results.append((name, f"{kind}, live{note}", wait, text, passage))
        del backend

    for name, audio, _ in clips:
        print(f"\n=== {name}: {len(audio) / live.RATE:.0f}s of speech ===")
        rows = [r for r in results if r[0] == name]
        for _, label, wait, text, passage in rows:
            print(f"  {label:<20} wait {wait:5.2f}s   "
                  f"word errors {wer.word_error_rate(passage, text):6.1%}")
        for _, label, _, text, _ in rows:
            print(f"\n  [{label}]\n  {text}")


if __name__ == "__main__":
    main()
