"""Reads `twinrally.toml`. Names, limits and commands live there, not in the code.

An unknown key is an error: a misspelled rule that silently does nothing is worse than a refused start.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from .model import ConfigError

FILE = "twinrally.toml"

PROVIDERS: dict[str, dict] = {
    # The prompt goes in on stdin, so its size is not limited by the command line and it does not show up in `ps`.
    # home_var: the variable that moves the folder in which the program keeps its login.
    # key_vars: keys that would win over that login, so they are not passed on when a role runs with an account.
    # allow_flag: how the program is told that it may run one command by itself; {command} stands for that command.
    "claude": {
        "command": ["claude", "-p", "--permission-mode", "acceptEdits"],
        "model_flag": "--model",
        "home_var": "CLAUDE_CONFIG_DIR",
        "key_vars": ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"],
        "login": ["claude", "auth", "login"],
        "allow_flag": ["--allowedTools", "Bash({command})"],
    },
    "codex": {
        "command": ["codex", "exec", "--sandbox", "workspace-write", "-"],
        "model_flag": "--model",
        "home_var": "CODEX_HOME",
        "key_vars": ["OPENAI_API_KEY", "CODEX_API_KEY"],
        "login": ["codex", "login"],
    },
    "gemini": {
        "command": ["gemini", "--approval-mode", "auto_edit", "-p", "Do the task given on standard input."],
        "model_flag": "--model",
        "home_var": "GEMINI_CLI_HOME",
        "key_vars": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        "login": ["gemini"],
    },
}

RULES: dict[str, dict] = {
    "wip_cap": {"enabled": True},
    "owner_only": {"enabled": True},
    "proof_on_close": {"enabled": True, "min_chars": 20, "labels": [], "pattern": r"\d"},
    "note_on_closed": {"enabled": True},
    "one_incident": {"enabled": True},
    "return_to_item": {"enabled": True, "days": 3},
    "no_progress": {"enabled": True, "hours": 24},
    "attempts": {"enabled": True, "max": 3, "max_questions": 5},
    "role_paths": {"enabled": True},
    "protected_paths": {
        "enabled": True,
        "checks": True,
        "paths": ["twinrally.toml", ".twinrally/**", ".github/workflows/**"],
    },
    "generated_files": {
        "enabled": True,
        "paths": [
            "**/__pycache__/**",
            "**/*.pyc",
            "**/.pytest_cache/**",
            "**/.mypy_cache/**",
            "**/.ruff_cache/**",
            "**/node_modules/**",
            "**/.DS_Store",
        ],
    },
}


@dataclass
class Role:
    name: str
    actor: str
    provider: str = ""
    model: str = ""
    account: str = ""
    fallback: list[str] = field(default_factory=list)
    wip: int = 3
    paths: list[str] = field(default_factory=list)
    instructions: str = ""
    inspector: str = ""
    notify: str = "none"
    target: str = ""


@dataclass
class Provider:
    name: str
    command: list[str]
    model_flag: str = ""
    home_var: str = ""
    key_vars: list[str] = field(default_factory=list)
    login: list[str] = field(default_factory=list)
    allow_flag: list[str] = field(default_factory=list)
    # What the programs print when a limit is reached or the login is gone. Narrow on purpose: an agent that fails while
    # it writes about rate limits or logins must not be taken for one that ran into them.
    limit_pattern: str = (
        r"(usage|session|weekly|daily|rate|spend|[0-9]+.?hour)[ _-]?limit[ _]?(reached|exceeded|error|hit)"
        r"|(hit|reached|exceed(ed)?) your (?!context)[^.\n]{0,30}limit|your limit will reset"
        r"|quota (exceeded|exhausted)|(exceeded|exhausted) your [^.\n]{0,30}(quota|capacity)|resource[ _]exhausted"
        r"|usage_limit_reached"
    )
    login_pattern: str = r"not logged in|please run /login|authentication_error|set an auth method"


@dataclass
class Account:
    """A login of its own: a folder in which the agent program keeps who you are."""

    name: str
    provider: str
    home: str


@dataclass
class Check:
    name: str
    command: list[str]
    timeout: int = 900


@dataclass
class Watch:
    """A check that runs on a schedule. When it turns red, the inspector files the problem for the owner."""

    name: str
    check: str
    owner: str
    inspector: str
    every_minutes: int = 30
    red_after: int = 2
    green_after: int = 3
    priority: int = 1


@dataclass
class CustomRule:
    name: str
    on: list[str]
    command: list[str]
    timeout: int = 20


@dataclass
class Notify:
    cooldown_minutes: int = 10
    urgent: list[str] = field(default_factory=lambda: ["new-urgent", "note-urgent", "promise-due", "promise-missed", "proof-due"])
    promise_lead_minutes: int = 15


@dataclass
class Run:
    parallel: int = 4
    timeout_minutes: int = 45
    base: str = "main"
    unknown_touches: str = "parallel"
    escalate_to: str = ""
    limit_pause_minutes: int = 30
    agents_run_checks: bool = False


@dataclass
class Config:
    root: Path
    store: str
    roles: dict[str, Role]
    providers: dict[str, Provider]
    accounts: dict[str, Account]
    checks: dict[str, Check]
    watches: dict[str, Watch]
    rules: dict[str, dict]
    custom: list[CustomRule]
    notify: Notify
    run: Run

    @property
    def state_dir(self) -> Path:
        return self.root / ".twinrally"

    def role(self, name: str) -> Role:
        if name not in self.roles:
            raise ConfigError(f"no role {name!r} in {FILE}; known: {', '.join(sorted(self.roles)) or 'none'}")
        return self.roles[name]

    def role_of_actor(self, actor: str) -> str:
        return next((role.name for role in self.roles.values() if role.actor == actor), "")

    def rule(self, name: str) -> dict | None:
        rule = self.rules[name]
        return rule if rule.get("enabled") else None


def _build(kind, name: str | None, table: dict, where: str):
    if not isinstance(table, dict):
        raise ConfigError(f"{where} must be a table")
    known = {f.name for f in fields(kind)} - ({"name"} if name is not None else set())
    unknown = set(table) - known
    if unknown:
        raise ConfigError(f"{where}: unknown key {', '.join(sorted(unknown))}; known: {', '.join(sorted(known))}")
    try:
        built = kind(**({"name": name} if name is not None else {}), **table)
    except TypeError as error:
        raise ConfigError(f"{where}: {error}") from None
    for f in fields(kind):
        value = getattr(built, f.name)
        wanted = {"int": int, "str": str, "bool": bool}.get(str(f.type))
        if wanted and (not isinstance(value, wanted) or (wanted is int and isinstance(value, bool))):
            raise ConfigError(f"{where}.{f.name} must be {wanted.__name__}, got {value!r}")
        if str(f.type) == "list[str]" and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
            raise ConfigError(f"{where}.{f.name} must be a list of strings, got {value!r}")
    return built


def clean_patterns(patterns: list[str], where: str) -> list[str]:
    """`./src/` and `src` mean the same. What can never match is an error: a guard that matches nothing looks like a guard."""
    cleaned = []
    for pattern in patterns:
        plain = pattern.strip()
        while plain.startswith("./"):
            plain = plain[2:]
        if not plain or plain.startswith("/") or ".." in plain.split("/"):
            raise ConfigError(f"{where}: {pattern!r} is not a path inside the repository")
        cleaned.append(plain.rstrip("/"))
    return cleaned


def find_root(start: Path) -> Path:
    for folder in (start, *start.parents):
        if (folder / FILE).is_file():
            return folder
    raise ConfigError(f"no {FILE} here or above; run `twinrally init` first")


def load(root: Path) -> Config:
    path = root / FILE
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"{path} is missing; run `twinrally init`") from None
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path}: {error}") from None
    return parse(raw, root)


def parse(raw: dict, root: Path) -> Config:
    sections = {"project", "roles", "providers", "accounts", "checks", "watches", "rules", "notify", "run"}
    if set(raw) - sections:
        raise ConfigError(f"unknown section {', '.join(sorted(set(raw) - sections))}; known: {', '.join(sorted(sections))}")
    project = raw.get("project", {})
    if set(project) - {"store"}:
        raise ConfigError(f"[project]: unknown key {', '.join(sorted(set(project) - {'store'}))}; known: store")

    providers = {name: Provider(name, **table) for name, table in PROVIDERS.items()}
    for name, table in raw.get("providers", {}).items():
        providers[name] = _build(Provider, name, {**PROVIDERS.get(name, {}), **table}, f"[providers.{name}]")
        if not providers[name].command:
            raise ConfigError(f"[providers.{name}] needs a command")
        if providers[name].allow_flag and not any("{command}" in part for part in providers[name].allow_flag):
            raise ConfigError(f"[providers.{name}] allow_flag needs {{command}} where the command goes")
        for key in ("limit_pattern", "login_pattern"):
            # Checked here and not after the first paid run. A pattern that matches everything would turn every failure
            # into a break.
            try:
                pattern = re.compile(getattr(providers[name], key), re.I)
            except re.error as error:
                raise ConfigError(f"[providers.{name}] {key} is not a regular expression: {error}") from None
            if pattern.search("") or pattern.search("I wrote the tests and all 12 of them pass."):
                raise ConfigError(f"[providers.{name}] {key} matches ordinary text; name the words the program prints")

    accounts: dict[str, Account] = {}
    for name, table in raw.get("accounts", {}).items():
        where = f"[accounts.{name}]"
        account = accounts[name] = _build(Account, name, {"provider": "", "home": "", **table}, where)
        if account.provider not in providers:
            raise ConfigError(f"{where} provider {account.provider!r} is not defined")
        if not providers[account.provider].home_var:
            raise ConfigError(f"{where} [providers.{account.provider}] needs home_var, the variable that moves its login folder")
        if not account.home or name in providers:
            raise ConfigError(f"{where} needs a home folder, and a name that is not a provider's")
        home = Path(account.home).expanduser()
        if not home.is_absolute():
            raise ConfigError(f"{where} home must be a full path or start with ~/")
        if home.resolve().is_relative_to(Path(root).resolve()):
            raise ConfigError(f"{where} home is inside the repository; a login there ends up in a commit sooner or later")
    homes = [str(Path(account.home).expanduser()) for account in accounts.values()]
    if len(set(homes)) != len(homes):
        raise ConfigError("two accounts share one home folder; one login would overwrite the other")

    checks = {name: _build(Check, name, table, f"[checks.{name}]") for name, table in raw.get("checks", {}).items()}
    for check in checks.values():
        if not check.command:
            raise ConfigError(f"[checks.{check.name}] needs a command")

    roles: dict[str, Role] = {}
    for name, table in raw.get("roles", {}).items():
        roles[name] = _build(Role, name, {"actor": name, **table}, f"[roles.{name}]")
    if not roles:
        raise ConfigError(f"{FILE} names no role; add at least one [roles.<name>]")
    for role in roles.values():
        role.paths = clean_patterns(role.paths, f"[roles.{role.name}].paths")
    actors = [role.actor for role in roles.values()]
    if len(set(actors)) != len(actors):
        raise ConfigError("two roles share one actor; notes and claims could not be told apart")
    for role in roles.values():
        if role.provider and role.provider not in providers:
            raise ConfigError(f"[roles.{role.name}] provider {role.provider!r} is not defined")
        if role.account and (role.account not in accounts or accounts[role.account].provider != role.provider):
            raise ConfigError(
                f"[roles.{role.name}] account {role.account!r} is not an account of {role.provider or 'a provider'}"
            )
        makers = [role.provider]
        for name in role.fallback:
            maker = accounts[name].provider if name in accounts else name
            if maker not in providers:
                raise ConfigError(f"[roles.{role.name}] fallback {name!r} is neither a provider nor an account")
            if maker in makers:
                raise ConfigError(
                    f"[roles.{role.name}] fallback {name!r}: {maker} is already in line. Going round a maker's limits with "
                    "several accounts can be against its terms, so Twinrally does not do it by itself. "
                    "`twinrally account use` switches by hand"
                )
            makers.append(maker)
        if role.inspector and role.inspector not in roles:
            raise ConfigError(f"[roles.{role.name}] inspector {role.inspector!r} is not a role")
        if role.inspector == role.name:
            raise ConfigError(f"[roles.{role.name}] cannot inspect its own work")

    watches: dict[str, Watch] = {}
    for name, table in raw.get("watches", {}).items():
        where = f"[watches.{name}]"
        watch = watches[name] = _build(Watch, name, {"check": "", "owner": "", "inspector": "", **table}, where)
        if watch.check not in checks:
            raise ConfigError(f"{where} check {watch.check!r} is not defined")
        for field_name in ("owner", "inspector"):
            if getattr(watch, field_name) not in roles:
                raise ConfigError(f"{where} {field_name} {getattr(watch, field_name)!r} is not a role")
        if min(watch.every_minutes, watch.red_after, watch.green_after) < 1:
            raise ConfigError(f"{where} every_minutes, red_after and green_after must be at least 1")

    rules = {name: dict(defaults) for name, defaults in RULES.items()}
    custom: list[CustomRule] = []
    for name, table in raw.get("rules", {}).items():
        if name == "custom":
            custom = [_build(CustomRule, None, t, "[[rules.custom]]") for t in _named(table)]
            continue
        if name not in RULES:
            raise ConfigError(f"[rules.{name}] is not a rule; known: {', '.join(sorted(RULES))}, or [[rules.custom]]")
        unknown = set(table) - set(RULES[name])
        if unknown:
            raise ConfigError(f"[rules.{name}]: unknown key {', '.join(sorted(unknown))}")
        rules[name].update(table)
    for name in ("protected_paths", "generated_files"):
        rules[name]["paths"] = clean_patterns(rules[name]["paths"], f"[rules.{name}].paths")

    notify = _build(Notify, None, raw.get("notify", {}), "[notify]")
    run = _build(Run, None, raw.get("run", {}), "[run]")
    if run.unknown_touches not in ("parallel", "serial"):
        raise ConfigError("[run].unknown_touches must be 'parallel' or 'serial'")
    if run.parallel < 1:
        raise ConfigError("[run].parallel must be at least 1")
    if run.limit_pause_minutes < 1:
        raise ConfigError("[run].limit_pause_minutes must be at least 1")
    if run.escalate_to and run.escalate_to not in roles:
        raise ConfigError(f"[run].escalate_to {run.escalate_to!r} is not a role")
    return Config(root, project.get("store", "bd"), roles, providers, accounts, checks, watches, rules, custom, notify, run)


def _named(tables) -> list[dict]:
    if not isinstance(tables, list):
        raise ConfigError("custom rules are written as [[rules.custom]], with double brackets")
    return tables


CREWS: dict[str, str] = {
    "solo": """\
