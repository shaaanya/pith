"""Lexical evidence signals shared by abstention (does the retrieved text cover the question?) and
the mechanical citation check. These are overlap measures: they say whether the words are there,
never that a claim is entailed."""
import re

from pith.retrieval.search import STOPWORDS

_TOKEN = re.compile(r"\w+")
_SUFFIX = re.compile(r"(?:ies|es|s|ing|ed|ly)$")


def stem(word: str) -> str:
    """Crude suffix stripper: enough to match plural and tense variants, nothing more."""
    return _SUFFIX.sub("", word) if len(word) > 4 else word


def terms(text: str) -> set[str]:
    """Stemmed content words and numbers of `text` (stopwords dropped, case folded)."""
    return {stem(w) for w in _TOKEN.findall(text.lower()) if w not in STOPWORDS and len(w) > 1}


def coverage(question: str, texts: list[str]) -> float:
    """Share of the question's content terms found in `texts` together; 1.0 for a question
    with no content terms."""
    want = terms(question)
    if not want:
        return 1.0
    have: set[str] = set()
    for t in texts:
        have |= terms(t)
    return len(want & have) / len(want)
