"""Turn a raw transcript into text you'd be happy to send.

Rules, not an LLM. On this CPU an LLM pass would cost more latency than the
transcription itself, and rules have the advantage of being predictable - the
same input always produces the same output, so when it gets something wrong you
can fix the rule rather than reroll and hope.
"""

import re


def strip_fillers(text, fillers):
    """Remove standalone filler words. Word-boundary matched, so 'um' never
    eats the 'um' inside 'number'."""
    for filler in fillers:
        text = re.sub(rf"\b{re.escape(filler)}\b[,]?\s*", "", text, flags=re.IGNORECASE)
    return text


def apply_replacements(text, replacements):
    """Fix predictable mistranscriptions - mostly acronyms and proper nouns that
    Whisper renders phonetically."""
    for wrong, right in replacements.items():
        text = re.sub(rf"\b{re.escape(wrong)}\b", right, text, flags=re.IGNORECASE)
    return text


def tidy_whitespace(text):
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"\s+([,.!?;:])", r"\1", text).strip()


def fix_symbol_spacing(text):
    """Parakeet sometimes glues a currency symbol to the preceding word, giving
    'the£2.3 million'. Only inserts a space after a letter or comma, so it never
    breaks the '£2.3' itself."""
    return re.sub(r"([A-Za-z,])([£$€])", r"\1 \2", text)


def clean(text, fillers=(), replacements=None, capitalise=True, trailing_space=True):
    text = strip_fillers(text, fillers)
    text = apply_replacements(text, replacements or {})
    text = fix_symbol_spacing(text)
    text = tidy_whitespace(text)
    if not text:
        return ""
    if capitalise:
        text = text[0].upper() + text[1:]
    # A trailing space means consecutive dictations don't run together, which
    # matters more in practice than it sounds.
    return text + " " if trailing_space else text
