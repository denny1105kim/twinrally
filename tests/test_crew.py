"""Builders and inspectors working with each other: watches, inspections, questions, escalation."""

import datetime as dt

import pytest

from conftest import git
from twinrally import notes as N
from twinrally.cli import board
from twinrally.inbox import Inbox
from twinrally.model import AWAITING, BLOCKED, CLOSED, IN_PROGRESS, OPEN, Conflict, Refused, TwinrallyError
from twinrally.runner import Runner
from twinrally.watch import Watches

GOOD = "Rewrote the parser; 12 tests pass"


def item(ledger, do="done", **kw):
    kw.setdefault("owner", "builder")
    return ledger.create(kw.pop("title", "task"), "lead", description=f"DO: {do}", **kw)[0]


def run(ledger, **kw):
    return Runner(ledger, say=lambda text: None).run(once=True, idle_s=0.2, **kw)


def markers(ledger, item):
    """What happened to the item, without the two marks that only say that something began or ended."""
    found = [parsed for note in ledger.store.notes(item.id) if (parsed := N.read_marker(note.text))]
    return [parsed for parsed in found if parsed[0] not in ("started", "freed")]


# -- watches ------------------------------------------------------------------------------------------------------------


@pytest.fixture
def watched(make, repo):
    """A check that is green while the file `ok` exists; its red text is the content of `why`."""

    def change(settings):
        code = "import os,sys; print(open('why').read()); sys.exit(not os.path.exists('ok'))"
        settings["checks"]["site"] = {"command": [settings["providers"]["fake"]["command"][0], "-c", code]}
        settings["watches"] = {"site": {"check": "site", "owner": "builder", "inspector": "critic", "every_minutes": 10}}

    (repo / "why").write_text("timeout after 3 s")
    return make(change)


def test_a_red_streak_becomes_one_item_for_the_builder(watched, repo, clock):
    look = Watches(watched)
    assert "once more" in look.look()[0]
    assert look.look() == []  # not due yet
    assert watched.live() == []  # red once is noise
    clock.forward(minutes=11)
    assert "created for builder" in look.look()[0]
    filed = watched.live()[0]
    assert (filed.owner, filed.creator, filed.check, filed.priority) == ("builder", "critic", "site", 1)
    for _ in range(3):
        clock.forward(minutes=11)
        assert "is on it" in look.look()[0]
    assert len(watched.live()) == 1 and watched.store.notes(filed.id) == []  # the same news is not told again
    (repo / "why").write_text("certificate expired")
    clock.forward(minutes=11)
    assert "folded" in look.look()[0]  # another cause is news


def test_green_again_closes_only_what_nobody_holds(watched, repo, clock):
    look = Watches(watched)

    def rounds(count):
        out = []
        for _ in range(count):
            clock.forward(minutes=11)
            out += look.look()
        return out

    rounds(2)
    first = watched.live()[0]
    (repo / "ok").touch()
    assert "nobody had started" in rounds(3)[-1]
    assert watched.store.get(first.id).status == CLOSED

    (repo / "ok").unlink()
    assert "reopened" in rounds(2)[-1]  # the same problem, the same item
    watched.claim(first.id, "builder")
    (repo / "ok").touch()
    assert "its holder decides" in rounds(3)[-1]
    held = watched.store.get(first.id)
    assert (held.status, held.assignee) == (IN_PROGRESS, "builder")
    rounds(3)
    assert [m[0] for m in markers(watched, first)].count("recovered") == 2  # once per recovery, not per round
    watched.close(first.id, "builder", "The proxy dropped idle connections; keep-alive set, 0 timeouts since")


def test_a_watched_problem_is_found_fixed_and_proven(make, repo):
    """The whole circle: inspector finds, builder fixes, inspector agrees, the check passes on the merged result."""

    def change(settings):
        python = settings["providers"]["fake"]["command"][0]
        settings["checks"]["site"] = {"command": [python, "-c", "import os; assert os.path.exists('fix.txt')"]}
        settings["watches"] = {"site": {"check": "site", "owner": "builder", "inspector": "critic", "red_after": 1}}
        settings["roles"]["builder"].update(inspector="critic")

    ledger = make(change)
    Watches(ledger).look()
    filed = ledger.live()[0]
    # The fake agent needs its order in the notes; a real one would read the failure text.
    ledger.store.add_note(filed.id, "DO: write fix.txt x; done", "lead-actor")
    assert all(outcome.ok for outcome in run(ledger))
    closed = ledger.store.get(filed.id)
    assert closed.status == CLOSED and "passed" in closed.close_reason
    assert "approved by critic" in markers(ledger, filed)[0][2]
    assert "green" in Watches(ledger).look(all_now=True)[0]


# -- a person inspects -----------------------------------------------------------------------------------------------------


@pytest.fixture
def judged(make):
    return make(lambda s: s["roles"]["builder"].update(inspector="person"))


def test_nothing_lands_before_the_person_agrees(judged, repo):
    inbox = Inbox(judged)
    inbox.pull("person")
    one = item(judged, "write a.txt x; done")
    run(judged)
    assert judged.store.get(one.id).status == AWAITING and not (repo / "a.txt").exists()
    assert any(f"twinrally inspect {one.id}" in line for line in inbox.pull("person"))
    assert board(judged, True)["person"]["to inspect"] == [one.id]
    with pytest.raises(Refused, match="inspected by person"):
        judged.inspect(one.id, "critic", True, "looks right to me")
    judged.inspect(one.id, "person", True, "Read the diff, tried it once")
    assert Runner(judged).land()[0].ok
    assert (repo / "a.txt").exists() and judged.store.get(one.id).status == CLOSED
    with pytest.raises(Conflict):
        judged.inspect(one.id, "person", True, "and again, just in case")


