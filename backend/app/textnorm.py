"""Text normalisation shared by extraction, alignment, retrieval and quotation checks.

The normalised view is only ever a *view*: surface text is stored untouched and
every normalised token maps back to exactly one source token (ALN-01).
"""
from __future__ import annotations

import re
import unicodedata

_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2032": "'",
                         "\u2013": "-", "\u2014": "-", "\u2010": "-", "\u2011": "-", "\u00ad": ""})
_SUPERSCRIPTS = {ord(c): None for c in "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079"}   # note markers
_EDGE = re.compile(r"^[^\w]+|[^\w]+$", re.UNICODE)

_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
         "fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def norm_token(text: str) -> str:
    """NFKC (expands ligatures such as 'ﬁ'), casefold, unify typographic punctuation, trim edges."""
    t = unicodedata.normalize("NFKC", text.translate(_SUPERSCRIPTS)).translate(_QUOTES).casefold()
    return _EDGE.sub("", t)


def fold(text: str) -> str:
    """Diacritic-insensitive form used for matching speech and for optional search folding."""
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def int_to_words(n: int) -> list[str]:
    if n < 20:
        return [_ONES[n]]
    if n < 100:
        return [_TENS[n // 10]] + ([_ONES[n % 10]] if n % 10 else [])
    if n < 1000:
        return [_ONES[n // 100], "hundred"] + (int_to_words(n % 100) if n % 100 else [])
    if n < 1_000_000:
        return int_to_words(n // 1000) + ["thousand"] + (int_to_words(n % 1000) if n % 1000 else [])
    return [str(n)]


def match_forms(norm: str) -> list[str]:
    """Expand one normalised token into the spoken-word units used for alignment.
    'well-known' -> [well, known]; '3' -> [three]; "reader's" -> [readers]. May be empty."""
    out: list[str] = []
    for part in re.split(r"[-/]", fold(norm)):
        part = part.replace("'", "").replace(".", "").replace(",", "")
        if not part:
            continue
        if part.isdigit() and len(part) <= 6:
            out.extend(int_to_words(int(part)))
        else:
            out.append(part)
    return out


def norm_text(text: str) -> list[str]:
    return [n for n in (norm_token(w) for w in text.split()) if n]


_ABBREV = {"e.g", "i.e", "cf", "pp", "p", "vol", "vols", "dr", "mr", "mrs", "ms", "prof", "st", "ed",
           "eds", "trans", "fig", "no", "nos", "ch", "viz", "ibid", "et", "al", "vs", "ca", "c"}
_TERMINAL = re.compile(r"[.?!][\"')\]\u201d\u2019]*$")


def ends_sentence(word: str, next_word: str | None) -> bool:
    """Rule-based sentence boundary. Conservative: an abbreviation or initial does not end a sentence."""
    if not _TERMINAL.search(word):
        return False
    if next_word is None:
        return True
    core = word.rstrip("\"')]\u201d\u2019")
    if core.endswith("."):
        stem = core[:-1].casefold().lstrip("(\"'\u201c\u2018[")
        if stem in _ABBREV or (len(stem) == 1 and stem.isalpha()) or stem.isdigit():
            return False
    first = next_word.lstrip("\"'(\u201c\u2018[")[:1]
    return (not first) or first.isupper() or first.isdigit()
