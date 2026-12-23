"""Logins change, limits are reached, and the work goes on."""

import json
import re
import sys
import threading
import time

import pytest

from conftest import git
from twinrally import notes as N
from twinrally.accounts import Accounts
from twinrally.cli import brief, main
from twinrally.config import Provider
from twinrally.model import AWAITING, CLOSED, OPEN, ConfigError, TwinrallyError
from twinrally.runner import Runner

# Writes down which login it was started with. While the file `limit-<login>` exists next to the repository, it writes half
# of its work, says that the limit is reached, and ends like the real programs do.
CODE = """
import json, os, pathlib, sys
prompt = sys.stdin.read()
me = os.path.basename(os.environ.get("FAKE_HOME", "normal"))
side = pathlib.Path(SIDE)
with (side / "started").open("a") as f: f.write(NAME + ":" + me + "\\n")
if (side / ("limit-" + me)).exists():
    pathlib.Path("half.txt").write_text("first half by " + me)
    print("You've hit your usage limit. Resets at 5pm."); sys.exit(1)
if (side / ("logout-" + me)).exists():
    print("Not logged in. Please run /login"); sys.exit(1)
there = pathlib.Path("half.txt")
text = there.read_text() if there.exists() else "first half by " + me
pathlib.Path("whole.txt").write_text(text + ", second half by " + NAME + ":" + me)
print("I also wrote a test for the rate limit reached case")
told = "yes" if "was interrupted, not rejected" in prompt else "no"
pathlib.Path(".twinrally-result.json").write_text(json.dumps({"status": "done", "summary": "resumed: " + told}))
"""


@pytest.fixture
def crew(make, repo, tmp_path):
    homes = {name: tmp_path / name for name in ("work", "home")}
    [folder.mkdir() for folder in homes.values()]

    def build(**role):
        def change(settings):
            for name in ("one", "two"):
                code = CODE.replace("SIDE", repr(str(tmp_path))).replace("NAME", repr(name))
                settings["providers"][name] = {"command": [sys.executable, "-c", code], "home_var": "FAKE_HOME"}
            settings["accounts"] = {name: {"provider": "one", "home": str(folder)} for name, folder in homes.items()}
            settings["roles"]["builder"].update(provider="one", **role)

        return make(change)

    return build


def item(ledger):
    return ledger.create("write it", "lead", owner="builder", description="DO: done")[0]


def run(ledger, **kw):
    lines = []
    return Runner(ledger, say=lines.append).run(once=True, idle_s=0.1, **kw), lines


def started(tmp_path):
    path = tmp_path / "started"
    return path.read_text().split() if path.exists() else []


def test_each_role_uses_its_own_login(crew, tmp_path):
    ledger = crew(account="work")
    one = item(ledger)
    run(ledger)
    assert started(tmp_path) == ["one:work"] and ledger.store.get(one.id).status == CLOSED


def test_without_an_account_your_normal_login_is_used(crew, tmp_path, monkeypatch):
    monkeypatch.delenv("FAKE_HOME", raising=False)
    ledger = crew()
    item(ledger)
    run(ledger)
    assert started(tmp_path) == ["one:normal"]


def test_a_switch_counts_from_the_next_start_without_a_restart(crew, tmp_path):
    ledger = crew(account="work", wip=1)
    [item(ledger) for _ in range(1)]
    runner = Runner(ledger, say=lambda text: None)
    thread = threading.Thread(target=runner.run, kwargs={"idle_s": 0.05, "land": False})
    thread.start()
    deadline = time.monotonic() + 10
    while len(started(tmp_path)) < 1 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert "from the next start on" in Accounts(ledger.config, ledger.clock).use("home")
    item(ledger)
    while len(started(tmp_path)) < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    runner.stop.set()
    thread.join(10)
    assert started(tmp_path) == ["one:work", "one:home"]


