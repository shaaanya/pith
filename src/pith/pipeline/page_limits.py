"""The calm line a note carries when PDF pages held pictures or scanned text that were not read."""
import re

_PAGE = re.compile(r"page=(\d+)")


def _covered(sections) -> set[int]:
    """Pages that an OCR or vision reading of the page itself covers (locator token `ocr`/`vision`)."""
    out = set()
    for loc, _ in sections or []:
        m = _PAGE.match(loc)
        if m and {"ocr", "vision"} & set(loc.split(";")):
            out.add(int(m.group(1)))
    return out


def _spans(pages: list[int]) -> list[str]:
    """Sorted page numbers as "4", "6 to 8": a run of three or more pages becomes a range."""
    out, i = [], 0
    while i < len(pages):
        j = i
        while j + 1 < len(pages) and pages[j + 1] == pages[j] + 1:
            j += 1
        if j - i >= 2:
            out.append(f"{pages[i]} to {pages[j]}")
        else:
            out += [str(p) for p in pages[i:j + 1]]
        i = j + 1
    return out


def unread_pages(metadata, sections) -> list[int]:
    """Pages the extractor flagged (little text, or mostly picture) that no OCR or vision reading covered."""
    flagged = {*metadata.get("low_text_pages", []), *metadata.get("image_heavy_pages", [])}
    return sorted(flagged - _covered(sections))


def unread_line(pages: list[int]) -> str | None:
    """"Pages 4 and 7 may hold pictures or scanned text that were not read.", or None when no page."""
    if not pages:
        return None
    parts = _spans(pages)
    head = "Page" if len(pages) == 1 else "Pages"
    where = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
    return f"{head} {where} may hold pictures or scanned text that were not read"
