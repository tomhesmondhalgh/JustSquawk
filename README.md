# JustSquawk — a local dictation hotkey

Hold a key, talk, get text pasted into whatever app has focus. Runs entirely offline:
nothing leaves the machine after the one-off model download.

Named for [NVIDIA Parakeet](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2), the
speech model doing the work.

## Install it

Every push builds `JustSquawk-Setup.exe` on GitHub: open the newest **Windows installer**
run under the Actions tab and download it from **Artifacts** (you need to be signed in).
It needs neither Python nor administrator rights, and downloads about 1.1 GB of speech
models the first time it starts. It isn't signed, so Windows may warn about it.

Your settings are in `%LOCALAPPDATA%\JustSquawk`, which updating and uninstalling leave
alone. If the script version starts at login, its settings and corrections are carried
over. The installed app doesn't update itself: run a newer installer over it.

## Run it from source

```powershell
cd justsquawk
.\.venv\Scripts\python.exe flow.py
```

| Key | Backend | When |
|---|---|---|
| **Hold Right Ctrl** | Parakeet TDT int8 | **Default for everything.** Measured 2.5x faster than Whisper on real speech, equally accurate, and better punctuated — it produced the question mark and clause comma Whisper missed. |
| **Tap Ctrl + Win** | Parakeet TDT int8 | Same backend, latched: tap to start, tap again to stop. For dictation long enough that holding a key gets tiring. |
| **Hold Right Alt** | Whisper `small.en` | When dictating an unusual name. The only backend that accepts the `vocabulary` list as hotwords, so it can be biased towards a word it would otherwise mishear. Parakeet has no prompt to bias, so for it only `replacements` apply — and those correct text after the fact rather than helping it hear correctly. |

## Transcribing while you talk

Parakeet starts work while you're still speaking, so the wait at the end no longer grows
with how long you talked. `live.py` settles each sentence once the model has heard what
follows it, and makes a pass at every pause; if you stop after a pause, the answer is
often already there. If anything goes wrong it transcribes the whole recording at the
end, as before.

On 14 clips of about 30 seconds from LibriSpeech, played in at talking speed, the average
wait went from 1.6s to 0.4s and the worst from 3.1s to 1.4s. That was a cloud machine
reading audiobooks, with several tests sharing it, so run `trial.py` for figures that
apply to you.

**The cost is a little accuracy**: word errors went from 1.6% to 2.3%. Working on shorter
pieces gives the model less to go on, and it showed almost entirely in unusual names,
which could be spelt differently from one sentence to the next, and in US/UK spellings.
Holding text back for longer before settling it was tried, and didn't help.

It uses more processor while you speak. `"live_transcription": false` turns it off.
Whisper is unaffected.

### Trying Nano

Cohere Transcribe 2 Nano is a newer model that may be faster or more accurate.
It isn't bound to a key. To compare it with Parakeet on your own voice:

```powershell
.\.venv\Scripts\python.exe record_sample.py
.\.venv\Scripts\python.exe trial.py
```

The first run downloads about 490 MB.

## Hold or toggle

Each profile takes a `mode`:

- **`hold`** (default) records while the key is down. No risk of leaving the mic live.
- **`toggle`** records from one tap until the next. The lozenge says **Tap to stop** and
  the mic indicator stays lit, so it's visible.

A latched recording also **stops itself after 3 seconds of silence**, once you've
actually said something — so forgetting to tap again costs you three seconds rather than
the full two minutes. It reuses the level the meter already computes, so it's free.
`silence_stop_seconds: 0` disables it; `silence_threshold_rms` sets what counts as
speech. The "once you've said something" condition matters: without it, a moment's pause
before you begin would end the recording immediately.

A hotkey can be a combination — `"hotkey": "left_ctrl+left_win"` — which is what a toggle
wants, since a single tap is far easier to trigger by accident than a hold.

**Modifier pairs are the best toggle bindings.** Two modifiers held together do nothing
in any application, so nothing happens in your document when you tap them. Ctrl+Win was
tested here and does *not* open the Start menu. `left_ctrl+left_alt` is the alternative.

Three things to avoid:

- **Don't reuse a key a hold profile already uses.** On `right_ctrl+up`, holding Right
  Ctrl would start the hold recording before you ever reached Up.
- **Avoid keys that act in the focused app.** `up`, `space` and `home` still reach the
  window, so tapping one moves your cursor — and the text then pastes in the new place.
- **Watch for combinations Windows already owns.** `Ctrl+Win+Left/Right/D` switch
  virtual desktops, so if you use those, they'll also start a recording. `Ctrl+Shift` is
  the layout-switch shortcut when you have more than one keyboard layout installed.