def test_a_limit_is_no_failure_and_the_next_login_goes_on(crew, repo, tmp_path):
    ledger = crew(account="work")
    one = item(ledger)
    (tmp_path / "limit-work").touch()
    outcomes, lines = run(ledger)
    assert not outcomes[0].ok and "usage limit is reached" in outcomes[0].text
    assert N.attempts(ledger.store.notes(one.id)) == 0
    back = ledger.store.get(one.id)
    assert (back.status, back.assignee) == (OPEN, "")
    assert any("waits  builder" in line and "twinrally account use" in line for line in lines)
    assert [line.split()[0] for line in lines[:2]] == ["start", "paused"]  # a break is not called a failure

    run(ledger)
    assert started(tmp_path) == ["one:work"]  # on a break: not even tried

    Accounts(ledger.config, ledger.clock).use("home")
    run(ledger)
    assert started(tmp_path) == ["one:work", "one:home"]
    assert ledger.store.get(one.id).status == CLOSED
    assert (repo / "whole.txt").read_text() == "first half by work, second half by one:home"
    assert any("resumed: yes" in note.text for note in ledger.store.notes(one.id))


def test_another_maker_steps_in_by_itself(crew, repo, tmp_path, monkeypatch):
    monkeypatch.delenv("FAKE_HOME", raising=False)
    ledger = crew(account="work", fallback=["two"], model="")
    one = item(ledger)
    (tmp_path / "limit-work").touch()
    assert Runner(ledger).choose({}) != []
    run(ledger)  # also with --once: a break is no failure, and another maker is free
    assert started(tmp_path) == ["one:work", "two:normal"]
    assert ledger.store.get(one.id).status == CLOSED
    assert (repo / "whole.txt").read_text() == "first half by work, second half by two:normal"


def test_after_the_break_the_first_login_is_used_again(crew, tmp_path, clock):
    ledger = crew(account="work")
    item(ledger)
    (tmp_path / "limit-work").touch()
    run(ledger)
    (tmp_path / "limit-work").unlink()
    assert Runner(ledger).choose({}) == []
    clock.forward(minutes=31)
    assert len(Runner(ledger).choose({})) == 1


def test_a_lost_login_is_named_and_not_counted(crew, tmp_path):
    ledger = crew(account="work")
    one = item(ledger)
    (tmp_path / "logout-work").touch()
    outcomes, _ = run(ledger)
    assert "twinrally account login work" in outcomes[0].text
    assert N.attempts(ledger.store.notes(one.id)) == 0


def test_an_agent_that_keeps_failing_with_the_right_words_is_stopped(crew, tmp_path, monkeypatch):
    monkeypatch.setattr("twinrally.runner.LONG_RUN_S", 0)  # as if each run had taken long
    ledger = crew(account="work")
    one = item(ledger)
    (tmp_path / "limit-work").touch()
    for _ in range(12):
        run(ledger)
        Accounts(ledger.config, ledger.clock).resume("work")
    assert len(started(tmp_path)) == 3 + 3  # three taken for a limit, then three attempts that count
    assert N.attempts(ledger.store.notes(one.id)) == 3


def test_talking_about_limits_is_not_reaching_one(crew):
    ledger = crew(account="work")
    item(ledger)
    outcomes, _ = run(ledger)  # the fake agent prints "rate limit reached" and does its work
    assert all(outcome.ok for outcome in outcomes)
    assert all(row["state"] == "ready" for row in Accounts(ledger.config, ledger.clock).rows())


