r"""Fix the words dictation reliably gets wrong, without wrecking the rest.

Two mechanisms, learned from the same gesture. Flag a mistake once and you get:

  an exact rule     "hezmond hall" -> "Hesmondhalgh", for the mistake actually
                    seen. Deterministic, and the only thing that can fix a
                    mangling too far from the real word to sound like it.

  a listed term     "Hesmondhalgh" joins a list of your own words. Anything that
                    *sounds* like a listed term is corrected too, so the next
                    mangling is caught without having been seen first.

The second one is where the danger is, and it is worth being precise about why.
A blanket replacement of "it" with "IT" would ruin every sentence you dictate.
The failure is not replacement itself - it is replacing a token that had a
perfectly good reading. So:

  Nothing that appears in an English dictionary is ever touched.

"hezmond" is not a word, so it can be corrected. "it" is a word, so no rule and
no phonetic match can ever change it. That is mechanical rather than a judgement
call, which is the point: it holds for words nobody anticipated.

Sound-alike matching is deliberately conservative on top of that. A run of words
must be a close phonetic match to a listed term, must contain at least one token
that is not English, and must not itself be an English word or phrase.
"""

import gzip
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).parent
CORRECTIONS = ROOT / "corrections.json"
WORDLIST = ROOT / "words_en.txt.gz"

# How alike a phrase and a listed term must sound before anything is changed.
# The residual risk this cannot remove: a real name that genuinely sounds like a
# listed term. "Hammond Hall" scores 0.92 against "Hesmondhalgh" - one consonant
# apart - so a threshold low enough to catch mishearings is also low enough to
# catch that. Hence dryrun.py, which reports what any threshold would have done
# to utterances you have already recorded, and the change log, which makes an
# over-correction visible rather than silent.
THRESHOLD = 0.90

# The longest run of words considered as one candidate. "hesmondhalgh" comes back
# as "hezmond hall" - two tokens - and three is enough headroom for a name broken
# into more pieces than that.
MAX_SPAN = 3

# British spellings missing from the word list are still English. Rather than
# patching the list, fall back to the American form before declaring a word
# unknown - a handful of -ise/-our endings, not a general transformation.
_BRITISH = (("isation", "ization"), ("isations", "izations"),
            ("ise", "ize"), ("ises", "izes"), ("ised", "ized"), ("ising", "izing"),
            ("yse", "yze"), ("ysed", "yzed"), ("ysing", "yzing"),
            ("our", "or"), ("ours", "ors"), ("oured", "ored"),
            ("re", "er"), ("res", "ers"))


def _load_words():
    """The English dictionary, read once and kept. ~370k words, about 30 MB."""
    try:
        with gzip.open(WORDLIST, "rt", encoding="utf-8") as handle:
            return frozenset(line.strip() for line in handle if line.strip())
    except OSError as exc:
        print(f"  ! no word list ({exc}) - sound-alike matching disabled")
        return frozenset()


_WORDS = None


def english_words():
    global _WORDS
    if _WORDS is None:
        _WORDS = _load_words()
    return _WORDS


def is_english(word):
    """Is this a real word, and therefore never to be corrected?"""
    word = word.lower().strip("'")
    if not word:
        return True  # punctuation is not ours to touch
    if len(word) == 1:
        # "I" and "a" are words, and every other single letter is an initial.
        # Treating them as unknown let "but I" pose as a mistranscription of an
        # acronym, which is how this was found.
        return True
    words = english_words()
    if not words:
        return True  # no dictionary means no guard, so change nothing
    if word in words:
        return True
    # Possessives and plurals of known words.
    for suffix in ("'s", "s"):
        if word.endswith(suffix) and word[: -len(suffix)] in words:
            return True
    for british, american in _BRITISH:
        if word.endswith(british) and word[: -len(british)] + american in words:
            return True
    return False


# --------------------------------------------------------------- phonetics

