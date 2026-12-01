"""Attaching the file itself (a video, a screenshot) to a save that is stuck."""
import pytest
from stubs.http_fixture_server import FIXTURES

from pith.pipeline import runner
from pith.worker import Processed

REEL = "https://www.instagram.com/reel/abc123/"


def _stuck(svc, status="needs_clarification"):
    iid = svc.inbox.submit(adapter="t", text=REEL).id
    svc.inbox.set_status(iid, status, "login or rate limit from www.instagram.com")
    svc.conn.execute("UPDATE jobs SET state='done' WHERE inbox_id=?", (iid,))
    return iid


def _events(svc, iid, stage):
    return [r["detail"] for r in svc.conn.execute(
        "SELECT detail FROM processing_events WHERE inbox_id=? AND stage=?", (iid, stage))]


@pytest.mark.parametrize("status", ["needs_clarification", "failed"])
def test_attach_stores_the_file_records_it_and_requeues(svc, status):
    iid = _stuck(svc, status)
    sha = svc.inbox.attach(iid, b"PNGDATA", "shot.png")
    assert svc.blobs.path(sha).read_bytes() == b"PNGDATA"
    row = svc.inbox.get(iid)
    assert row["status"] == "pending" and row["error"] is None
    assert row["payload_text"] == REEL and row["blob_sha256"] is None  # the link stays the record
    assert len(_events(svc, iid, "attached")) == 1
    assert svc.conn.execute("SELECT 1 FROM jobs WHERE inbox_id=? AND state='pending'",
                            (iid,)).fetchone()


def test_attach_refuses_saves_that_are_not_stuck_and_empty_files(svc):
    live = svc.inbox.submit(adapter="t", text=REEL).id
    with pytest.raises(ValueError, match="failed or need you"):
        svc.inbox.attach(live, b"x", "a.png")
    with pytest.raises(ValueError, match="empty"):
        svc.inbox.attach(_stuck(svc), b"", "a.png")
    with pytest.raises(KeyError):
        svc.inbox.attach("nope", b"x", "a.png")
    assert not _events(svc, live, "attached")


def test_runner_reads_the_attached_screenshot_and_keeps_the_link(svc, monkeypatch):
    class FakeOCR:  # pylint: disable=too-few-public-methods
        """Reads the attached screenshot."""
        def read(self, image):
            assert image.read_bytes() == (FIXTURES / "text_image.png").read_bytes()
            return "Tomato sauce: tomatoes, butter and one onion, simmered for 45 minutes."
    monkeypatch.setattr(svc.registry, "first", lambda task: FakeOCR() if task == "ocr" else None)
    iid = _stuck(svc)
    sha = svc.inbox.attach(iid, (FIXTURES / "text_image.png").read_bytes(), "text_image.png")
    assert isinstance(runner.process(svc, iid), Processed)
    row = svc.inbox.get(iid)
    assert row["content_type"] == "image"
    src = svc.conn.execute("SELECT url, blob_sha256 FROM sources WHERE id=?",
                           (row["source_id"],)).fetchone()
    assert src["url"] == REEL and src["blob_sha256"] == sha
    seg = " ".join(r[0] for r in svc.conn.execute("SELECT text FROM segments"))
    assert "Tomato sauce" in seg
    assert _events(svc, iid, "detect") == ["image (attached file)"]
