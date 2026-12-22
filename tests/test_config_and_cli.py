import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from conftest import git
from twinrally.cli import main, when
from twinrally.config import CREWS, parse, starter
from twinrally.model import ConfigError
from twinrally.rules import glob_match, may_overlap


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda s: s.update(rules={"wip_kap": {}}), "is not a rule"),
        (lambda s: s.update(rules={"no_progress": {"hour": 3}}), "unknown key hour"),
        (lambda s: s.update(roles={}), "names no role"),
        (lambda s: s.update(typo={}), "unknown section typo"),
        (lambda s: s["roles"]["builder"].update(provider="nope"), "is not defined"),
        (lambda s: s["roles"]["builder"].update(inspector="builder"), "cannot inspect its own work"),
        (lambda s: s["roles"]["builder"].update(inspector="nobody"), "is not a role"),
        (lambda s: s["run"].update(escalate_to="nobody"), "is not a role"),
        (lambda s: s.update(watches={"w": {"check": "x", "owner": "builder", "inspector": "critic"}}), "is not defined"),
        (lambda s: s.update(watches={"w": {"check": "good", "owner": "builder"}}), "inspector '' is not a role"),
        (lambda s: s["roles"]["critic"].update(actor="builder"), "share one actor"),
        (lambda s: s["roles"]["builder"].update(wip="4"), "must be int"),
        (lambda s: s["roles"]["builder"].update(paths="src"), "must be a list of strings"),
        (lambda s: s["run"].update(parallel=0), "at least 1"),
        (lambda s: s["project"].update(store="mysql"), "'bd' or 'sqlite'"),
        (lambda s: s.update(rules={"custom": {"name": "x"}}), "double brackets"),
        (lambda s: s["checks"].update(empty={"command": []}), "needs a command"),
    ],
)
def test_wrong_settings_are_named(make, change, message):
    with pytest.raises(ConfigError, match=message):
        make(change)


@pytest.mark.parametrize("crew", list(CREWS))
def test_the_starter_files_are_valid(tmp_path, crew):
    config = parse(tomllib.loads(starter("sqlite", crew, "claude", "codex", "main")), tmp_path)
    assert "lead" in config.roles
    if crew != "solo":
        assert config.roles["inspector"].provider == "codex"
        assert all(r.inspector == "inspector" for r in config.roles.values() if r.name not in ("lead", "inspector"))
        assert config.watches["main-is-green"].inspector == "inspector"


@pytest.mark.parametrize(
    ("path", "pattern", "expected"),
    [
        ("src/a/b.py", "src/**", True),
        ("src/a.py", "src/*", True),
        ("src/a/b.py", "src/*", False),
        ("a/b/x.py", "**/x.py", True),
        ("x.py", "**/x.py", True),
        ("srcx/a", "src/**", False),
        ("twinrally.toml", "twinrally.toml", True),
        ("a+b.py", "a+b.py", True),
    ],
)
def test_globs(path, pattern, expected):
    assert glob_match(path, pattern) is expected


def test_overlap_errs_on_the_safe_side():
    assert may_overlap(["src/api/**"], ["src/**"])
    assert may_overlap(["**/x.py"], ["docs/**"])
    assert not may_overlap(["src/api/**"], ["src/web/**"])


def cli(*args, role="lead"):
    return main([*(["--role", role] if role else []), *args])


