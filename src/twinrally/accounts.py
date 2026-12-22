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

    def seat(self, role: Role) -> Seat | None:
        """The first login in line that is not on a break. Read fresh every time, so a switch counts from the next start on."""
        state = self._read()
        return next((seat for seat in self.line(role, state) if not self._paused_until(seat, state)), None)

    def why(self, role: Role) -> str:
        """Why a role has no login right now, and what helps. Empty if it has one."""
        state = self._read()
        seats = self.line(role, state)
        if not seats or any(not self._paused_until(seat, state) for seat in seats):
            return ""
        soonest = min(self._paused_until(seat, state) for seat in seats)
        reasons = "; ".join(f"{seat}: {state['paused'][seat.key]['why']}" for seat in seats)
        return f"{reasons}. Goes on at {iso(soonest)}, or at once after `twinrally account use NAME`"

    # -- trouble ----------------------------------------------------------------------------------------------------

    def trouble(self, seat: Seat, log: Path, begin: int) -> str:
        """Did this run end because of the login? Then give the login a break and say so. Looks only at the end of the output."""
        with log.open("rb") as file:
            file.seek(max(begin, file.seek(0, os.SEEK_END) - LOOK_AT))
            text = file.read().decode(errors="replace")
        if re.search(seat.provider.limit_pattern, text, re.I):
            why = "its usage limit is reached"
        elif re.search(seat.provider.login_pattern, text, re.I):
            why = f"it is not logged in (`twinrally account login {seat.key}`)"
        else:
            return ""
        until = self.clock() + dt.timedelta(minutes=self.config.run.limit_pause_minutes)
        self._change(lambda state: state["paused"].update({seat.key: {"until": iso(until), "why": why}}))
        return f"{seat}: {why}. The work so far is kept, and the next run goes on from it"

    # -- commands ---------------------------------------------------------------------------------------------------

    def use(self, name: str, role: str = "") -> str:
        seat = self._seat_of(name)
        if role:
            target = self.config.role(role)
            if not target.provider:
                raise TwinrallyError(f"{role} is a person and has no login to switch")
            key, who = f"role:{role}", role
        else:
            key, who = f"provider:{seat.provider.name}", f"every role that runs on {seat.provider.name}"
            if not any(r.provider == seat.provider.name for r in self.config.roles.values()):
                raise TwinrallyError(f"no role runs on {seat.provider.name}; name one with --for ROLE")
        if seat.account and not Path(seat.account.home).expanduser().is_dir():
            raise TwinrallyError(f"{name} has no login yet; run `twinrally account login {name}` first")

        def change(state: dict) -> None:
            state["use"][key] = name
            state["paused"].pop(seat.key, None)

        self._change(change)
        return f"{who}: {seat}, from the next start on. Agents that run now finish with their old login"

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
        names = [*self.config.accounts, *dict.fromkeys(r.provider for r in self.config.roles.values() if r.provider)]
        rows = []
        for name in names:
            seat = self._seat_of(name)
            until = self._paused_until(seat, state)
            there = not seat.account or Path(seat.account.home).expanduser().is_dir()
            used = [r.name for r in self.config.roles.values() if (now := self.seat(r)) and now.key == seat.key]
            text = "ready" if there else f"no login yet: twinrally account login {name}"
            if until:
                text = f"on a break until {iso(until)}: {state['paused'][seat.key]['why']}"
            rows.append({"name": name, "provider": seat.provider.name, "used_by": used, "state": text})
        return rows
