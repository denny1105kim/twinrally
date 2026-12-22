"""Tells each role what changed, without interrupting it for every line.

`plan` turns a snapshot of the ledger into messages and is a pure function: same input, same lines. `Inbox` keeps the state file
and hands lines to a delivery adapter. A line leaves the queue only after the adapter took it, so nothing is lost when a
session is busy or the process stops. The other side of that promise: after a crash a line can arrive twice.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
from dataclasses import dataclass

from . import notes as N
from .config import Config
from .deliver import NotDelivered, deliver
from .ledger import Ledger, file_lock
from .model import AWAITING, CLOSED, LIVE, Item, Note, iso, parse_time

TOLD_MACHINE_KINDS = {
    "lapsed",
    "proof-failed",
    "folded",
    "reopened",
    "run-failed",
    "blocked",
    "answered",
    "recovered",
    "escalated",
    "ready-to-inspect",
    "paused",
}
KEEP_DELIVERED = dt.timedelta(days=30)
MAX_WAITING = 200


@dataclass
class Line:
    role: str
    key: str
    kind: str
    text: str


def _roles_of(item: Item, config: Config) -> set[str]:
    """The roles an item concerns: its owner, its holder and whoever asked for it."""
    names = {item.owner, config.role_of_actor(item.assignee), config.role_of_actor(item.creator)}
    return {name for name in names if name in config.roles}


def plan(items: list[Item], notes: dict[str, list[Note]], known: dict, config: Config, at: dt.datetime) -> list[Line]:
    """`notes` holds the notes of items that changed or carry a date; `known` is {item id: number of notes already told}."""
    lines: list[Line] = []
    lead = dt.timedelta(minutes=config.notify.promise_lead_minutes)
    since = parse_time(known.get("since")) or at
    counts: dict = known.get("counts", {})
    for item in items:
        roles = _roles_of(item, config)
        title = f"{item.id} (P{item.priority}) {item.title[:80]}"
        if item.status == CLOSED:
            asker = config.role_of_actor(item.creator)
            fresh = item.id in counts or (item.closed_at and item.closed_at >= since)  # counted: it was open last time
            if asker and asker != item.owner and item.closed_at and fresh:
                reason = " ".join(item.close_reason.split())[:160]
                stamp = iso(item.closed_at)
                lines.append(Line(asker, f"closed:{item.id}:{stamp}", "closed", f"closed: {title} - {reason}"))
            continue
        creator = config.role_of_actor(item.creator)
        if item.id not in counts and item.owner in config.roles and creator != item.owner:
            kind = "new-urgent" if item.priority <= 1 else "new"
            asked = f" from {creator}" if creator else ""
            lines.append(Line(item.owner, f"new:{item.id}", kind, f"new item{asked}: {title}"))
        own = notes.get(item.id, [])
        for note in own[counts.get(item.id, 0) :]:
            marker = N.read_marker(note.text)
            if marker and marker[0] not in TOLD_MACHINE_KINDS:
                continue
            author = config.role_of_actor(note.author)
            kind = "note-urgent" if item.priority == 0 else "note"
            body = " ".join((marker[2] if marker else note.text).split())[:160]
            label = marker[0] if marker else f"note by {author or note.author}"
            # A note Twinrally wrote under a role's name is news for that role too.
            told = roles if marker else roles - {author}
            if label == "escalated":
                told, kind = {marker[1].get("role", "")} & set(config.roles), "note-urgent"
            elif label == "ready-to-inspect":
                told = {config.roles[item.owner].inspector} & set(config.roles) if item.owner in config.roles else set()
                body = f'twinrally inspect {item.id} approve|reject "..." - commit {marker[1].get("commit", "")[:12]}. {body}'
            for role in sorted(told):
                lines.append(Line(role, f"note:{item.id}:{note.id}", kind, f"{label} on {title}: {body}"))
        trusted = {config.roles[r].actor for r in (item.owner, config.role_of_actor(item.assignee)) if r in config.roles}
        for promise in N.promises(own, trusted):
            role = config.role_of_actor(promise.author)
            if promise.done or not role:
                continue
            if at >= promise.due:
                hours = int((at - promise.due).total_seconds() // 7200)
                text = f"promise {promise.id} on {title} is PAST DUE since {iso(promise.due)}: {promise.text}"
                lines.append(Line(role, f"missed:{item.id}:{promise.id}:{hours}", "promise-missed", text))
            elif at >= promise.due - lead:
                text = f"promise {promise.id} on {title} is due at {iso(promise.due)}: {promise.text}"
                lines.append(Line(role, f"due:{item.id}:{promise.id}", "promise-due", text))
        if item.status == AWAITING:
            proof = N.open_proof(own)
            role = config.role_of_actor(item.assignee) or item.owner
            if proof and not proof.check and at >= proof.due and role in config.roles:
                text = f"proof read is due on {title}: {proof.text}. Close it with what you read, or say what failed"
                lines.append(Line(role, f"proof:{item.id}:{iso(proof.due)}", "proof-due", text))
    return lines


class Inbox:
    def __init__(self, ledger: Ledger):
        self.ledger = ledger
        self.config = ledger.config
        self.path = self.config.state_dir / "inbox.json"

    def _lock(self):
        return file_lock(self.config.state_dir / "locks" / "inbox")

    def _read(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _write(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=self.path.parent, delete=False, encoding="utf-8") as file:
            json.dump(state, file, indent=1)
            file.flush()
            os.fsync(file.fileno())
        os.replace(file.name, self.path)

    def _collect(self, state: dict) -> None:
        at = self.ledger.clock()
        items = self.ledger.store.list(closed=True)
        live = [item for item in items if item.status in LIVE]
        first = "counts" not in state
        if first:
            # Start from today: the past of a grown ledger is not news. Say once what waits.
            state.update(since=iso(at), counts={i.id: i.note_count for i in live}, dated=[], delivered={}, pending={}, sent={})
            for role in self.config.roles:
                ready = len(self.ledger.ready(role))
                if ready:
                    state["pending"].setdefault(role, {})["hello"] = {
                        "kind": "new",
                        "text": f"{ready} items are ready for {role}: twinrally ready --role {role}",
                        "at": iso(at),
                    }
        counts, dated = state["counts"], set(state["dated"])
        wanted = [i for i in live if i.id not in counts or i.note_count != counts[i.id] or i.id in dated or first]
        notes = {item.id: self.ledger.store.notes(item.id) for item in wanted if item.note_count or item.id in dated}
        for line in plan(items, notes, state, self.config, at):
            if line.key in state["delivered"].get(line.role, {}):
                continue
            queue = state["pending"].setdefault(line.role, {})
            queue.setdefault(line.key, {"kind": line.kind, "text": line.text, "at": iso(at)})
        for item in wanted:
            own = notes.get(item.id, [])
            counts[item.id] = len(own)
            has_date = any(not p.done for p in N.promises(own, set())) or bool(N.open_proof(own))
            (dated.add if has_date else dated.discard)(item.id)
        alive = {item.id for item in live}
        state["counts"] = {key: value for key, value in counts.items() if key in alive}
        state["dated"] = sorted(dated & alive)
        state["since"] = iso(at)
        horizon = at - KEEP_DELIVERED
        for role, queue in state["pending"].items():
            # A role that never asks must not grow the file for ever. The ledger still has everything.
            keep = [(k, v) for k, v in queue.items() if parse_time(v["at"]) >= horizon][-MAX_WAITING:]
            state["pending"][role] = dict(keep)
        for role, keys in state["delivered"].items():
            state["delivered"][role] = {k: v for k, v in keys.items() if parse_time(v) >= horizon}

    def _done(self, state: dict, role: str, keys: list[str]) -> None:
        stamp = iso(self.ledger.clock())
        for key in keys:
            state["pending"][role].pop(key, None)
            state["delivered"].setdefault(role, {})[key] = stamp
        state["sent"][role] = stamp

    def pull(self, role: str) -> list[str]:
        """The role asks: everything that waits for it, once."""
        self.config.role(role)
        with self._lock():
            state = self._read()
            self._collect(state)
            queue = state["pending"].get(role, {})
            texts = [entry["text"] for entry in queue.values()]
            if queue:
                self._done(state, role, list(queue))
            self._write(state)
        return texts

    def push(self) -> list[str]:
        """Send what is due. Urgent lines go at once and take the waiting ones along; the rest respects the cooldown."""
        report: list[str] = []
        with self._lock():
            state = self._read()
            self._collect(state)
            self._write(state)
            cooldown = dt.timedelta(minutes=self.config.notify.cooldown_minutes)
            for name, role in self.config.roles.items():
                queue = state["pending"].get(name, {})
                if not queue or role.notify == "none":
                    continue
                urgent = any(entry["kind"] in self.config.notify.urgent for entry in queue.values())
                last = parse_time(state["sent"].get(name))
                if not urgent and last and self.ledger.clock() - last < cooldown:
                    report.append(f"{name}: {len(queue)} lines wait for the cooldown")
                    continue
                ordered = sorted(queue.items(), key=lambda kv: kv[1]["kind"] not in self.config.notify.urgent)
                try:
                    deliver(role, [entry["text"] for _, entry in ordered], self.config.root)
                except NotDelivered as error:
                    report.append(f"{name}: not delivered, kept: {error}")
                    continue
                report.append(f"{name}: {len(ordered)} lines sent")
                self._done(state, name, [key for key, _ in ordered])
                self._write(state)
        return report
