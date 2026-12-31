r"""JustSquawk - hold a key, talk, get text pasted where your cursor is.

Runs entirely offline. Several recognition backends can be bound to different
keys at once, all loaded and warm in one process, so you can compare them on
real work rather than on benchmarks.

    .\.venv\Scripts\python.exe flow.py

Ctrl+C in the console to quit. Settings live in config.json.

Thread layout: tkinter must own the main thread, so main() hands it over to the
overlay and the whole dictation loop runs on a worker. Nothing but the overlay
touches Tk.
"""

import argparse
import json
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
import sounddevice as sd

import backends as backends_module
import cleanup
import config_sync
import corrections as corrections_module
import live as live_module
import paths
import sounds
import updates
import win_input
from overlay import NullOverlay, Overlay
from tray import NullTray, Tray

ROOT = paths.DATA
RATE = 16000
POLL_SECONDS = 0.015
LOG_PATH = ROOT / "dictation_log.jsonl"
CONSOLE_LOG = ROOT / "flow.log"


class AppState:
    """Shared between the dictation worker, the overlay and the tray."""

    def __init__(self):
        self.shutdown = threading.Event()
        self.paused = threading.Event()
        self.status = "Starting"
        self.recorder = None  # set once the dictation loop has built one
        self.corrections = None  # the learned-corrections store, once loaded
        # When something last happened, so an automatic update can wait for a
        # genuine lull rather than restarting between two sentences.
        self.last_activity = time.monotonic()
        self._on_shutdown = []

    def on_shutdown(self, callback):
        self._on_shutdown.append(callback)

    def request_shutdown(self):
        self.shutdown.set()
        for callback in self._on_shutdown:
            try:
                callback()
            except Exception:
                pass


class Tee:
    """Write to the console when there is one, and always to flow.log.

    Under pythonw.exe there is no console to read, so without a file the app
    would run completely silently - including its error messages.
    """

    def __init__(self, stream, path):
        self.stream = stream
        try:
            self.file = open(path, "a", encoding="utf-8", buffering=1)
        except OSError:
            self.file = None

    def write(self, text):
        if self.file is not None:
            try:
                self.file.write(text)
            except (OSError, ValueError):
                pass
        if self.stream is not None:
            try:
                self.stream.write(text)
            except (OSError, ValueError):
                pass  # detached console; the file copy is what matters
        return len(text)

    def flush(self):
        for target in (self.file, self.stream):
            if target is not None:
                try:
                    target.flush()
                except (OSError, ValueError):
                    pass

    def isatty(self):
        return bool(self.stream and getattr(self.stream, "isatty", lambda: False)())


def load_config(path):
    # utf-8-sig, not utf-8: Notepad and PowerShell both write a BOM by default,
    # and plain utf-8 turns an edited config into an opaque JSON parse error.
    config = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return {k: v for k, v in config.items() if not k.startswith("_comment")}


def cue(which, config):
    """Play the start or stop tone. Runs on a thread so it never delays recording.

    "beep": false in older configs still means silence.
    """
    style = config.get("sound", "soft" if config.get("beep", True) else "off")
    if style == "off":
        return
    volume = config.get("sound_volume", 0.25)
    threading.Thread(
        target=sounds.play, args=(which, style, volume), daemon=True
    ).start()


