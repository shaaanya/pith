"""Calibrate and check auto-grouping on real embeddings: cluster purity/coverage per LINK value and
leave-one-out attach separation per ATTACH value, over eval/notes/group_cases.json (8 topics x 5 notes).

    uv run python eval/notes/run_group_eval.py [--model nomic-embed-text] [--url http://localhost:11434]

Needs a local Ollama with the embedding model pulled. Prints a table; no files are written."""
import argparse
import itertools
import json
import sys
import urllib.request
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[1] / "src"))
sys.path.insert(0, str(ROOT))

# pylint: disable=wrong-import-position
from run_notes_eval import make_registry  # noqa: E402
from pith.pipeline import group as grouping  # noqa: E402
from pith.pipeline.group import ATTACH, LINK, MIN_SIZE, cluster  # noqa: E402

CASES = Path(__file__).with_name("group_cases.json")


def embed(url, model, texts):
    """Unit vectors for the texts from Ollama's /api/embed."""
    req = urllib.request.Request(f"{url}/api/embed", headers={"Content-Type": "application/json"},
                                 data=json.dumps({"model": model, "input": texts}).encode())
    v = np.array(json.load(urllib.request.urlopen(req, timeout=300))["embeddings"], dtype=np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def main():
    """Print the calibration tables."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="nomic-embed-text")
    ap.add_argument("--url", default="http://localhost:11434")
    ap.add_argument("--name", metavar="LLM", help="also name each topic's notes with this Ollama model, e.g. gemma4:e4b")
    a = ap.parse_args()
    cases = json.loads(CASES.read_text())
    lab = [c["topic"] for c in cases]
    v = embed(a.url, a.model, [f"{c['title']}\n{c['body']}" for c in cases])
    sim = v @ v.T
    pairs = list(itertools.combinations(range(len(cases)), 2))
    same = [sim[i, j] for i, j in pairs if lab[i] == lab[j]]
    diff = [sim[i, j] for i, j in pairs if lab[i] != lab[j]]
    print(f"model {a.model}: same-topic median {np.median(same):.3f}, different-topic median {np.median(diff):.3f}")
    print(f"current LINK={LINK} ATTACH={ATTACH} MIN_SIZE={MIN_SIZE}\n\nLINK  clusters  covered  min purity")
    for link in (0.45, 0.5, 0.55, 0.6, 0.65):
        cs = cluster(v, MIN_SIZE, link)
        pur = [max(Counter(lab[i] for i in c).values()) / len(c) for c in cs]
        print(f"{link:.2f}  {len(cs):8d}  {sum(map(len, cs)):3d}/{len(cases)}  {min(pur, default=0):.2f}")
    own, other = [], []
    for i in range(len(cases)):
        for t in set(lab):
            idx = [j for j in range(len(cases)) if lab[j] == t and j != i]
            c = v[idx].sum(0)
            (own if t == lab[i] else other).append(float(v[i] @ (c / np.linalg.norm(c))))
    print("\nATTACH  own topic kept  other topic wrongly joined")
    for t in (0.6, 0.64, 0.68, 0.72):
        print(f"{t:.2f}    {np.mean(np.array(own) >= t):6.0%}          {np.mean(np.array(other) >= t):6.1%}")


    if a.name:
        _, backend = make_registry(a.name, False, 8192)
        print("\nNaming (model sees the 5 titles of one topic):")
        ok = 0
        for t in dict.fromkeys(lab):
            titles = [c["title"] for c in cases if c["topic"] == t]
            got = grouping._name(backend, titles)  # pylint: disable=protected-access
            ok += got is not None
            print(f"  {t:10s} -> {got[:3] if got else 'UNUSABLE (rules would name it)'}")
        print(f"usable answers: {ok}/{len(set(lab))}")


if __name__ == "__main__":
    main()
