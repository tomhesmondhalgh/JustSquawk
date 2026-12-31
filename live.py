r"""Transcribe while you are still talking, so little is left when you stop.

Parakeet's cost grows with the length of the audio. Handing it a whole recording
at the end means a long dictation is a long wait. Instead a worker listens along
and settles the early sentences while the later ones are still being spoken.

The obvious way to do that - cut at every pause and join the pieces - ruins
punctuation, because the model puts a full stop at the end of whatever it is
given. So a cut is only made where the model, having already heard what comes
*next*, says a sentence ended, and where the audio there is really quiet. The text
kept is the text from that better-informed pass.

A pass is also made at every pause. If the key is released and nothing was said
since, that pass already is the answer and there is nothing left to wait for.

Nothing here is trusted to be right: any failure falls back to transcribing the
whole recording in one go, exactly as before.
"""

import re
import threading
import time

import numpy as np

RATE = 16000
FRAME = int(0.02 * RATE)

PAUSE_SECONDS = 0.4     # quiet for this long is a pause worth a pass
MIN_PASS_SECONDS = 1.0  # don't bother with less audio than this
MAX_WAIT_SECONDS = 6.0  # someone who never pauses still gets passes this often
MIN_CUT_SECONDS = 0.16  # a gap between sentences, not the closure inside a "t"
FORCE_CUT_SECONDS = 20.0  # no sentence end by now: settle for a pause
FORCE_GAP_SECONDS = 0.4
LOUD_FRAMES = 3         # shorter bursts are clicks - releasing a key makes one


def frame_levels(audio):
    count = len(audio) // FRAME
    if not count:
        return np.zeros(0, dtype=np.float32)
    frames = audio[: count * FRAME].reshape(count, FRAME)
    return np.sqrt(np.mean(frames * frames, axis=1))


def quiet_level(levels, ceiling=0.012):
    """What counts as quiet in this room, on this microphone.

    Judged from the recording itself, and capped, so that steady background noise
    means "never quiet" - which costs time - rather than quiet speech being taken
    for silence, which would cost words.
    """
    heard = levels[levels > 1e-5]  # a microphone still opening sends pure zeros
    if not len(heard):
        return 0.002
    return float(min(max(np.percentile(heard, 10) * 2.5, 0.002), ceiling))


def runs(mask):
    """[(start, end)] of each run of True."""
    edges = np.flatnonzero(np.diff(np.concatenate(([0], mask.astype(np.int8), [0]))))
    return list(zip(edges[::2], edges[1::2]))


def has_speech(audio, quiet):
    # Pad, so a word cut short by the end of the audio still fills a frame.
    padded = np.concatenate((audio, np.zeros(-len(audio) % FRAME, np.float32)))
    return any(b - a >= LOUD_FRAMES for a, b in runs(frame_levels(padded) >= quiet))


