"""Notes for the README screenshots: the kind of things a person saves in a few weeks.

    uv run python frontend/e2e/readme_seed.py <home>
"""

import sys
from pathlib import Path

from seed_lib import base_notes, note as _note, open_home

conn = open_home(Path(sys.argv[1]))
def note(*args, **kw):
    """Save one seeded note into this home."""
    return _note(conn, *args, **kw)


base_notes(conn)
note(
    "Bread dough hydration", None, "unknown", "note", 11, ["baking"],
    [("fact", "Hydration is the weight of water divided by the weight of flour"),
     ("step", "Start around 65 percent with supermarket bread flour")],
)
note(
    "Slow-cooked beans with a bay leaf", None, "unknown", "note", 7, ["food"],
    [("step", "Soak dried beans overnight, then simmer them with a bay leaf for about two hours")],
)