[roles.lead]                 # you
wip = 10

[roles.builder]              # does the work
provider = "{builder}"
wip = 2
""",
    "pair": """\
[roles.lead]                 # you
wip = 10

[roles.builder]              # does the work
provider = "{builder}"
wip = 2
inspector = "inspector"      # nothing lands before the inspector agrees
# paths = ["src/**"]         # the role may change only these files

[roles.inspector]            # finds problems, judges fixes, answers questions; never fixes anything itself
provider = "{inspector}"
instructions = "Look for what breaks for the user. Name file and line."
""",
    "squad": """\
[roles.lead]                 # you
wip = 10

[roles.backend]
provider = "{builder}"
wip = 2
inspector = "inspector"
# paths = ["server/**", "tests/**"]

[roles.frontend]
provider = "{inspector}"
wip = 2
inspector = "inspector"
# paths = ["web/**"]

[roles.inspector]            # finds problems, judges fixes, answers questions; never fixes anything itself
provider = "{inspector}"
instructions = "Look for what breaks for the user. Name file and line."
""",
}

WATCH = """\

# --- the inspector keeps looking ------------------------------------------------------------------------------------
# A watch runs a check on a schedule. Red twice in a row: the inspector files it for the owner, once. Green again: the
# item closes by itself, unless somebody is working on it - then only its holder closes it, with the cause.

