r"""Interchangeable speech-recognition backends behind one interface.

All three take float32 mono audio at 16 kHz in the range -1..1 and return text.
They have genuinely different shapes, which is why the app can bind several to
different keys at once rather than picking a winner up front:

  faster-whisper  Pads every clip to a 30-second window, so latency is nearly
                  flat regardless of length - expensive on a short phrase,
                  efficient on a long one. Supports hotword biasing.

  parakeet        NVIDIA Parakeet TDT via onnxruntime. Cost is proportional to
                  audio length. Emits punctuation and capitalisation itself.

  moonshine       Built specifically for short on-device dictation, with no
                  padding to a fixed window. Quickest on brief utterances.

Only faster-whisper accepts hotwords; the others ignore the vocabulary list, so
for them the `replacements` rules in config do all the correcting.
"""

import time

import numpy as np

# A little silence to force lazy graph setup and let the ONNX sessions allocate.
# Parakeet's first real call was 3x slower than its second without this.
WARMUP_SECONDS = 1.0


class Backend:
    """Common interface. label is what appears in the overlay and the log."""

    name = "base"

    def __init__(self, label=None):
        self.label = label or self.name

    def transcribe(self, audio, hotwords=None):
        raise NotImplementedError

    # Backends that can say when each word was spoken define
    # transcribe_timed(audio) -> (text, [(token, seconds)]), which is what
    # live.py needs to work while you are still talking.
    transcribe_timed = None

    def warm(self):
        try:
            self.transcribe(np.zeros(int(WARMUP_SECONDS * 16000), dtype=np.float32))
        except Exception as exc:
            print(f"  ! {self.label} warmup failed: {type(exc).__name__}: {exc}")


class FasterWhisperBackend(Backend):
    name = "faster-whisper"

    def __init__(self, model="small.en", cpu_threads=8, compute_type="int8",
                 beam_size=5, vad=True, label=None):
        super().__init__(label)
        from faster_whisper import WhisperModel
        self.beam_size = beam_size
        self.vad = vad
        self.model = WhisperModel(model, device="cpu", compute_type=compute_type,
                                  cpu_threads=cpu_threads)

    def transcribe(self, audio, hotwords=None):
        segments, _ = self.model.transcribe(
            audio,
            language="en",
            beam_size=self.beam_size,
            vad_filter=self.vad,
            condition_on_previous_text=False,
            hotwords=hotwords or None,
        )
        return " ".join(s.text.strip() for s in segments).strip()


class ParakeetBackend(Backend):
    name = "parakeet"

    def __init__(self, model="nemo-parakeet-tdt-0.6b-v2", quantization="int8",
                 label=None):
        super().__init__(label)
        import onnx_asr
        self.model = onnx_asr.load_model(model, quantization=quantization)

    def transcribe(self, audio, hotwords=None):
        # hotwords ignored: the TDT decoder has no prompt to bias.
        return self.model.recognize(audio, sample_rate=16000).strip()

    def transcribe_timed(self, audio):
        result = self.model.with_timestamps().recognize(audio, sample_rate=16000)
        return result.text.strip(), list(zip(result.tokens or [],
                                             result.timestamps or []))


class NanoBackend(Backend):
    """Cohere Transcribe 2 Nano. On trial: trial.py compares it with Parakeet.

    It has word timings too, but whole recordings only until it has earned a key.
    """

    name = "nano"

    def __init__(self, model="istupakov/cohere-transcribe-2.0-nano-onnx",
                 quantization="int8", label=None):
        super().__init__(label)
        import onnx_asr
        self.model = onnx_asr.load_model(model, quantization=quantization)

    def transcribe(self, audio, hotwords=None):
        return self.model.recognize(audio, sample_rate=16000, language="en").strip()


class MoonshineBackend(Backend):
    name = "moonshine"

    def __init__(self, model="moonshine/base", label=None):
        super().__init__(label)
        import moonshine_onnx
        self.model = moonshine_onnx.MoonshineOnnxModel(model_name=model)
        self.tokenizer = moonshine_onnx.load_tokenizer()

    def transcribe(self, audio, hotwords=None):
        audio = np.ascontiguousarray(audio[np.newaxis, :], dtype=np.float32)
        tokens = self.model.generate(audio)
        return self.tokenizer.decode_batch(tokens)[0].strip()


REGISTRY = {
    "faster-whisper": FasterWhisperBackend,
    "whisper": FasterWhisperBackend,
    "parakeet": ParakeetBackend,
    "nano": NanoBackend,
    "moonshine": MoonshineBackend,
}

# Arguments each backend accepts from a profile, so an unrelated config key
# doesn't become a TypeError at startup.
ACCEPTS = {
    FasterWhisperBackend: {"model", "cpu_threads", "compute_type", "beam_size",
                           "vad", "label"},
    ParakeetBackend: {"model", "quantization", "label"},
    NanoBackend: {"model", "quantization", "label"},
    MoonshineBackend: {"model", "label"},
}


def build(profile, defaults=None):
    """Construct one backend from a profile dict. Returns (backend, error)."""
    settings = dict(defaults or {})
    settings.update(profile)
    kind = settings.get("backend", "faster-whisper")
    cls = REGISTRY.get(kind)
    if cls is None:
        return None, f"unknown backend {kind!r}; choose from {', '.join(sorted(REGISTRY))}"

    kwargs = {k: v for k, v in settings.items() if k in ACCEPTS[cls]}
    try:
        t0 = time.perf_counter()
        backend = cls(**kwargs)
        backend.load_seconds = time.perf_counter() - t0
        return backend, None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"
