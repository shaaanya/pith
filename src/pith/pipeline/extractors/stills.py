"""Pictures worth keeping from a video, chosen with no model.

A how-to video shows each step for a second or two, often over a face that never leaves the screen and
under subtitles that change every word. The pipeline: sample small grey pictures densely, group
consecutive samples into shots (a shot is a run of samples that stay close to its first one), keep the
middle of each shot, drop shots that repeat an earlier picture, and drop the picture the video keeps
returning to (the speaker). Three or more distinct pictures make a how-to: those are the step stills.
Fewer make one cover still. Each kept picture is captioned from text on screen the speech does not say,
else from the words spoken then.
"""

from __future__ import annotations

import re
import time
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
SAME, CUT, GROUP = 0.03, 0.2, 0.06  # share of cells changed: a shot ends past SAME from its first sample or CUT from the last; shots within GROUP of a picture show it again
REPEAT = 4  # a picture seen in this many separate shots is the backdrop (the speaker), not a step
HOW_TO = 3  # distinct pictures that make a how-to; fewer give one cover still
JPEG_WIDTH, JPEG_BYTES, JPEG_QUALITIES = 640, 80_000, (5, 8, 12, 16)
OCR_SECONDS = 40  # wall-clock budget for reading the captions of one video
CAPTION_CHARS, CAPTION_WORDS = 90, 10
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


def shots(sigs: list[list[float]]) -> list[list[int]]:
    """Runs of consecutive sample indexes that show one picture: a sample joins the run while it stays
    near both its first sample (slow drift ends a shot) and the sample before it (a cut ends a shot)."""
    runs: list[list[int]] = [[0]] if sigs else []
    for i in range(1, len(sigs)):
        first, last = runs[-1][0], runs[-1][-1]
        if _dist(sigs[i], sigs[first]) > SAME or _dist(sigs[i], sigs[last]) > CUT:
            runs.append([i])
        else:
            runs[-1].append(i)
    return runs


def _thin(items: list, limit: int) -> list:
    """At most `limit` items, spread evenly."""
    if len(items) <= limit:
        return items
    return [items[int(i * len(items) / limit)] for i in range(limit)]


def choose(sigs: list[list[float]], step: float) -> tuple[str, list[tuple[float, float, float]]]:
    """("step" or "cover", [(time, shot start, shot end)]) in time order. A shot of one sample at a
    sampling step under a second is a transition blip and is ignored."""
    need = 1 if step >= 1.0 else 2
    runs = [r for r in shots(sigs) if len(r) >= need]
    groups: list[tuple[list[float], list[list[int]]]] = []  # picture, the shots that show it
    for r in runs:
        sig = sigs[r[len(r) // 2]]
        home = next((g for g in groups if _dist(sig, g[0]) <= GROUP), None)
        if home is None:
            groups.append((sig, [r]))
        else:
            home[1].append(r)

    def at(r: list[int]) -> tuple[float, float, float]:
        return (r[len(r) // 2] * step, r[0] * step, (r[-1] + 1) * step)

    firsts = sorted(g[1][0] for g in groups if len(g[1]) < REPEAT)
    if len(firsts) >= HOW_TO:
        return "step", [at(r) for r in _thin(firsts, MAX_STILLS)]
    pool = firsts or [max((g[1][0] for g in groups), key=len, default=[0])]
    return "cover", [at(max(pool, key=len))]


def _spoken(timed: list[TimedText], t0: float, t1: float) -> str:
    return " ".join(t.text.strip() for t in timed if t.end >= t0 and t.start <= t1).strip()


def _words(text: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(text)}


def _readable(line: str) -> bool:
    """True for a line of real words: OCR over a photo returns scraps like `a 4s` or `JIC |`. At least 85%
    letters, digits and spaces, and either two or more words or one word of five or more letters."""
    words = line.split()
    clean = sum(c.isalnum() or c in " .,:'-&#!?" for c in line) / max(len(line), 1)
    return (1 <= len(words) <= CAPTION_WORDS and clean >= 0.85 and all(len(w) >= 2 for w in words)
            and (len(words) >= 2 or len(words[0]) >= 5) and sum(c.isalpha() for c in line) >= 5)


def caption(ocr_text: str, spoken: str) -> tuple[str, str]:
    """(text, origin): a line of text on screen that the speech does not say (a step title), else the
    words spoken during the shot, else nothing."""
    said = _words(spoken)
    for line in (ln.strip() for ln in ocr_text.splitlines()):
        words = _words(line)
        if _readable(line) and words and len(words & said) / len(words) < 0.5:
            return line[:CAPTION_CHARS], "ocr"
    if spoken:
        return spoken[:CAPTION_CHARS].rstrip(), "speech"
    return "", ""


def _jpeg(ff: Ffmpeg, video: Path, t: float, out: Path) -> bytes | None:
    """One frame at `t` as a JPEG at most JPEG_WIDTH wide and JPEG_BYTES long (quality drops until it fits)."""
    data = None
    for q in JPEG_QUALITIES:
        ff(["-hide_banner", "-loglevel", "error", "-ss", f"{t:g}", "-i", str(video), "-an", "-frames:v", "1",
            "-vf", f"scale='min({JPEG_WIDTH},iw)':-2", "-q:v", str(q), str(out)], visual.TIMEOUT)
        if not out.exists():
            return None
        data = out.read_bytes()
        out.unlink()
        if len(data) <= JPEG_BYTES:
            break
    return data


def select(ff: Ffmpeg, ocr, video: Path, work: Path, duration: float | None, timed: list[TimedText],
           clock: Callable[[], float] = time.monotonic) -> list[Still]:
    """The stills of a video, in time order. `ocr` may be None (captions then come from speech)."""
    step = min(MAX_STEP, max(MIN_STEP, (duration or MAX_STEP * 8) / MAX_SAMPLES))
    sigs = samples(ff, video, step)
    if not sigs:
        return []
    kind, picks = choose(sigs, step)
    work.mkdir(parents=True, exist_ok=True)
    out, start = [], clock()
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
        words, origin = caption(text, _spoken(timed, t0, t1))
        out.append(Still(round(t, 2), jpeg, words, origin, kind))
    return out