@pytest.fixture
def ready_repo(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    monkeypatch.delenv("TWINRALLY_ROLE", raising=False)
    assert main(["init", "--store", "sqlite"]) == 0
    capsys.readouterr()
    return repo


def test_init_twice_changes_nothing(ready_repo, capsys):
    before = {p.name: p.read_text() for p in ready_repo.iterdir() if p.is_file()}
    (ready_repo / "CLAUDE.md").write_text("# Mine\n\nkeep this\n")
    assert main(["init"]) == 0
    assert {p.name: p.read_text() for p in ready_repo.iterdir() if p.is_file() and p.name != "CLAUDE.md"} == before
    text = (ready_repo / "CLAUDE.md").read_text()
    assert text.startswith("# Mine\n\nkeep this\n") and "twinrally:start" in text
    assert main(["init"]) == 0
    assert (ready_repo / "CLAUDE.md").read_text() == text
    assert git(ready_repo, "check-ignore", ".twinrally/x") == ".twinrally/x"


def test_init_refuses_the_wrong_folder(tmp_path, monkeypatch, capsys, ready_repo):
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 1
    (ready_repo / "sub").mkdir()
    monkeypatch.chdir(ready_repo / "sub")
    assert main(["init"]) == 1
    assert "top folder" in capsys.readouterr().err


def test_exit_codes_and_json(ready_repo, capsys):
    assert cli("create", "a task", "--owner", "builder", "--json") == 0
    item = json.loads(capsys.readouterr().out)
    assert item["action"] == "created"
    assert cli("claim", item["id"], role="") == 1
    assert "who are you" in capsys.readouterr().err
    assert cli("claim", item["id"], role="nobody") == 2
    assert cli("claim", item["id"], role="lead") == 3
    assert cli("show", "tr-nope!") == 4
    assert cli("release", item["id"], "not mine", role="builder") == 5
    capsys.readouterr()
    assert cli("--json", "claim", item["id"]) == 3
    assert json.loads(capsys.readouterr().out)["code"] == 3
    assert cli("claim", item["id"], role="builder") == 0
    assert cli("promise", item["id"], "+2h", "first draft", role="builder") == 0
    assert cli("show", item["id"]) == 0
    assert "promise p1" in capsys.readouterr().out
    for verb in (
        ["list"],
        ["ready"],
        ["board"],
        ["watch"],
        ["inbox"],
        ["tick"],
        ["notify"],
        ["rules"],
        ["run", "--dry-run"],
        ["land"],
    ):
        assert cli(*verb) == 0, verb


def test_no_settings_file_is_said_plainly(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli("list") == 2
    assert "twinrally init" in capsys.readouterr().err


def test_doctor_finds_real_trouble(ready_repo, capsys):
    text = (ready_repo / "twinrally.toml").read_text()
    text = text.replace('provider = "', 'provider = "ghost"  # "').replace(
        "[run]", '[providers.ghost]\ncommand = ["no-such-program-here"]\n\n[run]'
    )
    (ready_repo / "twinrally.toml").write_text(text)
    assert cli("doctor") == 1
    out = capsys.readouterr().out
    assert "FAIL role builder: `no-such-program-here` is not installed" in out
    assert "OK   store" in out


@pytest.mark.parametrize(
    "args",
    [
        ["gc"],
        ["-C", "/x", "prune"],
        ["--actor", "me", "--json", "backup", "restore", "--force"],
        ["delete", "x"],
        ["--db", "x", "flatten"],
        ["--database", "list", "delete", "x"],
        ["sql", "DELETE FROM issues"],
        [],
    ],
)
def test_destructive_beads_commands_are_refused(ready_repo, capsys, args):
    assert main(["bd", *args]) == 1
    assert "passes on:" in capsys.readouterr().err


def test_times():
    assert when("+2h") > when("+1h")
    assert when("2030-01-31T09:00:00Z").isoformat() == "2030-01-31T09:00:00+00:00"
    with pytest.raises(Exception, match="is not a time"):
        when("tomorrow")


def test_the_module_runs():
    done = subprocess.run([sys.executable, "-m", "twinrally", "--version"], capture_output=True, text=True, check=True)
    assert done.stdout.startswith("twinrally ")


def test_the_example_rule_works():
    script = Path(__file__).parent.parent / "examples/rules/no_weekend_close.py"
    for day, code in (("2030-01-05T10:00:00", 2), ("2030-01-07T10:00:00", 0)):
        done = subprocess.run(
            [sys.executable, str(script)],
            input=json.dumps({"verb": "close", "now": day}),
            text=True,
            capture_output=True,
            check=False,
        )
        assert done.returncode == code
