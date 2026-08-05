"""Find the thread count that actually goes fastest on this CPU.

The Core Ultra 7 165U is a hybrid part - a couple of performance cores, a pile of
slower efficiency cores. CTranslate2's automatic thread choice assumes homogeneous
cores, so spreading a matmul across E-cores can leave every thread waiting on the
slowest one. Worth measuring rather than assuming.

    python threads_sweep.py
    python threads_sweep.py --models small.en --threads 2,4,8
"""

import argparse
import time
from pathlib import Path

from faster_whisper import WhisperModel

ROOT = Path(__file__).parent
SAMPLE = ROOT / "samples" / "tts.wav"


def run(model, path):
    segments, _ = model.transcribe(
        str(path), beam_size=1, language="en", vad_filter=True,
        condition_on_previous_text=False,
    )
    return " ".join(s.text.strip() for s in segments)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="small.en,large-v3-turbo")
    ap.add_argument("--threads", default="2,4,6,8,14")
    ap.add_argument("--sample", default=str(SAMPLE))
    args = ap.parse_args()

    path = Path(args.sample)
    if not path.exists():
        raise SystemExit(f"No sample at {path}")

    import wave
    with wave.open(str(path), "rb") as w:
        secs = w.getnframes() / w.getframerate()
    print(f"Sample: {path.name} ({secs:.1f}s audio)\n")

    best = {}
    for name in args.models.split(","):
        name = name.strip()
        print(f"--- {name} " + "-" * (50 - len(name)))
        for threads in [int(t) for t in args.threads.split(",")]:
            t0 = time.perf_counter()
            model = WhisperModel(name, device="cpu", compute_type="int8",
                                 cpu_threads=threads)
            load_s = time.perf_counter() - t0

            run(model, path)  # warm up
            t0 = time.perf_counter()
            run(model, path)
            elapsed = time.perf_counter() - t0

            print(f"  threads={threads:<3} {elapsed:6.2f}s  "
                  f"({secs / elapsed:4.1f}x realtime)   load {load_s:5.1f}s")
            if name not in best or elapsed < best[name][1]:
                best[name] = (threads, elapsed, load_s)
            del model

    print("\nBest per model:")
    for name, (threads, elapsed, load_s) in best.items():
        print(f"  {name}: {threads} threads, {elapsed:.2f}s "
              f"({secs / elapsed:.1f}x realtime), warm-start load {load_s:.1f}s")


if __name__ == "__main__":
    main()
