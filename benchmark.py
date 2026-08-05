"""Time and score several Whisper models on this machine, with your own voice.

Measures the thing that actually matters for dictation: how long you wait after
releasing the hotkey, and how many words come out wrong. Model load time is
reported separately because in the real app the model stays warm in memory and
you only pay it once at login.

    python benchmark.py
    python benchmark.py --models small.en,large-v3-turbo --beams 1
    python benchmark.py --threads 8

First run downloads models to the HuggingFace cache (~4 GB for the default set).
"""

import argparse
import json
import time
import wave
from pathlib import Path

from faster_whisper import WhisperModel

from wer import word_error_rate

ROOT = Path(__file__).parent
PASSAGES = ROOT / "passages"
SAMPLES = ROOT / "samples"

# Spread of speed/accuracy trade-offs that make sense on CPU-only int8.
DEFAULT_MODELS = [
    "tiny.en",
    "small.en",
    "distil-small.en",
    "distil-large-v3",
    "large-v3-turbo",
]


def audio_duration(path):
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def transcribe(model, path, beam_size, use_vad):
    segments, _ = model.transcribe(
        str(path),
        beam_size=beam_size,
        language="en",
        vad_filter=use_vad,
        # Short dictation utterances have no useful prior context, and
        # conditioning on it is the classic cause of repetition loops.
        condition_on_previous_text=False,
    )
    return " ".join(s.text.strip() for s in segments).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default=",".join(DEFAULT_MODELS))
    ap.add_argument("--beams", default="1,5", help="beam sizes to compare")
    ap.add_argument("--runs", type=int, default=2, help="timed runs after a warmup")
    ap.add_argument("--threads", type=int, default=0, help="0 = let CTranslate2 decide")
    ap.add_argument("--no-vad", action="store_true", help="skip Silero VAD trimming")
    args = ap.parse_args()

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    beams = [int(b) for b in args.beams.split(",")]
    use_vad = not args.no_vad

    samples = sorted(SAMPLES.glob("*.wav"))
    if not samples:
        raise SystemExit("No samples found. Run: python record_sample.py")

    references = {}
    for s in samples:
        ref = PASSAGES / f"{s.stem}.txt"
        references[s.stem] = ref.read_text(encoding="utf-8").strip() if ref.exists() else None

    print(f"Samples:  {', '.join(f'{s.stem} ({audio_duration(s):.1f}s)' for s in samples)}")
    print(f"Models:   {', '.join(models)}")
    print(f"Beams:    {beams}   VAD: {'on' if use_vad else 'off'}   "
          f"Threads: {args.threads or 'auto'}\n")

    results = []
    for name in models:
        print(f"--- {name} " + "-" * (60 - len(name)))
        try:
            t0 = time.perf_counter()
            model = WhisperModel(
                name,
                device="cpu",
                compute_type="int8",
                cpu_threads=args.threads,
            )
            load_s = time.perf_counter() - t0
            print(f"  loaded in {load_s:.1f}s (one-off cost at app startup)")
        except Exception as exc:  # unknown name, download failure, OOM
            print(f"  SKIPPED - {type(exc).__name__}: {exc}")
            continue

        for sample in samples:
            secs = audio_duration(sample)
            for beam in beams:
                transcribe(model, sample, beam, use_vad)  # warm the caches
                timings, text = [], ""
                for _ in range(args.runs):
                    t0 = time.perf_counter()
                    text = transcribe(model, sample, beam, use_vad)
                    timings.append(time.perf_counter() - t0)
                best = min(timings)
                ref = references[sample.stem]
                wer = word_error_rate(ref, text) if ref else None
                results.append({
                    "model": name,
                    "load_s": round(load_s, 1),
                    "sample": sample.stem,
                    "audio_s": round(secs, 1),
                    "latency_s": round(best, 2),
                    "speed_x": round(secs / best, 1) if best else None,
                    "beam": beam,
                    "wer": round(wer, 4) if wer is not None else None,
                    "text": text,
                })
                wer_str = f"WER {wer:5.1%}" if wer is not None else "WER   n/a"
                print(f"  {sample.stem:<6} beam={beam}  {best:5.2f}s  "
                      f"({secs / best:4.1f}x realtime)  {wer_str}")

        del model  # free ~1 GB before loading the next one

    if not results:
        raise SystemExit("\nNo models ran successfully.")

    lines = [
        "# Benchmark results",
        "",
        "Latency is what you wait after releasing the hotkey (model already warm).",
        "",
        "| Model | Sample | Audio | Latency | Speed | WER | Load |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in sorted(results, key=lambda r: (r["sample"], r["latency_s"])):
        wer = f"{r['wer']:.1%}" if r["wer"] is not None else "n/a"
        lines.append(
            f"| {r['model']} (beam {r['beam']}) | {r['sample']} | {r['audio_s']}s | "
            f"{r['latency_s']}s | {r['speed_x']}x | {wer} | {r['load_s']}s |"
        )
    lines += ["", "## Transcripts", ""]
    for r in results:
        lines += [f"**{r['model']}** / {r['sample']} / beam {r['beam']}", "", f"> {r['text']}", ""]

    (ROOT / "results.md").write_text("\n".join(lines), encoding="utf-8")
    (ROOT / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print("\nWrote results.md and results.json")

    for sample in {r["sample"] for r in results}:
        rows = [r for r in results if r["sample"] == sample]
        fast = min(rows, key=lambda r: r["latency_s"])
        print(f"\n{sample}: fastest is {fast['model']} beam {fast['beam']} "
              f"at {fast['latency_s']}s")
        scored = [r for r in rows if r["wer"] is not None]
        if scored:
            acc = min(scored, key=lambda r: r["wer"])
            print(f"{sample}: most accurate is {acc['model']} beam {acc['beam']} "
                  f"at {acc['wer']:.1%} WER ({acc['latency_s']}s)")


if __name__ == "__main__":
    main()
