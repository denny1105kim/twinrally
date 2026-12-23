"""One test for every defect found after the first release: in runs with real agents, and in two more reviews of the paths by
which roles hand work to each other. Each of them failed before its fix; the one about an item claimed by hand says what
had to stay as it was."""

import datetime as dt
import json
import os
import shlex
import signal
import subprocess
import sys
import time

import pytest

from conftest import git
from twinrally import notes as N
from twinrally.config import Provider, Role
from twinrally.model import AWAITING, CLOSED, IN_PROGRESS, OPEN, ConfigError, Conflict, Note, TwinrallyError
from twinrally.runner import Runner, agent_command, born

DONE = (
    "import json,sys; sys.stdin.read(); open('b.txt','w').write('y');"
    "json.dump({'status':'done','summary':'finished it'}, open('.twinrally-result.json','w'))"
)


class Killed(BaseException):
    """Stands for a runner that dies at this very line: nothing after it runs, no handler sees it."""


def item(ledger, do="done", **kw):
    kw.setdefault("owner", "builder")
    return ledger.create(kw.pop("title", "task"), "lead", description=f"DO: {do}", **kw)[0]


def run(ledger, **kw):
    lines = []
    outcomes = Runner(ledger, say=lines.append).run(once=True, idle_s=0.2, **kw)
    return outcomes, lines


# -- questions ----------------------------------------------------------------------------------------------------------


def test_work_in_progress_survives_a_question(ledger, repo):
    one = item(ledger, "write partial.txt half; ask critic")
    run(ledger, land=False)
    assert ledger.store.get(one.id).status == AWAITING
    subjects = git(repo, "log", "--format=%s", f"twinrally/{one.id}").splitlines()
    assert any(subject.startswith("unfinished:") for subject in subjects)  # the same branch, not a fresh start
    assert not git(repo, "branch", "--list", "twinrally/*.old-*")


def test_a_question_is_not_called_a_failure_or_finished_work(ledger):
    item(ledger, "ask person")
    _, lines = run(ledger)
    assert [line.split()[0] for line in lines] == ["start", "asked"]


def test_a_short_answer_still_answers_the_question(make):
    ledger = make(lambda s: s.update(rules={"proof_on_close": {"min_chars": 60}}))
    one = item(ledger, "ask critic")  # the fake agent answers with 38 characters
    run(ledger)
    question = next(i for i in ledger.store.list(closed=True) if i.asked_for == one.id)
    assert question.status == CLOSED
    assert ledger.store.get(one.id).status == CLOSED
    with pytest.raises(TwinrallyError, match="cannot be empty"):
        ledger.close(ledger.ask(item(ledger).id, "builder", "person", "What is the limit here?").id, "person", "  ")


def test_an_answer_that_was_held_up_is_handed_over_by_the_runner(ledger, repo):
    one = item(ledger, "write a.txt x; done")
    asked = ledger.ask(one.id, "builder", "person", "How many may it be at most?")
    ledger.store.close(asked.id, "At most 7, counted in the log of May", "person")  # as if the hand-over had failed then
    assert ledger.store.get(one.id).status == "blocked"
    _, lines = run(ledger)
    assert any(line.startswith("freed") and "answered" in line for line in lines)
    assert any("At most 7" in note.text for note in ledger.store.notes(one.id))
    assert ledger.store.get(one.id).status == CLOSED


# -- a runner that dies -------------------------------------------------------------------------------------------------


def test_a_runner_killed_after_the_approval_note_still_lands(ledger, repo, monkeypatch):
    one = item(ledger, "write a.txt x; done", check="good")
    real = ledger.store.set_status

    def die(item_id, status, actor):
        if status == AWAITING:
            raise Killed
        return real(item_id, status, actor)

    monkeypatch.setattr(ledger.store, "set_status", die)
    with pytest.raises(Killed):
        Runner(ledger).work(one, ledger.config.role("builder"))
    monkeypatch.setattr(ledger.store, "set_status", real)
    run(ledger)
    assert ledger.store.get(one.id).status == CLOSED
    assert (repo / "a.txt").exists()
    assert len(git(repo, "worktree", "list").splitlines()) == 1