def find_cut(tokens, audio, quiet):
    """Where the settled text can safely end: (token_index, sample) or None.

    tokens is [(text, seconds)]. Text before token_index is kept, and audio from
    sample onwards is still to do.
    """
    levels = frame_levels(audio)

    def gap(i, shortest):
        """The middle of the quiet between tokens i-1 and i, if there is one."""
        spoken = i - 1
        while spoken > 0 and not re.search(r"\w", tokens[spoken][0]):
            spoken -= 1  # punctuation is not said, so its time means little
        first = int(tokens[spoken][1] * RATE / FRAME)
        last = int((tokens[i][1] + 0.1) * RATE / FRAME)
        found = runs(levels[first:last] < quiet)
        if not found:
            return None
        a, b = max(found, key=lambda run: run[1] - run[0])
        if (b - a) * FRAME < shortest * RATE:
            return None
        return (first + (a + b) // 2) * FRAME

    starts = [i for i in range(1, len(tokens)) if tokens[i][0].startswith(" ")]
    # The final two words have too little after them to be sure of.
    for i in reversed(starts[:-2]):
        if tokens[i - 1][0].rstrip().endswith((".", "?", "!")):
            cut = gap(i, MIN_CUT_SECONDS)
            if cut:
                return i, cut

    if len(audio) >= FORCE_CUT_SECONDS * RATE:
        for i in reversed(starts[:-2]):
            cut = gap(i, FORCE_GAP_SECONDS)
            if cut:
                return i, cut
    return None


def first_word(text):
    match = re.match(r"\s*([\w']+)", text)
    return match.group(1) if match else ""


class LiveTranscriber:
    """One utterance. start() when recording starts, finish(audio) when it ends."""

    def __init__(self, backend, snapshot):
        self.backend = backend
        self.snapshot = snapshot  # () -> float32 audio so far
        self.settled = []         # text that will not be looked at again
        self.position = 0         # samples of audio that text accounts for
        self.next_word = ""       # how the next word was written in context
        self.latest = None        # (samples covered, text) of the last pass
        self.passes = 0
        self.failed = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def cancel(self):
        self._stop.set()
        self._thread.join()

    def finish(self, audio):
        """The whole transcript. audio is the complete recording."""
        self.cancel()
        if self.failed is None:
            try:
                return self._finish(audio)
            except Exception as exc:
                self.failed = exc
        print(f" [live transcription failed: {type(self.failed).__name__}: "
              f"{self.failed} - redoing it whole]", end="")
        return self.backend.transcribe(audio)

    # ------------------------------------------------------------- internals

    def _finish(self, audio):
        quiet = quiet_level(frame_levels(audio))
        if self.latest and not has_speech(audio[self.latest[0]:], quiet):
            rest = self.latest[1]
        elif self.settled and not has_speech(audio[self.position:], quiet):
            rest = ""
        else:
            rest = self.backend.transcribe(audio[self.position:])
        return " ".join(t for t in (*self.settled, self._recase(rest)) if t).strip()

    def _run(self):
        try:
            while not self._stop.wait(0.05):
                audio = self.snapshot()
                if self._due(audio):
                    self._pass(audio)
        except Exception as exc:
            self.failed = exc

    def _due(self, audio):
        done = self.latest[0] if self.latest else self.position
        fresh = audio[done:]
        if (len(audio) - self.position < MIN_PASS_SECONDS * RATE
                or len(fresh) < PAUSE_SECONDS * RATE):
            return False
        quiet = quiet_level(frame_levels(audio))
        if not has_speech(fresh, quiet):
            return False
        paused = not has_speech(audio[-int(PAUSE_SECONDS * RATE):], quiet)
        return paused or len(fresh) >= MAX_WAIT_SECONDS * RATE

    def _pass(self, audio):
        pending = audio[self.position:]
        text, tokens = self.backend.transcribe_timed(pending)
        self.passes += 1
        cut = find_cut(tokens, pending, quiet_level(frame_levels(audio)))
        if cut is None:
            self.latest = (len(audio), text)
            return
        index, sample = cut
        before = "".join(t for t, _ in tokens[:index]).strip()
        after = "".join(t for t, _ in tokens[index:]).strip()
        self.settled.append(self._recase(before))
        self.position += sample
        self.next_word = first_word(after)
        self.latest = (len(audio), after)

    def _recase(self, text):
        """Undo the capital the model gives the first word of any audio, when the
        pass that heard it in context did not think it needed one."""
        word = first_word(text)
        if word and word != self.next_word and word.lower() == self.next_word.lower():
            return text.replace(word, self.next_word, 1)
        return text


def simulate(backend, audio, speed=1.0):
    """Play a recording in at talking speed. Returns (text, wait, live)."""
    began = time.perf_counter()

    def heard():
        return audio[: int((time.perf_counter() - began) * speed * RATE)]

    live = LiveTranscriber(backend, heard).start()
    time.sleep(len(audio) / RATE / speed)
    released = time.perf_counter()
    text = live.finish(audio)
    return text, time.perf_counter() - released, live
