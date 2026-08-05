r"""Does latency grow with utterance length, or stay flat?

This decides which backend suits which kind of dictation. Whisper pads every clip
to a 30-second window, so a 5-second phrase costs nearly the same as a 25-second
one - flat, but expensive at the short end. Parakeet and Moonshine process only
the audio you gave them, so they are far quicker on short utterances but their
cost rises with length. Somewhere there is a crossover, and it determines whether
one backend wins outright or each has a job.

Latency figures here are trustworthy; accuracy figures are not, because the input
is synthetic speech.
"""

import argparse
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parent
DURATIONS = [3, 6, 10, 15, 20, 30]

# Latency measurements are worthless if anything else is competing for the CPU.
# On this 15W chip a concurrent compile was enough to double every reading.
CONTENTION_WARNING = (
    "Run nothing else while this measures - on a 15W CPU even a background\n"
    "compile doubles the numbers, and it does so for every backend at once,\n"
    "which is easy to mistake for a property of the models."
)


def read_audio(path):
    with wave.open(str(path), "rb") as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        rate = w.getframerate()
    audio = audio.astype(np.float32) / 32768.0
    if rate != 16000:
        idx = (np.arange(int(len(audio) * 16000 / rate)) * rate / 16000).astype(int)
        audio = audio[np.clip(idx, 0, len(audio) - 1)]
    return audio


def load_backends():
    backends = {}

    try:
        from faster_whisper import WhisperModel
        whisper_model = WhisperModel("small.en", device="cpu", compute_type="int8",
                                     cpu_threads=8)

        # Bound as a default argument: a bare closure over whisper_model would be
        # rebound by later blocks in this function.
        def whisper(audio, m=whisper_model):
            segments, _ = m.transcribe(audio, language="en", beam_size=5,
                                       vad_filter=True,
                                       condition_on_previous_text=False)
            return " ".join(s.text.strip() for s in segments)

        backends["whisper small.en"] = whisper
    except Exception as exc:
        print(f"whisper unavailable: {exc}")

    try:
        import onnx_asr
        parakeet = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v2", quantization="int8")
        backends["parakeet tdt int8"] = lambda a: parakeet.recognize(a, sample_rate=16000)
    except Exception as exc:
        print(f"parakeet unavailable: {exc}")

    try:
        import moonshine_onnx
        moonshine_model = moonshine_onnx.MoonshineOnnxModel(model_name="moonshine/base")
        moonshine_tokenizer = moonshine_onnx.load_tokenizer()

        def moonshine(audio, m=moonshine_model, tok=moonshine_tokenizer):
            tokens = m.generate(audio[np.newaxis, :].astype(np.float32))
            return tok.decode_batch(tokens)[0]

        backends["moonshine base"] = moonshine
    except Exception as exc:
        print(f"moonshine unavailable: {exc}")

    return backends


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--durations", default=",".join(str(d) for d in DURATIONS))
    ap.add_argument("--runs", type=int, default=2)
    args = ap.parse_args()
    durations = [int(d) for d in args.durations.split(",")]

    source = ROOT / "samples" / "tts_long.wav"
    if not source.exists():
        raise SystemExit("Need samples/tts_long.wav")
    full = read_audio(source)
    print(f"Source audio: {len(full) / 16000:.1f}s")
    print(CONTENTION_WARNING + "\n")

    backends = load_backends()
    print()

    header = "  seconds  " + "".join(f"{name:>22}" for name in backends)
    print(header)
    print("  " + "-" * (len(header) - 2))

    results = {name: [] for name in backends}
    for seconds in durations:
        clip = full[: seconds * 16000]
        if len(clip) < seconds * 16000 * 0.9:
            continue
        row = f"  {seconds:>7}  "
        for name, fn in backends.items():
            fn(clip)  # warm the ONNX session / caches
            best = min(_time(fn, clip) for _ in range(args.runs))
            results[name].append((seconds, best))
            row += f"{best:>13.2f}s {seconds / best:>6.1f}x"
        print(row)

    print("\nHow latency scales from the shortest to the longest clip:")
    for name, points in results.items():
        if len(points) < 2:
            continue
        (s0, t0), (s1, t1) = points[0], points[-1]
        growth = t1 / t0 if t0 else float("inf")
        length_growth = s1 / s0
        verdict = ("nearly flat - fixed window cost dominates" if growth < 1.6
                   else "grows with length")
        print(f"  {name:<22} {s0}s->{s1}s ({length_growth:.0f}x audio) "
              f"= {growth:.1f}x latency   {verdict}")


def _time(fn, clip):
    t0 = time.perf_counter()
    fn(clip)
    return time.perf_counter() - t0


if __name__ == "__main__":
    main()
