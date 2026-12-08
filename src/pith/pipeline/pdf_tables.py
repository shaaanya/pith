"""Tables found in `pdftotext -layout` page text: runs of lines whose cells sit in the same columns."""
from __future__ import annotations

import re

MIN_ROWS = 3        # header plus two rows; two lines side by side are not enough evidence
MIN_COLUMNS = 3     # two columns are far more often prose laid out in two columns
MAX_MEAN_CELL = 25  # prose columns are long, table cells are short
_GAP = re.compile(r"\s{2,}")


def _cells(line: str) -> int:
    return len(_GAP.split(line.strip())) if line.strip() else 0


def _gutters(block: list[str]) -> int:
    """Number of column gaps (2+ characters wide) that are empty in every line of the block."""
    width = max(len(ln) for ln in block)
    used = [any(i < len(ln) and not ln[i].isspace() for ln in block) for i in range(width)]
    first = used.index(True)
    last = width - 1 - used[::-1].index(True)
    gaps, run = 0, 0
    for u in used[first:last + 1]:
        run = 0 if u else run + 1
        gaps += run == 2
    return gaps


def _is_table(block: list[str]) -> bool:
    cells = [c for ln in block for c in _GAP.split(ln.strip())]
    return (len(block) >= MIN_ROWS and _gutters(block) >= MIN_COLUMNS - 1
            and sum(map(len, cells)) / len(cells) <= MAX_MEAN_CELL)


def _dedent(block: list[str]) -> str:
    pad = min(len(ln) - len(ln.lstrip()) for ln in block)
    return "\n".join(ln[pad:].rstrip() for ln in block)


def find_tables(page: str) -> list[str]:
    """The tables on one layout page, each as its lines with the common indent removed (columns keep
    their alignment). Conservative: three or more rows, three or more columns of short cells."""
    lines = page.replace("\x00", "").split("\n")
    counts = [_cells(ln) for ln in lines]
    inside = [n >= MIN_COLUMNS for n in counts]
    for i in range(1, len(lines) - 1):  # a row with one empty cell stays in the table
        if counts[i] == 2 and inside[i - 1] and counts[i + 1] >= MIN_COLUMNS:
            inside[i] = True
    out, block = [], []
    for ln, keep in zip(lines + [""], inside + [False]):
        if keep:
            block.append(ln)
            continue
        if block and _is_table(block):
            out.append(_dedent(block))
        block = []
    return out
