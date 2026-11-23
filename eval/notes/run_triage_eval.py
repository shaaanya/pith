"""Triage eval: can the model pick the content type from title + the start of the text?

Design: docs/specs/2026-11-23-pipeline-design.md (section 2.3, 3, 9.1). Imports the prompt and label set from
pith.pipeline.triage (so it scores exactly what the pipeline sends); talks to Ollama's native /api/chat. No `format`: structured output is unavailable on the stock gemma4:e4b (HTTP 501), so the prompt
carries the schema and the reply is parsed with the markdown fence stripped.

Run: uv run python eval/notes/run_triage_eval.py [--model gemma4:e4b] [--limit N] [--think] [--only hard]
Prints accuracy, per-type precision/recall, the confusion matrix and confidence vs correctness.
"""
import argparse
import collections
import json
import re
import sys
import time
import types
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[1] / "src"))

# pylint: disable=wrong-import-position
from pith.pipeline import triage  # noqa: E402  # the eval scores the pipeline's own prompt and label set

TYPES = list(triage.TYPES)


def prompt(case):
    """The exact messages the pipeline sends (system + user), so the eval cannot drift from the code."""
    seg = types.SimpleNamespace(text=case["text"])
    return [{"role": "system", "content": triage.SYSTEM},
            {"role": "user", "content": triage.user_message([seg], case["title"], case["kind"])}]


def ask(host, model, messages, think):
    body = {"model": model, "messages": messages, "stream": False, "think": think,
            "options": {"temperature": 0, "num_predict": 4096 if think else 200}}
    req = urllib.request.Request(host + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=600))["message"]["content"]


def parse(raw):
    """Return (type, confidence); an unusable reply is ('invalid', '-'), a label outside the set is 'unknown'."""
    try:
        o = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip()))
        label, conf = o["type"], o.get("confidence", "-")
    except (ValueError, KeyError, TypeError, AttributeError):
        return "invalid", "-"
    return (label if label in TYPES else "unknown"), conf


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="gemma4:e4b")
    ap.add_argument("--host", default="http://localhost:11434")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--think", action="store_true")
    ap.add_argument("--only", choices=["hard", "easy"], default=None)
    ap.add_argument("--lang", choices=["en", "ru", "all"], default="en",
                    help="English only by default (scope decision 2026-11-23); ru cases are kept for later")
    a = ap.parse_args()
    cases = json.loads((ROOT / "triage_cases.json").read_text())
    if a.lang != "all":
        cases = [c for c in cases if c["lang"] == a.lang]
    if a.only:
        cases = [c for c in cases if bool(c.get("hard")) == (a.only == "hard")]
    if a.limit:
        cases = cases[:a.limit]
    rows = []
    for c in cases:
        t0 = time.time()
        raw = ask(a.host, a.model, prompt(c), a.think)
        pred, conf = parse(raw)
        if pred == "invalid":  # one retry, as the pipeline would
            pred, conf = parse(ask(a.host, a.model, prompt(c), a.think))
        rows.append({"id": c["id"], "lang": c["lang"], "label": c["label"], "pred": pred, "confidence": conf,
                     "hard": bool(c.get("hard")), "seconds": round(time.time() - t0, 1)})
        print(f"{c['id']:9s} {c['label']:10s} -> {pred:10s} {conf:6s} {rows[-1]['seconds']:5.1f}s"
              f"{'' if pred == c['label'] else '   MISS'}", flush=True)
    ok = sum(r["pred"] == r["label"] for r in rows)
    print(f"\naccuracy {ok}/{len(rows)} = {ok / len(rows):.0%}   invalid replies: {sum(r['pred'] == 'invalid' for r in rows)}")
    for grp, name in ((False, "easy"), (True, "hard")):
        g = [r for r in rows if r["hard"] == grp]
        if g:
            print(f"  {name}: {sum(r['pred'] == r['label'] for r in g)}/{len(g)}")
    for lang in ("en", "ru"):
        g = [r for r in rows if r["lang"] == lang]
        if g:
            print(f"  {lang}: {sum(r['pred'] == r['label'] for r in g)}/{len(g)}")
    print("\nper type (precision / recall):")
    per = {}
    for t in TYPES:
        tp = sum(r["pred"] == t and r["label"] == t for r in rows)
        pp = sum(r["pred"] == t for r in rows)
        ap_ = sum(r["label"] == t for r in rows)
        per[t] = {"precision": tp / pp if pp else None, "recall": tp / ap_ if ap_ else None, "n": ap_}
        p = f"{tp / pp:.2f}" if pp else " - "
        r_ = f"{tp / ap_:.2f}" if ap_ else " - "
        print(f"  {t:10s} {p} / {r_}   n={ap_}")
    conf = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        conf[r["confidence"]][r["pred"] == r["label"]] += 1
    print("\nconfidence -> [wrong, right]:", dict(conf))
    cm = collections.Counter((r["label"], r["pred"]) for r in rows if r["label"] != r["pred"])
    print("misses (true -> predicted):", dict(cm))
    out = ROOT / "results" / f"triage-{a.model.replace(':', '_')}{'-think' if a.think else ''}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"model": a.model, "think": a.think, "accuracy": ok / len(rows), "per_type": per,
                               "rows": rows}, indent=1))
    print("wrote", out)


if __name__ == "__main__":
    main()