Inert single keys — `scroll_lock`, `pause`, `f13`–`f24` — work too, but laptops commonly
put them behind an `Fn` key, which makes them awkward as a hotkey. `keycheck.py` shows
what your keyboard actually reports.

Profiles sharing identical backend settings share one loaded model, so the hold and
toggle bindings above cost 631 MB between them rather than twice that.

**Moonshine was removed.** Fastest by a whisker, but it hallucinated a sentence that was
never spoken — recoverable in a note, not in client correspondence. Re-add it by putting
the profile back in `config.json`; the comment there has the exact line.

The overlay shows which backend is running, and every utterance is appended to
`dictation_log.jsonl`. `compare.py` summarises latency by utterance length and
punctuation density per backend, and can score a known passage.

Right Shift is deliberately unused: holding Shift for 8 seconds can trigger Windows
FilterKeys. Right Alt is AltGr on a UK layout but types nothing when held alone.

Because the log contains your transcripts, it's announced at startup and gitignored.
Set `"log": "metrics"` for timings without text, or `"off"` for nothing.

## Tray icon and launching at login

A microphone appears in the notification area, colour-matched to the overlay: grey
idle, red recording, amber transcribing, dark grey paused. Right-click for:

| Menu item | |
|---|---|
| Status and key bindings | What it's doing, and which key runs which backend |
| **Pause dictation** | Stop listening without quitting |
| **Recent** | Last five transcripts — click one to copy it back to the clipboard |
| **Microphone** | Switch input device without editing config or restarting |
| **Icon** | Microphone or parrot in the notification area |
| **Corrections** | Everything it has learned — click one to forget it |
| **Open config.json** / **Open log** | |
| **Update automatically** | Install new commits by itself, once you've stopped dictating |
| **Check for updates now** / **Install N commits** | |
| **Quit** | |

**Recent** is the recovery route when a paste goes somewhere unexpected — the text is
still there, one click from the clipboard. It's read from `dictation_log.jsonl` each
time the menu opens, so `"log": "off"` leaves it empty.

**Icon** switches the notification-area glyph between a drawn microphone, tinted by
state, and the parrot. A colour emoji can't be tinted, so in parrot mode the state shows
as a small dot in the corner instead. The dot is deliberately small and allowed to
overlap the bird: a tray icon is drawn at roughly 16 px, so space given to the dot comes
straight out of the only part that has to be recognisable.

**Microphone** writes your choice to `config.json` and switches the live recorder, so it
survives a restart. Duplicate entries are collapsed: the same physical mic appears under
MME, DirectSound and WASAPI, which would otherwise be three identical lines.

## Teaching it words it gets wrong

Some words come out mangled every time — an unusual surname, a project code, an
acronym. Whisper can be biased towards spellings before it decodes; **Parakeet cannot**,
because a TDT decoder has no prompt to bias. So the fix has to work on the output, and it
has to work without a rule for "it" turning every sentence you dictate into nonsense.

**Select the wrong words, press Ctrl+Alt.** A prompt asks what it should have said. Type
it, press Enter, and the correction is pasted over the text you selected.

That one gesture teaches two things:

- **An exact rule** for the mistake you actually saw — `hezmond hall` → `Hesmondhalgh`.
  Deterministic, and the only thing that can fix a mangling too far from the real word to
  sound like it.
- **A listed term.** The correct spelling joins a list, and anything that *sounds* like it
  is corrected too — so the next mangling is caught without having been seen first.

### The guard

The second mechanism is where the danger is, and it's worth being precise about why. The
failure mode isn't replacement — it's replacing a token that had a perfectly good reading.
So:

> **Nothing that appears in an English dictionary is ever changed.**

"hezmond" isn't a word, so it can be corrected. "it" is, so no rule and no phonetic match
can ever touch it — the app refuses to even learn a rule whose left-hand side is ordinary
English. A bundled 370,000-word list is what "English" means here, with an -ise/-our
fallback so British spellings aren't treated as mistakes. On top of that, a run of words
must contain at least one non-dictionary token, must not itself be a word, and must clear
a similarity threshold.

### Checking before you trust it

```powershell
.\.venv\Scripts\python.exe dryrun.py --term Hesmondhalgh
.\.venv\Scripts\python.exe dryrun.py --term Hesmondhalgh --sweep
```

`dryrun.py` replays your recorded dictation through the corrections and prints every
change it *would* have made, in the sentence it appears in. Nothing is written. `--sweep`
counts changes across a range of thresholds, so you can see where it starts reaching for
things it should leave alone.