[watches.main-is-green]
check = "unit"
owner = "{owner}"
inspector = "inspector"
every_minutes = 60
"""

STARTER = """\
# Twinrally settings. Every name, limit and command of the crew is in this file.

[project]
store = "{store}"          # "bd" keeps the items in Beads; "sqlite" needs no other program

# --- the crew -------------------------------------------------------------------------------------------------------
# provider: claude, codex, gemini, or one you define under [providers]. A role without a provider is a person.

{crew}
# --- proof ----------------------------------------------------------------------------------------------------------
# Items name a check; Twinrally runs it. An item cannot bring its own command.

[checks.unit]
command = ["python3", "-m", "unittest", "discover", "-q"]
timeout = 600
{watch}
# --- parallel work --------------------------------------------------------------------------------------------------

[run]
parallel = 3
timeout_minutes = 45
base = "{base}"
escalate_to = "lead"         # hears about items the agents could not finish
# agents_run_checks = true   # a builder may run the check of its item itself; read docs/agents.md first

# --- rules ----------------------------------------------------------------------------------------------------------
# All built-in rules are on. Switch one off, or change its numbers:
# [rules.no_progress]
# hours = 12
#
# Your own rule is any program. It reads one JSON object and exits 0 (fine) or 2 (refused, the reason on stdout):
# [[rules.custom]]
# name = "no-weekend-close"
# on = ["close"]
# command = ["python3", "rules/no_weekend_close.py"]

[notify]
cooldown_minutes = 10
"""


def starter(store: str, crew: str, builder: str, inspector: str, base: str) -> str:
    roles = CREWS[crew].format(builder=builder, inspector=inspector)
    watch = "" if crew == "solo" else WATCH.format(owner="builder" if crew == "pair" else "backend")
    return STARTER.format(store=store, crew=roles, watch=watch, base=base)