def test_a_runner_killed_while_it_files_a_question_still_gets_the_answer(ledger, repo, monkeypatch):
    one = item(ledger, "ask critic")
    real = ledger.store.release

    def die(item_id, actor):
        if item_id == one.id:
            raise Killed
        return real(item_id, actor)

    monkeypatch.setattr(ledger.store, "release", die)
    with pytest.raises(Killed):
        Runner(ledger).work(one, ledger.config.role("builder"))
    monkeypatch.setattr(ledger.store, "release", real)
    assert ledger.store.get(one.id).status == "in_progress"  # the question is filed, the item is not parked
    run(ledger)
    assert ledger.store.get(one.id).status == CLOSED
    assert (repo / "limit.txt").read_text() == "42"


def test_an_agent_of_a_killed_runner_is_ended_before_its_item_goes_on(ledger, repo, settings):
    one = item(ledger, "write a.txt x; sleep 120; done")
    script = (
        "import json, pathlib, sys\n"
        "from twinrally.config import parse\nfrom twinrally.ledger import Ledger\n"
        "from twinrally.runner import Runner\nfrom twinrally.store import open_store\n"
        "config = parse(json.loads(sys.argv[1]), pathlib.Path(sys.argv[2]))\n"
        "ledger = Ledger(config, open_store(config.store, config.root, config.state_dir))\n"
        "Runner(ledger, say=lambda text: None).run(once=True)\n"
    )
    runner = subprocess.Popen([sys.executable, "-c", script, json.dumps(settings), str(repo)])
    marks = repo / ".twinrally" / "agents"
    agent = 0
    try:
        deadline = time.monotonic() + 60
        while not (list(marks.glob("*")) and (repo / ".twinrally/worktrees" / one.id / "a.txt").exists()):
            assert time.monotonic() < deadline, "the agent did not start"
            time.sleep(0.05)
        agent = int(next(marks.glob("*")).name)
        runner.kill()
        runner.wait()
        assert born(agent)  # it outlives its runner and would go on writing into the worktree
        assert (repo / ".twinrally" / "held" / one.id).exists()
        ledger.config.providers["fake"].command = [sys.executable, "-c", DONE]
        _, lines = run(ledger)
    finally:
        runner.kill()
        runner.wait()
        if agent and born(agent):  # the test failed half way: do not leave it sleeping
            os.killpg(agent, signal.SIGKILL)
    assert not born(agent)
    assert any(line.startswith("ended") for line in lines)
    assert ledger.store.get(one.id).status == CLOSED
    assert (repo / "a.txt").exists() and (repo / "b.txt").exists()
    assert not list(marks.glob("*"))


def test_a_process_that_only_has_the_number_of_an_old_agent_is_left_alone(ledger, repo):
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        marks = repo / ".twinrally" / "agents"
        marks.mkdir(parents=True)
        (marks / str(sleeper.pid)).write_text("Mon Jan  1 00:00:00 2001")  # an agent of long ago had this number
        run(ledger)
        assert sleeper.poll() is None
        assert not list(marks.glob("*"))
    finally:
        sleeper.kill()
        sleeper.wait()


@pytest.mark.parametrize("last_note", ["", "run-failed", "paused", "stopped"])
def test_an_item_a_killed_runner_still_held_is_freed_whatever_its_last_note_says(ledger, repo, last_note):
    # Killed right after the claim, or in the middle of giving the item back: the claim is all that is left of the run.
    one = item(ledger, "write a.txt x; done")
    ledger.claim(one.id, "builder")
    if last_note:
        ledger.store.add_note(one.id, N.mark("started", "x.log"), "builder")
        ledger.store.add_note(one.id, N.mark(last_note, "it ended"), "builder")
    held = repo / ".twinrally" / "held"
    held.mkdir(parents=True, exist_ok=True)
    (held / one.id).touch()
    _, lines = run(ledger)
    assert any(line.startswith("freed") for line in lines)
    assert ledger.store.get(one.id).status == CLOSED
    assert not list(held.glob("*"))