**This is not decoration — it caught four real false positives.** On the first run over
5,794 recorded words, `"but I"` was rewritten to `"BIT"` three times and `"bit. I"` once.
Three separate holes, none of which would have been obvious from reading the code:

- `"i"` wasn't in the word list (single letters had been filtered out when it was built),
  so `I` counted as non-English and unlocked the guard.
- A phrase was allowed to span a full stop, making "bit. I" a single candidate.
- `BIT` came from `vocabulary`, which bypassed the check `learn()` applies. Its lowercase
  *is* an ordinary word, so it matched "but I" perfectly.

After fixing all three it makes **zero changes at 0.82 and above**, with the four
false positives reappearing only at 0.80 and below — so the 0.9 default has real margin
rather than assumed margin.

An entry like `BIT` or `nudge` is now used as a Whisper hotword but never matched by
sound, because anything that sounds like an ordinary word probably *is* that word. The
app says at startup which of your vocabulary entries fall into that category.

### What it can still get wrong

A real name that genuinely sounds like a listed term. "Hammond Hall" scores 0.92 against
"Hesmondhalgh" — one consonant apart — so a threshold low enough to catch mishearings is
also low enough to catch that. There's no clever fix; the answer is that every change is
printed to the log, and the rule that caused it can be deleted from the tray in one click.

| Setting | |
|---|---|
| `corrections` | `false` disables the whole thing |
| `flag_hotkey` | Default `left_ctrl+left_alt`. Requires *only* that chord, so Ctrl+Alt+letter shortcuts don't trigger it |
| `correction_threshold` | How alike something must sound, 0–1. Default 0.9 |
| `flag_replaces_text` | Also paste the correction over what you selected |

Learned corrections live in `corrections.json`, which is gitignored — what your dictation
gets wrong is as personal as your vocabulary list. The `vocabulary` setting feeds the same
sound-alike pool, so words already listed there don't need flagging.

Flagging reads the selection by borrowing the clipboard (Ctrl+C, then restore) because
Windows offers no other way to see another application's selection. It needs the overlay
switched on, since that's where the prompt is drawn.

## Updating

Running this on two machines — or sharing it with people who won't be reading the source
— means changes made in one place have to reach everywhere else. **By default it updates
itself.** It checks hourly, and when there are new commits it installs them and restarts
without being asked.

The one condition is timing. Restarting costs about ten seconds of model loading, which is
invisible between sessions and infuriating mid-sentence, so it waits for a real lull:
nothing recording, nothing transcribing, and five minutes since your last utterance. In
practice it lands while you're in a meeting or at lunch, and the only trace is a
notification saying what's now running.

```
Updates: 2 new commits, installing when idle
Update automatically                          [x]
Check for updates now
Install 2 commits and restart                 <- still there if you'd rather not wait
```

Untick **Update automatically** to go back to being asked. The setting is saved, so it
survives a restart. The status line always says when it last checked, so "up to date" can
be trusted or distrusted on its own evidence.

Every outcome raises a **Windows notification** — including one on the next launch
confirming which commit is now running, sent by the new process rather than the one that
is about to disappear. Under `pythonw.exe` there is no console, so without notifications a
failed update and a successful one look identical.

What it still won't do:

- **Fast-forward only.** If the histories have diverged it stops rather than making a
  merge commit you didn't ask for.
- **Never overwrite your edits.** It compares the incoming files against the ones you've
  modified and refuses only when they actually overlap — an edit to something the update
  doesn't touch goes through, exactly as `git pull` would.
- **Give up rather than nag.** One failed automatic install switches automatic updating
  off. Otherwise a stuck copy would raise the same notification every minute forever.
- **Your settings are untouched.** `config.json` is gitignored, so an update never
  overwrites your vocabulary, hotkeys or microphone choice.

### When a copy gets stuck

Two things stop a fast-forward: an edit to a file the update wants to change, and local
commits that were never pushed. Both are normally fixed in a terminal — which for most
people sharing this means their copy simply stops updating, permanently and silently.

So a **Reset to the GitHub version** item appears in the tray once updating has actually
failed, and only then. It discards whatever is in the way and matches GitHub exactly.

It is less drastic than it sounds: local changes are `git stash`ed first, so they're still
in `git stash list` afterwards and a wrong click is recoverable. `config.json` is
gitignored and is touched by neither the stash nor the reset, so your own settings survive
regardless.

A folder that was **downloaded as a ZIP rather than cloned** has no `.git` at all and can
never update itself. It now says exactly that, instead of "no remote set up" — which reads
like a setting you could change.

### Settings don't travel — and that's a trade-off, not an oversight

