"""Pictures worth keeping from a video, chosen with no model.

A how-to video shows each step for a second or two, often over a face that never leaves the screen and
under subtitles that change every word. Sampling it evenly (one candidate per few seconds) finds the steps
better than looking for scene changes, because the steps often share one background. The pipeline: sample
small colour pictures densely, take one candidate per slot of the video at its calmest sample, drop
candidates that repeat an earlier picture, and drop the picture the video keeps returning to (the
speaker). Three or more distinct pictures make a how-to: those are the step stills. Fewer make one cover
still. Each kept picture is captioned from text on screen the speech does not say, else from the words
spoken then.
"""

from __future__ import annotations

import re
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable

from pith.pipeline.extractors import visual
from pith.pipeline.extractors.base import Still
from pith.pipeline.ocr_clean import clean_ocr
from pith.providers.ports import TimedText

MAX_STILLS = 12
MAX_SAMPLES, MIN_STEP, MAX_STEP = 160, 0.4, 2.0  # samples per video, and the closest and widest spacing (s)
SAMPLE_W, SAMPLE_H = 32, 18  # colour samples, area-averaged
CELL = 0.12  # a cell changed when any colour differs by more than this (0..1)
GROUP = 0.06  # share of cells changed below which two samples show the same picture
PER_STILL = 3.5  # seconds of video per candidate still
SHORT, PER_STILL_SHORT = 45.0, 2.5  # a video shorter than this shows a step for about 2 s: sample it denser
REPEAT = 4  # a picture shown by this many candidates is the backdrop (the speaker), not a step
HOW_TO = 3  # distinct pictures that make a how-to; fewer give one cover still
JPEG_WIDTH, JPEG_BYTES, JPEG_QUALITIES = 640, 80_000, (5, 8, 12, 16, 24, 31)
OCR_SECONDS = 40  # wall-clock budget for reading the captions of one video
CAPTION_CHARS, CAPTION_WORDS = 90, 10
SAID = 0.6  # share of an OCR line's letters found in one run of the speech: the screen shows what is said
_WORD = re.compile(r"\w{3,}|\d+", re.UNICODE)

Ffmpeg = visual.Ffmpeg


def samples(ff: Ffmpeg, video: Path, step: float) -> list[list[float]]:
    """One 16x9 colour sample (values 0..1) every `step` seconds, from a single ffmpeg pass."""
    r = ff(["-hide_banner", "-loglevel", "error", "-i", str(video), "-an", "-vf",
            f"fps=1/{step:g},scale={SAMPLE_W}:{SAMPLE_H}:flags=area,format=rgb24", "-f", "rawvideo", "-"],
           visual.TIMEOUT)
    raw = r.stdout if isinstance(r.stdout, bytes) else b""
    size = SAMPLE_W * SAMPLE_H * 3
    return [[b / 255 for b in raw[i:i + size]] for i in range(0, len(raw) - size + 1, size)]


def _dist(a: list[float], b: list[float]) -> float:
    """Share of cells (three values each, red green blue) in which any colour differs by more than CELL."""
    changed = sum(max(abs(a[i] - b[i]), abs(a[i + 1] - b[i + 1]), abs(a[i + 2] - b[i + 2])) > CELL
                  for i in range(0, len(a), 3))
    return changed / (len(a) // 3)


def _calm(sigs: list[list[float]], lo: int, hi: int) -> int:
    """The sample in lo..hi that differs least from its neighbours: a held picture, not a transition."""
    def motion(i: int) -> float:
        near = [sigs[j] for j in (i - 1, i + 1) if 0 <= j < len(sigs)]
        return sum(_dist(sigs[i], n) for n in near) / max(len(near), 1)
    return min(range(lo, hi + 1), key=motion)


def choose(sigs: list[list[float]], step: float) -> tuple[str, list[tuple[float, float, float]]]:
    """("step" or "cover", [(time, window start, window end)]) in time order. One candidate per PER_STILL
    seconds (3 to MAX_STILLS), each moved to the calmest sample in its slot. A candidate that shows an
    earlier picture is dropped, and so is a picture shown by REPEAT or more candidates (the speaker)
    when enough other pictures remain."""
    total = len(sigs) * step
    count = min(MAX_STILLS, max(HOW_TO, round(total / (PER_STILL_SHORT if total < SHORT else PER_STILL))), len(sigs))
    slot = len(sigs) / count
    picks = [_calm(sigs, int(k * slot), max(int(k * slot), min(len(sigs) - 1, int((k + 1) * slot) - 1)))
             for k in range(count)]
    groups: list[tuple[list[float], list[int]]] = []  # picture, the candidates that show it
    for i in picks:
        home = next((g for g in groups if _dist(sigs[i], g[0]) <= GROUP), None)
        if home is None:
            groups.append((sigs[i], [i]))
        else:
            home[1].append(i)
    steps = [g for g in groups if len(g[1]) < REPEAT]
    keep = steps if len(steps) >= HOW_TO else groups
    if len(keep) >= HOW_TO:
        return "step", [(i * step, (i - 1) * step, (i + 1) * step) for i in sorted(g[1][0] for g in keep)]
    best = max(groups, key=lambda g: len(g[1]))[1][0]
    return "cover", [(best * step, (best - 1) * step, (best + 1) * step)]


def _spoken(timed: list[TimedText], t0: float, t1: float) -> str:
    return " ".join(t.text.strip() for t in timed if t.end >= t0 and t.start <= t1).strip()


def _words(text: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(text)}


def _tidy(part: str) -> str:
    """One column of a screen line without the number of the next column ("1) Pulse to confirm   6)")."""
    return re.sub(r"(\s+\d{1,2}[.)])+\s*$", "", part.strip())


def _unfuse(line: str, vocab: frozenset[str]) -> str:
    """Split a word OCR fused over a fast subtitle ("toconfirm") into words the video's speech uses."""
    def fix(word: str) -> str:
        w = word.lower()
        if w in vocab or len(w) < 6:
            return word
        for i in range(2, len(w) - 1):
            if w[:i] in vocab and w[i:] in vocab:
                return f"{word[:i]} {word[i:]}"
        return word
    return " ".join(fix(w) for w in line.split())


def _said(line: str, spoken: str) -> bool:
    """True when most of the letters of `line` run on inside the speech once spaces are ignored. OCR over
    a fast subtitle fuses and clips words ("toconfirm 6)"), so the word sets miss that it is the speech."""
    a, b = (re.sub(r"[\W\d_]+", "", s.lower()) for s in (line, spoken))
    return len(a) >= 6 and SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b)).size >= SAID * len(a)