def test_an_account_is_not_overruled_by_a_key_in_the_shell(crew, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_KEY", "from the shell")
    code = CODE.replace("SIDE", repr(str(tmp_path))).replace("NAME", "os.environ.get('FAKE_KEY', 'no key').split()[0]")
    ledger = crew(account="work")
    provider = ledger.config.providers["one"]
    provider.command, provider.key_vars = [sys.executable, "-c", code], ["FAKE_KEY"]
    item(ledger)
    run(ledger)
    ledger.config.roles["builder"].account = ""
    item(ledger)
    run(ledger)
    # With an account: that login. Without one: whatever your shell says, as before.
    assert (tmp_path / "started").read_text().splitlines() == ["no:work", "from:normal"]


def test_work_is_kept_when_the_inspector_runs_into_its_limit(crew, repo, tmp_path):
    ledger = crew(account="work", inspector="critic")
    judge = (
        f"import json,pathlib,sys; sys.stdin.read()\nif pathlib.Path({str(tmp_path / 'judge-limit')!r}).exists():"
        " print('usage limit reached'); sys.exit(1)\n"
        "json.dump({'verdict':'approve','reasons':'reads well'}, open('.twinrally-review.json','w'))"
    )
    ledger.config.providers["two"].command = [sys.executable, "-c", judge]
    ledger.config.roles["critic"].provider = "two"
    one = item(ledger)
    (tmp_path / "judge-limit").touch()
    run(ledger)
    assert ledger.store.get(one.id).status == OPEN and N.attempts(ledger.store.notes(one.id)) == 0
    # The builder finds its finished work and has nothing to add.
    done = (
        "import json,sys; sys.stdin.read();"
        "json.dump({'status':'done','summary':'was complete'}, open('.twinrally-result.json','w'))"
    )
    ledger.config.providers["one"].command = [sys.executable, "-c", done]
    (tmp_path / "judge-limit").unlink()
    Accounts(ledger.config, ledger.clock).resume("two")
    run(ledger)
    assert ledger.store.get(one.id).status == CLOSED and (repo / "whole.txt").exists()


def test_nothing_is_built_that_nobody_can_judge(make, crew, tmp_path):
    ledger = crew(account="work", inspector="critic")
    ledger.config.roles["critic"].provider = "two"
    item(ledger)
    accounts = Accounts(ledger.config, ledger.clock)
    seat = accounts.seat(ledger.config.roles["critic"])
    log = tmp_path / "log"
    log.write_text("usage limit reached")
    accounts.trouble(seat, log, 0)
    assert Runner(ledger).choose({}) == []
    accounts.resume("two")
    assert len(Runner(ledger).choose({})) == 1


def test_a_stopped_runner_goes_on_where_it_was(ledger, repo):
    one = ledger.create("x", "lead", owner="builder", description="DO: write a.txt x; sleep 30; done")[0]
    runner = Runner(ledger, say=lambda text: None)
    thread = threading.Thread(target=runner.run, kwargs={"idle_s": 0.1})
    thread.start()
    time.sleep(1.2)
    runner.stop.set()
    thread.join(15)
    ledger.store.add_note(one.id, "keep going", "lead-actor")
    before = git(repo, "rev-parse", f"twinrally/{one.id}")
    # A new start has moved on main in the meantime: the item still goes on from its own files.
    (repo / "other.txt").write_text("x")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "other work")
    ledger.config.providers["fake"].command = [
        sys.executable,
        "-c",
        "import json,sys; sys.stdin.read(); open('b.txt','w').write('y');"
        "json.dump({'status':'done','summary':'finished it'}, open('.twinrally-result.json','w'))",
    ]
    run(ledger)
    assert ledger.store.get(one.id).status == CLOSED
    assert (repo / "a.txt").exists() and (repo / "b.txt").exists() and (repo / "other.txt").exists()
    assert before in git(repo, "log", "--format=%H", "main")


def test_a_rejected_attempt_starts_fresh(ledger, repo):
    one = ledger.create("x", "lead", owner="builder", check="bad", description="DO: write a.txt x; done")[0]
    run(ledger)
    run(ledger)
    names = git(repo, "branch", "--list", "twinrally/*").split()
    assert len(names) == 2  # the second attempt did not build on the rejected first one
    assert ledger.store.get(one.id).status == OPEN


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda s: s["roles"]["builder"].update(fallback=["home"], account="work"), "can be against its terms"),
        (lambda s: s["roles"]["builder"].update(fallback=["one"]), "already in line"),
        (lambda s: s["roles"]["builder"].update(fallback=["nobody"]), "neither a provider nor an account"),
        (lambda s: s["roles"]["critic"].update(account="work"), "is not an account of"),
        (lambda s: s["accounts"].update(third={"provider": "one", "home": "/x/work"}), "share one home"),
        (lambda s: s["accounts"].update(third={"provider": "fake", "home": "/y"}), "needs home_var"),
        (lambda s: s["accounts"].update(third={"provider": "one", "home": "logins/x"}), "full path"),
    ],
)
def test_wrong_account_settings_are_named(make, change, message):
    def base(settings):
        settings["providers"]["one"] = {"command": ["one"], "home_var": "FAKE_HOME"}
        settings["accounts"] = {n: {"provider": "one", "home": f"/x/{n}"} for n in ("work", "home")}
        settings["roles"]["builder"].update(provider="one")
        change(settings)

    with pytest.raises(ConfigError, match=message):
        make(base)


