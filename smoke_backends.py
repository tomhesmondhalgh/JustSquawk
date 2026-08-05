r"""Check Parakeet and Moonshine load and produce text before wiring them in.

Downloads models on first run (Parakeet int8 ~600 MB, Moonshine base ~200 MB).
"""

import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).parent
SAMPLE = ROOT / "samples" / "tts.wav"


def read_audio(path):
    with wave.open(str(path), "rb") as w:
        frames = w.readframes(w.getnframes())
        rate = w.getframerate()
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if rate != 16000:  # nearest-sample, adequate for a smoke test
        idx = (np.arange(int(len(audio) * 16000 / rate)) * rate / 16000).astype(int)
        audio = audio[np.clip(idx, 0, len(audio) - 1)]
    return audio


audio = read_audio(SAMPLE)
print(f"Sample: {len(audio) / 16000:.1f}s of audio\n")

print("=== Parakeet TDT 0.6b v2 (onnx-asr, int8) ===")
try:
    import onnx_asr
    t0 = time.perf_counter()
    model = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v2", quantization="int8")
    print(f"  loaded in {time.perf_counter() - t0:.1f}s")
    for attempt in range(2):
        t0 = time.perf_counter()
        text = model.recognize(audio, sample_rate=16000)
        elapsed = time.perf_counter() - t0
        print(f"  run {attempt + 1}: {elapsed:.2f}s "
              f"({len(audio) / 16000 / elapsed:.1f}x realtime)")
    print(f"  -> {text!r}")
except Exception as exc:
    print(f"  FAILED {type(exc).__name__}: {exc}")

print("\n=== Moonshine base (onnx) ===")
try:
    import moonshine_onnx
    print("  api:", [n for n in dir(moonshine_onnx) if not n.startswith("_")])
    t0 = time.perf_counter()
    model = moonshine_onnx.MoonshineOnnxModel(model_name="moonshine/base")
    tokenizer = moonshine_onnx.load_tokenizer()
    print(f"  loaded in {time.perf_counter() - t0:.1f}s")
    for attempt in range(2):
        t0 = time.perf_counter()
        tokens = model.generate(audio[np.newaxis, :].astype(np.float32))
        text = tokenizer.decode_batch(tokens)[0]
        elapsed = time.perf_counter() - t0
        print(f"  run {attempt + 1}: {elapsed:.2f}s "
              f"({len(audio) / 16000 / elapsed:.1f}x realtime)")
    print(f"  -> {text!r}")
except Exception as exc:
    import traceback
    print(f"  FAILED {type(exc).__name__}: {exc}")
    traceback.print_exc()
