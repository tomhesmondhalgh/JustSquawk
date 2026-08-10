r"""What would corrections have done to dictation you have already recorded?

The whole point of the guard is that it protects words nobody thought to
anticipate, and the only honest way to check that is against real sentences
rather than examples chosen to make it look good.

    python dryrun.py --term Hesmondhalgh
    python dryrun.py --term Hesmondhalgh --threshold 0.84
    python dryrun.py --sweep

Reads dictation_log.jsonl, applies the rules and terms you have, and prints every
change it would make with enough of the sentence around it to judge. Changes
nothing: no file is written and live dictation is unaffected.

--sweep is the useful one before choosing a threshold. It counts the changes each
setting would make, which is how you find the point where it starts reaching for
things it should leave alone.
"""

import argparse
import json
from pathlib import Path

import corrections as corrections_module

ROOT = Path(__file__).parent
LOG = ROOT / "dictation_log.jsonl"
CONTEXT = 46  # characters either side of a change, so it can be judged in place


def load_utterances(path=LOG):
    rows = []
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SystemExit(f"No dictation log to test against: {exc}")
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("text"):
            rows.append(row)
    return rows


def show(text, change):
    """One change, in the sentence it appears in."""
    where = text.find(change.before)
    if where < 0:
        return f"      {change.before!r} -> {change.after!r}"
    start, end = max(0, where - CONTEXT), where + len(change.before) + CONTEXT
    before = ("..." if start else "") + text[start:where]
    after = text[where + len(change.before):end] + ("..." if end < len(text) else "")
    # ASCII only: this prints to a console, and cp1252 raises on anything else.
    return (f"      {before}[{change.before} -> {change.after}]{after}"
            .replace("\n", " "))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--term", action="append", default=[],
                    help="a correct spelling to test, repeatable")
    ap.add_argument("--threshold", type=float,
                    default=corrections_module.THRESHOLD)
    ap.add_argument("--sweep", action="store_true",
                    help="count changes at a range of thresholds instead")
    ap.add_argument("--log", default=str(LOG))
    ap.add_argument("--no-vocabulary", action="store_true",
                    help="ignore config.json's vocabulary list")
    args = ap.parse_args()

    # The live app feeds config's vocabulary into the same pool, so a dry run
    # that ignored it would be testing something other than what runs.
    terms = list(args.term)
    if not args.no_vocabulary:
        try:
            config = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
            terms += [t for t in config.get("vocabulary", []) if t not in terms]
        except (OSError, json.JSONDecodeError):
            pass

    rows = load_utterances(args.log)
    words = sum(len(r["text"].split()) for r in rows)
    print(f"{len(rows)} utterances, {words} words, "
          f"{rows[0]['time'][:10]} to {rows[-1]['time'][:10]}")

    store = corrections_module.Corrections(extra_terms=terms)
    if not store.rules and not store.terms:
        raise SystemExit("Nothing to test: no learned rules, and no --term given.")
    print(f"{len(store.rules)} rule(s), {len(store.terms)} term(s): "
          f"{', '.join(store.terms) or 'none'}")
    print(f"dictionary: {len(corrections_module.english_words())} words\n")

    if args.sweep:
        print("  threshold   changes   utterances touched")
        for step in range(78, 99, 2):
            threshold = step / 100
            store.threshold = threshold
            total = touched = 0
            for row in rows:
                _, changes = store.apply(row["text"])
                total += len(changes)
                touched += bool(changes)
            print(f"  {threshold:>9.2f}   {total:>7}   {touched:>18}")
        print("\nA count that climbs steeply is the point where it has started")
        print("reaching for ordinary words. Run without --sweep to read them.")
        return

    store.threshold = args.threshold
    print(f"threshold {args.threshold}\n")
    total = 0
    for row in rows:
        text = row["text"]
        new, changes = store.apply(text)
        if not changes:
            continue
        total += len(changes)
        print(f"  {row['time'][:16]}  {row.get('backend', '?')}")
        for change in changes:
            print(show(text, change))
        print()

    print(f"{total} change(s) across {len(rows)} utterances.")
    if not total:
        print("Nothing matched. Either it gets these right, or the log predates")
        print("the mistakes you are trying to fix.")
    else:
        print("Read every one. A single wrong change here is worth more attention")
        print("than ten right ones - it is the failure mode that erodes trust.")


if __name__ == "__main__":
    main()
