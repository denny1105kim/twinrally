import threading
import time

import pytest

from conftest import git
from twinrally import notes as N
from twinrally.config import Provider, Role
from twinrally.model import AWAITING, CLOSED, OPEN
from twinrally.runner import Runner, agent_command


def item(ledger, do, **kw):
    kw.setdefault("owner", "builder")
    return ledger.create(kw.pop("title", "task"), "lead", description=f"DO: {do}", **kw)[0]


def run(ledger, **kw):
    lines = []
    outcomes = Runner(ledger, say=lines.append).run(once=True, idle_s=0.2, **kw)
    return outcomes, lines


def last_marker(ledger, item):
    return [N.read_marker(note.text) for note in ledger.store.notes(item.id) if N.read_marker(note.text)][-1]


def test_three_agents_work_and_land(ledger, repo):
    items = [item(ledger, f"write f{n}.txt hello; done", check="good") for n in range(3)]
    outcomes, _ = run(ledger)
    assert all(outcome.ok for outcome in outcomes)
    assert [ledger.store.get(i.id).status for i in items] == [CLOSED] * 3
    assert "passed" in ledger.store.get(items[0].id).close_reason
    assert sorted(p.name for p in repo.glob("f*.txt")) == ["f0.txt", "f1.txt", "f2.txt"]
    assert git(repo, "status", "--porcelain") == ""
    assert len(git(repo, "worktree", "list").splitlines()) == 1
    assert git(repo, "branch", "--list", "twinrally/*") == ""


def test_agents_really_run_side_by_side(ledger):
    for n in range(3):
        item(ledger, f"write f{n}.txt x; sleep 1.5; done")
    started = time.monotonic()
    outcomes, _ = run(ledger)
    assert sum(o.ok for o in outcomes) == 6  # three runs, three landings
    assert time.monotonic() - started < 4.4  # one after the other would take at least 4.5 s


def test_saying_done_is_not_enough(ledger, repo):
    failing = item(ledger, "write x.txt x; done", check="bad")
    lazy = item(ledger, "done")
    outcomes, _ = run(ledger)
    assert not any(outcome.ok for outcome in outcomes)
    assert last_marker(ledger, failing)[2].startswith("check bad FAILED")
    assert "nothing changed" in last_marker(ledger, lazy)[2]
    assert ledger.store.get(failing.id).status == OPEN and not ledger.store.get(failing.id).assignee
    assert not (repo / "x.txt").exists()


@pytest.mark.parametrize(
    ("do", "why"),
    [
        ("write x.txt x", "without writing"),
        ("write x.txt x; garbage", "cannot be read"),
        ("crash", "exit code 7"),
        ("write x.txt x; branch other; done", "changed the branch"),
        ("write twinrally.toml x; done", "protected_paths"),
        ("write .github/workflows/x.yml x; done", "protected_paths"),
    ],
)
def test_bad_runs_go_back_with_the_reason(ledger, repo, do, why):
    one = item(ledger, do)
    outcomes, _ = run(ledger)
    assert [o.ok for o in outcomes] == [False]
    assert why in last_marker(ledger, one)[2]
    assert ledger.store.get(one.id).status == OPEN
    assert len(git(repo, "worktree", "list").splitlines()) == 1


def test_a_role_stays_in_its_folders(make):
    ledger = make(lambda s: s["roles"]["builder"].update(paths=["src/**"]))
    inside, outside = item(ledger, "write src/a/b.txt x; done"), item(ledger, "write docs/x.txt x; done")
    run(ledger)
    assert ledger.store.get(inside.id).status == CLOSED
    assert "outside src/**" in last_marker(ledger, outside)[2]


def test_the_agent_may_commit_itself(ledger, repo):
    one = item(ledger, "write mine.txt x; commit; write more.txt y; done")
    run(ledger)
    assert ledger.store.get(one.id).status == CLOSED
    assert (repo / "mine.txt").exists() and (repo / "more.txt").exists()


def test_three_failures_and_a_person_must_look(ledger):
    one = item(ledger, "crash")
    for _ in range(3):
        run(ledger)
    assert N.attempts(ledger.store.notes(one.id)) == 3
    assert Runner(ledger).choose({}) == []
    ledger.store.add_note(one.id, N.mark("retry", "fixed the setup"), "lead-actor")
    assert [i.id for i, _ in Runner(ledger).choose({})] == [one.id]


def test_blocked_is_told_and_counted(ledger):
    one = item(ledger, "blocked")
    run(ledger)
    kinds = [N.read_marker(n.text)[0] for n in ledger.store.notes(one.id)]
    assert kinds == ["started", "blocked", "run-failed"]
    assert "need the key" in ledger.store.notes(one.id)[1].text


def test_the_inspector_decides(make, repo):
    ledger = make(lambda s: s["roles"]["builder"].update(inspector="critic"))
    fine, wrong = item(ledger, "write ok.txt fine; done"), item(ledger, "write no.txt FORBIDDEN; done")
    run(ledger)
    assert ledger.store.get(fine.id).status == CLOSED
    assert "rejected it: found FORBIDDEN" in last_marker(ledger, wrong)[2]
    assert not (repo / "no.txt").exists() and not (repo / ".twinrally-review.json").exists()


