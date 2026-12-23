"""What a list of notes means: promises, dated proof reads, the current state, and the short view a reader gets.

A marker is a line start like `[twinrally:promise id=p1 due=2030-01-01T09:00:00Z] text`. Notes are the only record, so nothing
here needs its own table and nothing is lost on a restart. Markers are written by Twinrally only: `Ledger.note` refuses them.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

from .model import Note, iso, parse_time

MARKER = re.compile(r"^\s*\[twinrally:([a-z-]+)((?: [a-z_]+=[^\s\]]*)*)\]\s*", re.I)
STATE = re.compile(r"^\s*STATE:", re.I)
DECISION = re.compile(r"^\s*(?:DECISION|ACCEPTANCE)\b", re.I | re.M)


def mark(kind: str, text: str = "", **fields: str) -> str:
    values = "".join(f" {name}={value}" for name, value in fields.items() if value)
    return f"[twinrally:{kind}{values}] {text}".rstrip()


def read_marker(text: str) -> tuple[str, dict[str, str], str] | None:
    match = MARKER.match(text)
    if not match:
        return None
    fields = dict(part.split("=", 1) for part in match.group(2).split())
    return match.group(1).lower(), fields, text[match.end() :].strip()


@dataclass
class Promise:
    id: str
    due: dt.datetime
    text: str
    author: str
    done: bool = False


def promises(notes: list[Note], trusted: set[str]) -> list[Promise]:
    """All promises of an item. Only the author, or an actor in `trusted` (holder, owner role), can mark one done."""
    found: dict[str, Promise] = {}
    for note in notes:
        parsed = read_marker(note.text)
        if not parsed:
            continue
        kind, fields, text = parsed
        if kind == "promise" and fields.get("id") and fields["id"] not in found:
            try:
                due = parse_time(fields.get("due"))
            except ValueError:
                due = None
            if due:
                found[fields["id"]] = Promise(fields["id"], due, text, note.author)
        elif kind == "promise-done" and fields.get("id") in found:
            promise = found[fields["id"]]
            if note.author == promise.author or note.author in trusted:
                promise.done = True
    return list(found.values())


@dataclass
class Proof:
    due: dt.datetime
    check: str
    text: str
    author: str


# What an agent run leaves behind. The newest of these says where the item stands.
RUN_KINDS = {"started", "run-failed", "run-error", "stopped", "paused", "asked", "ready-to-inspect", "ready-to-land", "landed"}


def run_state(notes: list[Note], writers: set[str]) -> tuple[str, dict[str, str]]:
    """Kind and fields of the newest run marker written by one of `writers`."""
    for note in reversed(notes):
        parsed = read_marker(note.text) if note.author in writers else None
        if parsed and parsed[0] in RUN_KINDS:
            return parsed[0], parsed[1]
    return "", {}


def open_proof(notes: list[Note]) -> Proof | None:
    """The dated read an `awaiting_proof` item waits for: the newest await marker, unless something ended that wait."""
    for note in reversed(notes):
        parsed = read_marker(note.text)
        if parsed and parsed[0] in RUN_KINDS | {"proof-failed", "released", "lapsed", "reopened"}:
            return None
        if parsed and parsed[0] == "await":
            _, fields, text = parsed
            try:
                due = parse_time(fields.get("read"))
            except ValueError:
                continue
            if due:
                return Proof(due, fields.get("check", ""), text, note.author)
    return None


def attempts(notes: list[Note], kind: str = "run-failed") -> int:
    """Failed agent runs (or questions asked) since a person last reset the count."""
    count = 0
    for note in notes:
        parsed = read_marker(note.text)
        if parsed and parsed[0] == kind:
            count += 1
        elif parsed and parsed[0] == "retry":
            count = 0
    return count


def last_progress(notes: list[Note], holder: str) -> dt.datetime | None:
    """The newest note the holder wrote. Notes written by Twinrally under the holder's name do not count as progress."""
    return next((note.at for note in reversed(notes) if note.author == holder and not read_marker(note.text)), None)


@dataclass
class View:
    shown: list[Note]
    hidden: int
    hidden_machine: int


def short_view(notes: list[Note], last: int = 10) -> View:
    """The notes a reader needs on a long item.

    The newest `STATE:` note and everything after it, or the last `last` notes when there is none; older decisions; the
    answers to questions; and the last machine notes that say why something did not count. A state note never hides a later
    note, so an outdated state cannot win over newer facts.
    """
    people = [note for note in notes if not read_marker(note.text)]
    machine = [note for note in notes if read_marker(note.text)]
    start = max((index for index, note in enumerate(people) if STATE.match(note.text)), default=None)
    keep = people[start:] if start is not None else people[-last:]
    chosen = {note.id for note in keep}
    chosen |= {note.id for note in people if DECISION.search(note.text)}
    # Answers stay: whoever cannot see one asks again. So do the last reasons why an attempt did not count.
    chosen |= {note.id for note in machine if read_marker(note.text)[0] == "answered"}
    telling = [
        note for note in machine if read_marker(note.text)[0] not in ("started", "freed", "long-pause", "answered", "asked")
    ]
    chosen |= {note.id for note in telling[-3:]}
    # Why the last attempt did not count stays in sight, however many breaks came after it.
    chosen |= {note.id for note in [n for n in machine if read_marker(n.text)[0] == "run-failed"][-1:]}
    shown = [note for note in notes if note.id in chosen]
    return View(shown, len(notes) - len(shown), sum(note.id not in chosen for note in machine))


def format_note(note: Note) -> str:
    return f"--- {note.author} {iso(note.at)}\n{note.text.rstrip()}"