# Ordered rewrites reducing a word to how it sounds. Not full Metaphone: this
# only has to bring two spellings of the same sound together, and the comparison
# afterwards is fuzzy anyway. Order matters - digraphs must go before the single
# letters they contain.
_SOUNDS = [
    (r"^x", "z"), (r"^wr", "r"), (r"^kn", "n"), (r"^gn", "n"), (r"^pn", "n"),
    (r"^ps", "s"), (r"^mb", "m"),
    (r"ough$", "o"), (r"augh$", "a"), (r"gh$", ""), (r"igh", "i"),
    (r"tch", "ch"), (r"sch", "sk"), (r"sh", "x"), (r"ch", "x"), (r"ph", "f"),
    (r"th", "0"), (r"wh", "w"), (r"ck", "k"), (r"qu", "kw"), (r"q", "k"),
    (r"dg", "j"), (r"gh", "g"), (r"gn", "n"), (r"kn", "n"),
    (r"ce", "se"), (r"ci", "si"), (r"cy", "sy"), (r"c", "k"),
    (r"x", "ks"), (r"z", "s"), (r"v", "f"), (r"y", "i"),
]


def sounds_like(text):
    """A rough phonetic key. Same sound in, same key out - usually.

    Vowels survive only as a single placeholder after the first letter, because
    they are what varies most between a name and someone's attempt at spelling
    it, while the consonant skeleton is what makes it recognisable.
    """
    word = re.sub(r"[^a-z]", "", text.lower())
    if not word:
        return ""
    for pattern, replacement in _SOUNDS:
        word = re.sub(pattern, replacement, word)
    first, rest = word[0], word[1:]
    rest = re.sub(r"[aeiou]+", "", rest)
    key = first + rest
    return re.sub(r"(.)\1+", r"\1", key)  # doubled letters sound single


