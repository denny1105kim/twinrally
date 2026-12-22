"""A throwaway repository, a clock you can turn, and an agent that does what its item tells it to."""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
from pathlib import Path

import pytest

from twinrally.config import parse
from twinrally.ledger import Ledger
from twinrally.store import open_store

# The fake agent reads the prompt like a real one and follows the line "DO: ..." of the item description.
AGENT = """
import json, pathlib, re, subprocess, sys, time
prompt = sys.stdin.read()
here = pathlib.Path(".")
def answer(**value):
    (here / ".twinrally-result.json").write_text(json.dumps(value))
if "Write the file .twinrally-review.json" in prompt:
    bad = "FORBIDDEN" in prompt.split("DIFF")[-1]
    (here / ".twinrally-review.json").write_text(json.dumps(
        {"verdict": "reject" if bad else "approve", "reasons": "found FORBIDDEN" if bad else "fine"}))
    sys.exit(0)
if "Another role asks you something" in prompt:
    (here / "vandalism.txt").write_text("thrown away")
    answer(status="done", summary="The limit is 42, see limits.txt line 1")
    sys.exit(0)
for step in re.search(r"DO: (.*)", prompt).group(1).split(";"):
    word, *rest = step.split()
    if word == "write":
        path = here / rest[0]; path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(" ".join(rest[1:]) + "\\n")
    elif word == "sleep": time.sleep(float(rest[0]))
    elif word == "done": answer(status="done", summary="I am sure it works")
    elif word == "blocked": answer(status="blocked", summary="need the key")
    elif word == "garbage": (here / ".twinrally-result.json").write_text("not json")
    elif word == "crash": sys.exit(7)
    elif word == "ask":
        if "The limit is 42" in prompt:
            (here / "limit.txt").write_text("42"); answer(status="done", summary="used the answer")
        else: answer(status="ask", role=rest[0], question="What is the limit for this value?")
    elif word == "commit":
        subprocess.run(["git", "add", "-A"], check=True)
        subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qm", "mine"], check=True)
    elif word == "branch": subprocess.run(["git", "checkout", "-q", "-b", rest[0]], check=True)
"""


class Clock:
    def __init__(self):
        self.shift = dt.timedelta()

    def __call__(self):
        return dt.datetime.now(dt.UTC) + self.shift

    def forward(self, **kwargs):
        self.shift += dt.timedelta(**kwargs)


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "test")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "README").write_text("start\n")
    (root / ".gitignore").write_text(".twinrally/\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "start")
    (tmp_path / "agent.py").write_text(AGENT)
    return root


@pytest.fixture
def settings(tmp_path):
    fake = [sys.executable, str(tmp_path / "agent.py")]
    return {
        "project": {"store": "sqlite"},
        "roles": {
            "lead": {"actor": "lead-actor", "wip": 5},
            "builder": {"provider": "fake", "wip": 4},
            "critic": {"provider": "fake"},
            "person": {},
        },
        "providers": {"fake": {"command": fake}},
        "checks": {
            "good": {"command": [sys.executable, "-c", "print('fine')"]},
            "bad": {"command": [sys.executable, "-c", "print('boom 1'); raise SystemExit(1)"]},
            "slow": {"command": [sys.executable, "-c", "import time; time.sleep(30)"], "timeout": 1},
            # Passes only while a.txt and b.txt are not both there: green alone, red together.
            "apart": {
                "command": [
                    sys.executable,
                    "-c",
                    "import os; raise SystemExit(os.path.exists('a.txt') and os.path.exists('b.txt'))",
                ]
            },
        },
        "run": {"parallel": 4, "timeout_minutes": 1},
    }


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def make(repo, settings, clock):
    """Build a ledger. `change` edits the settings first."""

    def build(change=None) -> Ledger:
        if change:
            change(settings)
        config = parse(settings, repo)
        store = open_store(config.store, repo, config.state_dir)
        store.prepare()
        return Ledger(config, store, clock)

    return build


@pytest.fixture
def ledger(make):
    return make()
