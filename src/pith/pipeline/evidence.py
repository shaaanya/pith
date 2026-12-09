"""Evidence records for note-v1 units, on two axes.

Origin: where the cited text came from (the author's words, speech recognition, OCR, or a model's
description of an image or frame). Relation: what ordinary code can say about the unit against that
text. Code alone reaches `quotation` (the unit's own words occur verbatim in the segment) or
`mechanical` (stems, numbers and negation agree with one sentence); nothing here claims entailment.
Records live in `data_json` next to the unit; no model is called.
"""
import hashlib
import re

from pith.ids import utcnow

from .note import _nums, _stems

MACHINE = {"asr", "ocr", "vision_description"}
ORIGIN_LABEL = {
    "source_text": "the source text", "author_caption": "the author's caption",
    "asr": "speech recognition", "ocr": "text read from the image",
    "vision_description": "an AI description of the image or frame", "user": "your own text"}
_NEG = re.compile(r"\b(?:not|no|never|cannot|without|n't)\b|n't\b", re.I)
_SENT = re.compile(r"[^.!?\n]+[.!?]?")
_WORD = re.compile(r"\S+")
_LONG, _WINDOW, _MIN = 300, 40, 0.6
_MAX_RECORDS = 3


def norm_hash(text):
    """Short stable hash of `text` with case and whitespace ignored."""
    return hashlib.sha1(" ".join((text or "").casefold().split()).encode()).hexdigest()[:12]


def raw_hash(text):
    """Short hash of the exact segment text (a changed byte changes it)."""
    return hashlib.sha1((text or "").encode()).hexdigest()[:12]


def origin_of(locator, kind="", via=""):
    """Origin of a segment from its locator tokens, the content type and how an image was read.
    Locators are `;`-joined tokens (`t=30;ocr`, `page=4;vision`); whole tokens are matched."""
    tokens = (locator or "").split(";")
    if "vision" in tokens:
        return "vision_description"
    if "ocr" in tokens:
        return "ocr"
    if "description" in tokens:
        return "author_caption"
    if kind == "image":
        return "vision_description" if via == "vision" else "ocr"
    if tokens[0].startswith("t=") or kind in ("video", "audio"):
        return "asr"
    return "user" if kind == "note" else "source_text"


def _origin_at(base, text, start):
    """A timed chunk can hold the `[visual]` line of a video next to speech: from that marker on,
    the text is the model's frame description. (ponytail: speech after the marker in the same
    chunk is labelled machine-derived too; isolate the visual segment for per-line precision.)"""
    mark = text.find("[visual]")
    return "vision_description" if mark != -1 and start >= mark else base


