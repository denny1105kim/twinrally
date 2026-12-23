"""`twinrally doctor`: looks at the real thing, not at a description of it. `twinrally init`: the first settings."""

from __future__ import annotations

import datetime as dt
import shutil
import subprocess
from pathlib import Path

from . import notes as N
from .config import CREWS, FILE, PROVIDERS, Config, load, starter
from .gitops import git, rev
from .ledger import Ledger
from .model import AWAITING, TwinrallyError, iso
from .rules import validate_custom
from .store import open_store

CREW_NAMES = tuple(CREWS)
BLOCK_START = "<!-- twinrally:start -->"
BLOCK_END = "<!-- twinrally:end -->"

AGENT_TEXT = f"""{BLOCK_START}
## Work ledger (Twinrally)

Work is tracked with `twinrally`. Say who you are with `--role <name>` or the variable `TWINRALLY_ROLE`.

- `twinrally brief` first, in every new session: what you hold, what you promised, who waits for you.
- `twinrally inbox` - what changed for you. `twinrally ready` - what you can start.
- `twinrally claim ID` when you start, not before. A claim without a progress note is released again.
- `twinrally show ID` - the state, the decisions and the last notes. `--all` prints everything.
- `twinrally note ID "..."` - progress. On a long item write a note that starts `STATE:` (goal, done, open, next step).
- `twinrally promise ID +2h "..."` when you name a time. You are reminded before it passes.
- `twinrally close ID "what was done and how it was checked"`. If the item names a check, it runs now and must pass.
- `twinrally ask ID ROLE "..."` when one answer from another role is missing. The item waits and comes back with the answer.
  To answer a question, close it: the reason is the answer.
- `twinrally await ID +1d "what to read"` when only a later result is missing.
- One problem is one item. When it comes back, `twinrally reopen ID "what came back"`.
{BLOCK_END}
"""


def _write_block(path: Path) -> str:
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if BLOCK_START in text and BLOCK_END in text:
        before, rest = text.split(BLOCK_START, 1)
        after = rest.split(BLOCK_END, 1)[1].lstrip("\n")
        new = before + AGENT_TEXT + after
    else:
        new = (text.rstrip("\n") + "\n\n" if text.strip() else "") + AGENT_TEXT
    if new == text:
        return f"{path.name} is up to date"
    path.write_text(new, encoding="utf-8")
    return f"{path.name} written"


def init(root: Path, store: str = "", crew: str = "pair") -> list[str]:
    report = []
    if git(root, "rev-parse", "--is-inside-work-tree", check=False).returncode:
        raise TwinrallyError("this is not a git repository; run `git init` first")
    top = Path(git(root, "rev-parse", "--show-toplevel").stdout.strip())
    if top.resolve() != root.resolve():
        raise TwinrallyError(f"run this in the top folder of the repository: {top}")
    path = root / FILE
    if path.exists():
        report.append(f"{FILE} exists and is left as it is")
    else:
        store = store or ("bd" if (root / ".beads").exists() else "sqlite")
        there = [name for name in PROVIDERS if shutil.which(name)] or ["claude"]
        # A second pair of eyes sees more when it is a different model.
        builder, inspector = there[0], there[1] if len(there) > 1 else there[0]
        base = git(root, "symbolic-ref", "--short", "HEAD", check=False).stdout.strip() or "main"
        path.write_text(starter(store, crew, builder, inspector, base), encoding="utf-8")
        models = builder if crew == "solo" else f"{builder} builds, {inspector} inspects"
        report.append(f"{FILE} written: crew {crew} ({models}), store {store}, base {base}")
    config = load(root)
    if config.store == "bd" and not (root / ".beads").exists():
        raise TwinrallyError('no Beads database here; run `bd init`, or set store = "sqlite" in twinrally.toml')
    ignore = root / ".gitignore"
    lines = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    if ".twinrally/" not in lines:
        ignore.write_text("\n".join([*lines, ".twinrally/"]) + "\n", encoding="utf-8")
        report.append(".gitignore: .twinrally/ added")
    report.append(open_store(config.store, root, config.state_dir).prepare())
    report.append(_write_block(root / "AGENTS.md"))
    for name in ("CLAUDE.md", "GEMINI.md"):
        target = root / name
        if target.exists() and not target.is_symlink():
            report.append(_write_block(target))
    return report


