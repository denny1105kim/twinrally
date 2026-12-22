"""The rules, and the log that shows which of them ever fire.

Rules pile up: each one made sense once, and after a while nobody dares to remove any. So every refusal is counted, and
`twinrally rules` lists the ones that never fired. Built-in rules are short functions; your own rules are programs.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

from .config import Config
from .model import IN_PROGRESS, Item, Refused, TwinrallyError, iso, now, parse_time

# The files in which agents answer. They never belong into a commit.
RESULT = ".twinrally-result.json"
REVIEW = ".twinrally-review.json"
ANSWERS = {RESULT, REVIEW}


def glob_match(path: str, pattern: str) -> bool:
    """`**` crosses folders, `*` and `?` do not. A pattern without either names a file, or a folder with all it holds."""
    if not re.search(r"[*?]", pattern):
        return path == pattern.rstrip("/") or path.startswith(pattern.rstrip("/") + "/")
    out = ""
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            out += "(?:.*/)?"
            index += 3
        elif pattern.startswith("**", index):
            out += ".*"
            index += 2
        elif pattern[index] == "*":
            out += "[^/]*"
            index += 1
        elif pattern[index] == "?":
            out += "[^/]"
            index += 1
        else:
            out += re.escape(pattern[index])
            index += 1
    return re.fullmatch(out, path) is not None


def static_prefix(pattern: str) -> str:
    return re.split(r"[*?]", pattern, maxsplit=1)[0]


def may_overlap(left: list[str], right: list[str]) -> bool:
    """True when two sets of globs could name the same file. It compares fixed beginnings, so it errs towards True."""
    for one in left:
        for two in right:
            a, b = static_prefix(one), static_prefix(two)
            if a.startswith(b) or b.startswith(a):
                return True
    return False


class Rules:
    def __init__(self, config: Config):
        self.config = config
        self.log = config.state_dir / "rules.jsonl"

    # -- counting ---------------------------------------------------------------------------------------------------

    def refuse(self, rule: str, verb: str, role: str, message: str):
        self._count(rule, verb, role)
        raise Refused(rule, message)

    def _count(self, rule: str, verb: str, role: str) -> None:
        try:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            with self.log.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"at": iso(now()), "rule": rule, "verb": verb, "role": role}) + "\n")
        except OSError:
            pass  # counting must never change the answer of a rule

    def stats(self, days: int) -> dict:
        since = now() - dt.timedelta(days=days)
        hits: Counter = Counter()
        first = None
        if self.log.exists():
            for line in self.log.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                    at = parse_time(row["at"])
                except (ValueError, KeyError):
                    continue
                first = min(first or at, at)
                if at >= since:
                    hits[row["rule"]] += 1
        names = [name for name, rule in self.config.rules.items() if rule.get("enabled")]
        names += [f"custom:{rule.name}" for rule in self.config.custom]
        return {
            "days": days,
            "log_starts": iso(first) if first else None,
            "hits": {name: hits.get(name, 0) for name in names},
            "off": [name for name, rule in self.config.rules.items() if not rule.get("enabled")],
        }

    # -- built-in rules ---------------------------------------------------------------------------------------------

    def before_claim(self, item: Item, role: str, live: list[Item]) -> None:
        self.owner_only("claim", item, role)
        if self.config.rule("wip_cap"):
            limit = self.config.role(role).wip
            actor = self.config.role(role).actor
            held = [i.id for i in live if i.assignee == actor and i.status == IN_PROGRESS and i.id != item.id]
            if len(held) >= limit:
                self.refuse(
                    "wip_cap",
                    "claim",
                    role,
                    f"{role} already holds {len(held)} of {limit}: {', '.join(held)}. Finish or release one first",
                )

    def owner_only(self, verb: str, item: Item, role: str) -> None:
        if self.config.rule("owner_only") and item.owner and item.owner != role:
            self.refuse("owner_only", verb, role, f"{item.id} belongs to {item.owner}. {role} can read it and leave a note")

    def closing_text(self, item: Item, role: str, reason: str) -> None:
        rule = self.config.rule("proof_on_close")
        if not rule:
            return
        text = reason.strip()
        if len(text) < rule["min_chars"]:
            self.refuse(
                "proof_on_close",
                "close",
                role,
                f"say what was done and how it was checked, in at least {rule['min_chars']} characters",
            )
        marked = set(rule["labels"]) & set(item.labels)
        if marked and not re.search(rule["pattern"], text):
            self.refuse(
                "proof_on_close",
                "close",
                role,
                f"{item.id} is labelled {', '.join(sorted(marked))}: the reason must match /{rule['pattern']}/ "
                "(by default: hold a measured number)",
            )

    def judges(self) -> list[str]:
        """Files that decide about the work: an agent that may edit its own check has no check."""
        commands = [check.command for check in self.config.checks.values()] + [rule.command for rule in self.config.custom]
        found = []
        for part in {part for command in commands for part in command}:
            path = part.removeprefix("./")
            if path and not path.startswith(("-", "/")) and (self.config.root / path).is_file():
                found.append(path)
        return sorted(found)

    def changed_files(self, item: Item, role: str, files: list[str]) -> None:
        planted = [f for f in files if f.rsplit("/", 1)[-1] in ANSWERS]
        if planted:
            self.refuse("protected_paths", "run", role, f"{item.id} committed an answer file: {', '.join(planted)}")
        protected = self.config.rule("protected_paths")
        if protected:
            patterns = [p.casefold() for p in [*protected["paths"], *(self.judges() if protected["checks"] else [])]]
            hit = [f for f in files if any(glob_match(f.casefold(), pattern) for pattern in patterns)]
            if hit:
                self.refuse("protected_paths", "run", role, f"{item.id} changed protected files: {', '.join(hit[:5])}")
        allowed = self.config.role(role).paths
        if self.config.rule("role_paths") and allowed:
            outside = [f for f in files if not any(glob_match(f, pattern) for pattern in allowed)]
            if outside:
                self.refuse(
                    "role_paths",
                    "run",
                    role,
                    f"{item.id} changed files outside {', '.join(allowed)}: {', '.join(outside[:5])}",
                )

    # -- your own rules ---------------------------------------------------------------------------------------------

    def custom(self, verb: str, item: Item | None, role: str, **extra) -> None:
        """Ask every custom rule for this verb. A rule that crashes or hangs refuses: a broken guard must not be an open door."""
        for rule in self.config.custom:
            if verb not in rule.on:
                continue
            event = {"verb": verb, "role": role, "item": item.as_dict() if item else None, **extra}
            name = f"custom:{rule.name}"
            try:
                done = subprocess.run(
                    rule.command,
                    input=json.dumps(event),
                    cwd=self.config.root,
                    capture_output=True,
                    text=True,
                    timeout=rule.timeout,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                self.refuse(name, verb, role, f"the rule could not run: {error}")
            if done.returncode == 2:
                self.refuse(name, verb, role, done.stdout.strip() or "refused without a reason")
            if done.returncode != 0:
                last = (done.stderr.strip().splitlines() or ["no message"])[-1]
                self.refuse(name, verb, role, f"the rule failed with exit code {done.returncode}: {last}")


def validate_custom(config: Config) -> list[str]:
    verbs = {"create", "claim", "note", "ask", "close", "reopen", "await", "run", "land"}
    problems = []
    for rule in config.custom:
        if set(rule.on) - verbs:
            problems.append(f"custom rule {rule.name}: unknown verb {', '.join(sorted(set(rule.on) - verbs))}")
        script = next((part for part in rule.command[1:] if part.endswith((".py", ".sh", ".js"))), None)
        if script and not (config.root / script).exists() and not Path(script).is_absolute():
            problems.append(f"custom rule {rule.name}: {script} does not exist")
    return problems


__all__ = ["Rules", "TwinrallyError", "glob_match", "may_overlap", "validate_custom"]