def test_an_item_claimed_by_hand_is_nobodys_to_free(ledger):
    one = item(ledger, "write a.txt x; done")
    ledger.claim(one.id, "builder")  # a session you talk to took it, no runner
    ledger.store.add_note(one.id, N.mark("run-failed", "an earlier run"), "builder")
    _, lines = run(ledger)
    after = ledger.store.get(one.id)
    assert (after.status, after.assignee) == (IN_PROGRESS, "builder") and lines == []


def test_a_mark_of_an_earlier_claim_does_not_free_a_claim_made_by_hand(ledger, repo):
    one = item(ledger, "write a.txt x; done")
    ledger.claim(one.id, "builder")
    ledger.store.add_note(one.id, N.mark("run-failed", "an earlier run"), "builder")
    held = repo / ".twinrally" / "held"
    held.mkdir(parents=True)
    (held / one.id).write_text("2001-01-01T00:00:00Z")  # a runner held it once, was killed, and somebody took it since
    run(ledger)
    after = ledger.store.get(one.id)
    assert (after.status, after.assignee) == (IN_PROGRESS, "builder")


def test_finished_work_that_somebody_took_back_by_hand_is_left_alone(make):
    ledger = make(lambda s: s["roles"]["builder"].update(inspector="person"))
    one = item(ledger, "write a.txt x; done")
    run(ledger)
    ledger.release(one.id, "builder", "I take this one myself")
    ledger.claim(one.id, "builder")
    run(ledger)
    assert ledger.store.get(one.id).status == IN_PROGRESS  # not sent on to the inspector with the old commit


def test_a_store_error_while_an_item_is_given_back_does_not_strand_it(ledger, monkeypatch):
    one = item(ledger, "crash")
    real, seen = ledger.store.release, []

    def flaky(item_id, actor):
        if not seen:
            seen.append(1)
            raise TwinrallyError("the store gave no answer in 60 s")
        return real(item_id, actor)

    monkeypatch.setattr(ledger.store, "release", flaky)
    outcomes, lines = run(ledger)
    assert not outcomes[0].ok and any(line.startswith("freed") for line in lines)
    after = ledger.store.get(one.id)
    assert (after.status, after.assignee) == (OPEN, "")


def test_an_agent_that_cannot_be_ended_keeps_the_runner_from_starting(ledger, repo, monkeypatch):
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        marks = repo / ".twinrally" / "agents"
        marks.mkdir(parents=True)
        (marks / str(sleeper.pid)).write_text(born(sleeper.pid))

        def refuse(pid, sign):
            raise PermissionError

        monkeypatch.setattr("twinrally.runner.os.killpg", refuse)
        with pytest.raises(TwinrallyError, match="could not be ended"):
            run(ledger)
        assert list(marks.glob("*"))  # it is still true, so it stays
    finally:
        sleeper.kill()
        sleeper.wait()


def test_an_item_left_free_in_the_middle_of_a_question_is_parked_again(ledger, repo):
    one = item(ledger, "ask critic")
    asked = ledger.ask(one.id, "builder", "critic", "What is the limit for this value?", mid_run=True)
    ledger.store.set_status(one.id, OPEN, "builder")  # killed between the two steps: released, but not parked
    run(ledger)
    notes = [N.read_marker(note.text) for note in ledger.store.notes(one.id)]
    kinds = [parsed[0] for parsed in notes if parsed]
    assert kinds.index("answered") < kinds.index("started")  # it did not start before the answer was there
    assert ledger.store.get(asked.id).status == CLOSED and ledger.store.get(one.id).status == CLOSED
    assert (repo / "limit.txt").read_text() == "42"


