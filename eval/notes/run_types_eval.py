"""Shape check: real model, one case per shape, deterministic checks (required terms present, nothing
invented comes from `verify`). Run: PYTHONPATH=src uv run python eval/notes/run_types_eval.py [--model gemma4:e4b]
Compares each case WITH its shape against the generic prompt so a shape that does not help is visible."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parents[1] / "src"))

# pylint: disable=wrong-import-position
from pith.domain.models import SegmentIn  # noqa: E402
from pith.pipeline import note  # noqa: E402
from run_notes_eval import make_registry  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="gemma4:e4b")
    ap.add_argument("--ctx", type=int, default=8192)
    ap.add_argument("-v", action="store_true", help="print each note")
    a = ap.parse_args()
    cases = json.loads((ROOT / "types_cases.json").read_text())
    reg, _ = make_registry(a.model, False, a.ctx)
    for c in cases:
        segs = [SegmentIn(i, t, loc) for i, (loc, t) in enumerate(c["segments"])]
        row = [c["name"].ljust(18)]
        for shape in (c["shape"], None):
            cands, _ = note.build(reg, segs, title=c["title"], kind=c.get("kind", ""), shape=shape)
            body = cands[0].body if cands else ""
            hit = [t for t in c["require"] if t.lower() in body.lower()]
            row.append(f"{shape or 'generic':8} {len(hit)}/{len(c['require'])}")
            if a.v:
                print(f"--- {c['name']} [{shape}]\n{body}\n")
        print("  ".join(row))


if __name__ == "__main__":
    main()