def test_a_rejection_goes_back_with_its_reason(judged, repo):
    one = item(judged, "write a.txt x; done")
    run(judged)
    judged.inspect(one.id, "person", False, "a.txt line 1: the wrong unit")
    back = judged.store.get(one.id)
    assert (back.status, back.assignee) == (OPEN, "")
    assert "the wrong unit" in markers(judged, one)[-1][2]
    assert Runner(judged).land() == []


# -- questions -------------------------------------------------------------------------------------------------------------


def test_a_question_parks_the_item_and_the_answer_frees_it(ledger):
    inbox = Inbox(ledger)
    [inbox.pull(role) for role in ("builder", "person")]
    one = item(ledger)
    ledger.claim(one.id, "builder")
    asked = ledger.ask(one.id, "builder", "person", "Which of the two formats do the users have?")
    waiting = ledger.store.get(one.id)
    assert (waiting.status, waiting.assignee) == (BLOCKED, "")
    assert (asked.owner, asked.asked_for) == ("person", one.id)
    assert "Which of the two formats" in inbox.pull("person")[0]
    assert ledger.tick() == []
    ledger.close(asked.id, "person", "Version 2 only, checked 200 accounts")
    freed = ledger.store.get(one.id)
    assert freed.status == OPEN
    assert "Version 2 only" in markers(ledger, one)[-1][2]
    assert any("Version 2 only" in line for line in inbox.pull("builder"))


def test_two_questions_need_two_answers_and_a_crash_heals(ledger):
    one = item(ledger)
    first = ledger.ask(one.id, "builder", "person", "What is the first number?")
    ledger.store.set_status(one.id, OPEN, "builder")
    second = ledger.ask(one.id, "builder", "lead", "What is the second number?")
    ledger.close(first.id, "person", "The first number is 1, see the table")
    assert ledger.store.get(one.id).status == BLOCKED
    ledger.store.close(second.id, "The second number is 2, see the table", "lead-actor")  # closed behind our back
    assert ledger.store.get(one.id).status == BLOCKED
    assert "all questions are answered" in ledger.tick()[0]
    assert ledger.store.get(one.id).status == OPEN
    assert [m[0] for m in markers(ledger, one)].count("answered") == 2


def test_a_block_by_a_person_is_left_alone(ledger):
    one = item(ledger)
    ledger.store.set_status(one.id, BLOCKED, "builder")
    assert ledger.tick() == []
    assert ledger.store.get(one.id).status == BLOCKED


def test_questions_that_make_no_sense(ledger):
    one = item(ledger)
    with pytest.raises(TwinrallyError, match="asking yourself"):
        ledger.ask(one.id, "builder", "builder", "What do I think about this?")
    with pytest.raises(TwinrallyError, match="no role"):
        ledger.ask(one.id, "builder", "nobody", "Is anybody out there?")
    with pytest.raises(Refused, match="owner_only"):
        ledger.ask(one.id, "critic", "lead", "May I join in on this?")
    assert ledger.store.get(one.id).status == OPEN and len(ledger.live()) == 1


def test_one_agent_asks_another_and_finishes(ledger, repo):
    one = item(ledger, "ask critic")
    run(ledger)
    assert ledger.store.get(one.id).status == CLOSED
    assert (repo / "limit.txt").read_text() == "42"
    assert not (repo / "vandalism.txt").exists()  # who answers does not change files
    kinds = [m[0] for m in markers(ledger, one)]
    assert kinds == ["asked", "answered", "ready-to-land", "landed"]
    assert N.attempts(ledger.store.notes(one.id)) == 0  # a good question is not a failure


def test_asking_for_ever_ends(make):
    ledger = make(lambda s: s.update(rules={"attempts": {"max_questions": 1}}))
    one = item(ledger, "ask person")
    run(ledger)
    ledger.close(next(i for i in ledger.live() if i.asked_for).id, "person", "I do not know that number")
    run(ledger)
    assert "more than 1 questions" in markers(ledger, one)[-1][2]


# -- when agents cannot do it ----------------------------------------------------------------------------------------------


def test_the_lead_hears_about_it_once(make):
    ledger = make(lambda s: s["run"].update(escalate_to="lead"))
    inbox = Inbox(ledger)
    inbox.pull("lead")
    one = item(ledger, "crash")
    for _ in range(4):
        run(ledger)
    lines = [line for line in inbox.pull("lead") if "escalated" in line]
    assert len(lines) == 1 and f"twinrally retry {one.id}" in lines[0]


def test_the_board_shows_who_waits_for_whom(ledger, clock):
    doing, asking, proving, free = (item(ledger, title=t) for t in ("doing", "asking", "proving", "free"))
    ledger.claim(doing.id, "builder")
    ledger.ask(asking.id, "builder", "critic", "How is this meant to work?")
    ledger.await_proof(proving.id, "builder", clock() + dt.timedelta(hours=1), "the nightly run")
    ledger.create("unowned", "lead")
    rows = board(ledger, True)
    assert rows["builder"]["doing"] == [doing.id]
    assert rows["builder"]["waits for an answer"] == [asking.id]
    assert rows["builder"]["done, not proven"] == [proving.id]
    assert free.id in rows["builder"]["ready"] and len(rows["critic"]["ready"]) == 2
    assert "no owner" in board(ledger, False)[-1]


def test_worktrees_are_gone_after_every_kind_of_end(ledger, repo):
    for do in ("ask critic", "blocked", "crash", "write z.txt x; done"):
        item(ledger, do)
    run(ledger)
    assert len(git(repo, "worktree", "list").splitlines()) == 1
    assert list((repo / ".twinrally/worktrees").iterdir()) == []
