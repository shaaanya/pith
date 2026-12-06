"""[security] public_only_fetch: public hosts only, no env proxy, one pinned address."""
import ipaddress
from types import SimpleNamespace

import pytest
from stubs.http_fixture_server import FIXTURES, FixtureServer, Route

from pith import netguard
from pith.config import ConfigError, load_config
from pith.pipeline.extractors import media, web
from pith.pipeline.extractors.base import NeedsClarificationError

LOOPBACK = ipaddress.ip_address("127.0.0.1")


def _port(srv):
    return srv.base.rsplit(":", 1)[1]


@pytest.fixture(name="dns")
def dns_fixture(monkeypatch):
    """Names resolve through a table of answer lists (consumed one per lookup); 127.0.0.1 counts
    as public so a loopback server can play 'the internet'. Returns the lookup log."""
    table = {"a.pub": [["127.0.0.1"]], "b.pub": [["127.0.0.1"]],
             "priv.test": [["10.0.0.5"]], "mixed.test": [["127.0.0.1", "10.0.0.5"]],
             "rebind.pub": [["127.0.0.1"], ["10.0.0.5"]]}
    log: list[str] = []

    def resolve(host):
        log.append(host)
        answers = table.get(host)
        if not answers:
            raise netguard.BlockedURL(f"cannot resolve {host!r}")
        return answers.pop(0) if len(answers) > 1 else answers[0]

    real = netguard.is_public
    monkeypatch.setattr(netguard, "is_public", lambda ip: ip == LOOPBACK or real(ip))
    monkeypatch.setattr(netguard, "resolve", resolve)
    return log


def _fetch(url, public_only=True):
    return web.fetch(url, max_bytes=100, public_only=public_only)


@pytest.mark.usefixtures("dns")
def test_public_target_is_fetched_and_pinned_to_one_lookup(dns):
    """The host is resolved once, whatever DNS says later: a rebinding answer is never used."""
    with FixtureServer({"/ok": Route(b"hello", ctype="text/plain")}) as srv:
        res = _fetch(f"http://rebind.pub:{_port(srv)}/ok")
        assert res.body == b"hello" and srv.hits == ["/ok"]
    assert dns == ["rebind.pub"]


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:{p}/x", "http://2130706433:{p}/x", "http://0x7f000001:{p}/x",
    "http://0177.0.0.1:{p}/x", "http://127.1:{p}/x", "http://localhost:{p}/x",
    "http://[::ffff:127.0.0.1]:{p}/x", "http://priv.test:{p}/x", "http://mixed.test:{p}/x",
    "http://user:pw@a.pub:{p}/x", "http://nxdomain.test:{p}/x", "file:///etc/passwd",
])
def test_refused_with_switch_on_and_nothing_is_sent(url, monkeypatch):
    """Private, odd-form, mixed, credential, unresolvable and non-http URLs never reach a server."""
    table = {"priv.test": ["10.0.0.5"], "mixed.test": ["93.184.216.34", "10.0.0.5"],
             "a.pub": ["93.184.216.34"], "localhost": ["127.0.0.1", "::1"]}
    monkeypatch.setattr(netguard, "resolve", lambda h: table.get(h) or _unresolvable(h))
    with FixtureServer({"/x": Route(b"secret")}) as srv:
        with pytest.raises((netguard.BlockedURL, ValueError)):
            _fetch(url.format(p=_port(srv)))
        assert not srv.hits


def _unresolvable(host):
    raise netguard.BlockedURL(host)


@pytest.mark.parametrize("url", ["http://127.0.0.1:{p}/x", "http://2130706433:{p}/x",
                                 "http://0x7f000001:{p}/x", "http://127.1:{p}/x"])
def test_same_urls_still_work_with_switch_off(url, monkeypatch):
    """Local behaviour is unchanged: a deliberately local URL is fetched when the switch is off."""
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    with FixtureServer({"/x": Route(b"ok", ctype="text/plain")}) as srv:
        assert _fetch(url.format(p=_port(srv)), public_only=False).body == b"ok"


@pytest.mark.usefixtures("dns")
def test_private_at_connect_time_is_refused():
    """A host that answers private the first time is refused before any connection."""
    with pytest.raises(netguard.BlockedURL):
        _fetch("http://priv.test/x")


@pytest.mark.parametrize("target", ["http://10.0.0.5/x", "http://169.254.169.254/x",
                                    "http://[::1]/x", "http://priv.test/x"])
@pytest.mark.usefixtures("dns")
def test_redirect_public_to_private_is_refused(target):
    """A public page cannot bounce the fetch into private space, by literal or by name."""
    with FixtureServer({"/r": Route(b"", 302, headers={"Location": target})}) as srv:
        with pytest.raises(netguard.BlockedURL):
            _fetch(f"http://a.pub:{_port(srv)}/r")
        assert srv.hits == ["/r"]


@pytest.mark.usefixtures("dns")
def test_redirect_to_public_host_is_followed():
    """A public to public redirect still works with the switch on."""
    routes = {"/r": Route(b"", 302), "/ok": Route(b"hi", ctype="text/plain")}
    with FixtureServer(routes) as srv:
        routes["/r"].headers["Location"] = f"http://b.pub:{_port(srv)}/ok"
        assert _fetch(f"http://a.pub:{_port(srv)}/r").body == b"hi"


@pytest.mark.usefixtures("dns")
def test_env_proxy_is_ignored(monkeypatch):
    """With the switch on the request goes to the pinned address, never through HTTP_PROXY."""
    with FixtureServer({"/p": Route(b"proxied")}) as proxy, \
            FixtureServer({"/ok": Route(b"direct", ctype="text/plain")}) as srv:
        monkeypatch.setenv("http_proxy", proxy.base)
        monkeypatch.setenv("HTTP_PROXY", proxy.base)
        assert _fetch(f"http://a.pub:{_port(srv)}/ok").body == b"direct"
        assert not proxy.hits


def test_config_switch(tmp_path):
    """Default off; a real boolean turns it on; anything else is a configuration error."""
    def load(body):
        cfg = tmp_path / "config.toml"
        cfg.write_text(body)
        return load_config(cfg, env={})

    assert load("").public_only_fetch is False
    assert load("[security]\npublic_only_fetch = true\n").public_only_fetch is True
    with pytest.raises(ConfigError):
        load('[security]\npublic_only_fetch = "true"\n')


def test_video_links_are_refused_with_switch_on():
    """yt-dlp cannot be pinned, so with the switch on it is never run."""
    ctx = SimpleNamespace(cfg=SimpleNamespace(public_only_fetch=True), row={})
    with pytest.raises(NeedsClarificationError):
        media._from_url(ctx, "http://a.pub/video", None)  # pylint: disable=protected-access


def test_web_extractor_applies_switch(svc):
    """A submitted loopback page is saved normally, but refused once the switch is on."""
    from pith.pipeline import runner  # pylint: disable=import-outside-toplevel
    from pith.worker import Processed  # pylint: disable=import-outside-toplevel
    routes = {"/a": Route(FIXTURES / "article.html"), "/b": Route(FIXTURES / "article.html")}
    with FixtureServer(routes) as srv:
        iid = svc.inbox.submit(adapter="t", text=f"http://127.0.0.1:{_port(srv)}/a").id
        assert isinstance(runner.process(svc, iid), Processed)
        svc.cfg.public_only_fetch = True
        iid = svc.inbox.submit(adapter="t", text=f"http://127.0.0.1:{_port(srv)}/b").id
        assert not isinstance(runner.process(svc, iid), Processed)
        assert srv.hits == ["/a"]
