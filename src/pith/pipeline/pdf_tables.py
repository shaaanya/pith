"""Tables found in `pdftotext -layout` page text: runs of lines whose cells sit in the same columns."""
from __future__ import annotations

import re

MIN_ROWS = 3        # header plus two rows; two lines side by side are not enough evidence
MIN_COLUMNS = 3     # two columns are far more often prose laid out in two columns
MAX_MEAN_CELL = 25  # prose columns are long, table cells are short
MAX_LABEL = 24      # a one-cell line this short inside a table is a group label
_GAP = re.compile(r"\s{2,}")


def _cells(line: str) -> int:
    return len(_GAP.split(line.strip())) if line.strip() else 0


def _gutters(block: list[str]) -> int:
    """Number of column gaps (2+ characters wide) that are empty in all but a few lines of the block (a
    header or label line may straddle a gap)."""
    rows = [ln for ln in block if ln.strip()]
    tolerance = (len(rows) - 1) // 4
    width = max(len(ln) for ln in rows)
    ink = [sum(i < len(ln) and not ln[i].isspace() for ln in rows) for i in range(width)]
    used = [n > tolerance for n in ink]
    if True not in used:
        return 0
    first = used.index(True)
    last = width - 1 - used[::-1].index(True)
    gaps, run = 0, 0
    for u in used[first:last + 1]:
        run = 0 if u else run + 1
        gaps += run == 2
    return gaps


def _is_table(block: list[str]) -> bool:
    rows = [ln for ln in block if ln.strip()]
    cells = [c for ln in rows for c in _GAP.split(ln.strip())]
    wide = sum(_cells(ln) >= MIN_COLUMNS for ln in rows)
    return (wide >= MIN_ROWS and _gutters(block) >= MIN_COLUMNS - 1
            and sum(map(len, cells)) / len(cells) <= MAX_MEAN_CELL)


def _dedent(block: list[str]) -> str:
    pad = min(len(ln) - len(ln.lstrip()) for ln in block if ln.strip())
    return "\n".join(ln[pad:].rstrip() for ln in block)


def _runs(lines: list[str]) -> list[tuple[int, int]]:
    """(start, end) of runs of lines that look like table rows: three or more cells, where a line between
    two such lines also belongs when it has two cells (a header over merged columns) or is a short label;
    a short two-cell line right above the first rows is the header."""
    counts = [_cells(ln) for ln in lines]
    inside = [n >= MIN_COLUMNS for n in counts]
    for i in range(1, len(lines) - 1):
        label = counts[i] == 1 and len(lines[i].strip()) <= MAX_LABEL
        if (counts[i] == 2 or label) and inside[i - 1] and counts[i + 1] >= MIN_COLUMNS:
            inside[i] = True
        elif counts[i] == 2 and len(lines[i].strip()) <= 2 * MAX_MEAN_CELL and not inside[i - 1] \
                and counts[i + 1] >= MIN_COLUMNS and i + 2 < len(lines) and counts[i + 2] >= MIN_COLUMNS:
            inside[i] = True  # a header over merged columns above the first rows
    out, start = [], None
    for i, keep in enumerate(inside + [False]):
        if keep and start is None:
            start = i
        elif not keep and start is not None:
            out.append((start, i))
            start = None
    return out


def find_tables(page: str) -> list[str]:
    """The tables on one layout page, each as its lines with the common indent removed (columns keep
    their alignment). Conservative: three or more rows, three or more columns of short cells. Row groups
    set apart by one blank line are one table when the columns line up across them."""
    lines = page.replace("\x00", "").split("\n")
    blocks: list[tuple[list[str], int]] = []  # (lines, end index)
    for a, b in _runs(lines):
        if blocks and a - blocks[-1][1] == 1 and _is_table(blocks[-1][0] + lines[a - 1:b]):
            blocks[-1] = (blocks[-1][0] + lines[a - 1:b], b)
        else:
            blocks.append((lines[a:b], b))
    return [_dedent(blk) for blk, _ in blocks if _is_table(blk)]