def _spans(text):
    """(start, end) of each sentence; long unpunctuated runs (speech) become word windows."""
    for m in _SENT.finditer(text):
        a, b = m.start(), m.end()
        raw = text[a:b]
        a, b = a + len(raw) - len(raw.lstrip()), b - (len(raw) - len(raw.rstrip()))
        if b <= a:
            continue
        if b - a <= _LONG:
            yield a, b
            continue
        words = [(a + w.start(), a + w.end()) for w in _WORD.finditer(text[a:b])]
        for i in range(0, len(words), _WINDOW // 2):
            win = words[i:i + _WINDOW]
            yield win[0][0], win[-1][1]
            if i + _WINDOW >= len(words):
                break


def _quote(claim, text):
    """(start, end) where the claim's own words occur in `text` (case and spacing ignored)."""
    words = re.sub(r"[`*]", "", claim).strip().rstrip(".!?").split()
    if not words:
        return None
    m = re.search(r"\s+".join(re.escape(w) for w in words), text, re.I)
    return m.span() if m else None


def _score(claim, claim_stems, claim_nums, sentence):
    """Share of the claim's stems in `sentence`; 0 when a number or negation polarity disagrees."""
    if not claim_stems or not claim_nums <= _nums(sentence):
        return 0.0
    if bool(_NEG.search(claim)) != bool(_NEG.search(sentence)):
        return 0.0
    return len(claim_stems & _stems(sentence)) / len(claim_stems)


def _best_per_origin(claim, segments, kind, via):
    """Best (score, relation, segment, span, origin) for each origin that holds the claim."""
    cs, cn, found = _stems(claim), _nums(claim), {}
    for seg in segments:
        base = origin_of(seg.locator, kind, via)
        if (q := _quote(claim, seg.text)):
            hit = (2.0, "quotation", seg, q, _origin_at(base, seg.text, q[0]))
        else:
            best = max(((_score(claim, cs, cn, seg.text[a:b]), a, b) for a, b in _spans(seg.text)),
                       default=(0.0, 0, 0))
            hit = ((best[0], "mechanical", seg, best[1:], _origin_at(base, seg.text, best[1]))
                   if best[0] >= _MIN else None)
        if hit and (hit[4] not in found or hit[0] > found[hit[4]][0]):
            found[hit[4]] = hit
    return sorted(found.values(), key=lambda h: -h[0])


def records_for(claim, segments, kind="", via="", prefer=None):
    """Evidence records for one claim: one per origin that supports it (best first, `prefer` breaks
    ties toward the unit's chosen segment); a single `unverified` record when none does."""
    now, chash = utcnow(), norm_hash(claim)
    hits = _best_per_origin(claim, segments, kind, via)
    hits.sort(key=lambda h: (-h[0], h[2].idx != prefer))
    out = [{"idx": s.idx, "origin": o, "locator": s.locator, "span": list(sp), "claim_hash": chash,
            "segment_text_hash": raw_hash(s.text), "relation": rel, "checker": "mechanical",
            "checked_at": now} for _, rel, s, sp, o in hits[:_MAX_RECORDS]]
    if out:
        return out
    seg = next((s for s in segments if s.idx == prefer), None)
    return [{"idx": prefer, "origin": origin_of(seg.locator, kind, via) if seg else None,
             "locator": seg.locator if seg else None, "span": None, "claim_hash": chash,
             "segment_text_hash": raw_hash(seg.text) if seg else None, "relation": "unverified",
             "checker": "mechanical", "checked_at": now}]


def annotate(cands, segments, kind="", via=""):
    """Attach `records` to the units of note-v1 candidates (the note's `units`, the unit items)."""
    cache = {}

    def recs(text, idx):
        if (text, idx) not in cache:
            cache[text, idx] = records_for(text, segments, kind, via, idx)
        return cache[text, idx]

    for c in cands:
        if c.kind == "note" and c.data.get("version") == "note-v1":
            for u in c.data.get("units", []):
                u["records"] = recs(u["text"], u.get("segment_idx"))
        elif c.kind == "unit" and c.data.get("type"):
            c.data["records"] = recs(c.body, c.segment_idx)
    return cands


def render(records, claim, segments_by_idx, *, edited=False):
    """What the reader shows for one claim: {"state", "entries"}.

    State is `source_backed`, `check` or `yours`. A record whose claim or segment text no longer
    matches its hash is stale and reads as `unverified`; a claim the user edited is `yours`. Support
    that rests only on a model's description of an image is `check`, never a source quotation."""
    chash, entries = norm_hash(claim), []
    for r in records or []:
        seg = segments_by_idx.get(r.get("idx"))
        stale = (r.get("claim_hash") != chash or seg is None
                 or r.get("segment_text_hash") != raw_hash(seg["text"]))
        rel = "unverified" if stale else r["relation"]
        origin = r.get("origin")
        if rel == "quotation" and origin in MACHINE:
            rel = "machine_quotation" if origin != "vision_description" else "description_match"
        span = r.get("span")
        quote = seg["text"][span[0]:span[1]][:400] if seg and span and not stale else None
        entries.append({"origin": origin, "origin_label": ORIGIN_LABEL.get(origin),
                        "locator": r.get("locator"), "relation": rel, "stale": stale,
                        "quote": quote, "segment_id": seg and seg.get("id")})
    if edited and any(r.get("claim_hash") != chash for r in records or []):
        return {"state": "yours", "entries": entries}
    backed = any(e["relation"] != "unverified" and e["origin"] != "vision_description"
                 for e in entries)
    return {"state": "source_backed" if backed else "check", "entries": entries}
