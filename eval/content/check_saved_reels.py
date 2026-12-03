"""Counts-only check of saved reels/videos in the owner's Pith home. Never prints or stores content.

Flags items whose transcript script differs from the caption script (an English-only whisper
model reading Russian audio, for example).
Usage: uv run python eval/content/check_saved_reels.py [db]
"""
import sqlite3
import sys
from pathlib import Path

from pith.config import resolve_home

THRESHOLD = 0.3  # share of letters that are Cyrillic for a text to count as Cyrillic


def _cyrillic(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum("а" <= c.lower() <= "я" or c.lower() == "ё" for c in letters) / len(letters) > THRESHOLD


def script_mismatch(caption: str, transcript: str) -> bool:
    """True when exactly one of the two texts is mostly Cyrillic."""
    if not (caption or "").strip() or not (transcript or "").strip():
        return False
    return _cyrillic(caption) != _cyrillic(transcript)


def check(db: Path) -> dict:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out = {"video_items": 0, "with_transcript": 0, "with_caption": 0, "script_mismatch": 0,
           "needs_clarification": 0}
    out["needs_clarification"] = c.execute(
        "select count(*) from inbox_items where status='needs_clarification'").fetchone()[0]
    for (sid,) in c.execute("select source_id from inbox_items where content_type='video'").fetchall():
        out["video_items"] += 1
        rows = c.execute("select locator, text from segments where source_id=?", (sid,)).fetchall()
        cap = " ".join(t for loc, t in rows if (loc or "").startswith("description"))
        tr = " ".join(t for loc, t in rows if (loc or "").startswith("t="))
        out["with_transcript"] += bool(tr.strip())
        out["with_caption"] += bool(cap.strip())
        out["script_mismatch"] += script_mismatch(cap, tr)
    return out


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else resolve_home() / "infoparser.db"
    for k, v in check(path).items():
        print(f"{k}: {v}")