def test_switching_to_a_login_that_does_not_exist(crew, tmp_path):
    ledger = crew(account="work")
    accounts = Accounts(ledger.config, ledger.clock)
    (tmp_path / "home").rmdir()
    with pytest.raises(TwinrallyError, match="has no login yet"):
        accounts.use("home")
    with pytest.raises(TwinrallyError, match="known: work, home"):
        accounts.use("nobody")
    with pytest.raises(TwinrallyError, match="is a person"):
        accounts.use("work", "lead")


def test_a_login_folder_inside_the_repository_is_refused(make, repo):
    def change(settings):
        settings["providers"]["one"] = {"command": ["one"], "home_var": "FAKE_HOME"}
        settings["accounts"] = {"job": {"provider": "one", "home": str(repo / "logins")}}

    with pytest.raises(ConfigError, match="ends up in a commit"):
        make(change)


def test_a_fallback_follows_a_switch_too(crew):
    ledger = crew()
    ledger.config.roles["critic"].provider, ledger.config.roles["critic"].fallback = "two", ["one"]
    accounts = Accounts(ledger.config, ledger.clock)
    accounts.use("home")
    assert [seat.key for seat in accounts.line(ledger.config.roles["critic"])] == ["two", "home"]


def test_login_runs_the_program_in_the_right_folder(crew, tmp_path):
    ledger = crew(account="work")
    (tmp_path / "home").rmdir()
    code = "import os; open(os.path.join(os.environ['FAKE_HOME'], 'token'), 'w').write('secret')"
    ledger.config.providers["one"].login = [sys.executable, "-c", code]
    accounts = Accounts(ledger.config, ledger.clock)
    assert accounts.login("home") == 0
    assert (tmp_path / "home/token").exists() and (tmp_path / "home").stat().st_mode & 0o077 == 0
    # What is in there is none of our business: it shows up nowhere.
    assert "secret" not in json.dumps(accounts.rows()) + "".join(
        p.read_text(errors="ignore") for p in ledger.config.state_dir.rglob("*.json")
    )


def test_the_brief_holds_all_a_new_session_needs(ledger, clock):
    import datetime as dt

    held = ledger.create("the parser", "lead", owner="builder", description="It must accept spaces")[0]
    ledger.claim(held.id, "builder")
    ledger.note(held.id, "lead", "DECISION: keep the old format")
    for number in range(30):
        ledger.note(held.id, "builder", f"step {number}")
    ledger.note(held.id, "builder", "STATE: grammar done, two tests left")
    ledger.promise(held.id, "builder", clock() + dt.timedelta(hours=2), "all tests green")
    parked = ledger.create("the lexer", "lead", owner="builder")[0]
    ledger.ask(parked.id, "builder", "lead", "Which encoding do we get?")
    ledger.create("the printer", "lead", owner="builder")
    text = brief(ledger, "builder")
    for part in ("the parser", "It must accept spaces", "keep the old format", "two tests left", "all tests green", "the lexer"):
        assert part in text
    assert "Ready to start" in text and "step 3\n" not in text
    assert "Somebody waits for your answer" in brief(ledger, "lead")
    assert "You hold nothing" in brief(ledger, "critic")


