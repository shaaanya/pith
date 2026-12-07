"""On-screen text from video, with no model: scene-change candidates, thumbnail dedupe, OCR novelty.

The funnel is cheapest first and capped at every step: one ffmpeg pass samples tiny grey thumbnails, a
frame is a candidate when it differs clearly from every frame kept so far, and OCR keeps only the
frames whose text is not already in the transcript. The result is text sections located
`t=<seconds>;ocr`; whatever the transcript already says is not repeated.
"""

from __future__ import annotations

import difflib
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from pith.pipeline.ocr_clean import clean_ocr
from pith.procs import ProcResult

MAX_FRAMES, MAX_OCR = 24, 12
MAX_SAMPLES, MIN_STEP = 150, 2.0  # thumbnails taken per video, and the closest they are spaced (seconds)
THUMB_W, THUMB_H = 64, 36
CHANGED, SAME = 40, 0.01  # grey step that counts as changed; changed share under which frames are the same
MIN_NOVEL, NOVEL_SHARE, SAME_TEXT, SAME_CHARS = 3, 0.3, 0.8, 0.75
MAX_SECTION = 1500
OCR_SECONDS = 90  # wall-clock budget for all OCR reads of one video
TIMEOUT = 300
_WORD = re.compile(r"\w{3,}|\d+", re.UNICODE)

Ffmpeg = Callable[[list[str], float], ProcResult]


@dataclass
class Visual:
    """What the funnel found: OCR sections and the frames it kept, with how many it looked at."""

    sections: list[tuple[str, str]] = field(default_factory=list)
    frames: list[tuple[float, Path]] = field(default_factory=list)
    candidates: int = 0
    ocr_calls: int = 0


def _thin(items: list, limit: int) -> list:
    """At most `limit` items, spread evenly."""
    if len(items) <= limit:
        return items
    return [items[int(i * len(items) / limit)] for i in range(limit)]


def _changed(a: bytes, b: bytes) -> float:
    """Share of pixels whose grey value differs by more than CHANGED."""
    return sum(abs(x - y) > CHANGED for x, y in zip(a, b)) / len(a)


def _samples(ff: Ffmpeg, video: Path, step: float) -> list[bytes]:
    """One 64x36 grey thumbnail every `step` seconds, from a single ffmpeg pass."""
    r = ff(["-hide_banner", "-loglevel", "error", "-i", str(video), "-an", "-vf",
            f"fps=1/{step:g},scale={THUMB_W}:{THUMB_H},format=gray", "-f", "rawvideo", "-"], TIMEOUT)
    raw = r.stdout if isinstance(r.stdout, bytes) else b""
    size = THUMB_W * THUMB_H
    return [raw[i:i + size] for i in range(0, len(raw) - size + 1, size)]


def change_times(ff: Ffmpeg, video: Path, duration: float | None) -> list[float]:
    """Seconds at which the picture shows something not seen before, at most MAX_FRAMES. A frame is new
    when at least SAME of its pixels differ clearly from every frame kept so far (text slides change few
    pixels, so ffmpeg's own scene score misses them; coming back to an earlier slide is not new)."""
    step = max(MIN_STEP, (duration or 0) / MAX_SAMPLES)
    kept: list[tuple[float, bytes]] = []
    for i, px in enumerate(_samples(ff, video, step)):
        if all(_changed(px, k) >= SAME for _, k in kept):
            kept.append((i * step, px))
    return _thin([t for t, _ in kept], MAX_FRAMES)


def candidates(ff: Ffmpeg, video: Path, out: Path, duration: float | None) -> list[tuple[float, Path]]:
    """(seconds, jpeg) for each new picture, at most MAX_FRAMES, frames capped at 1280 px wide."""
    out.mkdir(parents=True, exist_ok=True)
    frames = []
    for i, t in enumerate(change_times(ff, video, duration)):
        f = out / f"c_{i:03d}.jpg"
        ff(["-hide_banner", "-loglevel", "error", "-ss", f"{t:g}", "-i", str(video), "-an", "-vf",
            "scale='min(1280,iw)':-2", "-frames:v", "1", str(f)], TIMEOUT)
        if f.exists():
            frames.append((t, f))
    return frames


def _words(text: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(text)}


def novel_text(ocr_text: str, spoken: set[str]) -> str:
    """OCR text if enough of its words are absent from the transcript, else an empty string."""
    words = _words(ocr_text)
    novel = words - spoken
    if len(novel) >= MIN_NOVEL and len(novel) / max(len(words), 1) >= NOVEL_SHARE:
        return ocr_text
    return ""


def _repeat(text: str, words: set[str], seen: list[tuple[str, set[str]]]) -> bool:
    """True when text is a near copy of one already kept: shared words, or similar characters (OCR noise
    changes words but not the shape of the text)."""
    return any(len(words & w) / max(len(words | w), 1) >= SAME_TEXT
               or difflib.SequenceMatcher(None, text.lower(), t.lower()).ratio() >= SAME_CHARS
               for t, w in seen)


def ocr_sections(ocr, frames: list[tuple[float, Path]], transcript: str,
                 clock: Callable[[], float] = time.monotonic) -> tuple[list[tuple[str, str]], int]:
    """Located OCR text for frames that show something the speech does not say. At most MAX_OCR frames
    (spread over the video) and OCR_SECONDS of reading; a frame whose text repeats one already kept (an
    animation step, a cursor moving) is skipped, and so is a frame that cannot be read.
    Returns (sections, ocr_calls)."""
    spoken, out, seen, calls, start = _words(transcript), [], [], 0, clock()
    for t, f in _thin(frames, MAX_OCR):
        if clock() - start > OCR_SECONDS:
            break
        calls += 1
        try:
            text = clean_ocr((ocr.read(f) or "").replace("\x00", "").strip())
        except Exception:  # pylint: disable=broad-exception-caught  # one unreadable frame is not fatal
            continue
        text = novel_text(text, spoken)
        words = _words(text)
        if not text or _repeat(text, words, seen):
            continue
        seen.append((text, words))
        out.append((f"t={t:g};ocr", text[:MAX_SECTION]))
    return out, calls


def find(ff: Ffmpeg, ocr, video: Path, work: Path, duration: float | None, transcript: str) -> Visual:
    """Run the funnel. `ocr` may be None: frames are still selected for a vision backend."""
    frames = candidates(ff, video, work, duration)
    found = Visual(frames=frames, candidates=len(frames))
    if ocr is not None and frames:
        found.sections, found.ocr_calls = ocr_sections(ocr, frames, transcript)
    return found