def doctor(ledger: Ledger) -> list[tuple[str, str]]:
    """(OK, WARN or FAIL, text) for everything the crew depends on."""
    config: Config = ledger.config
    found: list[tuple[str, str]] = []

    def add(level: str, text: str) -> None:
        found.append((level, text))

    ok, text = ledger.store.health()
    add("OK" if ok else "FAIL", f"store: {text}")
    if rev(config.root, config.run.base):
        add("OK", f"base branch {config.run.base}")
    else:
        add("FAIL", f"[run].base {config.run.base!r} is not a branch with a commit")
    ignored = git(config.root, "check-ignore", "-q", ".twinrally/x", check=False).returncode == 0
    add("OK" if ignored else "FAIL", ".twinrally/ is " + ("ignored by git" if ignored else "NOT ignored by git"))

    for role in config.roles.values():
        if role.provider:
            program = config.providers[role.provider].command[0]
            if not (shutil.which(program) or (config.root / program).is_file()):
                add("FAIL", f"role {role.name}: `{program}` is not installed")
                continue
            if program not in PROVIDERS:  # looking must not start a program that this repository brought along
                add("OK", f"role {role.name}: {role.provider} is there ({program}, not started)")
                continue
            try:
                done = subprocess.run(
                    [program, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    stdin=subprocess.DEVNULL,
                    check=False,
                )
                line = (done.stdout.strip() or done.stderr.strip() or "no version").splitlines()[0]
                add("OK" if done.returncode == 0 else "WARN", f"role {role.name}: {role.provider} {line[:60]}")
            except (OSError, subprocess.TimeoutExpired) as error:
                add("WARN", f"role {role.name}: `{program} --version` gave no answer ({error})")
        if role.notify not in ("none", "stdout") and not role.target:
            add("FAIL", f"role {role.name}: notify = {role.notify!r} needs a target")
    for role in config.roles.values():
        for name in role.fallback:
            maker = config.accounts[name].provider if name in config.accounts else name
            program = config.providers[maker].command[0]
            if not (shutil.which(program) or (config.root / program).is_file()):
                add("WARN", f"role {role.name}: its fallback {name} will be skipped, `{program}` is not installed")
    for account in config.accounts.values():
        if Path(account.home).expanduser().is_dir():
            add("OK", f"account {account.name}: {account.provider}, its login folder exists")
        else:
            add("WARN", f"account {account.name}: not logged in yet; run `twinrally account login {account.name}`")
    for check in config.checks.values():
        program = check.command[0]
        there = shutil.which(program) or (config.root / program).exists()
        add("OK" if there else "FAIL", f"check {check.name}: {' '.join(check.command)}")
    for problem in validate_custom(config):
        add("FAIL", problem)
    judges = ledger.rules.judges()
    if judges and not (config.rule("protected_paths") or {}).get("checks"):
        add("WARN", f"agents may edit what judges them: {', '.join(judges)}")

    at = ledger.clock()
    for item in ledger.live() if ok else []:
        if item.owner and item.owner not in config.roles:
            add("WARN", f"{item.id} belongs to {item.owner!r}, which is not a role: nobody will see it")
        if item.check and item.check not in config.checks:
            add("WARN", f"{item.id} names check {item.check!r}, which is not defined: it cannot be closed")
        if not item.note_count:
            continue
        notes = ledger.store.notes(item.id)
        for promise in N.promises(notes, ledger.trusted(item)):
            if not promise.done and promise.due < at:
                add("WARN", f"{item.id}: promise {promise.id} passed at {iso(promise.due)}")
        proof = N.open_proof(notes)
        if item.status == AWAITING and proof and proof.due < at - dt.timedelta(hours=1):
            add("WARN", f"{item.id}: its proof read was due at {iso(proof.due)}; does `twinrally tick` run?")
    return found