def _readable(line: str) -> bool:
    """True for a line of real words: OCR over a photo returns scraps like `a 4s` or `JIC |`. At least 85%
    letters, digits and spaces, and either two or more words or one word of five or more letters."""
    words = line.split()
    clean = sum(c.isalnum() or c in " .,:'-&#!?" for c in line) / max(len(line), 1)
    return (1 <= len(words) <= CAPTION_WORDS and clean >= 0.85 and all(len(w) >= 2 for w in words)
            and (len(words) >= 2 or len(words[0]) >= 5) and sum(c.isalpha() for c in line) >= 5)


def caption(ocr_text: str, spoken: str, vocab: frozenset[str] = frozenset()) -> tuple[str, str]:
    """(text, origin): a line of text on screen that the speech does not say (a step title), else the
    words spoken during the shot, else nothing."""
    said = _words(spoken)
    for line in (_unfuse(_tidy(part), vocab) for ln in ocr_text.splitlines() for part in ln.split("|")):
        words = _words(line)
        if _readable(line) and words and len(words & said) / len(words) < 0.5 and not _said(line, spoken):
            return line[:CAPTION_CHARS], "ocr"
    if spoken:
        return spoken[:CAPTION_CHARS].rstrip(), "speech"
    return "", ""


def _jpeg(ff: Ffmpeg, video: Path, t: float, out: Path) -> bytes | None:
    """One frame at `t` as a JPEG of at most JPEG_BYTES: quality drops first, then the width shrinks."""
    data = None
    for width in (JPEG_WIDTH, JPEG_WIDTH * 3 // 4, JPEG_WIDTH // 2):
        for q in JPEG_QUALITIES:
            ff(["-hide_banner", "-loglevel", "error", "-ss", f"{t:g}", "-i", str(video), "-an", "-frames:v", "1",
                "-vf", f"scale='min({width},iw)':-2", "-q:v", str(q), str(out)], visual.TIMEOUT)
            if not out.exists():
                return None
            data = out.read_bytes()
            out.unlink()
            if len(data) <= JPEG_BYTES:
                return data
    return data


def _key(line: str) -> str:
    return re.sub(r"\W+", "", line.lower())


def _banners(texts: list[str]) -> set[str]:
    """Screen lines shown on several pictures of one video (the reel's title, a logo, a handle): they
    name the video, not a step, so they are no caption."""
    seen = [{_key(ln) for ln in text.splitlines() if _key(ln)} for text in texts]
    return {k for s in seen for k in s if sum(k in o for o in seen) >= 2}


def select(ff: Ffmpeg, ocr, video: Path, work: Path, duration: float | None, timed: list[TimedText],
           clock: Callable[[], float] = time.monotonic) -> list[Still]:
    """The stills of a video, in time order. `ocr` may be None (captions then come from speech)."""
    step = min(MAX_STEP, max(MIN_STEP, (duration or MAX_STEP * 8) / MAX_SAMPLES))
    sigs = samples(ff, video, step)
    if not sigs:
        return []
    kind, picks = choose(sigs, step)
    work.mkdir(parents=True, exist_ok=True)
    shots, start = [], clock()
    for t, t0, t1 in picks:
        jpeg = _jpeg(ff, video, t, work / "still.jpg")
        if jpeg is None:
            continue
        text = ""
        if ocr is not None and clock() - start <= OCR_SECONDS:
            (work / "read.jpg").write_bytes(jpeg)
            try:
                text = clean_ocr((ocr.read(work / "read.jpg") or "").replace("\x00", "").strip())
            except Exception:  # pylint: disable=broad-exception-caught  # a caption is optional
                text = ""
        shots.append((t, jpeg, text, _spoken(timed, t0, t1)))
    vocab = frozenset(w for x in timed for w in _words(x.text))
    banner = _banners([text for _, _, text, _ in shots])
    out = []
    for t, jpeg, text, spoken in shots:
        words, origin = caption("\n".join(ln for ln in text.splitlines() if _key(ln) not in banner), spoken, vocab)
        out.append(Still(round(t, 2), jpeg, words, origin, kind))
    return out