class Recorder:
    """Captures the microphone while the key is held.

    Two modes, because the honest trade-off here is privacy against a clipped
    first word, and that is the user's call rather than ours. Measured on this
    machine with audio_latency.py:

      on_demand  Open the mic on key-down, close it on key-up. Windows' mic-in-use
                 indicator is then truthful about exactly when we are listening.
                 Costs ~130 ms at the start of each utterance, because the host
                 API buffers before delivering its first callback. Waiting for the
                 beep covers it in practice.

      warm       Open one stream at startup and merely start/stop it per utterance.
                 Drops the loss to ~24 ms, but the device stays open for the life
                 of the process, so the mic indicator is permanently lit.
    """

    def __init__(self, device, max_seconds, level_sink=None,
                 mode="on_demand", tail_ms=120):
        self.device = device
        self.max_frames = int(max_seconds * RATE)
        self.level_sink = level_sink
        self.mode = mode
        self.tail = tail_ms / 1000.0
        self.chunks = []
        self.stream = None
        self.overflowed = False

    def _callback(self, indata, frames, time_info, status):
        if status:
            self.overflowed = True
        self.chunks.append(indata.copy())
        if self.level_sink is not None:
            samples = indata.astype(np.float32) / 32768.0
            self.level_sink(float(np.sqrt(np.mean(samples * samples))))

    def _open(self):
        if self.stream is None:
            self.stream = sd.InputStream(
                samplerate=RATE, channels=1, dtype="int16",
                device=self.device, callback=self._callback,
            )
        return self.stream

    def set_device(self, device):
        """Switch microphone, keeping the old one if the new one won't open.

        Not every host API accepts 16 kHz mono - WASAPI rejects it on some
        microphones - so the device is proved before it is adopted.
        """
        sd.check_input_settings(device=device, channels=1, samplerate=RATE)
        previous = self.device
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        self.device = device
        try:
            self.prime()
        except Exception:
            self.device = previous
            raise

    def prime(self):
        """In warm mode the very first start still pays the full buffering cost,
        so spend it at startup rather than on the user's first sentence."""
        if self.mode != "warm":
            return
        stream = self._open()
        stream.start()
        time.sleep(0.2)
        stream.stop()
        self.chunks.clear()

    def start(self):
        self.chunks, self.overflowed = [], False
        self._open().start()

    def so_far(self):
        """Everything heard so far, as float audio, while still recording."""
        chunks = self.chunks[:]  # the callback appends from another thread
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        audio = np.concatenate(chunks)[: self.max_frames]
        return audio.astype(np.float32).flatten() / 32768.0

    def stop(self):
        if self.stream is not None:
            # Let buffers already in flight arrive, or we clip the last word too.
            time.sleep(self.tail)
            self.stream.stop()
            if self.mode != "warm":
                self.stream.close()
                self.stream = None
        if not self.chunks:
            return np.zeros((0, 1), dtype="int16")
        return np.concatenate(self.chunks)[: self.max_frames]


class Binding:
    """One hotkey, one backend, one trigger style.

    mode is "hold" (record while held, the default) or "toggle" (tap to start,
    tap again to stop), for dictation long enough that holding a key gets tiring.
    """

    def __init__(self, vks, hotkey, backend, mode="hold"):
        self.vks = vks
        self.hotkey = hotkey
        self.backend = backend
        self.mode = mode
        self.was_down = False

    @property
    def display(self):
        pretty = " + ".join(p.replace("_", " ").upper()
                            for p in self.hotkey.replace("-", "_").split("+"))
        return pretty if self.mode == "hold" else f"{pretty} (tap)"

    def down(self):
        return win_input.are_keys_down(self.vks)

    def pressed(self):
        """True on the transition from up to down, so a held key fires once."""
        now = self.down()
        edge = now and not self.was_down
        self.was_down = now
        return edge


def flag_correction(config, overlay, store, state):
    """Learn from a mistake the user has just selected on screen.

    The gesture is: select the wrong words, press the key. Windows will not let
    us add an item to another application's right-click menu, so a hotkey is as
    close as the idea gets.

    Returns a short line for the overlay.
    """
    # Where the corrected text would go back. Captured before the prompt opens,
    # because the prompt takes focus and deliver() checks it has not moved.
    target = win_input.foreground_window()
    heard = win_input.read_selection()
    if not heard:
        return "Select the wrong words first"
    heard = " ".join(heard.split())
    if len(heard) > 120:
        return "Select just the mistake"

    answer = overlay.ask("What should it have said?", heard, initial=heard)
    if answer is None:
        return None  # cancelled: say nothing
    answer = " ".join(answer.split())

    ok, message = store.learn(heard, answer)
    print(f"  flag: {message}")
    if not ok:
        return "Not learned - see log"

    # Having been told the right answer, put it where the wrong one was. The
    # focus guard applies as usual, so if the prompt left focus somewhere else
    # the text lands on the clipboard instead of in the wrong window.
    if config.get("flag_replaces_text", True):
        outcome = deliver(answer, config, target)
        if outcome == "clipboard":
            return "Learned · on clipboard"
    state.last_activity = time.monotonic()
    return f"Learned · {answer[:24]}"


