"""The inspector's rounds: checks on a schedule that turn into items for the role that can fix them.

Two lessons are built in. A check that is red once is often noise, so an item needs a streak. And a check that is green again
does not prove that the work is over: an item somebody holds is told about it, but only its holder closes it, with the cause.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import tempfile

from . import notes as N
from .config import Watch
from .ledger import Ledger, cause_head, file_lock, run_check
from .model import CLOSED, OPEN, Item, TwinrallyError, iso, parse_time


class Watches:
    def __init__(self, ledger: Ledger):
        self.ledger = ledger
        self.config = ledger.config
        self.path = self.config.state_dir / "watches.json"

    def _read(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _write(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=self.path.parent, delete=False, encoding="utf-8") as file:
            json.dump(state, file, indent=1)
        os.replace(file.name, self.path)

    def look(self, *, all_now: bool = False) -> list[str]:
        """Run every watch that is due."""
        report = []
        with file_lock(self.config.state_dir / "locks" / "watch", wait_s=0):
            state = self._read()
            for watch in self.config.watches.values():
                mine = state.setdefault(watch.name, {"red": 0, "green": 0})
                last = parse_time(mine.get("at"))
                if not all_now and last and self.ledger.clock() - last < dt.timedelta(minutes=watch.every_minutes):
                    continue
                try:
                    report.append(self._one(watch, mine))
                except TwinrallyError as error:
                    report.append(f"{watch.name}: {error}")
                self._write(state)
        return report

    def _item(self, watch: Watch) -> Item | None:
        key = f"watch:{watch.name}"
        return next((item for item in self.ledger.store.list() if item.key == key and item.status != CLOSED), None)

    def _one(self, watch: Watch, mine: dict) -> str:
        result = run_check(self.config.checks[watch.check], self.config.root)
        mine["at"] = iso(self.ledger.clock())
        if result.ok:
            mine.update(red=0, green=mine["green"] + 1)
            return f"{watch.name}: green ({mine['green']} in a row){self._recovered(watch, mine)}"
        mine.update(green=0, red=mine["red"] + 1)
        if mine["red"] < watch.red_after:
            return f"{watch.name}: red, once more before anyone is told"
        cause = cause_head(result.tail)
        live = self._item(watch)
        if live and mine.get("cause") == cause:
            return f"{watch.name}: red, {live.id} is on it"
        item, action = self.ledger.create(
            f"{watch.name} is red",
            watch.inspector,
            owner=watch.owner,
            priority=watch.priority,
            check=watch.check,
            key=f"watch:{watch.name}",
            cause=result.tail,
            description=f"{result.line()}\n\n{result.tail}\n\nFind the cause and fix it. Making the check quiet is not a fix.",
        )
        mine.update(cause=cause, told_green="")
        return f"{watch.name}: red, {item.id} {action} for {watch.owner}"

    def _recovered(self, watch: Watch, mine: dict) -> str:
        if mine["green"] < watch.green_after:
            return ""
        item = self._item(watch)
        if not item or mine.get("told_green") == item.id:
            return ""
        actor = self.ledger.actor(watch.inspector)
        text = f"{watch.check} passed {mine['green']} times in a row"
        if item.status == OPEN and not item.assignee:
            self.ledger._machine_note(item, "recovered", text, actor)
            self.ledger.store.close(item.id, f"recovered without a fix: {text}", actor)
            mine["cause"] = ""
            return f"; {item.id} closed, nobody had started"
        mine["told_green"] = item.id
        text += ". Close it with the cause, or say why it is not over"
        self.ledger._machine_note(item, "recovered", text, actor)
        return f"; {item.id} is told, its holder decides"


__all__ = ["N", "Watches"]
