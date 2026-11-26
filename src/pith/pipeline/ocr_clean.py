"""Light cleanup of OCR text from screenshots: undo hard wraps, drop stray marks, keep everything else."""
import re

WRAP_MIN = 30  # a hard-wrapped line runs close to the page width; shorter ones are list items or messages
_MARKS = set("|~.,:;'`\"_-")  # what OCR invents from borders and speckle; emoji and symbols are content


def _noise(line: str) -> bool:
    s = line.strip()
    return bool(s) and len(s) <= 2 and all(c in _MARKS for c in s)


_LINK_CHARS = re.compile(r"[\w./%#?=&~+:@-]+")


def _link_piece(prev: str, line: str) -> bool:
    """`line` continues the link on `prev`: prev is a bare link, line is one unbroken token that is
    not a link itself, and it follows a break after / or - or starts like a link tail (lowercase,
    digit). A capitalised word ("Reply") after a link stays its own line."""
    return (prev.startswith(("http://", "https://")) and " " not in prev
            and bool(_LINK_CHARS.fullmatch(line)) and not line.startswith(("http://", "https://"))
            and (prev[-1] in "/-" or line[0].islower() or line[0].isdigit() or line[0] in "-./_"))


def clean_ocr(text: str) -> str:
    """Join a wrapped line to the next one (previous line is long, unindented and ends in a letter or
    comma; next starts lowercase and unindented), rejoin a word split by a trailing hyphen the same
    way (a wrapped link is glued back together), drop 1-2 character lines made only of stray marks, collapse blank runs. Code, short list
    items, separate chat messages, prices and emoji are left alone."""
    out: list[str] = []
    for line in (ln.rstrip() for ln in text.splitlines()):
        if _noise(line):
            continue
        prev = out[-1] if out else ""
        if _link_piece(prev, line):
            out[-1] = prev + line  # a link the screenshot wrapped, mid-path or mid-word: no space
            continue
        if len(prev) >= WRAP_MIN and not prev[0].isspace() and line and line[0].islower() \
                and not line.startswith(("http://", "https://")):
            if prev[-1] == "-" and prev[-2].isalpha():
                out[-1] = prev[:-1] + line
                continue
            if prev[-1].isalpha() or prev[-1] == ",":
                out[-1] = prev + " " + line
                continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n")
