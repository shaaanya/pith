"""Connector routing: which submissions a rule claims, and what payload it hands over."""
from pith.connectors.router import Connector, Router
from pith.connectors.ports import DEFAULT_ADAPTERS, Event


def conn(name="job", match=None, adapters=None, **spec):
    """A Connector as the config loader builds it."""
    return Connector(name=name, spec={"name": name, "type": "command", **spec},
                     adapters=frozenset(adapters or DEFAULT_ADAPTERS),
                     match=match if match is not None else {"prefix": "job:"},
                     attempts=1, timeout=900)


def ev(text="job: https://x.test/1", adapter="telegram", kind="text", url=None, platform=None,
       child=False, name="submitted"):
    """A submitted event."""
    return Event(name=name, adapter=adapter, kind=kind, text=text, url=url, platform=platform,
                 child=child)


def test_prefix_matches_and_strips():
    route = Router([conn()]).route(ev())
    assert route.connector.name == "job"
    assert route.payload == "https://x.test/1"


def test_prefix_is_case_insensitive_first_token_only():
    router = Router([conn()])
    assert router.route(ev("JOB: a")).payload == "a"
    assert router.route(ev("my job: a")) is None


def test_prefix_only_message_does_not_route():
    router = Router([conn()])
    assert router.route(ev("job:")) is None
    assert router.route(ev("job:   ")) is None


def test_first_match_wins_in_config_order():
    router = Router([conn("a", {"prefix": "x:"}), conn("b", {"prefix": "job:"}),
                     conn("c", {"prefix": "job:"})])
    assert router.route(ev()).connector.name == "b"


def test_all_match_keys_must_hold():
    router = Router([conn(match={"prefix": "job:", "platform": "github"})])
    assert router.route(ev(platform="unknown")) is None
    assert router.route(ev(platform="github")) is not None


def test_url_glob_matches_host_and_path():
    router = Router([conn(match={"url": "example.com/jobs/*"})])
    hit = ev("https://Example.com/jobs/42?utm_source=x", kind="url",
             url="https://Example.com/jobs/42?utm_source=x")
    miss = ev("https://example.com/blog/1", kind="url", url="https://example.com/blog/1")
    assert router.route(hit).payload == "https://Example.com/jobs/42?utm_source=x"
    assert router.route(miss) is None


def test_child_events_never_route():
    assert Router([conn()]).route(ev(child=True)) is None


def test_default_adapters_exclude_untrusted():
    router = Router([conn()])
    for bad in ("imap", "telegram_export", "fs"):
        assert router.route(ev(adapter=bad)) is None
    for good in ("telegram", "http", "cli", "dashboard"):
        assert router.route(ev(adapter=good)) is not None


def test_explicit_adapters_list_overrides_default():
    router = Router([conn(adapters=["imap"])])
    assert router.route(ev(adapter="imap")) is not None
    assert router.route(ev(adapter="telegram")) is None


def test_event_name_must_match():
    assert Router([conn()]).route(ev(name="saved")) is None


def test_predicate_dotted_path_is_called_with_the_event():
    seen = []

    def pred(event):
        seen.append(event)
        return event.platform == "github"

    global PRED  # reachable as "tests.test_connectors_router:PRED"
    PRED = pred
    router = Router([conn(match={"predicate": f"{__name__}:PRED"})])
    assert router.route(ev(platform="github")) is not None
    assert router.route(ev(platform="unknown")) is None
    assert len(seen) == 2


def test_kind_and_platform_equality_without_prefix_keeps_text_as_payload():
    router = Router([conn(match={"kind": "url"})])
    e = ev("https://x.test/1", kind="url", url="https://x.test/1")
    assert router.route(e).payload == "https://x.test/1"


def test_prefix_in_the_context_routes_a_bare_link():
    """Chat adapters send the link as text and the user's own words as context."""
    e = Event("submitted", "telegram", "url", "https://x.test/1", "https://x.test/1", None,
              context="job: https://x.test/1")
    route = Router([conn()]).route(e)
    assert route.payload == "https://x.test/1"


def test_context_prefix_alone_still_routes_the_text_it_came_with():
    e = Event("submitted", "telegram", "url", "https://x.test/1", "https://x.test/1", None, context="JOB:")
    assert Router([conn()]).route(e).payload == "https://x.test/1"


def test_a_context_without_the_prefix_does_not_route():
    e = Event("submitted", "telegram", "url", "https://x.test/1", "https://x.test/1", None,
              context="read later: https://x.test/1")
    assert Router([conn()]).route(e) is None
