"""Mechanical per-sentence check of a cited answer against the excerpts it cites.

A cited sentence is `mechanically matched` when its numbers, dates and quoted strings occur in the
cited excerpts, enough of its words do, and its negation agrees with the closest cited sentence.
Anything else, including a sentence with no citation, is `unverified`. This is the ceiling of a
check without a model: it catches an invented figure or a flipped negation, not a subtle
misreading, and `mechanically matched` is never entailment."""
import re

from pith.compare import _dates, _numbers
from pith.retrieval.support import terms

MATCHED, UNVERIFIED = "mechanically matched", "unverified"
MIN_SUPPORT = 0.6  # share of a sentence's words the cited excerpts must contain
_MARK = re.compile(r"\s*\[(\d+(?:, \d+)*)\]")
_SENT = re.compile(r"(?<=[.!?])\s+|\n+")
_QUOTED = re.compile(r"[\"“]([^\"”]{3,})[\"”]")
_NEG = re.compile(r"\b(?:not|never|neither|nor|cannot|without)\b|n't\b", re.I)
_WS = re.compile(r"\s+")


def _flat(text: str) -> str:
    return _WS.sub(" ", text).casefold()


def _numeric_gaps(claim: str, cited: str) -> list[str]:
    """Dates and numbers in `claim` that the cited text lacks."""
    cd, claim_rest = _dates(claim)
    xd, cited_rest = _dates(cited)
    gaps = [d for d in sorted(cd) if d not in xd and not (
        len(d) == 4 and any(x.startswith(d) for x in xd))]
    have = {n.rstrip("%") for n in _numbers(cited_rest)} | {n.rstrip("%") for n in _numbers(cited)}
    return gaps + [n for n in sorted(_numbers(claim_rest)) if n.rstrip("%") not in have]


def _polarity_flipped(claim: str, cited: str) -> bool:
    """True when the cited sentence that overlaps the claim most differs from it in negation."""
    want = terms(claim)
    best = max((s for s in _SENT.split(cited) if s.strip()),
               key=lambda s: len(want & terms(s)), default="")
    return bool(want & terms(best)) and bool(_NEG.search(claim)) != bool(_NEG.search(best))


def _reasons(claim: str, cited: str) -> list[str]:
    out = []
    if gaps := _numeric_gaps(claim, cited):
        out.append("not in the cited text: " + ", ".join(gaps))
    flat = _flat(cited)
    out += [f"quotation not found: {q}" for q in _QUOTED.findall(claim) if _flat(q) not in flat]
    want = terms(claim)
    if want and len(want & terms(cited)) / len(want) < MIN_SUPPORT:
        out.append("few of its words appear in the cited text")
    if _polarity_flipped(claim, cited):
        out.append("negation differs from the cited text")
    return out


def _sentences(answer: str):
    """(sentence, start, end) of each non-empty sentence, offsets into `answer` itself."""
    pos = 0
    for piece in _SENT.split(answer):
        start = answer.index(piece, pos) if piece else pos
        pos = start + len(piece)
        lead = len(piece) - len(piece.lstrip())
        yield piece.strip(), start + lead, start + lead + len(piece.strip())


def check(answer: str, excerpts) -> list[dict]:
    """-> one entry per sentence of `answer`: text, cited numbers, status, reasons, a quiet note
    when unverified, and `start`/`end`, the sentence's offsets in `answer` (markers included).
    `excerpts` carry `.n` and `.text`; nothing is removed or rewritten."""
    by_n = {e.n: e.text for e in excerpts}
    out = []
    for sent, start, end in _sentences(answer):
        claim = _MARK.sub("", sent).strip()
        if not terms(claim):
            continue
        cites = sorted({int(n) for m in _MARK.findall(sent) for n in m.split(", ")} & by_n.keys())
        reasons = _reasons(claim, "\n".join(by_n[n] for n in cites)) if cites else ["no citation"]
        status = UNVERIFIED if reasons else MATCHED
        note = None if not reasons else (
            "check this against " + ", ".join(f"[{n}]" for n in cites) if cites
            else "check this: no source is cited")
        out.append({"text": claim, "cites": cites, "status": status, "reasons": reasons,
                    "note": note, "start": start, "end": end})
    return out
