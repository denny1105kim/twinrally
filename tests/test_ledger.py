import datetime as dt
import sys
import threading

import pytest

from twinrally import notes as N
from twinrally.model import AWAITING, CLOSED, IN_PROGRESS, OPEN, Conflict, NotFound, Refused, TwinrallyError

GOOD = "Rewrote the parser; 12 tests pass"


def new(ledger, title="a task", **kw):
    kw.setdefault("owner", "builder")
    return ledger.create(title, "lead", **kw)[0]


def test_life_of_an_item(ledger):
    item = new(ledger, check="good", priority=1, touches=["src/**"])
    assert (item.status, item.owner, item.check, item.touches, item.creator) == (
        OPEN,
        "builder",
        "good",
        ["src/**"],
        "lead-actor",
    )
    assert ledger.claim(item.id, "builder").status == IN_PROGRESS
    ledger.note(item.id, "builder", "half way")
    closed = ledger.close(item.id, "builder", GOOD)
    assert closed.status == CLOSED
    assert "check good passed" in closed.close_reason


def test_a_failing_check_beats_any_claim(ledger):
    item = new(ledger, check="bad")
    ledger.claim(item.id, "builder")
    with pytest.raises(Refused, match="check bad FAILED"):
        ledger.close(item.id, "builder", "All tests pass, I promise: 100 of 100")
    assert ledger.store.get(item.id).status == IN_PROGRESS
    assert "boom" in ledger.store.notes(item.id)[-1].text


def test_a_check_that_hangs_is_a_failure(ledger):
    item = new(ledger, check="slow")
    with pytest.raises(Refused, match="no result after 1 s"):
        ledger.close(item.id, "builder", GOOD)


def test_a_bare_done_is_not_a_reason(ledger):
    item = new(ledger)
    with pytest.raises(Refused, match="proof_on_close"):
        ledger.close(item.id, "builder", "done")


def test_labelled_items_need_a_number(make):
    ledger = make(lambda s: s.update(rules={"proof_on_close": {"labels": ["critical"]}}))
    item = new(ledger, labels=["critical"])
    with pytest.raises(Refused, match="critical"):
        ledger.close(item.id, "builder", "Measured it and it is much faster now")
    assert ledger.close(item.id, "builder", "Median went from 900 ms to 120 ms").status == CLOSED


def test_only_the_owner_acts_and_everyone_may_write(ledger):
    item = new(ledger)
    with pytest.raises(Refused, match="owner_only"):
        ledger.claim(item.id, "critic")
    with pytest.raises(Refused, match="owner_only"):
        ledger.close(item.id, "critic", GOOD)
    ledger.note(item.id, "critic", "I saw this before")


def test_claim_cap(make):
    ledger = make(lambda s: s["roles"]["builder"].update(wip=1))
    first, second = new(ledger), new(ledger)
    ledger.claim(first.id, "builder")
    ledger.claim(first.id, "builder")  # mine already: not a second one
    with pytest.raises(Refused, match=first.id):
        ledger.claim(second.id, "builder")
    ledger.release(first.id, "builder", "wrong one")
    ledger.claim(second.id, "builder")