def test_the_account_command(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    monkeypatch.setattr("twinrally.accounts.shutil.which", lambda program: f"/usr/bin/{program}")  # as if installed
    main(["init", "--store", "sqlite", "--crew", "solo"])
    text = (repo / "twinrally.toml").read_text().replace('provider = "', 'account = "job"\nprovider = "claude"  # "')
    (repo / "twinrally.toml").write_text(text + f'\n[accounts.job]\nprovider = "claude"\nhome = "{repo.parent}/job"\n')
    capsys.readouterr()
    assert main(["account"]) == 0
    assert "no login yet: twinrally account login job" in capsys.readouterr().out
    assert main(["account", "use", "job"]) == 1
    (repo.parent / "job").mkdir()
    assert main(["account", "use", "job", "--for", "builder"]) == 0
    assert main(["account", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out.split("login\n", 1)[-1])
    assert next(r for r in rows if r["name"] == "job")["used_by"] == ["builder"]
    assert main(["account", "use"]) == 1
    assert main(["--role", "lead", "brief"]) == 0
    assert AWAITING


# -- found after the first release, in runs with real agents and in a review of these paths --------------------------------

LIMITS = [
    "5-hour limit reached ∙ resets 5am",
    "Claude usage limit reached. Your limit will reset at 3pm (America/Santiago).",
    "You've hit your limit · resets 8pm (Australia/Sydney)",
    "You've hit your session limit · resets 3:45pm",
    "You've hit your weekly limit · resets Mon 12:00am",
    "You've hit your Opus limit · resets 3:45pm",
    "Weekly limit reached ∙ resets Oct 9 at 5pm",
    "You've hit your usage limit. Upgrade to Plus to continue using Codex, or try again in 3 days 1 hour.",
    "You have exhausted your daily quota on this model.",
    "GoogleJsonResponseException: 429 Quota Exceeded",
    "You exceeded your current quota, please check your plan and billing details",
    "You have exhausted your capacity on this model.",
    '"message": "Resource exhausted."',
    '"status": "RESOURCE_EXHAUSTED"',
    "Rate limit reached for requests",
    '{"type":"error","error":{"type":"rate_limit_error"}}',
]
LOGINS = [
    "Not logged in · Please run /login",
    "Invalid API key · Please run /login",
    '{"type":"error","error":{"type":"authentication_error"}}',
    "Please set an Auth method in your settings.json",
]
NEITHER = [
    "I was adding the rate limit middleware and could not finish",
    "retry limit reached after 3 tries",
    "Context limit reached · /compact or /clear to continue",
    "the limit of 5 items per page is reached in test_pages",
    "Login fails for names with spaces; the form says: please log in again",
    "the test for authentication failed before my change and passes now",
    "the API answered 401 Unauthorized in my test, as it should",
    "raise ValueError('Invalid API key') is what the task asks for",
]


@pytest.mark.parametrize("text", LIMITS)
def test_what_the_programs_print_at_their_limit_is_recognised(text):
    provider = Provider("x", ["x"])
    assert re.search(provider.limit_pattern, text, re.I) and not re.search(provider.login_pattern, text, re.I)


@pytest.mark.parametrize("text", LOGINS)
def test_what_they_print_without_a_login_is_recognised(text):
    provider = Provider("x", ["x"])
    assert re.search(provider.login_pattern, text, re.I) and not re.search(provider.limit_pattern, text, re.I)


@pytest.mark.parametrize("text", NEITHER)
def test_an_agent_that_writes_about_limits_and_logins_has_not_run_into_one(text):
    provider = Provider("x", ["x"])
    assert not re.search(provider.limit_pattern, text, re.I) and not re.search(provider.login_pattern, text, re.I)


def test_a_crash_that_talks_about_rate_limits_is_a_failed_attempt(crew):
    ledger = crew(account="work")
    code = "import sys; sys.stdin.read(); print('I was adding the rate limit middleware'); sys.exit(7)"
    ledger.config.providers["one"].command = [sys.executable, "-c", code]
    one = item(ledger)
    run(ledger)
    assert N.attempts(ledger.store.notes(one.id)) == 1
    assert all(row["state"] == "ready" for row in Accounts(ledger.config, ledger.clock).rows())


def test_what_twinrally_writes_about_a_break_is_not_taken_for_another_one(crew, tmp_path):
    # Some programs repeat their task in their output, and the task holds the notes of the item.
    ledger = crew(account="work")
    accounts = Accounts(ledger.config, ledger.clock)
    seat = accounts.seat(ledger.config.roles["builder"])
    log = tmp_path / "log"
    for printed in ("usage limit reached", "Not logged in · Please run /login"):
        log.write_text(printed)
        told = accounts.trouble(seat, log, 0)
        assert told
        log.write_text(told + " " + accounts.why(ledger.config.roles["builder"]))
        accounts.resume("work")
        assert accounts.trouble(seat, log, 0) == ""


def test_nothing_is_built_when_the_inspector_is_not_installed(crew, tmp_path):
    ledger = crew(account="work", inspector="critic")
    ledger.config.roles["critic"].provider = "two"
    ledger.config.providers["two"].command = ["/nonexistent/twinrally-inspector"]
    item(ledger)
    _, lines = run(ledger)
    assert started(tmp_path) == []
    assert any("waits  critic" in line and "is not installed" in line for line in lines)


def test_work_is_kept_and_counted_when_the_inspector_cannot_be_started(crew, repo, tmp_path):
    broken = tmp_path / "broken"
    broken.write_text("this is no program")
    ledger = crew(account="work", inspector="critic")
    ledger.config.roles["critic"].provider = "two"
    ledger.config.providers["two"].command = [str(broken)]
    one = item(ledger)
    for _ in range(6):
        run(ledger)
    assert len(started(tmp_path)) == 3  # not again and again, for ever, at the builder's cost
    assert N.attempts(ledger.store.notes(one.id)) == 3
    assert not git(repo, "branch", "--list", "twinrally/*.old-*")  # and each time from the work that was there


def test_a_start_that_fails_in_between_does_not_lose_the_unfinished_files(crew, repo, tmp_path):
    broken = tmp_path / "broken"
    broken.write_text("this is no program")
    ledger = crew(account="work", fallback=["two"], model="")
    ledger.config.providers["two"].command = [str(broken)]
    one = item(ledger)
    (tmp_path / "limit-work").touch()
    run(ledger)  # work runs into its limit, half.txt is kept; the other maker cannot be started
    kinds = [N.read_marker(note.text)[0] for note in ledger.store.notes(one.id)]
    assert kinds == ["started", "paused", "started", "run-error"]
    (tmp_path / "limit-work").unlink()
    Accounts(ledger.config, ledger.clock).resume("work")
    run(ledger)
    assert ledger.store.get(one.id).status == CLOSED
    assert any("resumed: yes" in note.text for note in ledger.store.notes(one.id))
    assert (repo / "whole.txt").read_text() == "first half by work, second half by one:work"


def test_the_login_of_a_maker_that_only_stands_in_can_be_switched(make, tmp_path):
    (tmp_path / "alt").mkdir()

    def change(s):
        s["providers"]["one"] = {"command": ["one"], "home_var": "H1"}
        s["providers"]["two"] = {"command": ["two"], "home_var": "H2"}
        s["accounts"] = {"alt": {"provider": "two", "home": str(tmp_path / "alt")}}
        s["roles"]["builder"].update(provider="one", fallback=["two"])

    ledger = make(change)
    accounts = Accounts(ledger.config, ledger.clock)
    accounts.use("alt")
    assert [seat.key for seat in accounts.line(ledger.config.roles["builder"])] == ["one", "alt"]
    rows = {row["name"]: row["state"] for row in accounts.rows()}
    assert rows["two"] == "`two` is not installed" and "alt" in rows  # listed, and its trouble is told


def test_an_account_without_a_login_folder_is_not_started(crew, tmp_path):
    ledger = crew(account="work")
    (tmp_path / "work").rmdir()
    item(ledger)
    assert Runner(ledger).choose({}) == []
    assert "account login work" in Accounts(ledger.config, ledger.clock).why(ledger.config.roles["builder"])
    run(ledger)
    assert started(tmp_path) == []


def test_a_question_does_not_need_the_inspectors_login(crew, tmp_path):
    ledger = crew(account="work", inspector="critic")
    ledger.config.roles["critic"].provider = "two"
    parent = ledger.create("p", "lead", owner="critic")[0]
    asked = ledger.ask(parent.id, "critic", "builder", "Which encoding do we get?")
    accounts = Accounts(ledger.config, ledger.clock)
    log = tmp_path / "log"
    log.write_text("usage limit reached")
    accounts.trouble(accounts.seat(ledger.config.roles["critic"]), log, 0)
    assert [found.id for found, _ in Runner(ledger).choose({})] == [asked.id]


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s["run"].update(limit_pause_minutes=0),
        lambda s: s["providers"]["fake"].update(limit_pattern=""),
        lambda s: s["providers"]["fake"].update(limit_pattern="out of credits ("),
        lambda s: s["providers"]["fake"].update(login_pattern="("),
        lambda s: s["providers"]["fake"].update(login_pattern="x*"),
        lambda s: s["providers"]["fake"].update(limit_pattern=".+"),
    ],
)
def test_the_break_and_the_patterns_are_checked_when_the_settings_load(make, change):
    with pytest.raises(ConfigError):
        make(change)


