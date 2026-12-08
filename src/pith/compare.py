"""Deterministic comparison of items: aligned sentences with the numbers and dates that differ.

A difference is a candidate for the reader to check, never a verdict of contradiction."""
from __future__ import annotations

import re
from datetime import date
from itertools import combinations

from pith.retrieval.search import STOPWORDS

MIN_SHARED = 3     # content words two sentences share before they count as the same claim
MIN_JACCARD = 0.4
EXCERPT = 240
_SENT = re.compile(r"(?<=[.!?])\s+|\n+")
_MONTHS = {m: i for i, m in enumerate(
    "january february march april may june july august september october november december"
    .split(), 1)}
_MON = "|".join(_MONTHS)
_DATES = re.compile(
    rf"\b(\d{{4}})-(\d{{2}})-(\d{{2}})\b|\b({_MON})\s+(\d{{1,2}}),?\s+(\d{{4}})\b"
    rf"|\b(\d{{1,2}})\s+({_MON})\s+(\d{{4}})\b|\b((?:19|20)\d{{2}})\b", re.I)
_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?%?")


def _dates(text: str) -> tuple[set[str], str]:
    """-> (dates as ISO strings or bare years, text with the dates removed)."""
    found = set()
    for m in _DATES.finditer(text):
        g = m.groups()
        try:
            if g[0]:
                found.add(date(int(g[0]), int(g[1]), int(g[2])).isoformat())
            elif g[3]:
                found.add(date(int(g[5]), _MONTHS[g[3].lower()], int(g[4])).isoformat())
            elif g[6]:
                found.add(date(int(g[8]), _MONTHS[g[7].lower()], int(g[6])).isoformat())
            else:
                found.add(g[9])
        except ValueError:
            continue
    return found, _DATES.sub(" ", text)


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER.findall(text)}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W\d_]+", text.lower()) if w not in STOPWORDS and len(w) > 1}


def _sentences(item: dict) -> list[str]:
    text = f"{item['title'] or ''}. {item['body'] or ''}"
    return [s.strip() for s in _SENT.split(text) if len(s.strip()) > 20]


def _best(sentence_words: set, others: list[tuple[str, set]]):
    best, top = None, 0.0
    for text, words in others:
        shared = len(sentence_words & words)
        j = shared / len(sentence_words | words) if shared >= MIN_SHARED else 0.0
        if j >= MIN_JACCARD and j > top:
            best, top = text, j
    return best, top


def _pair(a_item: dict, b_item: dict) -> list[dict]:
    b_sents = [(s, _words(s)) for s in _sentences(b_item)]
    out = []
    for sa in _sentences(a_item):
        sb, overlap = _best(_words(sa), b_sents)
        if sb is None:
            continue
        da, rest_a = _dates(sa)
        db, rest_b = _dates(sb)
        na, nb = _numbers(rest_a), _numbers(rest_b)
        out.append({"a": sa[:EXCERPT], "b": sb[:EXCERPT], "overlap": round(overlap, 2),
                    "numbers_only_a": sorted(na - nb), "numbers_only_b": sorted(nb - na),
                    "dates_only_a": sorted(da - db), "dates_only_b": sorted(db - da)})
    return out


def compare_items(items: list[dict]) -> dict:
    """Pairwise aligned sentences; `differs` marks pairs where a number or date is on one side only."""
    pairs = []
    for a, b in combinations(items, 2):
        aligned = _pair(a, b)
        differs = [x for x in aligned if x["numbers_only_a"] and x["numbers_only_b"]
                   or x["dates_only_a"] and x["dates_only_b"]]
        pairs.append({"a": a["id"], "b": b["id"], "aligned": aligned, "differs": differs})
    return {"items": [{"id": i["id"], "title": i["title"], "created_at": i["created_at"]}
                      for i in items], "pairs": pairs,
            "note": "Differences are candidates to check, not findings of contradiction."}
