"""Realistic fixtures for the redesign journeys, written with Pith's own store functions into the
throwaway e2e home (never ~/Pith). Test data only; no application code is touched.

    uv run python frontend/e2e/seed.py <home> [volume]
"""

import subprocess
import sys
from pathlib import Path

from seed_lib import base_notes, new_id, note as _note, open_home, ts

from pith.config import load_config
from pith.pipeline.extractors.base import Still
from pith.store import knowledge, stills as stills_store
from pith.store.blobs import BlobStore

home, volume = Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 0
conn = open_home(home)


def note(*args, **kw):
    """Save one seeded note into this home."""
    return _note(conn, *args, **kw)

base_notes(conn)

# Titles and leads as poor extraction leaves them: Markdown, a bare URL, a lead whose 220th
# character falls mid-word ("without"). Home and Library must show them as clean text.
note(
    "**Bold** and [a link](https://x.test)", "https://x.test/", "web", "web", 6, ["baking"],
    [("fact", "**Rye** flour holds more water than [wheat](https://x.test/wheat) flour")],
)
note(
    "https://www.example.com/articles/slow-cooking-beans/?utm_source=share", None, "unknown", "note", 7, ["food"],
    [("step", "Soak dried beans overnight, then simmer them with a bay leaf for about two hours")],
)
note(
    "Bread dough hydration", None, "unknown", "note", 11, ["baking"],
    [("fact", "Hydration is the weight of water divided by the weight of flour, so 350g of water in 500g of flour is a 70 percent dough"),
     ("fact", "Higher hydration gives a more open crumb but a stickier dough that is harder to shape by hand without practice and a bench scraper"),
     ("step", "Start around 65 percent with supermarket bread flour")],
)

note("A random thought about naming things", None, "unknown", "note", 1, [], [("claim", "Names should say what, not how")])

# A failed Instagram item: login-walled, the classic reel failure.
conn.execute(
    "INSERT INTO inbox_items(id,adapter,platform,submitted_at,content_type,payload_text,canonical_url,status,error,attempts,updated_at)"
    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
    (new_id(), "telegram", "instagram", ts(0.2), "url", "https://www.instagram.com/reel/C9failed/",
     "https://www.instagram.com/reel/C9failed/", "failed", "HTTP 403: login required", 2, ts(0.2)),
)

# A login-walled Threads post that waits for a paste; the backend kept its public caption.
conn.execute(
    "INSERT INTO inbox_items(id,adapter,platform,submitted_at,content_type,payload_text,canonical_url,status,error,attempts,updated_at)"
    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
    (new_id(), "telegram", "threads", ts(0.1), "url", "https://www.threads.net/@cook/post/C9walled",
     "https://threads.net/@cook/post/C9walled", "needs_clarification",
     "login or rate limit from www.threads.net; paste the transcript or text. "
     "Caption found: Tomato butter sauce: one can of tomatoes, five tablespoons of butter, half an onion, 45 minutes.",
     1, ts(0.1)),
)

# A reel with three step stills (real JPEGs from ffmpeg's test pattern) and one reel with a single cover still.
def jpeg(hue: int) -> bytes:
    """One 180x320 JPEG frame whose colours depend on `hue`."""
    return subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=s=180x320:d=1:r=1,hue=h={hue}",
         "-frames:v", "1", "-f", "mjpeg", "-"], capture_output=True, check=True).stdout


blobs = BlobStore(load_config(env={"PITH_HOME": str(home)}).blobs_dir)
moves = note(
    "Five mobility moves", "https://www.instagram.com/reel/C9moves/", "instagram", "video", 2, ["fitness"],
    [("step", "Kneel against a wall and lean back"), ("step", "Rock onto your hands and lift your hips")],
)
stills_store.replace(conn, blobs, knowledge.get_item(conn, moves)["source_id"], [
    Still(1.2, jpeg(0), "Wall kneel", "ocr"), Still(4.0, jpeg(90), "", ""), Still(7.6, jpeg(200), "Lift your hips", "speech"),
])
tip = note("Desk setup tip", "https://www.instagram.com/reel/C9desk/", "instagram", "video", 3, ["work"],
           [("fact", "Put the monitor at arm's length")])
stills_store.replace(conn, blobs, knowledge.get_item(conn, tip)["source_id"], [Still(2.0, jpeg(40), "", "", "cover")])

for i in range(volume):
    note(
        f"Bulk note {i}: {['kubernetes', 'rust', 'sleep', 'tax', 'cycling', 'jazz', 'espresso'][i % 7]} detail {i}",
        None, "unknown", "note", 1 + (i % 400) / 2, [f"topic{i % 40}"], [("fact", f"Fact number {i} about topic{i % 40}")],
    )
print("seeded", volume, "bulk notes")
