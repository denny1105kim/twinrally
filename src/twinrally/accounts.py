"""Whose login an agent runs with, and how the work goes on when that changes.

An account is a folder. Claude Code, Codex and Gemini CLI each have a variable that moves the folder in which they keep their
login; Twinrally sets that variable when it starts an agent, and never opens, copies or moves what is inside.

The work itself is not tied to a login: it lives in the ledger and on a branch. So a switch needs no restart. Agents that run
finish with the login they started with, the next one starts with the new one. When a login runs into its limit in the middle of
an item, the item goes back uncounted, and whoever takes it next goes on from the unfinished files.

What Twinrally does not do by itself: rotate accounts of one maker around that maker's limits.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .config import Account, Config, Provider, Role
from .ledger import file_lock
from .model import TwinrallyError, iso, parse_time

LOOK_AT = 4000


@dataclass
class Seat:
    """A provider with one of its logins. Without an account it is the login you use in your terminal."""

    provider: Provider
    account: Account | None = None

    @property
    def key(self) -> str:
        return self.account.name if self.account else self.provider.name

    def __str__(self) -> str:
        return f"{self.provider.name}, account {self.account.name}" if self.account else self.provider.name

    def surroundings(self, **more: str) -> dict[str, str]:
        """The variables the program is started with. An account means that login: a key in your shell must not win over it."""
        mine = dict(os.environ)
        if self.account:
            for name in self.provider.key_vars:
                mine.pop(name, None)
            mine[self.provider.home_var] = str(Path(self.account.home).expanduser())
        return {**mine, **more}


class Accounts:
    def __init__(self, config: Config, clock):
        self.config = config
        self.clock = clock
        self.path = config.state_dir / "accounts.json"

    # -- state ------------------------------------------------------------------------------------------------------

    def _read(self) -> dict:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            state = {}
        return {"use": {}, "paused": {}, **state}

    def _change(self, change) -> None:
        with file_lock(self.config.state_dir / "locks" / "accounts"):
            state = self._read()
            change(state)
            with tempfile.NamedTemporaryFile("w", dir=self.path.parent, delete=False, encoding="utf-8") as file:
                json.dump(state, file, indent=1)
            os.replace(file.name, self.path)

    # -- who sits where ---------------------------------------------------------------------------------------------

    def _seat_of(self, name: str) -> Seat:
        if name in self.config.accounts:
            account = self.config.accounts[name]
            return Seat(self.config.providers[account.provider], account)
        if name in self.config.providers:
            return Seat(self.config.providers[name])
        known = ", ".join([*self.config.accounts, *self.config.providers])
        raise TwinrallyError(f"no account or provider {name!r}; known: {known}")

    def line(self, role: Role, state: dict | None = None) -> list[Seat]:
        """The seats of a role in order: the one chosen with `account use`, else the one in the settings, then the fallbacks."""
        if not role.provider:
            return []
        use = (state or self._read())["use"]
        first = use.get(f"role:{role.name}") or use.get(f"provider:{role.provider}") or role.account or role.provider
        try:
            seats = [self._seat_of(first)]
        except TwinrallyError:  # it was removed from the settings since
            seats = [self._seat_of(role.account or role.provider)]
        # A fallback that names a provider means the login that provider is switched to right now.
        return seats + [self._seat_of(use.get(f"provider:{name}", name)) for name in role.fallback]

    def _paused_until(self, seat: Seat, state: dict) -> dt.datetime | None:
        until = parse_time(state["paused"].get(seat.key, {}).get("until"))
        return until if until and until > self.clock() else None

    def _missing(self, seat: Seat) -> str:
        """What keeps this login from being used at all, whatever the clock says. Empty if nothing does."""
        program = seat.provider.command[0]
        if not (shutil.which(program) or (self.config.root / program).is_file()):
            return f"`{program}` is not installed"
        if seat.account and not Path(seat.account.home).expanduser().is_dir():
            return f"it has no login yet (`twinrally account login {seat.key}`)"
        return ""

    def seat(self, role: Role) -> Seat | None:
        """The first login in line that can be used now. Read fresh every time, so a switch counts from the next start on."""
        state = self._read()
        line = self.line(role, state)
        return next((seat for seat in line if not self._paused_until(seat, state) and not self._missing(seat)), None)

    def why(self, role: Role) -> str:
        """Why a role has no login right now, and what helps. Empty if it has one."""
        state = self._read()
        reasons, soonest = [], None
        for seat in self.line(role, state):
            until, missing = self._paused_until(seat, state), self._missing(seat)
            if not until and not missing:
                return ""
            reasons.append(f"{seat}: {missing or state['paused'][seat.key]['why']}")
            if until and not missing:
                soonest = min(soonest or until, until)
        if not reasons:
            return ""
        goes_on = f"Goes on at {iso(soonest)}, or" if soonest else "Goes on when that is put right, or"
        return f"{'; '.join(reasons)}. {goes_on} at once after `twinrally account use NAME`"

    def stands_in(self, role: Role) -> str:
        """Empty while a role runs on its first login. Otherwise who steps in, and why those in front of it are passed over."""
        state = self._read()
        passed: list[str] = []
        for seat in self.line(role, state):
            until = self._paused_until(seat, state)
            reason = self._missing(seat) or (state["paused"][seat.key]["why"] if until else "")
            if not reason:
                return f"{seat} steps in. {'; '.join(passed)}" if passed else ""
            passed.append(f"{seat}: {reason}")
        return ""

    # -- trouble ----------------------------------------------------------------------------------------------------

    def trouble(self, seat: Seat, log: Path, begin: int, item: str = "", role: str = "") -> str:
        """Did this run end because of the login? Then give the login a break and say so. Looks only at the end of the output."""
        with log.open("rb") as file:
            file.seek(max(begin, file.seek(0, os.SEEK_END) - LOOK_AT))
            text = file.read().decode(errors="replace")
        if re.search(seat.provider.limit_pattern, text, re.I):
            why = "its usage limit is reached"
        elif re.search(seat.provider.login_pattern, text, re.I):
            why = f"its login is missing or has expired (`twinrally account login {seat.key}`)"
        else:
            return ""
        state = self._read()
        last = state["paused"].get(seat.key, {})
        if item and last.get("by") == item and state.get("worked", {}).get(f"{seat.key}:{role}", "") > last.get("at", "~"):
            # Since this item last sent the login on a break, the login has worked for the same role. So it is the item
            # that makes the program say these words: an ordinary failure, and no break for everybody else.
            return ""
        at = self.clock()
        until = at + dt.timedelta(minutes=self.config.run.limit_pause_minutes)
        record = {"until": iso(until), "why": why, "by": item, "at": iso(at)}
        self._change(lambda state: state["paused"].update({seat.key: record}))
        return f"{seat}: {why}. The work so far is kept, and the next run goes on from it"

    def blamed(self) -> set[str]:
        """The items that last sent a login on a break. They start behind the others, so that it shows whether the login
        works again before the same item can send it on the next break."""
        return {record.get("by", "") for record in self._read()["paused"].values()} - {""}

    def worked(self, seat: Seat, role: str) -> None:
        """Remember that the login just worked for this role. Kept only where it tells something: after a break."""
        if seat.key in self._read()["paused"]:
            self._change(lambda state: state.setdefault("worked", {}).update({f"{seat.key}:{role}": iso(self.clock())}))

    # -- commands ---------------------------------------------------------------------------------------------------

    def use(self, name: str, role: str = "") -> str:
        seat = self._seat_of(name)
        roles = list(self.config.roles.values())
        if role:
            target = self.config.role(role)
            if not target.provider:
                raise TwinrallyError(f"{role} is a person and has no login to switch")
            key, who = f"role:{role}", role
        else:
            key, who = f"provider:{seat.provider.name}", f"every role that runs on {seat.provider.name}"
            # A maker that only stands in for another one has a login to switch as well.
            makers = {r.provider for r in roles} | {self._seat_of(f).provider.name for r in roles for f in r.fallback}
            if seat.provider.name not in makers:
                raise TwinrallyError(f"no role runs on {seat.provider.name}; name one with --for ROLE")
        if seat.account and not Path(seat.account.home).expanduser().is_dir():
            raise TwinrallyError(f"{name} has no login yet; run `twinrally account login {name}` first")
        own: list[str] = []

        def change(state: dict) -> None:
            state["use"][key] = name
            state["paused"].pop(seat.key, None)
            if not role:
                own.extend(r.name for r in roles if r.provider == seat.provider.name and f"role:{r.name}" in state["use"])

        self._change(change)
        kept = f". {', '.join(own)} keeps its own choice; `twinrally account reset --for ROLE` ends that" if own else ""
        return f"{who}: {seat}, from the next start on. Agents that run now finish with their old login{kept}"

    def reset(self, role: str = "") -> str:
        """Forget what `use` chose, for one role or for all. The logins named in the settings count again."""
        if role:
            self.config.role(role)

        def change(state: dict) -> None:
            if role:
                state["use"].pop(f"role:{role}", None)
            else:
                state["use"].clear()

        self._change(change)
        return f"{role or 'every role'}: the login from twinrally.toml again, from the next start on"

    def resume(self, name: str) -> str:
        seat = self._seat_of(name)
        self._change(lambda state: state["paused"].pop(seat.key, None))
        return f"{seat} is used again"

    def login(self, name: str) -> int:
        """Start the program's own login in the account's folder. You talk to the program; Twinrally does not listen."""
        seat = self._seat_of(name)
        if not seat.provider.login:
            raise TwinrallyError(f"[providers.{seat.provider.name}] has no login command")
        if seat.account:
            Path(seat.account.home).expanduser().mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            code = subprocess.run(seat.provider.login, env=seat.surroundings(), check=False).returncode
        except OSError as error:
            raise TwinrallyError(f"{seat.provider.login[0]} could not start: {error}") from None
        if code == 0:
            self.resume(name)
        return code

    def rows(self) -> list[dict]:
        state = self._read()
        roles = [role for role in self.config.roles.values() if role.provider]
        makers = [name for role in roles for name in (role.provider, *role.fallback) if name in self.config.providers]
        rows = []
        for name in [*self.config.accounts, *dict.fromkeys(makers)]:
            seat = self._seat_of(name)
            until, missing = self._paused_until(seat, state), self._missing(seat)
            used = [r.name for r in roles if (now := self.seat(r)) and now.key == seat.key]
            text = "ready"
            if missing:
                there = not seat.account or Path(seat.account.home).expanduser().is_dir()
                text = missing if there else f"no login yet: twinrally account login {name}"
            if until:
                text = f"on a break until {iso(until)}: {state['paused'][seat.key]['why']}"
            rows.append({"name": name, "provider": seat.provider.name, "used_by": used, "state": text})
        return rows
