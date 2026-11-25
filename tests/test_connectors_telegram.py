"""A routed Telegram message is reacted to by its delivery status, not by the inbox row's `routed`."""
from stubs.fake_telegram import FakeTelegram
from test_telegram_bot import CHAT, channel

from pith.adapters.telegram_bot import OK, WARN
from pith.config import _connectors
from pith.connectors.router import Router
from pith.store import deliveries


def _route(svc):
    svc.cfg.connectors = _connectors({"connector": [
        {"name": "job", "match": {"prefix": "job:"}, "command": ["true"]}]})
    svc.inbox.router = Router.from_config(svc.cfg)


def test_reaction_follows_the_delivery(svc):
    _route(svc)
    with FakeTelegram() as fake:
        good, bad = fake.message(CHAT, "job: https://x.test/1"), fake.message(CHAT, "job: https://x.test/2")
        ch = channel(svc, fake)
        ch.poll()
        assert fake.reactions() == []  # handed over, delivery not finished: still waiting
        for ext, status in ((good, "done"), (bad, "failed")):
            iid = svc.inbox.find_by_external("telegram", f"{CHAT}:{ext}:0")
            assert svc.inbox.get(iid)["status"] == "routed"
            deliveries.set_status(svc.conn, deliveries.for_item(svc.conn, iid)[0]["id"], status)
        ch.poll()
        ch.poll()
        assert fake.reactions() == [(CHAT, good, OK), (CHAT, bad, WARN)]


def test_a_reply_to_a_routed_message_never_reruns_the_program(svc):
    """A casual reply adds your words to the item; it must not fire the non-idempotent hand-off again."""
    _route(svc)
    with FakeTelegram() as fake:
        mid = fake.message(CHAT, "job: https://x.test/1")
        ch = channel(svc, fake)
        ch.poll()
        iid = svc.inbox.find_by_external("telegram", f"{CHAT}:{mid}:0")
        (d,) = deliveries.for_item(svc.conn, iid)
        deliveries.set_status(svc.conn, d["id"], "done")
        svc.conn.execute("UPDATE jobs SET state='done'")
        fake.message(CHAT, "nice one", reply_to_message={"message_id": mid})
        ch.poll()
    assert deliveries.get(svc.conn, d["id"])["status"] == "done"
    assert svc.conn.execute("SELECT count(*) FROM jobs WHERE state='pending'").fetchone()[0] == 0
    assert "nice one" in svc.inbox.get(iid)["user_note"]