def test_one_winner_when_many_claim(make):
    ledger = make(lambda s: s["roles"].update({f"r{i}": {} for i in range(8)}))
    item = ledger.create("race", "lead")[0]
    won, lost = [], []

    def grab(name):
        try:
            ledger.claim(item.id, name)
            won.append(name)
        except Conflict:
            lost.append(name)

    threads = [threading.Thread(target=grab, args=(f"r{i}",)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert (len(won), len(lost)) == (1, 7)
    assert ledger.store.get(item.id).assignee == won[0]


def test_one_incident_is_one_item(ledger):
    first, action = ledger.create("api is red", "lead", owner="builder", key="api", cause="timeout after 31 s")
    assert action == "created"
    again, action = ledger.create("api is red again", "lead", key="api", cause="timeout after 77 s")
    assert (again.id, action) == (first.id, "folded")
    ledger.close(first.id, "builder", GOOD)
    back, action = ledger.create("api is red", "lead", key="api", cause="timeout after 5 s")
    assert (back.id, action, back.status) == (first.id, "reopened", OPEN)
    ledger.close(first.id, "builder", GOOD)
    other, action = ledger.create("api is red", "lead", key="api", cause="certificate expired")
    assert action == "created" and other.id != first.id


def test_an_old_incident_is_a_new_item(ledger, clock):
    first, _ = ledger.create("api is red", "lead", key="api")
    ledger.close(first.id, "lead", GOOD)
    clock.forward(days=4)
    second, action = ledger.create("api is red", "lead", key="api")
    assert action == "created" and second.id != first.id


def test_the_same_incident_filed_at_once(ledger):
    results = []
    threads = [threading.Thread(target=lambda: results.append(ledger.create("boom", "lead", key="k")[1])) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["created", *["folded"] * 5]
    assert len(ledger.live()) == 1


def test_a_silent_claim_lapses_and_a_working_one_does_not(ledger, clock):
    quiet, busy, promised = new(ledger), new(ledger), new(ledger)
    for item in (quiet, busy, promised):
        ledger.claim(item.id, "builder")
    ledger.promise(promised.id, "builder", clock() + dt.timedelta(hours=60), "waits for the nightly build")
    clock.forward(hours=25)
    ledger.store.add_note(busy.id, "still on it", "builder")
    # The note above carries the real clock; a turned clock needs the rule to see it as recent.
    clock.shift -= dt.timedelta(hours=2)
    report = ledger.tick()
    assert report == []
    clock.forward(hours=3)
    released = [line.split(":")[0] for line in ledger.tick()]
    assert quiet.id in released and promised.id not in released
    assert ledger.store.get(quiet.id).status == OPEN


def test_promises_belong_to_the_one_who_gave_them(ledger, clock):
    item = new(ledger)
    number = ledger.promise(item.id, "builder", clock() + dt.timedelta(hours=1), "numbers by then")
    with pytest.raises(Refused, match="cannot mark it done"):
        ledger.keep_promise(item.id, "critic", number, "looks fine")
    with pytest.raises(TwinrallyError, match="marker"):
        ledger.note(item.id, "critic", N.mark("promise-done", id=number))
    # Even a marker written behind Twinrally's back does not count.
    ledger.store.add_note(item.id, N.mark("promise-done", id=number), "critic")
    assert not N.promises(ledger.store.notes(item.id), ledger.trusted(item))[0].done
    ledger.keep_promise(item.id, "builder", number, "posted")
    assert N.promises(ledger.store.notes(item.id), ledger.trusted(item))[0].done


def test_a_dated_proof_is_judged_by_its_check(ledger, clock):
    good, bad = new(ledger), new(ledger)
    due = clock() + dt.timedelta(hours=1)
    assert ledger.await_proof(good.id, "builder", due, "nightly numbers", "good").status == AWAITING
    ledger.await_proof(bad.id, "builder", due, "nightly numbers", "bad")
    assert ledger.tick() == []
    clock.forward(hours=2)
    assert len(ledger.tick()) == 2
    assert ledger.store.get(good.id).status == CLOSED
    assert ledger.store.get(bad.id).status == OPEN


def test_reopen_needs_its_reason_before_it_writes(ledger):
    item = new(ledger)
    ledger.close(item.id, "builder", GOOD)
    with pytest.raises(TwinrallyError, match="what came back"):
        ledger.reopen(item.id, "builder", "again")
    assert ledger.store.get(item.id).status == CLOSED
    with pytest.raises(Refused, match="note_on_closed"):
        ledger.note(item.id, "lead", "nobody would read this")
    assert ledger.reopen(item.id, "builder", "the timeout is back").status == OPEN


def test_ids_are_exact(ledger):
    item = new(ledger)
    with pytest.raises(NotFound):
        ledger.note(item.id[:-1], "builder", "to the wrong item")


def test_custom_rules_refuse_and_fail_closed(make, repo):
    (repo / "rule.py").write_text(
        "import json,sys\ne=json.load(sys.stdin)\n"
        "if 'crash' in e['reason']: raise RuntimeError('bug')\n"
        "if 'ticket' not in e['reason']: print('name the ticket'); sys.exit(2)\n"
    )
    ledger = make(
        lambda s: s.update(rules={"custom": [{"name": "ticket", "on": ["close"], "command": [sys.executable, "rule.py"]}]})
    )
    item = new(ledger)
    with pytest.raises(Refused, match="name the ticket"):
        ledger.close(item.id, "builder", GOOD)
    with pytest.raises(Refused, match="exit code 1"):
        ledger.close(item.id, "builder", GOOD + " crash")
    assert ledger.close(item.id, "builder", GOOD + " ticket 7").status == CLOSED
    assert ledger.rules.stats(1)["hits"]["custom:ticket"] == 2


def test_rules_can_be_switched_off(make):
    ledger = make(lambda s: s.update(rules={"owner_only": {"enabled": False}, "proof_on_close": {"enabled": False}}))
    item = new(ledger, check="bad")
    assert ledger.close(item.id, "critic", "ok").status == CLOSED
    assert "owner_only" in ledger.rules.stats(1)["off"]


def test_short_view_keeps_decisions_and_the_state(ledger):
    item = new(ledger)
    ledger.note(item.id, "lead", "DECISION: we keep the old format")
    for number in range(40):
        ledger.note(item.id, "builder", f"step {number}")
    view = N.short_view(ledger.store.notes(item.id))
    texts = [note.text for note in view.shown]
    assert texts[0].startswith("DECISION") and texts[-1] == "step 39" and len(texts) == 11 and view.hidden == 30
    ledger.note(item.id, "builder", "STATE: 40 steps done, one left")
    ledger.note(item.id, "lead", "stop, the plan changed")
    texts = [note.text for note in N.short_view(ledger.store.notes(item.id)).shown]
    assert texts == ["DECISION: we keep the old format", "STATE: 40 steps done, one left", "stop, the plan changed"]
