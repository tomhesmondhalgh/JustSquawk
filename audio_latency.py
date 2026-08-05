r"""Find a microphone configuration that doesn't clip the start of your speech.

flow.py opens the mic when you press the key. If the host API buffers before
delivering its first callback, the opening moments of your speech are simply
never captured - you press, say "Can you", and the transcript starts at "you".

Holds each configuration open for a fixed wall-clock window and reports how much
audio actually arrived. Anything materially short of the window is lost speech.
"""

import time

import numpy as np
import sounddevice as sd

RATE = 16000
WINDOW = 2.0


def find_device(want_hostapi=None, want_name=None):
    """Locate an input device, optionally on a specific host API."""
    for index, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] < 1:
            continue
        api = sd.query_hostapis(dev["hostapi"])["name"]
        if want_hostapi and want_hostapi.lower() not in api.lower():
            continue
        if want_name and want_name.lower() not in dev["name"].lower():
            continue
        return index, dev["name"], api
    return None, None, None


def measure(label, device, extra_kwargs=None, reuse=None):
    chunks = []

    def callback(indata, frames, time_info, status):
        chunks.append(indata.copy())

    kwargs = dict(samplerate=RATE, channels=1, dtype="int16",
                  device=device, callback=callback)
    kwargs.update(extra_kwargs or {})

    try:
        stream = reuse if reuse is not None else sd.InputStream(**kwargs)
        if reuse is not None:
            stream.callback  # reused streams keep their original callback
        stream.start()
        time.sleep(WINDOW)
        stream.stop()
        if reuse is None:
            stream.close()
    except Exception as exc:
        print(f"  {label:<44} FAILED: {type(exc).__name__}: {exc}")
        return None

    captured = sum(len(c) for c in chunks) / RATE
    lost_ms = (WINDOW - captured) * 1000
    verdict = "good" if lost_ms < 60 else ("marginal" if lost_ms < 150 else "CLIPS")
    print(f"  {label:<44} captured {captured:.2f}s of {WINDOW:.1f}s"
          f"   lost {lost_ms:4.0f} ms   {verdict}")
    return lost_ms


def main():
    default_index = sd.default.device[0]
    default = sd.query_devices(default_index)
    print(f"Default input: {default['name']} "
          f"via {sd.query_hostapis(default['hostapi'])['name']}\n")

    print("Each row holds the mic open for exactly 2.0s:\n")

    measure("default device, default settings", None)
    measure("default device, latency='low'", None, {"latency": "low"})
    measure("default device, blocksize=256", None, {"blocksize": 256})

    for api in ("Windows WASAPI", "Windows DirectSound"):
        index, name, actual = find_device(want_hostapi=api,
                                         want_name=default["name"].split("(")[0].strip())
        if index is None:
            index, name, actual = find_device(want_hostapi=api)
        if index is None:
            print(f"  {api:<44} no input device found")
            continue
        measure(f"{api} (device {index})", index)
        measure(f"{api} + latency='low' (device {index})", index, {"latency": "low"})

    print("\nReusing a single stream, started and stopped per utterance:")
    chunks = []
    stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16",
                            callback=lambda i, f, t, s: chunks.append(i.copy()))
    for attempt in range(1, 4):
        chunks.clear()
        stream.start()
        time.sleep(WINDOW)
        stream.stop()
        captured = sum(len(c) for c in chunks) / RATE
        print(f"  attempt {attempt}: captured {captured:.2f}s   "
              f"lost {(WINDOW - captured) * 1000:4.0f} ms")
    stream.close()

    print("\nA reused stream keeps the device open for the app's lifetime, so")
    print("Windows shows the mic-in-use indicator permanently. That is the")
    print("trade-off against losing the first word.")


if __name__ == "__main__":
    main()