def test_a_store_error_after_the_claim_does_not_end_the_runner(ledger, repo, monkeypatch):
    bad = item(ledger, "write a.txt x; done")
    good = item(ledger, "write b.txt x; done")
    real, seen = ledger.store.notes, []

    def flaky(item_id):
        if item_id == bad.id and not seen:
            seen.append(1)
            raise TwinrallyError("the store gave no answer in 60 s")
        return real(item_id)

    monkeypatch.setattr(ledger.store, "notes", flaky)
    run(ledger)
    assert ledger.store.get(good.id).status == CLOSED and (repo / "b.txt").exists()
    after = ledger.store.get(bad.id)
    assert (after.status, after.assignee) == (OPEN, "")


# -- landing ------------------------------------------------------------------------------------------------------------


def test_a_merged_item_that_cannot_be_closed_does_not_hold_up_the_queue(ledger, repo, monkeypatch):
    first = item(ledger, "write a.txt x; done")
    run(ledger, land=False)
    real = ledger.store.close

    def broken(item_id, *rest):
        if item_id == first.id:
            raise TwinrallyError("the store is busy")
        return real(item_id, *rest)

    monkeypatch.setattr(ledger.store, "close", broken)
    assert not Runner(ledger).land()[0].ok
    second = item(ledger, "write b.txt x; done")
    run(ledger, land=False)
    outcomes = Runner(ledger).land()
    assert any(o.item == second.id and o.ok for o in outcomes)
    assert any(o.item == first.id and not o.ok for o in outcomes)
    assert (repo / "b.txt").exists()


def test_a_reopened_item_that_awaits_proof_is_not_closed_by_the_lander(ledger, repo, clock):
    one = item(ledger, "write a.txt x; done", check="good")
    run(ledger)
    assert ledger.store.get(one.id).status == CLOSED
    ledger.reopen(one.id, "builder", "the problem came back")
    ledger.await_proof(one.id, "builder", clock() + dt.timedelta(hours=1), "wait for the nightly run", check="good")
    Runner(ledger).land()
    assert ledger.store.get(one.id).status == AWAITING


def test_work_that_waits_for_its_inspector_cannot_be_closed_past_them(make):
    ledger = make(lambda s: s["roles"]["builder"].update(inspector="person"))
    one = item(ledger, "write a.txt x; done")
    run(ledger)
    with pytest.raises(Conflict, match="waits for its inspector"):
        ledger.close(one.id, "builder", "I am sure it works, I looked at it 3 times")
    with pytest.raises(Conflict, match="that comes first"):  # the other door: a dated read that closes it later
        ledger.await_proof(one.id, "builder", ledger.clock() + dt.timedelta(hours=1), "the nightly run", check="good")
    assert ledger.store.get(one.id).status == AWAITING


def test_finished_work_cannot_be_parked_past_the_merge_either(ledger, clock):
    one = item(ledger, "write a.txt x; done")
    run(ledger, land=False)
    with pytest.raises(Conflict, match="that comes first"):
        ledger.await_proof(one.id, "builder", clock() + dt.timedelta(hours=1), "the nightly run", check="good")


# -- what gets committed ------------------------------------------------------------------------------------------------


def test_files_that_tools_generate_are_left_out_of_the_commit(ledger, repo):
    one = item(ledger, "write a.txt x; write __pycache__/a.cpython-313.pyc junk; write pkg/.pytest_cache/v/x junk; done")
    outcomes, _ = run(ledger)
    assert ledger.store.get(one.id).status == CLOSED
    files = git(repo, "ls-files").splitlines()
    assert "a.txt" in files and not [name for name in files if "cache" in name]
    assert "2 generated files left out" in outcomes[0].text
    assert ledger.rules.stats(1)["hits"]["generated_files"] == 1


def test_that_rule_can_be_switched_off_and_changed(make, repo):
    ledger = make(lambda s: s.update(rules={"generated_files": {"enabled": False}}))
    item(ledger, "write a.txt x; write __pycache__/a.pyc junk; done")
    run(ledger)
    assert "__pycache__/a.pyc" in git(repo, "ls-files").splitlines()
    with pytest.raises(ConfigError, match="not a path inside the repository"):
        make(lambda s: s.update(rules={"generated_files": {"paths": ["/tmp/**"]}}))