`config.json` is gitignored so nobody's vocabulary or hotkeys travel with the repo, and
so an update can never overwrite them. The cost is that **settings added later never
reach a machine that already has a config**: `setup.ps1` writes it once and then leaves
it alone, and pulling brings new code but not new settings.

This produces a confusing symptom. Anything with a fallback in the code keeps working —
the parrot appears on a fresh machine because `overlay.py` defaults to it. Anything that
lives *only* in config, hotkey profiles above all, silently doesn't. So a second machine
can show the newest cosmetic change while its hotkeys are months out of date.

The app now says so at startup and offers to fix it:

```
config.json is missing 7 newer setting(s): sound, guard_focus, overlay_follow_focus…
hotkeys differ from the shipped defaults - yours: right_ctrl, scroll_lock (tap)
                                        shipped: right_ctrl, left_ctrl+left_win (tap), right_alt
```

A tray item appears — **Add N new setting(s)**, or **Update settings & hotkeys** — which
merges and restarts. It only ever *adds* missing keys; values you've set are untouched,
so your vocabulary survives. Hotkey profiles are the exception: they're replaced, since a
stale profile list is exactly the problem being solved.

From a terminal instead:

```powershell
.\.venv\Scripts\python.exe flow.py --sync-config    # add missing settings
.\.venv\Scripts\python.exe flow.py --sync-hotkeys   # also reset hotkeys
```

| Setting | |
|---|---|
| `update_check` | `false` switches the whole thing off, checking included |
| `auto_update` | `false` to be asked rather than updated. Also the tray tick |
| `auto_update_idle_minutes` | How long a lull has to be before it restarts. Default 5 |
| `update_check_minutes` | How often it looks. Default 60 |

Needs `git` on PATH and a clone with a remote; without either, the menu says so and does
nothing.

The restart relaunches via `sys.executable`, which is the venv's `pythonw` even though a
stub launcher spawned the real interpreter — so the virtual environment survives.

```powershell
.\.venv\Scripts\python.exe install_startup.py            # launch at login
.\.venv\Scripts\python.exe install_startup.py --status
.\.venv\Scripts\python.exe install_startup.py --remove
```

That writes `JustSquawk.lnk` to your own Startup folder — no admin rights, no registry
keys, no scheduled task. You can delete it from Explorer by hand instead if you'd
rather not trust the script.

The shortcut runs **pythonw.exe**, so no console window appears. Everything that would
have been printed goes to `flow.log` instead, which is where to look if the tray icon
never shows up. `flow.log` is appended to, not truncated, and each run starts with a
timestamped `=== started ... ===` line.

`"tray": false` in config, or `--no-tray`, disables the icon — but don't do that if you
launch at login, or you'll have a running process with no way to reach it short of Task
Manager.

Two dependencies arrived with the tray: `pystray` and `pillow`. That's a deliberate
exception to this project's otherwise dependency-free approach — a Win32 tray icon needs
a window class, a window procedure and its own message loop, and hand-rolling that in
ctypes invites an icon that won't disappear on exit. Neither package sits in the path
that touches your keystrokes or clipboard; that stays pure ctypes.

Wait for `Ready`, then hold **Right Ctrl**, speak, and release. A rising beep means
the mic is live; a falling beep means it's stopped. Text is pasted at your cursor.
Ctrl+C to quit. All settings live in `config.json`.

Useful flags: `--model tiny.en` to try a different model without editing config,
`--save-audio` to keep each utterance in `samples/` for debugging a misrecognition,
`--no-overlay` for console output only.

## Start and stop cues

A soft rising pair of notes when the mic opens, falling when it closes. Hear every
option, no model loading involved:

```powershell
.\.venv\Scripts\python.exe sounds.py
```

| `"sound"` | |
|---|---|
| `soft` (default) | Generated sine pair, A4 → E5 rising and E5 → A4 falling |
| `beep` | The original `winsound.Beep` square wave |
| `system` | Windows notification sounds |
| `off` | Silence |

`"sound_volume"` defaults to `0.25`.

The original beep was harsh for three separate reasons, and all three needed fixing:
it was a square wave, it played at full volume, and it started and stopped instantly,
which puts an audible click at each edge. The replacement uses sine waves at low volume
with a raised-cosine attack and release, so the tone fades in and out instead of
snapping.

The audio is generated at runtime and written to two small WAVs under
`%TEMP%\justsquawk`, removed on exit. That indirection is forced rather than chosen:
`winsound` refuses `SND_MEMORY` together with `SND_ASYNC`, and playing from memory
*synchronously* costs over a second of overhead — long enough that the "you can speak
now" cue would arrive after you'd started speaking. Playing an async file returns in
under 30ms. Still no dependency beyond the standard library.

