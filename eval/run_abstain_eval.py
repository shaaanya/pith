"""Abstention measurement on a prepared question set; no model is called.

    uv run python eval/run_abstain_eval.py --corpus DIR --split dev        # fit: candidate signals
    uv run python eval/run_abstain_eval.py --corpus DIR --split heldout    # report the frozen rule

DIR holds `<split>/cases.json` (cases with `expect_abstain`, `source_ids`) and the cached texts as
`raw/<id>.(txt|md|rst)` or `derived/<id>.txt`. Cases whose sources have no text (images, video
without a transcript) are skipped. Each case is asked twice with the plain full-text retriever and
no embedder: scoped to its own sources, and over the whole split. Output is JSON on stdout."""
import argparse
import json
import math
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# pylint: disable=wrong-import-position
from pith import access  # noqa: E402
from pith.config import load_config  # noqa: E402
from pith.pipeline import runner  # noqa: E402
from pith.retrieval import ask as ask_mod  # noqa: E402
from pith.retrieval import support  # noqa: E402
from pith.services import build  # noqa: E402

SKIP_TYPES = ("visual",)
FALSE_ABSTAIN_BUDGET = 0.10


def text_of(corpus: Path, sid: str) -> str | None:
    """Cached text of a source, or None when it has none."""
    for rel in (f"raw/{sid}.txt", f"raw/{sid}.md", f"raw/{sid}.rst", f"derived/{sid}.txt"):
        if (corpus / rel).is_file():
            return (corpus / rel).read_text(encoding="utf-8", errors="replace")
    return None


def ingest(svc, corpus: Path, sids) -> dict[str, list[str]]:
    """Process each source text; -> eval source id -> knowledge item ids."""
    out = {}
    for sid in sorted(sids):
        runner.process(svc, svc.inbox.submit(adapter="t", text=text_of(corpus, sid)).id)
        src = svc.conn.execute("SELECT id FROM sources ORDER BY fetched_at DESC, rowid DESC"
                               ).fetchone()["id"]
        out[sid] = [r["id"] for r in svc.conn.execute(
            "SELECT id FROM knowledge_items WHERE source_id=? AND deleted_at IS NULL", (src,))]
    return out


def features(question: str, excerpts) -> dict:
    """Candidate signals for one retrieval."""
    texts = [e.text for e in excerpts]
    return {"n": len(texts), "cov1": support.coverage(question, texts[:1]),
            "cov3": support.coverage(question, texts[:3]),
            "covall": support.coverage(question, texts)}


def wilson(k: int, n: int) -> list[float | None]:
    """95% Wilson interval for k of n."""
    if not n:
        return [None, None]
    p, z = k / n, 1.96
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 2), round(c + h, 2)]


def rates(rows, key: str, t: float) -> dict:
    """Abstain when rows' `key` < t: recall on unanswerable, false-abstain on answerable."""
    un = [r for r in rows if r["expect_abstain"]]
    an = [r for r in rows if not r["expect_abstain"]]
    hit = sum(r[key] < t for r in un)
    fa = sum(r[key] < t for r in an)
    return {"t": t, "recall": [hit, len(un), *wilson(hit, len(un))],
            "false_abstain": [fa, len(an), *wilson(fa, len(an))]}


def fit(rows, key: str) -> dict:
    """Highest threshold whose false-abstain rate stays within budget; ties go to the midpoint
    between neighbouring observed values."""
    vals = sorted({r[key] for r in rows})
    best = rates(rows, key, 0.0)
    for lo, hi in zip(vals, vals[1:] + [vals[-1] + 1]):
        cand = rates(rows, key, round((lo + hi) / 2, 3))
        n_an = cand["false_abstain"][1]
        if n_an and cand["false_abstain"][0] / n_an <= FALSE_ABSTAIN_BUDGET:
            best = cand
    return best


def run(corpus: Path, split: str) -> dict:
    """Measure every runnable case of `split`."""
    cases = json.loads((corpus / split / "cases.json").read_text())["cases"]
    keep = [c for c in cases if not any(s in c["type"] for s in SKIP_TYPES)
            and all(text_of(corpus, s) for s in c["source_ids"])]
    sids = {s for c in keep for s in c["source_ids"]}
    with tempfile.TemporaryDirectory() as home:
        svc = build(load_config(env={"PITH_HOME": home}))
        ids = ingest(svc, corpus, sids)
        rows = []
        for c in keep:
            scope = access.Scope(item_ids=tuple(i for s in c["source_ids"] for i in ids[s]))
            for mode, sc in (("scoped", scope), ("whole", None)):
                a = ask_mod.retrieve(svc, c["question"], scope=sc)
                rows.append({"id": c["id"], "mode": mode, "expect_abstain": c["expect_abstain"],
                             **features(c["question"], a.retrieved)})
    return {"split": split, "cases": len(keep), "skipped": len(cases) - len(keep), "rows": rows}


def report(res: dict, frozen: float | None) -> dict:
    """Per mode and signal: the fitted threshold (dev) or the frozen rule's rates (held-out)."""
    out = {"split": res["split"], "cases": res["cases"], "skipped": res["skipped"]}
    for mode in ("scoped", "whole"):
        rows = [r for r in res["rows"] if r["mode"] == mode]
        out[mode] = {k: (rates(rows, k, frozen) if frozen is not None else fit(rows, k))
                     for k in ("cov1", "cov3", "covall")}
    out["rows"] = res["rows"]
    return out


def main() -> None:
    """CLI entry."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    ap.add_argument("--corpus", type=Path, required=True)
    ap.add_argument("--split", choices=("dev", "heldout"), default="dev")
    ap.add_argument("--threshold", type=float,
                    help="report this fixed cov3 rule instead of fitting (default on heldout: "
                         "the shipped ABSTAIN_COVERAGE)")
    a = ap.parse_args()
    frozen = a.threshold if a.threshold is not None else (
        ask_mod.ABSTAIN_COVERAGE if a.split == "heldout" else None)
    print(json.dumps(report(run(a.corpus, a.split), frozen), indent=1))


if __name__ == "__main__":
    main()
