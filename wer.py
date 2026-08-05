r"""Word error rate, shared by benchmark.py and compare.py.

Scores words, not formatting: the reference and hypothesis are lowercased and
stripped of punctuation first. That is the conventional definition, but it means
WER is blind to exactly the thing that most annoys you in practice - a transcript
with every word right and no punctuation scores 0%. Check punctuation separately.
"""

import re


def normalise(text):
    text = text.lower().replace("-", " ")
    text = re.sub(r"[^a-z0-9' ]+", " ", text)
    return text.split()


def word_error_rate(reference, hypothesis):
    """Levenshtein distance over words, divided by reference length."""
    ref, hyp = normalise(reference), normalise(hypothesis)
    if not ref:
        return 0.0
    row = list(range(len(hyp) + 1))
    for i in range(1, len(ref) + 1):
        prev, row[0] = row[0], i
        for j in range(1, len(hyp) + 1):
            cur = row[j]
            row[j] = min(row[j] + 1, row[j - 1] + 1, prev + (ref[i - 1] != hyp[j - 1]))
            prev = cur
    return row[len(hyp)] / len(ref)


def diff_words(reference, hypothesis):
    """Which reference words went missing or came back wrong.

    Deliberately crude - a set difference, not an alignment - because for spotting
    'attrition' turning into 'nutrition' that is enough, and an aligned diff would
    be a lot of code for little gain.
    """
    ref, hyp = normalise(reference), normalise(hypothesis)
    missing = [w for w in dict.fromkeys(ref) if w not in hyp]
    spurious = [w for w in dict.fromkeys(hyp) if w not in ref]
    return missing, spurious