If playback ever fails, the app says so once in the console and `flow.log` rather than
falling silent.

The start tone still plays *after* the microphone stream is live, so it remains an
honest "go" signal rather than a decoration.

## The on-screen lozenge

A small pill appears at the bottom centre of the primary screen while dictation is
active, and hides itself when idle:

| State | Shows |
|---|---|
| Loading model | grey dot, at startup only |
| Listening | red breathing dot, plus a live input level meter |
| Transcribing | amber dot |
| Pasted | green dot, then hides after 1s |
| Error | red dot with the reason, then hides |

The level meter is the useful part: it moves with your actual voice, so a muted or
wrong-input mic is obvious immediately rather than after a failed transcription.

It's five small bars, right-aligned, and the label is measured with the real font and
trimmed to fit the space left over — so a long backend name can never run underneath it.
The bars are scaled in **decibels**, not raw amplitude: speech RMS sits around 0.02–0.1,
so a linear meter spends its whole life in the bottom bar or two and tells you nothing.
`LEVEL_FLOOR_DB` and `LEVEL_CEIL_DB` in `overlay.py` set the range, currently −48 dB
(quiet room) to −12 dB (talking firmly into the mic).

Two Windows flags make it safe to have on screen. `WS_EX_NOACTIVATE` stops it taking
keyboard focus — without that, our synthetic Ctrl+V would land in the lozenge instead
of your document, breaking the app rather than merely looking untidy. `WS_EX_TRANSPARENT`
makes it click-through so it can never intercept a mouse click. If either can't be
applied, the app prints a warning rather than degrading silently.

Tune with `overlay_offset_y` (pixels up from the bottom — raise it for a tall taskbar
or large display scaling) and `overlay_width`. Set `"overlay": false` to disable.
See it on its own with `.\.venv\Scripts\python.exe overlay.py`, which cycles every state.

### It follows your focus

The lozenge appears on whichever monitor holds the focused window, not always the
primary one. It uses `MonitorFromWindow` on the foreground window and centres itself in
that monitor's *work area*, so it sits above the taskbar wherever that screen keeps it.

The position is worked out each time it appears rather than every frame, so it can't
drift across screens mid-utterance. Set `"overlay_follow_focus": false` to pin it to
the primary monitor.

The overlay is `WS_EX_NOACTIVATE`, so it never becomes the foreground window and can
never mistake itself for the window you're dictating into.

One known gap: on a mixed-DPI setup — a 4K laptop panel beside a 1080p monitor, say —
the lozenge may be offset, because the process isn't per-monitor DPI aware. Making it so
would change how Tk scales the text, so it's not a one-line fix.

### The parrot

A 🦜 sits at the left of the lozenge, because the tool is called JustSquawk. Set
`"overlay_emoji"` to any other emoji, or `""` to remove it.

It's rendered with Pillow rather than handed to Tk as text: Tk draws through the
platform's monochrome text path, so an emoji arrives as a flat outline. Pillow reads the
colour layers out of Segoe UI Emoji, and the result is encoded as PNG, which Tk 8.6
loads natively. If any of that fails the lozenge simply appears without it.

## Why this shape

| Concern | How this addresses it |
|---|---|
| Transcripts leaving the machine | No network calls at runtime. Verifiable: add an outbound firewall block rule for `.venv\Scripts\python.exe` and confirm it still works. |
| Installing third-party software | No installer, service, driver or admin rights. A venv plus scripts you can read. The hotkey, clipboard and paste use `ctypes` against the Windows API directly, so there are no third-party packages in the path that touches your keystrokes. |
| Mic left listening | The stream is opened on key-down and closed on key-up. Windows' mic-in-use indicator is therefore honest about when we're recording. Audio is never written to disk unless you pass `--save-audio`. |
| Clipboard clobbered | Every clipboard format is snapshotted and restored ~0.4s after pasting, not just text. |
| Text landing in the wrong window | The focused window is recorded when you start speaking. If focus has moved by the time the text is ready, it goes to the clipboard instead of being pasted. |

## Measured performance on this laptop

Intel Core Ultra 7 165U, 15.5 GB RAM, integrated graphics only — no CUDA. Latency for
4.7s of audio, model already warm, int8 on CPU:

| Model | Threads | Latency | Speed | Warm load |
|---|---|---|---|---|
| tiny.en | auto | 0.91s | 5.1x realtime | ~1s |
| distil-small.en | auto | 3.58s | 1.3x | ~2.5s |
| **small.en** | **8** | **3.48s** | **1.3x** | **2.5s** |
| large-v3-turbo | 6 | 12.08s | 0.4x | 5.5s |
| distil-large-v3 | auto | 19.62s | 0.2x | ~6s |

