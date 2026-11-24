"""Light cleanup of OCR text from screenshots: undo hard wraps, drop stray marks, keep everything else."""
import re


def _noise(line: str) -> bool:
    s = line.strip()
    return bool(s) and len(s) <= 2 and not any(c.isalnum() for c in s)


def clean_ocr(text: str) -> str:
    """Join wrapped lines (next line starts lowercase, previous ends in a letter or comma), rejoin
    words split by a trailing hyphen, drop 1-2 character lines with no letter or digit, collapse
    blank runs. Separate chat messages, prices and short words are left alone."""
    out: list[str] = []
    for line in (ln.rstrip() for ln in text.splitlines()):
        if _noise(line):
            continue
        prev = out[-1] if out else ""
        if prev and line and line[0].islower():
            if len(prev) > 1 and prev[-1] == "-" and prev[-2].isalpha():
                out[-1] = prev[:-1] + line
                continue
            if prev[-1].isalpha() or prev[-1] == ",":
                out[-1] = prev + " " + line
                continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
