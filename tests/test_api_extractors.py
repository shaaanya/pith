"""Thread / Q&A / repo extractors against saved real API responses; no network. Each falls back to the
plain page when the API gives nothing usable."""
import base64
import json
from pathlib import Path
from urllib.parse import urlparse

from pith.pipeline import runner, shapes
from pith.pipeline.extractors import api, web
from pith.worker import Processed
from test_note import Fake, reg  # noqa: F401

FIX = Path(__file__).parent / "fixtures" / "types"


def load(name):
    return (FIX / name).read_bytes()


class Net:
    """Stands in for web.fetch: {url prefix: bytes | (status, bytes)}; anything else is a 404."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, url, **kw):
        self.calls.append(url)
        for prefix, body in self.routes.items():
            if url.startswith(prefix):
                status, data = body if isinstance(body, tuple) else (200, body)
                return web.FetchResult(status, "application/json", data, url)
        return web.FetchResult(404, "text/plain", b"nope", url)


def run(svc, monkeypatch, url, routes, page=None):
    net = Net(routes)
    monkeypatch.setattr(web, "fetch", net)
    iid = svc.inbox.submit(adapter="t", text=url).id
    assert isinstance(runner.process(svc, iid), Processed)
    return net, svc.conn.execute("SELECT * FROM sources").fetchone()


def segs(svc):
    return "\n".join(r["text"] for r in svc.conn.execute("SELECT text FROM segments ORDER BY id"))


def test_url_types():
    got = [shapes.url_type(urlparse(u)) for u in (
        "https://news.ycombinator.com/item?id=8863", "https://bsky.app/profile/bsky.app/post/3l6oveex3ii2l",
        "https://stackoverflow.com/questions/11227809/why", "https://github.com/psf/requests",
        "https://github.com/pricing", "https://example.com/post", "https://x.com/jack/status/20")]
    assert got == ["thread", "thread", "qa", "repo", None, None, "thread"]


def test_text_of_keeps_code_blocks_verbatim():
    out = api.text_of("<p>Use <code>x</code> &amp; run:</p><pre><code>if a &lt; b:\n    go()\n</code></pre><p>Done</p>")
    assert "Use x & run:" in out and "```\nif a < b:\n    go()\n```" in out and out.endswith("Done")


def test_hacker_news_thread(svc, monkeypatch):
    net, src = run(svc, monkeypatch, "https://news.ycombinator.com/item?id=8863",
                   {api.HN_API: load("hn_item.json")})
    assert src["content_type"] == "thread" and "Dropbox" in src["title"]
    text = segs(svc)
    assert "# My YC app: Dropbox" in text and "dhouston: oh, and a mac port is coming" in text


def test_bluesky_thread_resolves_handle_uris(svc, monkeypatch):
    net, src = run(svc, monkeypatch, "https://bsky.app/profile/bsky.app/post/3l6oveex3ii2l",
                   {api.BSKY_API: load("bsky_thread.json")})
    assert src["content_type"] == "thread" and "at%3A%2F%2Fbsky.app%2Fapp.bsky.feed.post%2F3l6oveex3ii2l" in net.calls[0]
    assert segs(svc).startswith("bsky.app:")


def test_stack_overflow_question_with_answers(svc, monkeypatch):
    routes = {api.SE_API + "11227809/answers": load("se_answers.json"), api.SE_API + "11227809": load("se_question.json")}
    net, src = run(svc, monkeypatch, "https://stackoverflow.com/questions/11227809/why", routes)
    assert src["content_type"] == "qa" and "site=stackoverflow" in net.calls[0]
    assert "Answer" in segs(svc) and "# " in segs(svc)


def test_github_repo_reads_facts_and_readme(svc, monkeypatch):
    readme = json.loads(load("gh_readme.json"))
    routes = {api.GH_API + "psf/requests/readme": json.dumps(readme).encode(), api.GH_API + "psf/requests": load("gh_repo.json")}
    net, src = run(svc, monkeypatch, "https://github.com/psf/requests", routes)
    assert src["content_type"] == "repo"
    text = segs(svc)
    assert "Repository: psf/requests" in text and "Language: Python" in text
    assert base64.b64decode(readme["content"]).decode()[:40] in text


def test_rate_limit_falls_back_to_the_plain_page_not_a_retryable_error(svc, monkeypatch):
    page = b"<html><head><title>psf/requests</title></head><body><main><h1>requests</h1>" + b"<p>HTTP for humans. " * 40 + b"</p></main></body></html>"

    def net(url, **kw):
        if "api.github.com" in url:
            return web.FetchResult(403, "application/json", b'{"message":"rate limit"}', url)
        return web.FetchResult(200, "text/html", page, url)
    monkeypatch.setattr(web, "fetch", net)
    iid = svc.inbox.submit(adapter="t", text="https://github.com/psf/requests").id
    assert isinstance(runner.process(svc, iid), Processed)
    assert svc.conn.execute("SELECT content_type FROM sources").fetchone()[0] == "web"
    assert "HTTP for humans" in segs(svc)


def test_x_post_says_replies_need_a_paste(svc, monkeypatch):
    from pith.pipeline.extractors.base import ExtractCtx
    monkeypatch.setattr(web, "fetch", Net({api.X_OEMBED: load("x_oembed.json")}))
    row = svc.inbox.get(svc.inbox.submit(adapter="t", text="https://x.com/jack/status/20").id)
    ex = api.extract_thread(ExtractCtx(row, svc.blobs, svc.registry, svc.cfg))
    assert "just setting up my twttr" in ex.text
    assert "paste the thread" in ex.metadata["partial"]