def resolve_profiles(config):
    """Turn config into [Binding], loading each backend.

    A single-backend config with a top-level "hotkey" still works - it becomes a
    one-entry profile list.
    """
    profiles = config.get("profiles")
    if not profiles:
        profiles = [{
            "hotkey": config.get("hotkey", "right_ctrl"),
            "backend": config.get("backend", "faster-whisper"),
        }]

    defaults = {k: config[k] for k in
                ("model", "cpu_threads", "compute_type", "beam_size", "vad")
                if k in config}

    bound = []
    # Two bindings on the same model - a hold key and a toggle key, say - should
    # share one loaded instance rather than paying for it twice in memory.
    loaded = {}

    for profile in profiles:
        hotkey = profile.get("hotkey")
        if not hotkey:
            print(f"  ! profile with no hotkey, skipping: {profile}")
            continue
        try:
            vks = win_input.resolve_hotkey(hotkey)
        except ValueError as exc:
            print(f"  ! {exc}")
            continue

        mode = profile.get("mode", "hold")
        if mode not in ("hold", "toggle"):
            print(f"  ! {hotkey}: unknown mode {mode!r}, using hold")
            mode = "hold"

        settings = dict(defaults)
        settings.update({k: v for k, v in profile.items()
                         if k not in ("hotkey", "mode")})
        key = json.dumps(settings, sort_keys=True, default=str)

        if key in loaded:
            backend = loaded[key]
            binding = Binding(vks, hotkey, backend, mode)
            print(f"  {binding.display:<24} -> {backend.label}  (shared)")
        else:
            backend, error = backends_module.build(profile, defaults)
            if backend is None:
                print(f"  ! {hotkey}: could not load {profile.get('backend')} - {error}")
                continue
            loaded[key] = backend
            binding = Binding(vks, hotkey, backend, mode)
            print(f"  {binding.display:<24} -> {backend.label}"
                  f"  (loaded in {backend.load_seconds:.1f}s)")
            backend.warm()
        bound.append(binding)
    return bound


def deliver(text, config, target=None):
    """Clipboard-and-paste, because synthesising each character is slow and
    breaks in apps that autocomplete or reformat as you type.

    target is the window that had focus when recording started. Transcription
    takes a second or more, which is long enough to alt-tab away, and pasting
    into whatever happens to be in front by then is worse than not pasting.

    Returns "pasted", "clipboard" (text is on the clipboard but not pasted), or
    "failed".
    """
    if not config.get("paste", True):
        print("  (paste disabled) " + text)
        return "clipboard"

    # Every format, not just text: dictating used to destroy a copied image.
    previous = win_input.snapshot_clipboard()
    if not win_input.set_clipboard_text(text):
        print("  ! could not write to clipboard - another app is holding it")
        return "failed"

    def restore_later():
        if not previous:
            return
        delay = config.get("restore_clipboard_after", 0.4)

        def restore():
            # The target app reads the clipboard asynchronously on WM_PASTE, so
            # restoring too eagerly would paste the old contents instead.
            time.sleep(delay)
            win_input.restore_clipboard(previous)

        threading.Thread(target=restore, daemon=True).start()

    if config.get("guard_focus", True) and target:
        current = win_input.foreground_window()
        if current and current != target:
            was = win_input.window_title(target) or "the original window"
            now = win_input.window_title(current) or "another window"
            print(f"  focus moved from {was!r} to {now!r} - not pasting.")
            print("  the text is on your clipboard; press Ctrl+V where you want it.")
            return "clipboard"  # deliberately leave it on the clipboard

    time.sleep(0.03)  # give the clipboard a moment to settle before pasting
    if not win_input.send_paste():
        print("  ! SendInput failed - is a window running as administrator focused?")
        return "failed"

    restore_later()
    return "pasted"