# -- the agent may run its check ------------------------------------------------------------------------------------------

RECORD = (
    "import json,sys; sys.stdin.read(); open(SIDE,'a').write(json.dumps(sys.argv[1:])+'\\n'); open('x.txt','a').write('x');"
    "json.dump({'status':'done','summary':'ok'}, open('.twinrally-result.json','w'))"
)


@pytest.fixture
def recorded(make, tmp_path):
    side = tmp_path / "options"

    def build(change=lambda s: None):
        def settings(s):
            code = RECORD.replace("SIDE", repr(str(side)))
            s["providers"]["fake"] = {"command": [sys.executable, "-c", code], "allow_flag": ["--allow", "run:{command}"]}
            s["checks"]["plain"] = {"command": ["true"]}
            s["run"]["agents_run_checks"] = True
            change(s)

        return make(settings), lambda: [json.loads(line) for line in side.read_text().splitlines()]

    return build


def test_the_agent_is_told_that_it_may_run_its_check(recorded):
    ledger, options = recorded()
    item(ledger, check="plain")
    run(ledger)
    assert options() == [["--allow", f"run:{shlex.join(ledger.config.checks['plain'].command)}"]]


def test_the_inspector_runs_nothing(recorded):
    # It reads what somebody else wrote, and that may carry orders.
    ledger, options = recorded(lambda s: s["roles"]["builder"].update(inspector="critic"))
    item(ledger, check="plain")
    run(ledger)
    assert options() == [["--allow", "run:true"], []]


def test_nobody_runs_anything_unless_you_say_so(recorded):
    ledger, options = recorded(lambda s: s["run"].pop("agents_run_checks"))
    item(ledger, check="plain")
    run(ledger)
    assert options() == [[]]


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s["run"].update(agents_run_checks=False),
        lambda s: s["providers"]["fake"].update(allow_flag=[]),
        lambda s: s["providers"]["fake"]["command"].extend(["--allow", "mine"]),
        lambda s: s["providers"]["fake"]["command"].extend(["--ALLOW_", "spelled another way"]),
        lambda s: s["providers"]["fake"]["command"].append("--allow=mine"),
    ],
)
def test_but_not_when_you_decide_about_permissions_yourself(recorded, change):
    ledger, options = recorded(change)
    item(ledger, check="plain")
    run(ledger)
    assert "run:" not in json.dumps(options())


def test_only_a_plain_command_is_passed_on(recorded):
    ledger, options = recorded()
    item(ledger, check="good")  # its command holds quotes and brackets, which mean something else in a permission rule
    item(ledger)  # no check, nothing to allow
    run(ledger)
    assert options() == [[], []]
    provider = Provider("p", ["prog"], allow_flag=["--allow", "Bash({command})"])
    for command in ("make test; rm -rf ~", "pytest 'a b'", "pytest tests/*", "echo $(id)", "a && b", ""):
        assert agent_command(provider, Role("x", "x", "p"), command) == ["prog"]
    assert agent_command(provider, Role("x", "x", "p"), "npm test") == ["prog", "--allow", "Bash(npm test)"]


def test_an_allow_flag_has_to_say_where_the_command_goes(make):
    with pytest.raises(ConfigError, match="where the command goes"):
        make(lambda s: s["providers"]["fake"].update(allow_flag=["--allow-everything"]))


# -- what the next agent reads ------------------------------------------------------------------------------------------


def test_the_reason_of_the_last_rejection_stays_in_sight_after_many_breaks():
    at = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)
    texts = [N.mark("run-failed", "critic rejected it: the sum is wrong for negative numbers")]
    texts += [N.mark("paused", "claude: its usage limit is reached", resume="1")] * 6
    notes = [Note(str(n), "x", "builder", text, at + dt.timedelta(minutes=n)) for n, text in enumerate(texts)]
    assert any("negative numbers" in note.text for note in N.short_view(notes).shown)