Two findings worth keeping:

**Thread count matters and more is not better.** 14 threads is slower than 8. This is a
hybrid CPU — 2 performance cores and 8 slower efficiency ones — and CTranslate2's
automatic choice assumes homogeneous cores, so work spread onto E-cores leaves every
thread waiting on the slowest. Hence `cpu_threads: 8` in config.

**The large models are architecturally wrong for this chip, not just slow.** Whisper
decodes one token at a time, and a 15W part doesn't have the single-core clock for it.
`small.en` is the practical ceiling here; no amount of tuning brings turbo under 10s.

Accuracy is still unmeasured on real speech — see below.

## Backend scaling

From `scaling.py`, on synthetic speech. Latency generalises; the accuracy of these
clips does not.

| Audio | Whisper small.en | Parakeet TDT int8 | Moonshine base |
|---|---|---|---|
| 3s | 3.11s | 0.85s | **0.63s** |
| 6s | 2.97s | 1.23s | **0.76s** |
| 10s | 3.42s | 1.64s | **1.54s** |
| 15s | 5.58s | 4.28s | **3.98s** |
| 20s | 8.46s | 4.67s | **4.07s** |
| 25s | 8.16s | 5.57s | **5.21s** |
| 30s | 9.83s | 6.62s | **5.94s** |

**Moonshine is fastest at every length measured, Parakeet second, Whisper slowest
throughout.** Whisper's curve is flatter — it grows ~3x for 10x the audio, against
roughly linear growth for the other two — but it starts so much higher that it never
catches up inside 30 seconds. Any crossover is beyond the measured range and beyond
normal dictation length, so treat it as extrapolation rather than fact.

**Treat the absolute numbers as indicative only.** Repeat runs of the identical 15s
clip gave Moonshine 2.03s and 3.98s — a 2x spread. This is a 15W chip sharing a laptop
with VS Code, Slack, Chrome and Teams, and inference latency moves with whatever else
is running. The *ordering* was stable across runs; the magnitudes were not.

The corollary matters in practice: dictating during a busy call will be slower than
any table here suggests.

## If the hotkey doesn't seem to work

```powershell
.\.venv\Scripts\python.exe keycheck.py
```

Runs an automatic check that synthesises a keypress and confirms we detect it, then
watches for 30s and prints the virtual-key code of every key you press. If Right Ctrl
reports `0xA3`, detection is working and the problem is that `flow.py` wasn't listening.

Things to confirm, in the order they usually go wrong:

- The console must show `Hold RIGHT CTRL and speak` — before that line appears, the
  model is still loading and keypresses are ignored.
- Hold the key for at least 0.3s. Shorter is discarded as an accidental tap, though
  the console still says `too short, ignoring`.
- It's Right Ctrl *on its own*, not Ctrl combined with anything.
- You should hear a rising beep. No beep means the app isn't listening.

`keycheck.py --hold 2.0` synthesises the hotkey held down, which drives a running
`flow.py` without a human at the keyboard — useful for testing the whole pipeline.
Pair it with `config.test.json`, which disables pasting so an automated test can't
inject text into whatever window has focus.

## Publishing to GitHub

The repository is set up and everything is staged. What's deliberately **not** tracked:

| Excluded | Why |
|---|---|
| `config.json` | Your vocabulary, colleagues' names, device indices. `config.example.json` ships instead. |
| `dictation_log.jsonl` | Everything you've dictated. |
| `flow.log` | Console output, including anything a crash printed. |
| `samples/` | Recordings of your voice. |
| `results.md`, `results.json` | Benchmark output, specific to one machine. |
| `.venv/` | Hardcodes absolute paths; useless on another machine. |

Verify before pushing, every time:

```powershell
git status --short          # nothing unexpected
git check-ignore -v config.json dictation_log.jsonl flow.log
```

Then:

```powershell
git commit -m "Local dictation hotkey for Windows"
gh repo create <name> --public --source=. --push
```

`gh repo create --private` if you'd rather share by invitation. For friends on other
machines, a private repo plus `setup.ps1` is the whole distribution story.

### What a recipient does

```powershell
git clone <url>
cd <folder>
powershell -ExecutionPolicy Bypass -File setup.ps1
```

That builds the environment, creates `config.json` from the example, downloads ~1.1 GB
of models and runs the self-tests. They need Python 3.11+ and Windows. No admin rights.

### Model licensing

No model weights are in the repository — each downloads from Hugging Face on first use.
But if you publish this, the models it pulls are separately licensed by NVIDIA and
OpenAI respectively, and **worth checking yourself** rather than taking my word for it,
particularly if anyone might use it commercially. `LICENSE` notes this; the MIT terms
there cover only the code in this repository.