def write_log(mode, record):
    """Append one utterance to dictation_log.jsonl for later comparison."""
    if mode == "off":
        return
    if mode == "metrics":
        record = {k: v for k, v in record.items() if k != "text"}
    try:
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"  ! could not write log: {exc}")


def model_downloaded():
    """Has Parakeet been fetched before? Only decides what the overlay says."""
    from huggingface_hub.constants import HF_HUB_CACHE
    folder = Path(HF_HUB_CACHE) / "models--istupakov--parakeet-tdt-0.6b-v2-onnx"
    return any(folder.glob("snapshots/*/encoder*.onnx"))


def only_instance():
    """False if the installed app is already running: two would both paste.

    Waits a little first, because a restart starts the new copy before the old
    one has gone. The handle is deliberately never closed - Windows does that when
    the process ends, however it ends. The installer looks for the same name.
    """
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel32.CreateMutexW(None, False, "JustSquawkRunning"))
    WAIT_TIMEOUT = 0x102
    return kernel32.WaitForSingleObject(handle, 15000) != WAIT_TIMEOUT


def show_error(message):
    """The installed app has no console, so a fatal error needs a window."""
    if paths.INSTALLED:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, f"{message}\n\nDetails are in {CONSOLE_LOG}", "JustSquawk", 0x10)


def self_check(path):
    """Load the real model and transcribe one WAV, whole and live. The build uses
    this to prove that the packaged program has everything it needs."""
    with wave.open(path, "rb") as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    audio = audio.astype(np.float32) / 32768.0
    ok = True
    for kind in ("parakeet", "faster-whisper"):
        backend, error = backends_module.build({"backend": kind})
        text = error or backend.transcribe(audio)
        print(f"self-check {kind}: {text}")
        ok = ok and "draft report" in text.lower()
        if backend and backend.transcribe_timed:
            text, wait, run = live_module.simulate(backend, audio)
            print(f"self-check {kind} live: {text} (waited {wait:.2f}s)")
            ok = ok and not run.failed and "draft report" in text.lower()
    words = len(corrections_module.english_words())
    print(f"self-check words: {words}, microphones: {len(sd.query_devices())}")
    return ok and words > 100000


