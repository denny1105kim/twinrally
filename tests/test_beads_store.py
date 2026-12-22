"""The same ledger on a real Beads. Skipped when `bd` is not installed; CI runs it against several versions."""

import datetime as dt
import shutil
import subprocess

import pytest

from conftest import git
from twinrally import notes as N
from twinrally.model import AWAITING, CLOSED, IN_PROGRESS, OPEN, Conflict, NotFound, Refused, TwinrallyError
from twinrally.runner import Runner

pytestmark = pytest.mark.skipif(not shutil.which("bd"), reason="Beads (bd) is not installed")
GOOD = "Rewrote the parser; 12 tests pass"


@pytest.fixture
def beads(repo, make, monkeypatch):
    for name in ("BEADS_DIR", "BEADS_ACTOR", "BD_ACTOR"):
        monkeypatch.delenv(name, raising=False)
    subprocess.run(["bd", "init", "--prefix", "t", "--quiet"], cwd=repo, check=True, capture_output=True, timeout=120)
    # Some versions commit their files themselves, some leave that to you.
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "beads", "--no-verify", "--allow-empty")
    return make(lambda s: s["project"].update(store="bd"))


def new(ledger, title="a task", **kw):
    kw.setdefault("owner", "builder")
    return ledger.create(title, "lead", **kw)[0]


def test_life_of_an_item(beads):
    assert beads.store.prepare().endswith("already registered")
    assert beads.store.health()[0]
    item = new(beads, "-dash title, with, commas", check="good", priority=0, touches=["src/**", "docs/*"], labels=["x"])
    assert item.title == "-dash title, with, commas"
    assert (item.status, item.priority, item.owner, item.creator) == (OPEN, 0, "builder", "lead-actor")
    assert (item.check, item.touches) == ("good", ["src/**", "docs/*"])
    assert beads.claim(item.id, "builder").status == IN_PROGRESS
    with pytest.raises(Conflict):
        beads.store.claim(item.id, "somebody")
    beads.note(item.id, "lead", '--not-a-flag "quoted" $(not run)\nsecond line')
    assert beads.store.notes(item.id)[-1].text == '--not-a-flag "quoted" $(not run)\nsecond line'
    assert beads.store.notes(item.id)[-1].author == "lead-actor"
    beads.release(item.id, "builder", "later")
    assert beads.store.get(item.id).assignee == ""
    beads.claim(item.id, "builder")
    assert beads.close(item.id, "builder", GOOD).status == CLOSED
    assert beads.store.get(item.id).close_reason.startswith(GOOD)
    assert [i.id for i in beads.store.list()] == []
    assert [i.id for i in beads.store.list(closed=True)] == [item.id]
    back = beads.reopen(item.id, "builder", "the timeout is back")
    assert (back.status, back.assignee) == (OPEN, "")


def test_a_short_id_is_never_guessed(beads):
    item = new(beads)
    with pytest.raises(NotFound):
        beads.note(item.id[:-1], "builder", "to the wrong item")
    assert beads.store.notes(item.id) == []


def test_incident_promise_and_proof(beads, clock):
    item, _ = beads.create("api is red", "lead", owner="builder", key="api", cause="timeout after 3 s")
    assert beads.create("again", "lead", key="api", cause="timeout after 9 s")[1] == "folded"
    number = beads.promise(item.id, "builder", clock() + dt.timedelta(hours=1), "numbers")
    assert not N.promises(beads.store.notes(item.id), beads.trusted(item))[0].done
    beads.keep_promise(item.id, "builder", number, "sent")
    beads.claim(item.id, "builder")
    beads.await_proof(item.id, "builder", clock() + dt.timedelta(hours=1), "nightly numbers", "good")
    assert beads.store.get(item.id).status == AWAITING
    clock.forward(hours=2)
    assert "proven" in beads.tick()[0]
    assert beads.store.get(item.id).status == CLOSED
    assert beads.create("api is red", "lead", key="api", cause="timeout after 1 s")[1] == "reopened"


def test_agents_work_on_beads(beads, repo):
    fine = beads.create("one", "lead", owner="builder", check="good", description="DO: write a.txt x; done")[0]
    wrong = beads.create("two", "lead", owner="builder", check="bad", description="DO: write b.txt x; done")[0]
    Runner(beads, say=lambda text: None).run(once=True, idle_s=0.2)
    assert beads.store.get(fine.id).status == CLOSED
    assert (beads.store.get(wrong.id).status, beads.store.get(wrong.id).assignee) == (OPEN, "")
    assert (repo / "a.txt").exists() and not (repo / "b.txt").exists()


def test_a_refused_close_changes_nothing(beads):
    item = new(beads, check="bad")
    beads.claim(item.id, "builder")
    with pytest.raises(Refused):
        beads.close(item.id, "builder", GOOD)
    assert beads.store.get(item.id).status == IN_PROGRESS


def test_a_missing_bd_is_explained(beads):
    beads.store.binary = "no-such-bd"
    with pytest.raises(TwinrallyError, match="was not found"):
        beads.store.list()