def test_a_choice_for_one_role_is_named_and_can_be_taken_back(crew, tmp_path):
    ledger = crew(account="work")
    accounts = Accounts(ledger.config, ledger.clock)
    builder = ledger.config.roles["builder"]
    accounts.use("home", "builder")
    assert "builder keeps its own choice" in accounts.use("work")
    assert accounts.seat(builder).key == "home"
    assert "twinrally.toml" in accounts.reset("builder")
    assert accounts.seat(builder).key == "work"
    accounts.use("home")
    accounts.reset()
    assert accounts.seat(builder).key == "work"
    with pytest.raises(ConfigError):
        accounts.reset("nobody")


def test_reset_does_not_take_a_name_it_would_ignore(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    main(["init", "--store", "sqlite", "--crew", "solo"])
    assert main(["account", "reset", "claude"]) == 1 and "takes no name" in capsys.readouterr().err
    assert main(["account", "reset"]) == 0 and main(["account", "reset", "--for", "builder"]) == 0


def test_a_limit_that_lasts_does_not_use_up_the_attempts(crew, tmp_path):
    ledger = crew(account="work")
    one = item(ledger)
    (tmp_path / "limit-work").touch()
    for _ in range(20):  # it is tried every half hour, for days if it must be
        run(ledger)
        Accounts(ledger.config, ledger.clock).resume("work")
    assert N.attempts(ledger.store.notes(one.id)) == 0 and len(started(tmp_path)) == 20
    (tmp_path / "limit-work").unlink()
    run(ledger)
    assert ledger.store.get(one.id).status == CLOSED  # and when the limit is lifted, the work goes on by itself


SOUNDS_LIKE_A_LIMIT = (
    "import json, pathlib, sys\n"
    "if 'the words' in sys.stdin.read().split('NOTES SO FAR')[0]:\n"
    "    print('usage limit reached')\n    sys.exit(1)\n"
    "pathlib.Path('fine.txt').write_text('x')\n"
    "json.dump({'status': 'done', 'summary': 'fine'}, open('.twinrally-result.json', 'w'))\n"
)


def test_an_item_that_only_sounds_like_a_limit_does_not_stop_the_login_for_everybody(crew, clock):
    ledger = crew(account="work", wip=1)
    ledger.config.providers["one"].command = [sys.executable, "-c", SOUNDS_LIKE_A_LIMIT]
    bad = ledger.create("it says the words", "lead", owner="builder", priority=0)[0]
    run(ledger)  # it sends the login on a break. So far nothing tells it from a real limit, and it does not count
    assert N.attempts(ledger.store.notes(bad.id)) == 0
    clock.forward(minutes=31)
    good = item(ledger)
    _, lines = run(ledger)
    starts = [line.split()[1] for line in lines if line.startswith("start")]
    assert starts == [good.id, bad.id]  # the one that caused the break waits behind the others, urgent or not
    assert ledger.store.get(good.id).status == CLOSED  # the login works: so it was the item
    assert N.attempts(ledger.store.notes(bad.id)) == 1
    assert all(row["state"] == "ready" for row in Accounts(ledger.config, ledger.clock).rows())


def test_you_are_told_when_another_login_steps_in(crew, tmp_path, monkeypatch):
    monkeypatch.delenv("FAKE_HOME", raising=False)
    ledger = crew(account="work", fallback=["two"], model="")
    (tmp_path / "work").rmdir()  # a typing error in the settings, a disk that is not there
    item(ledger)
    _, lines = run(ledger)
    assert started(tmp_path) == ["two:normal"]
    told = [line for line in lines if line.startswith("note")]
    assert len(told) == 1 and "two steps in" in told[0] and "account login work" in told[0]