def dictation_loop(config, args, overlay, state, tray):
    """Everything except the UI. Runs on a worker thread."""
    if paths.INSTALLED and not model_downloaded():
        # Minutes, not seconds, and otherwise indistinguishable from a hang.
        overlay.show("loading", label="First run: downloading")
    else:
        overlay.show("loading")
    tray.set_state("loading", "JustSquawk - loading models")
    state.status = "Loading models"
    print("Loading backends...")
    bound = resolve_profiles(config)
    if not bound:
        raise SystemExit("No usable backends. Check the profiles in config.json.")
    overlay.hide()

    device = config.get("input_device")
    name = sd.query_devices(device if device is not None else None, "input")["name"]
    print(f"\nMicrophone: {name}")

    log_mode = config.get("log", "full")
    if log_mode != "off":
        detail = "with transcripts" if log_mode == "full" else "metrics only, no text"
        print(f"Logging to {LOG_PATH.name} ({detail}) - set \"log\": \"off\" to stop.")

    # Voice activity, tracked from the level the meter already computes, so
    # latched recordings can stop themselves rather than run to max_seconds.
    voice = {"last": 0.0, "heard": False}
    silence_seconds = config.get("silence_stop_seconds", 3.0)
    speaking_rms = config.get("silence_threshold_rms", 0.012)

    def set_level(value):
        overlay.level = value
        if value >= speaking_rms:
            voice["last"] = time.monotonic()
            voice["heard"] = True

    recorder = Recorder(
        device, config.get("max_seconds", 120), level_sink=set_level,
        mode=config.get("mic_mode", "on_demand"),
        tail_ms=config.get("tail_ms", 120),
    )
    # Let the tray switch microphone without a restart.
    state.recorder = recorder
    recorder.prime()
    if recorder.mode == "warm":
        print("Mic held open (mic_mode: warm) - the in-use indicator stays lit.")

    keys = " or ".join(b.display for b in bound)
    # Under pythonw there is no console to press Ctrl+C in, so name the way out
    # that actually exists.
    quit_hint = ("right-click the tray icon to quit" if config.get("tray", True)
                 else "Ctrl+C here to quit")
    print(f"\nHold {keys} and speak. {quit_hint}.\n")

    state.status = "Ready"
    tray.set_state("idle", f"JustSquawk - hold {keys}")

    # Learned corrections. The config vocabulary joins the same pool, so words
    # already listed there are matched without having to be flagged again.
    store = corrections_module.Corrections(
        extra_terms=config.get("vocabulary", []),
        threshold=config.get("correction_threshold", corrections_module.THRESHOLD),
    )
    state.corrections = store
    correcting = config.get("corrections", True)
    if correcting and (store.rules or store.terms):
        print(f"Corrections: {len(store.rules)} rule(s), {len(store.terms)} term(s).")
    if correcting and store.skipped:
        # Not a failure, but it would be baffling to list a word and find it
        # never matched. Ordinary English cannot be matched by sound, because
        # anything that sounds like it is probably just that word.
        count = len(store.skipped)
        print(f"  {count} vocabulary {'entry is' if count == 1 else 'entries are'} "
              f"ordinary English, so {'it biases' if count == 1 else 'they bias'} "
              f"Whisper but {'is' if count == 1 else 'are'} not sound-matched:")
        print(f"    {', '.join(store.skipped[:8])}"
              f"{'...' if count > 8 else ''}")

    flag = None
    flag_key = config.get("flag_hotkey", "left_ctrl+left_alt")
    if flag_key:
        try:
            flag = Binding(win_input.resolve_hotkey(flag_key), flag_key, None)
            print(f"Flag a mistake: select it and press {flag.display}.")
        except ValueError as exc:
            print(f"  ! flag_hotkey: {exc}")

    hotwords = " ".join(config.get("vocabulary", [])) or None
    min_seconds = config.get("min_seconds", 0.3)
    max_seconds = config.get("max_seconds", 120)
    utterance = 0

    while not state.shutdown.is_set():
        if state.paused.is_set():
            time.sleep(0.1)
            # Consume edges while paused, or unpausing fires a stale keypress.
            for b in bound:
                b.was_down = b.down()
            continue

        if flag is not None and flag.pressed():
            # Strictly this chord and nothing else, or Ctrl+Alt+anything in any
            # application would open the prompt.
            if not win_input.only_keys_down(flag.vks):
                flag.was_down = flag.down()
                continue
            win_input.wait_for_key_release(flag.vks)  # before we synthesise Ctrl+C
            state.status = "Flagging"
            try:
                note = flag_correction(config, overlay, store, state)
            except Exception as exc:
                print(f"  ! flag failed: {type(exc).__name__}: {exc}")
                note = "Flag failed"
            if note:
                overlay.show("done", label=note, hide_after=2.5)
            state.status = "Ready"
            # The prompt swallowed keystrokes; none of them are a new trigger.
            for b in bound:
                b.was_down = b.down()
            flag.was_down = flag.down()
            continue

        triggered = next((b for b in bound if b.pressed()), None)
        if triggered is None:
            time.sleep(POLL_SECONDS)
            continue
        binding, backend, vks = triggered, triggered.backend, triggered.vks
        state.last_activity = time.monotonic()

        # Remember where the text is meant to go before anything can steal focus.
        target = win_input.foreground_window()
        voice["last"], voice["heard"] = time.monotonic(), False
        recorder.start()
        live = None
        if config.get("live_transcription", True) and backend.transcribe_timed:
            live = live_module.LiveTranscriber(backend, recorder.so_far).start()
        latched = binding.mode == "toggle"
        # "Tap to stop" rather than "Listening" in latched mode: it names the way
        # out, and it's short enough to fit beside the meter without ellipsis.
        lead = "Tap to stop" if latched else "Listening"
        overlay.show("recording", label=f"{lead} · {backend.label}")
        state.status = f"Listening ({backend.label})"
        tray.set_state("recording", f"JustSquawk - listening · {backend.label}")
        cue("start", config)  # plays after the stream is live, so "go" is honest
        print(f"[{backend.label}] recording{' (latched)' if latched else ''}...",
              end="", flush=True)

        started = time.monotonic()
        if latched:
            # Let go of the starting tap before watching for the stopping one,
            # otherwise one press both starts and stops the recording.
            win_input.wait_for_key_release(vks)
            binding.was_down = False
            while time.monotonic() - started <= max_seconds:
                if binding.pressed():
                    break
                if state.shutdown.is_set():
                    break
                # Stop by itself once you've clearly finished, so a latched
                # recording left running doesn't sit there for two minutes.
                if (silence_seconds and voice["heard"]
                        and time.monotonic() - voice["last"] > silence_seconds):
                    print(f" ({silence_seconds:.0f}s silence)", end="")
                    break
                time.sleep(POLL_SECONDS)
            else:
                print(" (hit max length)", end="")
        else:
            while win_input.are_keys_down(vks):
                time.sleep(POLL_SECONDS)
                if time.monotonic() - started > max_seconds:
                    print(" (hit max length)", end="")
                    break

        audio = recorder.stop()
        overlay.level = 0.0
        seconds = len(audio) / RATE
        cue("stop", config)

        if seconds < min_seconds:
            print(f" too short ({seconds:.2f}s), ignoring")
            if live:
                live.cancel()
            overlay.hide()
            tray.set_state("idle")
            win_input.wait_for_key_release(vks)
            for b in bound:
                b.was_down = b.down()
            continue

        overlay.show("transcribing", label=f"Transcribing · {backend.label}")
        state.status = f"Transcribing ({backend.label})"
        tray.set_state("transcribing", f"JustSquawk - transcribing · {backend.label}")
        print(f" {seconds:.1f}s, transcribing...", end="", flush=True)
        samples = audio.astype(np.float32).flatten() / 32768.0
        t0 = time.perf_counter()
        try:
            if live:
                raw = live.finish(samples)
            else:
                raw = backend.transcribe(samples, hotwords=hotwords)
        except Exception as exc:
            print(f" failed: {type(exc).__name__}: {exc}")
            overlay.show("error", label=type(exc).__name__, hide_after=2.5)
            tray.set_state("idle")
            continue
        elapsed = time.perf_counter() - t0

        if recorder.overflowed:
            print(" [audio dropouts - CPU was busy]", end="")

        text = cleanup.clean(
            raw,
            fillers=config.get("fillers", []),
            replacements=config.get("replacements", {}),
            capitalise=config.get("capitalise", True),
            trailing_space=config.get("trailing_space", True),
        )
        if live:
            print(f" {elapsed:.1f}s wait ({live.passes} passes while talking)")
        else:
            print(f" {elapsed:.1f}s ({seconds / elapsed:.1f}x realtime)")

        # Learned corrections last, so they see the finished text. Every change
        # is printed: an over-correction has to be visible to be caught.
        corrected = []
        if correcting:
            text, corrected = store.apply(text)
            for change in corrected:
                print(f"  corrected: {change}")

        write_log(log_mode, {
            "time": datetime.now().isoformat(timespec="seconds"),
            "backend": backend.label,
            "hotkey": binding.hotkey,
            "mode": binding.mode,
            "audio_s": round(seconds, 2),
            "latency_s": round(elapsed, 2),
            "speed_x": round(seconds / elapsed, 1) if elapsed else None,
            "words": len(text.split()),
            # Live latency is the wait after release, not the total work done.
            **({"live_passes": live.passes} if live else {}),
            "text": text.strip(),
            # Kept so dryrun.py can tell a transcript that was corrected from one
            # that never needed to be.
            **({"corrected": [f"{c.before} -> {c.after}" for c in corrected]}
               if corrected else {}),
        })

        if args.save_audio:
            utterance += 1
            out = ROOT / "samples" / f"utterance_{utterance:03d}.wav"
            out.parent.mkdir(exist_ok=True)
            with wave.open(str(out), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(RATE)
                w.writeframes(audio.tobytes())
            print(f"  saved {out.name}")

        if not text:
            print("  (nothing recognised)")
            overlay.show("error", label="Nothing heard", hide_after=2.0)
            tray.set_state("idle")
            continue

        print(f"  {text.strip()}")
        # Our synthetic Ctrl+V must not collide with a still-held trigger key.
        win_input.wait_for_key_release(vks)
        outcome = deliver(text, config, target)
        if outcome == "pasted":
            overlay.show("done", label=f"Pasted · {backend.label}", hide_after=1.0)
        elif outcome == "clipboard":
            overlay.show("done", label="On clipboard · Ctrl+V", hide_after=3.0)
        else:
            overlay.show("error", label="Paste failed", hide_after=2.5)
        state.status = "Ready"
        state.last_activity = time.monotonic()
        tray.set_state("idle")
        # Re-baseline every binding: the keys pressed during this utterance must
        # not read as a fresh trigger on the next pass.
        for b in bound:
            b.was_down = b.down()

    print("Dictation loop ended.")


def resolve_config_path(requested):
    """config.json is gitignored, so a fresh clone won't have one. Fall back to
    the shipped example rather than failing with a bare FileNotFoundError."""
    path = Path(requested)
    if path.exists():
        return path
    example = paths.APP / "config.example.json"
    if path == ROOT / "config.json" and example.exists():
        print(f"No {path.name} yet - using {example.name}.")
        print(f"Copy it to {path.name} to set your own vocabulary and hotkeys.")
        return example
    raise SystemExit(f"No config file at {path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.json"))
    ap.add_argument("--model", help="override the model on every profile")
    ap.add_argument("--no-overlay", action="store_true", help="hide the lozenge")
    ap.add_argument("--no-tray", action="store_true", help="hide the tray icon")
    ap.add_argument("--sync-config", action="store_true",
                    help="add settings shipped since your config.json was created")
    ap.add_argument("--sync-hotkeys", action="store_true",
                    help="also replace hotkey profiles with the shipped defaults")
    ap.add_argument("--save-audio", action="store_true",
                    help="also write each utterance to samples/ for debugging")
    ap.add_argument("--self-check", metavar="WAV", help=argparse.SUPPRESS)
    args = ap.parse_args()

    # Do this before anything can fail, so startup errors reach flow.log even
    # when launched by pythonw.exe with no console to print to.
    sys.stdout = Tee(sys.stdout, CONSOLE_LOG)
    sys.stderr = Tee(sys.stderr, CONSOLE_LOG)
    print(f"\n=== started {datetime.now().isoformat(timespec='seconds')} ===")

    if args.self_check:
        sys.exit(0 if self_check(args.self_check) else 1)

    if args.sync_config or args.sync_hotkeys:
        added, error = config_sync.sync(include_profiles=args.sync_hotkeys)
        if error:
            sys.exit(f"Could not update config.json: {error}")
        print(f"Added to config.json: {', '.join(added)}" if added
              else "config.json already has everything shipped.")
        return

    if paths.INSTALLED and not only_instance():
        print("Already running - leaving it to the other copy.")
        return

    config = load_config(resolve_config_path(args.config))
    # config.json is gitignored, so a machine set up earlier keeps an older one
    # indefinitely. Say so rather than leaving new settings quietly inactive.
    for line in config_sync.startup_notice():
        print(f"  {line}")
    if args.model:
        config["model"] = args.model
        for profile in config.get("profiles", []):
            profile.pop("model", None)
    if args.no_overlay:
        config["overlay"] = False
    if args.no_tray:
        config["tray"] = False

    state = AppState()
    overlay = Overlay(config) if config.get("overlay", True) else NullOverlay()

    summary = "   ".join(
        f"{p.get('hotkey', '?').replace('_', ' ').title()}: {p.get('label', p.get('backend'))}"
        for p in config.get("profiles", [])
    )
    def restart():
        """Relaunch after an update. The replacement spends ~10s loading models,
        by which time this process has released the tray icon and microphone."""
        print("Restarting after update...")
        try:
            updates.restart_process()
        except Exception as exc:
            print(f"  ! could not relaunch: {type(exc).__name__}: {exc}")
            print("    start it again from the Start menu shortcut")
        state.request_shutdown()

    quiet_seconds = config.get("auto_update_idle_minutes", 5) * 60

    def idle_for_update():
        """Is now a moment when a ten-second restart would go unnoticed?

        Requires both that nothing is in flight and that nothing has been for a
        few minutes: between two sentences the status reads Ready, and that is
        the worst possible time to disappear.
        """
        if state.shutdown.is_set() or state.status != "Ready":
            return False
        return time.monotonic() - state.last_activity >= quiet_seconds

    # notify is wired after the tray exists; until then messages go to flow.log.
    # It works by pulling commits, so the installed app cannot use it.
    updater = None if paths.INSTALLED else updates.Updater(
        on_restart=restart,
        interval_minutes=config.get("update_check_minutes", 60),
        auto_install=config.get("auto_update", True),
        is_idle=idle_for_update,
    )

    def change_device(index):
        """Returns True only if the new device is usable, so the tray doesn't
        save a setting that would break recording."""
        if state.recorder is None:
            return False
        try:
            state.recorder.set_device(index)
            return True
        except Exception as exc:
            print(f"  ! could not switch microphone: {type(exc).__name__}: {exc}")
            print("    keeping the previous one")
            return False

    tray = (Tray(state, config, summary, on_device_change=change_device,
                 updater=updater, on_restart=restart)
            if config.get("tray", True) else NullTray())
    if updater:
        updater.notify = tray.notify  # so background checks can speak too
        if config.get("update_check", True):
            updater.start_background(config.get("update_check_on_start", True))
        state.on_shutdown(updater.stop)

    state.on_shutdown(overlay.stop)
    state.on_shutdown(tray.stop)

    def worker():
        try:
            dictation_loop(config, args, overlay, state, tray)
        except SystemExit as exc:
            print(f"\n{exc}")
            show_error(exc)
        except Exception as exc:
            import traceback
            print(f"\nDictation loop stopped: {type(exc).__name__}: {exc}")
            traceback.print_exc()
            show_error(f"{type(exc).__name__}: {exc}")
        finally:
            # Whatever happened, don't leave a tray icon behind with no app.
            state.request_shutdown()

    threading.Thread(target=worker, daemon=True).start()
    if config.get("tray", True):
        threading.Thread(target=tray.run, daemon=True).start()

    try:
        overlay.run()  # blocks on the Tk event loop; no-op without the overlay
        # Without the overlay there is nothing blocking the main thread, so wait
        # here instead. Also the path taken after the overlay loop exits.
        while not state.shutdown.wait(0.2):
            pass
    except KeyboardInterrupt:
        print("\nStopped.")
        state.request_shutdown()


if __name__ == "__main__":
    main()
