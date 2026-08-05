r"""Summarise dictation_log.jsonl so a week of real use tells you which backend wins.

Benchmarks measure the wrong thing: they use fixed passages read carefully. This
reads what you actually dictated during work, which is the only fair comparison.

    python compare.py
    python compare.py --recent 50
    python compare.py --texts          # show transcripts side by side by length
"""

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).parent
LOG = ROOT / "dictation_log.jsonl"


def load(path, recent=None):
    if not path.exists():
        raise SystemExit(f"No log at {path}. Use flow.py for a while first.")
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a partial final line from a killed process
    return rows[-recent:] if recent else rows


def bucket(seconds):
    if seconds < 5:
        return "under 5s"
    if seconds < 12:
        return "5-12s"
    if seconds < 25:
        return "12-25s"
    return "over 25s"


BUCKETS = ["under 5s", "5-12s", "12-25s", "over 25s"]


# Things a transcript of passages/diagnostic.txt should contain, and the wrong
# answers actually seen from these models. Checked as substrings on the raw text,
# because casing and punctuation are exactly what WER throws away.
DIAGNOSTIC_CHECKS = [
    ("DfE",             ["DFE", "D F E", "dfe", "DFE."],      "mixed-case acronym"),
    ("RCT",             ["R C T", "rct"],                      "acronym"),
    ("EAST",            ["East framework", "east"],            "acronym as a word"),
    ("BIT",             ["bit ran", "Bit ran"],                "acronym that is also a word"),
    ("VAT",             ["vat", "V A T"],                      "acronym"),
    ("attrition",       ["nutrition"],                         "known confusion"),
    ("1,240",           ["1240", "one thousand"],              "thousands separator"),
    ("14.5%",           ["14.5 percent", "145"],               "decimal percentage"),
    ("9%",              ["9 percent"],                         "percentage"),
    ("£2.3 million",    ["2.3 million pounds", "$2.3"],        "currency symbol"),
    ("3rd of March",    ["third of March"],                    "ordinal date"),
    ("18th of April",   ["eighteenth of April"],               "ordinal date"),
    ("half past four",  [],                                    "spoken time"),
    ("pre-registered",  ["pre registered", "preregistered"],    "hyphenated compound"),
    ("randomisation",   ["randomization"],                      "British spelling"),
    (":",               [],                                     "colon before a list"),
    (";",               [],                                     "semicolon between list items"),
    ("?",               [],                                     "question mark at the end"),
]


def score_against_reference(path, by_backend):
    """Compare each backend's best attempt at a known passage."""
    from wer import diff_words, word_error_rate

    if not path.exists():
        print(f"\nNo reference at {path}")
        return
    reference = path.read_text(encoding="utf-8").strip()
    ref_words = len(reference.split())

    print(f"\nScored against {path.name} ({ref_words} words):")
    print(f"  {'backend':<12} {'WER':>7} {'checks':>9}  worst misses")
    for name, group in sorted(by_backend.items()):
        # The attempt closest in length is the one most likely to be this passage.
        candidates = [r for r in group if r.get("text")]
        if not candidates:
            print(f"  {name:<12} no transcripts logged")
            continue
        best = min(candidates, key=lambda r: abs(len(r["text"].split()) - ref_words))
        text = best["text"]

        rate = word_error_rate(reference, text)
        passed, failed = 0, []
        for expected, wrong, why in DIAGNOSTIC_CHECKS:
            if expected in text:
                passed += 1
            else:
                got = next((w for w in wrong if w in text), None)
                failed.append(f"{expected}{f' -> {got}' if got else ' missing'} ({why})")
        print(f"  {name:<12} {rate:>6.1%} {passed:>4}/{len(DIAGNOSTIC_CHECKS)}  "
              f"{failed[0] if failed else 'all present'}")
        for item in failed[1:]:
            print(f"  {'':<12} {'':>6} {'':>9}  {item}")

        missing, spurious = diff_words(reference, text)
        if missing or spurious:
            print(f"  {'':<12} words missing: {', '.join(missing[:6]) or 'none'}")
            print(f"  {'':<12} words invented: {', '.join(spurious[:6]) or 'none'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recent", type=int, help="only the last N utterances")
    ap.add_argument("--texts", action="store_true", help="print transcripts")
    ap.add_argument("--reference", metavar="FILE",
                    help="score utterances against a known passage, e.g. "
                         "passages/diagnostic.txt")
    args = ap.parse_args()

    rows = load(LOG, args.recent)
    if not rows:
        raise SystemExit("Log is empty.")

    by_backend = defaultdict(list)
    for row in rows:
        by_backend[row.get("backend", "?")].append(row)

    print(f"{len(rows)} utterances across {len(by_backend)} backend(s)\n")

    print("Overall:")
    print(f"  {'backend':<12} {'uses':>5} {'median':>9} {'worst':>8} "
          f"{'median speed':>13} {'words':>7}")
    for name, group in sorted(by_backend.items()):
        latencies = [r["latency_s"] for r in group if r.get("latency_s")]
        speeds = [r["speed_x"] for r in group if r.get("speed_x")]
        words = sum(r.get("words", 0) for r in group)
        if not latencies:
            continue
        print(f"  {name:<12} {len(group):>5} {statistics.median(latencies):>8.2f}s "
              f"{max(latencies):>7.2f}s {statistics.median(speeds):>12.1f}x "
              f"{words:>7}")

    # Latency by utterance length is the interesting cut: the backends have
    # different shapes, so which one wins depends on how long you talk.
    print("\nMedian latency by utterance length:")
    header = f"  {'backend':<12}" + "".join(f"{b:>12}" for b in BUCKETS)
    print(header)
    for name, group in sorted(by_backend.items()):
        row = f"  {name:<12}"
        for b in BUCKETS:
            vals = [r["latency_s"] for r in group
                    if r.get("audio_s") and bucket(r["audio_s"]) == b]
            row += f"{statistics.median(vals):>11.2f}s" if vals else f"{'-':>12}"
        print(row)

    print("\nPunctuation density (marks per 100 words) - a rough proxy for how")
    print("much tidying each backend leaves you:")
    for name, group in sorted(by_backend.items()):
        texts = [r.get("text", "") for r in group if r.get("text")]
        if not texts:
            print(f"  {name:<12} no transcripts logged")
            continue
        words = sum(len(t.split()) for t in texts)
        marks = sum(t.count(c) for t in texts for c in ".,;:?!-")
        commas = sum(t.count(",") for t in texts)
        print(f"  {name:<12} {marks / max(words, 1) * 100:5.1f} marks   "
              f"{commas / max(words, 1) * 100:5.1f} commas   ({words} words)")

    if args.reference:
        score_against_reference(Path(args.reference), by_backend)

    if args.texts:
        print("\nTranscripts, longest first:")
        for row in sorted(rows, key=lambda r: -(r.get("audio_s") or 0)):
            if not row.get("text"):
                continue
            print(f"\n  [{row.get('backend')}] {row.get('audio_s')}s audio, "
                  f"{row.get('latency_s')}s latency")
            print(f"  {row['text']}")

    print("\nNote: this compares latency and punctuation habits, not correctness.")
    print("Only you can judge which transcripts needed less fixing.")


if __name__ == "__main__":
    main()