## Sharing this with someone else

```powershell
powershell -ExecutionPolicy Bypass -File setup.ps1
powershell -ExecutionPolicy Bypass -File setup.ps1 -WithMoonshine   # optional 3rd backend
```

Send the folder **excluding `.venv` and `samples/`** — that's 252 KB of scripts.
`setup.ps1` builds the environment on the recipient's machine, downloads the models
and runs the self-tests. It needs no admin rights.

What they need and what it costs:

| | |
|---|---|
| Python 3.11+ | The per-user installer from python.org needs no admin |
| Disk, environment | ~330 MB, or ~650 MB with `-WithMoonshine` |
| Disk, models | ~1.1 GB, downloaded on first run into their user profile |
| Platform | Windows only — the hotkey, clipboard and paste all use Win32 |

**Never copy `.venv`.** It hardcodes absolute paths and won't work elsewhere.

**They should edit `config.json`.** `setup.ps1` creates it from `config.example.json`,
which ships with an empty `vocabulary`. Adding your own jargon and colleagues' names is
what makes Whisper accurate on them, and `input_device` may need setting.

### Honest limits on sharing

Fine for a technically comfortable colleague. Awkward for anyone else, for reasons
that aren't really fixable:

- **Running a PowerShell setup script and a Python app is a real barrier** for most
  people, however good the script is.
- **Packaging it as a single .exe reintroduces the problem it was built to solve.**
  PyInstaller would remove the Python prerequisite, but produces a large unsigned
  executable — and an unsigned binary of unknown provenance is *harder* to justify to
  IT than a commercial tool with a compliance page, not easier.
- **You become the support desk.** There are no updates and no vendor. When a
  dependency update breaks it, the person who shared it does the fixing.
- **Distributing it may need a conversation with IT anyway.** It records audio and
  synthesises keystrokes into other applications. The data never leaves the machine,
  which is the substantive point, but informally distributing such a tool across an
  organisation is a different question from running your own.

### Disk footprint

The model cache in `~/.cache/huggingface/hub` now holds only what's in use:

```
models--istupakov--parakeet-tdt-0.6b-v2-onnx     631 MB
models--Systran--faster-whisper-small.en         464 MB
```

Anything a benchmark needs re-downloads automatically, so `benchmark.py` and
`scaling.py` still work; they'll just be slow the first time.

The environment is ~330 MB. `-WithMoonshine` roughly doubles that, because the package
drags in librosa, numba, llvmlite, scipy and scikit-learn — about 320 MB for one
optional backend.

## Which backends ship

Parakeet and Whisper are installed and enabled. **Moonshine is neither**, but the code
for it remains, so it's two steps to add:

1. `pip install useful-moonshine-onnx`, or re-run `setup.ps1 -WithMoonshine`
2. Add its profile to `config.json` — the exact line is in the comment there

`backends.py` imports each backend lazily inside its constructor, so an uninstalled one
costs nothing: `flow.py` reports which profile it couldn't load and carries on with the
rest, rather than failing to start.

It's excluded by default because it invented a sentence that was never spoken during
testing. It was also marginally the fastest, so it may suit throwaway notes — just not
anything you'd send to someone.

## Checking whether it's already running

One running app shows up as **two processes**, which is misleading if you're hunting
for duplicates. The venv's `Scripts\pythonw.exe` is a stub that launches the base
interpreter as a child, so you see both:

```
PID 42756  .venv\Scripts\pythonw.exe flow.py        <- stub
PID 2840   ...\Python312\pythonw.exe flow.py        <- the actual app, child of 42756
```

Only the child runs your code. To count real instances, count the ones whose parent
isn't also a `pythonw.exe` running `flow.py`:

```powershell
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
  Where-Object { $_.CommandLine -like '*flow.py*' } |
  Select-Object ProcessId, ParentProcessId, CommandLine
```

Genuine duplicates are worth avoiding — both would answer the hotkey and both would
paste. The tray icon is the simpler check: two icons means two apps.

## Microphone timing

The host API buffers before delivering its first callback, so audio from the moment
you press the key can be lost. Measured with `audio_latency.py` on this machine:

| Configuration | Lost at start |
|---|---|
| MME default | 128ms |
| `latency='low'` | 115ms |
| DirectSound | 137ms |
| WASAPI at 16 kHz | fails — the device rejects that sample rate |
| Reused stream, after first use | 24ms |

`mic_mode` in config chooses the trade-off:

- **`on_demand`** (default) opens the mic on key-down and closes it on key-up, so
  Windows' mic-in-use indicator is truthful about exactly when we're listening. Costs
  ~130ms at the start. Waiting for the beep covers it in practice, since human reaction
  time exceeds the loss.
- **`warm`** keeps one stream open for the life of the process — captures the full
  utterance, but the mic indicator stays permanently lit.

`tail_ms` (default 120) waits for in-flight buffers after you release, which stops the
last word being clipped too. Verified end-to-end: holding the key for exactly 2.0s now
captures 1.8–1.9s in `on_demand` and a full 2.0s in `warm`, against 1.6s before.

## Limitations, honestly

- **Clipboard restore skips GDI-object formats.** Bitmaps, palettes and metafiles are
  GDI handles rather than memory blocks, so they aren't snapshotted. Images copied by
  normal applications also carry `CF_DIB`, which *is* restored, so a picture survives in
  practice. The snapshot is capped at 16 MB — a very large spreadsheet selection may not
  be fully preserved.
- **Won't work over an elevated window.** `GetAsyncKeyState` and `SendInput` can't reach
  a process running as administrator. Nothing to be done short of running as admin too.
- **Right Ctrl isn't suppressed.** We poll rather than hook, so the app with focus also
  sees Ctrl held. Harmless alone, but don't pick a trigger key that types something.
- **First word can clip** if you speak the instant you press. Wait for the beep.
- **Filler stripping is blunt.** `fillers` in config is a plain word list. Keep it to
  genuine noise — anything meaningful in context will be removed wherever it appears.
- **The lozenge only appears on the primary monitor.** It doesn't follow the focused
  window to another screen.

## Benchmarking

```powershell
.\.venv\Scripts\python.exe record_sample.py   # read the two passages aloud
.\.venv\Scripts\python.exe benchmark.py       # time and score every model
.\.venv\Scripts\python.exe threads_sweep.py   # find the best thread count
.\.venv\Scripts\python.exe selftest.py        # check the plumbing
```

`record_sample.py` records you reading the fixed passages in `passages/`. Because the
expected text is known, `benchmark.py` scores word error rate against it rather than
relying on impressions.

**`samples/tts.wav` is Windows text-to-speech, used to validate the harness. Its latency
figures are representative; its accuracy figures are not** — every model scored 0.0% WER
on it, which tells you only that synthetic speech is too clean to discriminate. Real
accuracy numbers need your voice.

## Layout

```
flow.py             the app
config.json         hotkeys, backends, vocabulary, replacements, overlay, tray
config.test.json    diagnostic config with pasting disabled
backends.py         Whisper / Parakeet / Moonshine behind one interface
win_input.py        keyboard polling, clipboard, synthetic Ctrl+V/Ctrl+C (ctypes only)
overlay.py          the status lozenge and the correction prompt (tkinter)
tray.py             notification-area icon and menu
cleanup.py          filler stripping, replacements, capitalisation
live.py             transcribing while you are still talking
trial.py            Parakeet, whole and live, against Nano on your recordings
corrections.py      learned rules, sound-alike matching, the dictionary guard
words_en.txt.gz     370k English words — what the guard protects
dryrun.py           what corrections would have done to dictation already recorded
sounds.py           generated start and stop tones
updates.py          check GitHub for newer commits, pull and restart
install_startup.py  add or remove the login shortcut
paths.py            where settings live, from source and when installed
packaging/          the program and installer build, run by .github/workflows
selftest.py         plumbing checks that need no mic
keycheck.py         diagnose a hotkey that isn't triggering
audio_latency.py    measure how much audio the mic loses at the start
benchmark.py        latency + word error rate per Whisper model
scaling.py          how each backend's latency grows with utterance length
threads_sweep.py    thread count tuning
compare.py          summarise dictation_log.jsonl; score against a passage
wer.py              word error rate, shared by benchmark.py and compare.py
passages/           fixed text to read, so accuracy is measurable
samples/            recorded audio (gitignored — it's your voice)
flow.log            console output, especially when launched without a console
```

## Possible next steps

1. **Measure accuracy on your voice.** Everything else is guesswork until then. If
   `small.en` misreads work vocabulary too often, extend `vocabulary` in config before
   concluding the model is wrong — hotword biasing is cheap and often enough.
2. **Purpose-built ASR.** Moonshine and Parakeet are designed for short on-device
   dictation and skip Whisper's expensive token-by-token decode. Plausibly both faster
   *and* more accurate than `small.en` here. Still local, still pip-installable.
3. **OpenVINO offload** to the NPU and Arc iGPU in this chip. Potentially a large
   speedup, but materially more setup and more to break.
4. **Tray icon** instead of a console window, plus a Startup shortcut for launch at login.