def test_a_conflict_goes_back_and_the_rest_lands(ledger, repo):
    first = item(ledger, "write same.txt one; done", priority=1)
    second = item(ledger, "write same.txt two; done")
    run(ledger, land=False)
    assert {ledger.store.get(i.id).status for i in (first, second)} == {AWAITING}
    outcomes = Runner(ledger).land()
    assert [(o.item, o.ok) for o in outcomes] == [(first.id, True), (second.id, False)]
    assert "conflicts with work that landed first: same.txt" in last_marker(ledger, second)[2]
    assert (repo / "same.txt").read_text() == "one\n"


def test_green_alone_and_red_together_does_not_land(ledger, repo):
    a, b = item(ledger, "write a.txt x; done", check="apart"), item(ledger, "write b.txt x; done", check="apart")
    run(ledger, land=False)
    outcomes = Runner(ledger).land()
    assert sorted(o.ok for o in outcomes) == [False, True]
    assert "after the merge" in next(o.text for o in outcomes if not o.ok)
    assert {ledger.store.get(i.id).status for i in (a, b)} == {CLOSED, OPEN}


def test_your_uncommitted_work_is_safe(ledger, repo):
    one = item(ledger, "write new.txt x; done")
    run(ledger, land=False)
    (repo / "README").write_text("I am editing this\n")
    outcomes = Runner(ledger).land()
    assert "uncommitted changes" in outcomes[0].text
    assert (repo / "README").read_text() == "I am editing this\n"
    assert ledger.store.get(one.id).status == AWAITING
    git(repo, "checkout", "README")
    assert Runner(ledger).land()[0].ok


def test_a_base_nobody_has_checked_out_moves_too(ledger, repo):
    git(repo, "checkout", "-q", "-b", "elsewhere")
    item(ledger, "write new.txt x; done")
    outcomes, _ = run(ledger)
    assert all(o.ok for o in outcomes)
    assert "new.txt" in git(repo, "ls-tree", "--name-only", "main") and not (repo / "new.txt").exists()


def test_work_on_the_same_files_waits(ledger):
    one = item(ledger, "write src/a.txt x; done", touches=["src/api/**"])
    item(ledger, "write src/b.txt x; done", touches=["src/**"])
    three = item(ledger, "write docs/c.txt x; done", touches=["docs/**"])
    assert [i.id for i, _ in Runner(ledger).choose({})] == [one.id, three.id]


def test_a_started_item_is_not_started_again(ledger):
    one, two = item(ledger, "done"), item(ledger, "done")
    # `one` was handed to a worker a moment ago; its claim is not in the ledger yet.
    assert [i.id for i, _ in Runner(ledger).choose({one.id: "builder"})] == [two.id]


def test_unknown_files_can_be_serial(make):
    ledger = make(lambda s: s["run"].update(unknown_touches="serial"))
    item(ledger, "done"), item(ledger, "done")
    assert len(Runner(ledger).choose({})) == 1


def test_a_missing_program_is_named_and_nothing_starts(make):
    ledger = make(lambda s: s["providers"]["fake"].update(command=["no-such-program-here"]))
    one = item(ledger, "done")
    outcomes, lines = run(ledger)
    assert outcomes == [] and not ledger.store.notes(one.id)
    assert any(line.startswith("waits") and "`no-such-program-here` is not installed" in line for line in lines)
    assert ledger.store.get(one.id).status == OPEN


def test_a_program_that_cannot_be_started_does_not_spin(make, tmp_path):
    broken = tmp_path / "broken"
    broken.write_text("this is no program")
    ledger = make(lambda s: s["providers"]["fake"].update(command=[str(broken)]))
    one = item(ledger, "done")
    runner = Runner(ledger, say=lambda text: None)
    thread = threading.Thread(target=runner.run, kwargs={"idle_s": 0.05})
    thread.start()
    time.sleep(1.5)
    runner.stop.set()
    thread.join(10)
    errors = [n for n in ledger.store.notes(one.id) if N.read_marker(n.text)[0] == "run-error"]
    assert len(errors) == 1 and "could not start" in errors[0].text
    assert ledger.store.get(one.id).status == OPEN
    for _ in range(3):  # and each try does not leave a branch behind
        run(ledger)
    assert git(ledger.config.root, "branch", "--list", "twinrally/*").split() == [f"twinrally/{one.id}"]


def test_stop_ends_the_agents_and_frees_the_items(ledger, repo):
    one = item(ledger, "write x.txt x; sleep 60; done")
    runner = Runner(ledger, say=lambda text: None)
    thread = threading.Thread(target=runner.run, kwargs={"idle_s": 0.2})
    thread.start()
    time.sleep(1.5)
    started = time.monotonic()
    runner.stop.set()
    thread.join(20)
    assert not thread.is_alive() and time.monotonic() - started < 12
    assert ledger.store.get(one.id).status == OPEN
    assert N.attempts(ledger.store.notes(one.id)) == 0  # stopping is not the agent's failure
    assert git(repo, "branch", "--list", "twinrally/*") != ""  # its unfinished work is kept


def test_a_forged_landing_note_is_ignored(ledger, repo):
    one = item(ledger, "done")
    ledger.store.add_note(one.id, N.mark("ready-to-land", commit=git(repo, "rev-parse", "HEAD")), "critic")
    ledger.store.set_status(one.id, AWAITING, "builder")
    assert Runner(ledger).land() == []


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("claude", ["claude", "--model", "m", "-p", "--permission-mode", "acceptEdits"]),
        ("codex", ["codex", "exec", "--model", "m", "--sandbox", "workspace-write", "-"]),
    ],
)
def test_the_model_goes_in_front_of_the_options(name, expected, make):
    provider: Provider = make().config.providers[name]
    assert agent_command(provider, Role("x", "x", name, "m")) == expected
