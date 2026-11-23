"""Triage inside the runner: off by default, and when on it types the source and builds with that shape."""
import json

from pith.pipeline import runner
from pith.providers.heuristic import HeuristicBackend
from pith.providers.ports import Capabilities, GenResult
from pith.providers.registry import Registry

TEXT = ("How to run Postgres in Docker. First pull the image with docker pull postgres:16. Then start it with "
        "docker run --name pg -e POSTGRES_PASSWORD=secret -p 5432:5432 -d postgres:16. To stop it, run "
        "docker stop pg. Warning: do not use that password outside local testing. ") * 2
UNITS = {"context": "Running Postgres in Docker.",
         "units": [{"type": "step", "text": "Pull the image with docker pull postgres:16"},
                   {"type": "step", "text": "Stop it with docker stop pg"}],
         "entities": ["Postgres", "Docker"], "gaps": []}


class Fake:
    locality, type, name = "local", "fake", "f"
    capabilities = Capabilities(text=True, context_window=8192)

    def __init__(self, label):
        self.label, self.systems = label, []

    def generate(self, messages, *, json_schema=None, max_tokens=None):
        system = messages[0]["content"]
        self.systems.append(system)
        if system.startswith("Classify saved content"):
            return GenResult(json.dumps({"type": self.label, "confidence": "high"}), "m", "f")
        return GenResult(json.dumps(UNITS), "m", "f")


def run(svc, label, triage_on):
    h = HeuristicBackend()
    h.type = "heuristic"
    fake = Fake(label)
    svc.registry = Registry({"f": fake, "heuristic": h}, {}, {"distill": ["f"], "classify": ["f"]}, False)
    svc.cfg.triage = triage_on
    iid = svc.inbox.submit(adapter="cli", text=TEXT).id
    runner.process(svc, iid)
    stages = [(r["stage"], r["detail"]) for r in svc.conn.execute(
        "SELECT stage, detail FROM processing_events WHERE inbox_id=? ORDER BY id", (iid,))]
    data = json.loads(svc.conn.execute("SELECT data_json FROM knowledge_items WHERE kind='note'").fetchone()[0])
    return fake, stages, data


def test_off_by_default_no_triage_call_and_no_shape(svc):
    fake, stages, data = run(svc, "procedure", triage_on=False)
    assert not any(s == "triage" for s, _ in stages)
    assert not any(s.startswith("Classify saved content") for s in fake.systems)
    assert data["shape"] is None


def test_on_types_the_source_and_builds_with_that_shape(svc):
    fake, stages, data = run(svc, "procedure", triage_on=True)
    assert ("triage", "procedure (high)") in stages
    assert data["shape"] == "procedure"
    extraction = [s for s in fake.systems if s.startswith("You turn a saved source")]
    assert extraction and all("This is a how-to." in s for s in extraction)


def test_an_unknown_label_leaves_the_generic_prompt(svc):
    fake, stages, data = run(svc, "unknown", triage_on=True)
    assert ("triage", "unknown (high)") in stages and data["shape"] is None
    extraction = [s for s in fake.systems if s.startswith("You turn a saved source")]
    assert extraction and not any("This is a how-to." in s for s in extraction)
