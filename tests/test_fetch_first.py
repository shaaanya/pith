"""A link is read after it is fetched: the response decides whether it is an article or a video."""

import json

import pytest
from stubs.http_fixture_server import FIXTURES, FixtureServer, Route

from pith.pipeline import runner
from pith.pipeline.extractors.base import EXTRACTORS
from pith.providers.ports import ProviderError
from pith.worker import Failed, NeedsClarification, Processed

FAKE = str(FIXTURES.parent / "stubs" / "fake_ytdlp.py")
BODY = "A long enough paragraph about quokkas on Rottnest Island and how they live. " * 8


def page(og_type: str) -> Route:
    html = (f'<html><head><title>Post</title><meta property="og:type" content="{og_type}"></head>'
            f"<body><article><p>{BODY}</p></article></body></html>")
    return Route(html.encode())


@pytest.fixture(name="ytdlp")
def _ytdlp(svc, monkeypatch, tmp_path):
    log = tmp_path / "ytdlp.log"
    monkeypatch.setenv("FAKE_YTDLP_LOG", str(log))
    monkeypatch.delenv("FAKE_YTDLP_MODE", raising=False)
    svc.cfg.yt_dlp_binary = FAKE
    return lambda: [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def read(svc, route: Route):
    with FixtureServer({"/p": route}) as srv:
        iid = svc.inbox.submit(adapter="t", text=srv.base + "/p").id
        return runner.process(svc, iid), svc.conn.execute("SELECT content_type FROM sources").fetchone()


def test_a_text_post_is_read_as_a_page_whatever_its_host(svc, ytdlp):
    done, src = read(svc, page("article"))
    assert isinstance(done, Processed) and src["content_type"] == "web"
    assert not ytdlp()


def test_a_page_that_declares_a_video_goes_to_the_media_reader(svc, ytdlp):
    done, src = read(svc, page("video.other"))
    assert isinstance(done, Processed) and src["content_type"] == "video"
    assert ytdlp()


def test_a_page_with_no_content_is_tried_as_media(svc, ytdlp):
    done, src = read(svc, Route(b"<html><head><title>App</title></head><body></body></html>"))
    assert isinstance(done, Processed) and src["content_type"] == "video"
    assert ytdlp()


def test_a_page_with_no_content_and_no_media_asks_for_a_paste(svc, ytdlp, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "fail")
    done, _ = read(svc, Route((FIXTURES / "login_wall.html").read_bytes()))
    assert isinstance(done, NeedsClarification)


def test_a_model_failure_while_reading_a_walled_video_is_retried_not_called_a_wall(svc, monkeypatch):
    def busy(_ctx):
        raise ProviderError("m: HTTP 503")
    monkeypatch.setitem(EXTRACTORS, "video", busy)
    done, _ = read(svc, Route((FIXTURES / "login_wall.html").read_bytes()))
    assert isinstance(done, Failed) and "HTTP 503" in done.error


def test_a_declared_video_the_reader_cannot_take_keeps_the_page_text(svc, ytdlp, monkeypatch):
    monkeypatch.setenv("FAKE_YTDLP_MODE", "fail")
    done, src = read(svc, page("video.other"))
    assert isinstance(done, Processed) and src["content_type"] == "web"
