"""The bot reacts to a saved message: OK when processed, WARN when failed; never with words."""
from stubs.fake_telegram import FakeTelegram
from test_telegram_bot import CHAT, channel

from pith.adapters.telegram_bot import OK, WARN
from pith.domain.models import Status


def test_reacts_when_processed_and_when_failed(svc):
    with FakeTelegram() as fake:
        good, bad = fake.message(CHAT, "keep this"), fake.message(CHAT, "and this")
        ch = channel(svc, fake)
        ch.poll()
        assert fake.reactions() == []  # saved, not processed yet: no reaction
        for ext, status in ((good, Status.PROCESSED), (bad, Status.FAILED)):
            svc.inbox.set_status(svc.inbox.find_by_external("telegram", f"{CHAT}:{ext}"), status)
        ch.poll()
        ch.poll()  # a settled message is reacted to once
        assert fake.reactions() == [(CHAT, good, OK), (CHAT, bad, WARN)]
        assert fake.sent() == []


def test_split_message_waits_for_every_item(svc):
    with FakeTelegram() as fake:
        mid = fake.message(CHAT, "https://a.example/x and https://b.example/y")
        ch = channel(svc, fake)
        ch.poll()
        a, b = (svc.inbox.find_by_external("telegram", f"{CHAT}:{mid}:{i}") for i in (0, 1))
        svc.inbox.set_status(a, Status.PROCESSED)
        ch.poll()
        assert fake.reactions() == []
        svc.inbox.set_status(b, Status.NEEDS_CLARIFICATION)
        ch.poll()
        assert fake.reactions() == [(CHAT, mid, WARN)]


def test_refused_reaction_does_not_wedge_the_queue(svc):
    with FakeTelegram() as fake:
        mid = fake.message(CHAT, "keep this")
        ch = channel(svc, fake)
        ch.poll()
        svc.inbox.set_status(svc.inbox.find_by_external("telegram", f"{CHAT}:{mid}"), Status.PROCESSED)
        fake.fail_next(400)
        ch.poll()
        assert ch.state.get("react_queue") == "[]"


def test_item_saved_without_the_model_gets_warn_and_flips_to_ok_once_healed(svc):
    with FakeTelegram() as fake:
        mid = fake.message(CHAT, "keep this")
        ch = channel(svc, fake)
        ch.poll()
        iid = svc.inbox.find_by_external("telegram", f"{CHAT}:{mid}")
        svc.conn.execute("UPDATE inbox_items SET model_state='pending' WHERE id=?", (iid,))
        svc.inbox.set_status(iid, Status.PROCESSED)
        ch.poll()
        assert fake.reactions() == [(CHAT, mid, WARN)]  # processed, but not by the model: not a thumbs up
        ch.poll()
        assert fake.reactions() == [(CHAT, mid, WARN)]  # still waiting for the model: nothing new
        svc.conn.execute("UPDATE inbox_items SET model_state=NULL WHERE id=?", (iid,))  # heal re-ran it
        ch.poll()
        assert fake.reactions() == [(CHAT, mid, WARN), (CHAT, mid, OK)]
        ch.poll()
        assert len(fake.reactions()) == 2 and ch.state.get("react_degraded") == "[]"