def similarity(a, b):
    """0..1 on how alike two phrases sound."""
    ka, kb = sounds_like(a), sounds_like(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    return SequenceMatcher(None, ka, kb).ratio()


# --------------------------------------------------------------- the store

_TOKEN = re.compile(r"[A-Za-z][A-Za-z']*")


def worth_matching(term):
    """Is this term unusual enough to be matched by sound?

    "BIT" is not, however much you want it capitalised: it sounds exactly like
    "bit", so nothing can tell them apart, and a term whose sound is an ordinary
    word will capture ordinary sentences. Found by dry run - "but I" scored a
    perfect phonetic match against "BIT" and rewrote four real utterances.

    Such terms are still useful as Whisper hotwords, and can still be fixed by an
    exact rule. They just cannot drive sound-alike matching.
    """
    tokens = _TOKEN.findall(term)
    return bool(tokens) and any(not is_english(t) for t in tokens)


class Change:
    """One edit made to a transcript, so it can be shown and questioned."""

    def __init__(self, before, after, kind):
        self.before, self.after, self.kind = before, after, kind

    def __repr__(self):
        return f"{self.before!r} -> {self.after!r} ({self.kind})"


class Corrections:
    """Learned rules and terms, and the code that applies them.

    Rules and terms are kept in corrections.json, which is gitignored: what your
    dictation gets wrong is as personal as your vocabulary list.
    """

    def __init__(self, path=CORRECTIONS, extra_terms=(), threshold=THRESHOLD):
        self.path = Path(path)
        self.threshold = threshold
        self.rules = {}          # lowercased wrong phrase -> right phrase
        self.terms = []          # correct spellings, phonetically matched
        self.load()
        # config's vocabulary list joins the same pool: someone who has already
        # listed their jargon should not have to flag it a second time. It goes
        # through the same filter learn() applies, so a vocabulary entry cannot
        # do what a flagged correction would have been refused for.
        self.skipped = []
        for term in extra_terms:
            if not term or term in self.terms:
                continue
            if worth_matching(term):
                self.terms.append(term)
            else:
                self.skipped.append(term)

    # ------------------------------------------------------------- storage

    def load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            return
        rules = data.get("rules", {})
        if isinstance(rules, dict):
            self.rules = {str(k).lower(): str(v) for k, v in rules.items()}
        terms = data.get("terms", [])
        if isinstance(terms, list):
            self.terms = [str(t) for t in terms if str(t).strip()]

    def save(self):
        try:
            self.path.write_text(json.dumps(
                {"_comment": "Learned from the flag hotkey. Delete anything that "
                             "over-corrects; the tray menu can do it for you.",
                 "rules": self.rules, "terms": self.terms},
                indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            return True
        except OSError as exc:
            print(f"  ! could not save corrections: {exc}")
            return False

    # ------------------------------------------------------------- learning

    def learn(self, wrong, right):
        """Record one flagged mistake. Returns (ok, message) for the user.

        Refuses to learn a rule whose left-hand side is ordinary English, which
        is the one case where an exact rule could do real damage: a rule turning
        "it" into "IT" would fire in every sentence.
        """
        wrong, right = " ".join(wrong.split()), " ".join(right.split())
        if not wrong or not right:
            return False, "Nothing to learn from an empty correction."
        if wrong.lower() == right.lower():
            return False, "Those are the same."
        if len(wrong) > 120 or len(right) > 120:
            return False, "That's too long to be a word - select just the mistake."

        # Console output stays ASCII: a cp1252 terminal raises on smart quotes
        # and arrows, and a crash while reporting success is a poor trade for
        # nicer punctuation.
        tokens = _TOKEN.findall(wrong)
        if tokens and all(is_english(t) for t in tokens):
            return False, (f'"{wrong}" is ordinary English, so a rule for it '
                           f'would fire in sentences where you meant it. '
                           f'Not learned.')

        self.rules[wrong.lower()] = right
        learned = ["the exact mistake"]
        # The corrected spelling itself is worth listing only if it is unusual;
        # listing a dictionary word would let it capture ordinary sentences.
        if right not in self.terms and worth_matching(right):
            self.terms.append(right)
            learned.append("similar mistakes")
        self.save()
        return True, f'Learned "{wrong}" -> "{right}" ({" and ".join(learned)}).'

    def forget(self, wrong):
        removed = self.rules.pop(wrong.lower(), None)
        if removed is not None:
            self.terms = [t for t in self.terms if t != removed]
            self.save()
        return removed is not None

    # ------------------------------------------------------------- applying

    def apply(self, text, extra_terms=()):
        """Correct a transcript. Returns (text, [Change]).

        extra_terms is for context that lives only as long as one utterance -
        words read off the screen, say - which are matched but never stored.
        """
        changes = []
        text = self._apply_rules(text, changes)
        terms = list(self.terms) + [t for t in extra_terms if t]
        if terms:
            text = self._apply_sounds(text, terms, changes)
        return text, changes

    def _apply_rules(self, text, changes):
        for wrong, right in self.rules.items():
            pattern = re.compile(rf"\b{re.escape(wrong)}\b", re.IGNORECASE)
            found = pattern.search(text)
            if found:
                changes.append(Change(found.group(0), right, "rule"))
                text = pattern.sub(right.replace("\\", "\\\\"), text)
        return text

    def _apply_sounds(self, text, terms, changes):
        """Replace runs of words that sound like a listed term.

        Longest runs first: "hezmond hall" should be recognised as one name
        rather than "hezmond" alone being matched and "hall" left behind.
        """
        spans = [(m.start(), m.end(), m.group(0))
                 for m in _TOKEN.finditer(text)]
        if not spans:
            return text

        replacements = []   # (start, end, new text)
        taken = set()
        for width in range(MAX_SPAN, 0, -1):
            for i in range(len(spans) - width + 1):
                if any(j in taken for j in range(i, i + width)):
                    continue
                window = spans[i:i + width]
                phrase = text[window[0][0]:window[-1][1]]
                words = [w for _, _, w in window]
                # A name does not straddle a full stop. "bit. I" matched "BIT"
                # before this, by treating the end of one sentence and the start
                # of the next as a single phrase.
                if any(c in phrase for c in ".!?;:\n"):
                    continue
                if not self._correctable(phrase, words):
                    continue
                best, score = self._closest(phrase, terms)
                if best is None or best.lower() == phrase.lower():
                    continue
                replacements.append((window[0][0], window[-1][1], best))
                changes.append(Change(phrase, best, f"sounds alike {score:.2f}"))
                taken.update(range(i, i + width))

        for start, end, new in sorted(replacements, reverse=True):
            text = text[:start] + new + text[end:]
        return text

    def _correctable(self, phrase, words):
        """The guard. Everything ordinary is protected here, not later."""
        # Something in here must be a word that does not exist, and it has to
        # carry some weight: a two-letter fragment is not evidence that the
        # phrase around it was misheard.
        if not any(len(word) >= 3 and not is_english(word) for word in words):
            return False
        # A hyphen-free run that is itself a word, e.g. "wellbeing".
        if is_english(phrase.replace(" ", "")):
            return False
        # Single letters and initials are too short to match meaningfully.
        return len(phrase.replace(" ", "")) >= 4

    def _closest(self, phrase, terms):
        best, score = None, 0.0
        for term in terms:
            ratio = similarity(phrase, term)
            if ratio > score:
                best, score = term, ratio
        return (best, score) if score >= self.threshold else (None, score)
