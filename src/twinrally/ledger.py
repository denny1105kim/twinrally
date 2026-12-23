"""The work ledger: every action on an item, with its rules. The command line, the runner and the lander all go through here."""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import hashlib
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import notes as N
from .config import Check, Config
from .model import AWAITING, BLOCKED, CLOSED, IN_PROGRESS, LIVE, OPEN, Conflict, Item, Refused, TwinrallyError, iso, now
from .rules import Rules
from .store import Store


@contextlib.contextmanager
def file_lock(path: Path, wait_s: float = 60):
    """One holder at a time on this machine. The lock ends with the process, so a crash never leaves it behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Conflict(f"{path.name} is busy: another twinrally process holds it") from None
                time.sleep(0.1)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


@dataclass
class CheckResult:
    name: str
    ok: bool
    seconds: float
    tail: str

    def line(self) -> str:
        return f"check {self.name} {'passed' if self.ok else 'FAILED'} in {self.seconds:.1f} s"


def end_group(process: subprocess.Popen) -> None:
    """End a program and everything it started: test runs and dev servers would outlive it."""
    for sign in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sign)
        except (ProcessLookupError, PermissionError):
            break
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=5)
    process.wait()


def run_check(check: Check, folder: Path, stop: threading.Event | None = None) -> CheckResult:
    """Run a check in its own process group. The output goes through a file, so a chatty check cannot block or fill memory."""
    started = time.monotonic()
    ok, why = False, ""
    with tempfile.TemporaryFile() as output:
        try:
            process = subprocess.Popen(
                check.command,
                cwd=folder,
                stdout=output,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as error:
            return CheckResult(check.name, False, 0.0, f"could not start: {error}")
        try:
            while process.poll() is None:
                if stop and stop.is_set():
                    why = "stopped by the operator"
                elif time.monotonic() - started > check.timeout:
                    why = f"no result after {check.timeout} s"
                if why:
                    break
                time.sleep(0.05)
            ok = not why and process.returncode == 0
        finally:
            end_group(process)
        output.seek(max(0, output.seek(0, os.SEEK_END) - 20_000))
        text = output.read().decode(errors="replace")
    tail = "\n".join([*text.strip().splitlines()[-20:], *([why] if why else [])])[-3000:]
    return CheckResult(check.name, ok, time.monotonic() - started, tail)


def cause_head(text: str) -> str:
    """A failure text without the parts that differ each time (numbers, ids, paths' digits), for comparing causes."""
    plain = re.sub(r"0x[0-9a-f]+|\b[0-9a-f]{8,}\b|\d+", "#", text.lower())
    return " ".join(plain.split())[:80]


class Ledger:
    def __init__(self, config: Config, store: Store, clock=now):
        self.config = config
        self.store = store
        self.clock = clock
        self.rules = Rules(config)

    # -- helpers ----------------------------------------------------------------------------------------------------

    def actor(self, role: str) -> str:
        return self.config.role(role).actor

    def live(self) -> list[Item]:
        return [item for item in self.store.list() if item.status in LIVE]

    def trusted(self, item: Item) -> set[str]:
        """Who may mark a promise of this item done, besides the one who gave it."""
        actors = {item.assignee} if item.assignee else set()
        if item.owner in self.config.roles:
            actors.add(self.actor(item.owner))
        return actors

    def _machine_note(self, item: Item, kind: str, text: str, actor: str, **fields: str) -> None:
        self.store.add_note(item.id, N.mark(kind, text, **fields), actor)

    def _writer(self, item: Item, role: str) -> str:
        """The actor a status change runs under: the holder if there is one, because stores refuse others."""
        return item.assignee or self.actor(role)

    # -- create -----------------------------------------------------------------------------------------------------

    def create(
        self,
        title: str,
        role: str,
        *,
        owner: str = "",
        description: str = "",
        priority: int = 2,
        labels: list[str] | None = None,
        check: str = "",
        key: str = "",
        cause: str = "",
        touches: list[str] | None = None,
    ) -> tuple[Item, str]:
        """Returns the item and what happened: `created`, `folded` into a live item or `reopened`."""
        title = " ".join(title.split())
        if not title:
            raise TwinrallyError("an item needs a title")
        if not 0 <= priority <= 4:
            raise TwinrallyError("priority is 0 (highest) to 4")
        if owner:
            self.config.role(owner)
        if check and check not in self.config.checks:
            raise TwinrallyError(
                f"no check {check!r} in twinrally.toml; known: {', '.join(sorted(self.config.checks)) or 'none'}"
            )
        self.rules.custom("create", None, role, title=title, owner=owner, priority=priority, labels=labels or [])
        actor = self.actor(role)
        if not key:
            return self._create(title, actor, owner, description, priority, labels, check, key, cause, touches), "created"
        name = hashlib.sha256(key.encode()).hexdigest()[:16]
        with file_lock(self.config.state_dir / "locks" / f"key-{name}"):
            found = self._same_incident(key, cause)
            if found:
                item, action = found
                body = f"{title}\n{description}".strip()
                if action == "reopened":
                    self.store.reopen(item.id, f"came back: {title}", actor)
                self._machine_note(item, action, body, actor, key=name)
                return self.store.get(item.id), action
            return self._create(title, actor, owner, description, priority, labels, check, key, cause, touches), "created"

    def _create(self, title, actor, owner, description, priority, labels, check, key, cause, touches) -> Item:
        meta = {
            "twinrally_check": check,
            "twinrally_key": key,
            "twinrally_cause": cause_head(cause) if cause else "",
            "twinrally_touches": ",".join(touches or []),
        }
        all_labels = list(dict.fromkeys([*(labels or []), *([f"owner:{owner}"] if owner else [])]))
        return self.store.create(title, description, priority, all_labels, {k: v for k, v in meta.items() if v}, actor)

    def _same_incident(self, key: str, cause: str) -> tuple[Item, str] | None:
        fold, back = self.config.rule("one_incident"), self.config.rule("return_to_item")
        if not fold and not back:
            return None
        same = [item for item in self.store.list(closed=True) if item.key == key]
        live = [item for item in same if item.status != CLOSED]
        if live and fold:
            return min(live, key=lambda item: item.created_at), "folded"
        if live or not back:
            return None
        window = self.clock() - dt.timedelta(days=back["days"])
        recent = [item for item in same if item.closed_at and item.closed_at >= window]
        if cause:
            head = cause_head(cause)
            recent = [item for item in recent if (item.meta.get("twinrally_cause") or head) == head]
        return (max(recent, key=lambda item: item.closed_at), "reopened") if recent else None

    # -- hold and release -------------------------------------------------------------------------------------------

    def ready(self, role: str) -> list[Item]:
        items = [item for item in self.live() if item.status == OPEN and not item.assignee and item.owner in ("", role)]
        return sorted(items, key=lambda item: (item.priority, item.created_at))

    def claim(self, item_id: str, role: str) -> Item:
        item = self.store.get(item_id)
        with file_lock(self.config.state_dir / "locks" / f"claim-{role}"):
            self.rules.before_claim(item, role, self.live())
            self.rules.custom("claim", item, role)
            return self.store.claim(item_id, self.actor(role))

    def release(self, item_id: str, role: str, reason: str) -> Item:
        item = self.store.get(item_id)
        if item.assignee != self.actor(role):
            raise Conflict(f"{item_id} is held by {item.assignee or 'nobody'}, not by {role}")
        self._machine_note(item, "released", reason, item.assignee)
        return self.store.release(item_id, item.assignee)

    # -- notes and promises -----------------------------------------------------------------------------------------

    def note(self, item_id: str, role: str, text: str) -> None:
        item = self.store.get(item_id)
        if not text.strip():
            raise TwinrallyError("an empty note says nothing")
        if N.read_marker(text):
            raise TwinrallyError("a note cannot start with a [twinrally:...] marker; use the command that writes it")
        if item.status == CLOSED and self.config.rule("note_on_closed"):
            self.rules.refuse(
                "note_on_closed",
                "note",
                role,
                f"{item_id} is closed and nobody would be told. Reopen it if the same problem is back, or create a new item",
            )
        self.rules.custom("note", item, role, text=text)
        self.store.add_note(item_id, text.strip(), self.actor(role))

    def promise(self, item_id: str, role: str, due: dt.datetime, text: str) -> str:
        item = self.store.get(item_id)
        if due <= self.clock():
            raise TwinrallyError(f"{iso(due)} has passed; a promise needs a time ahead")
        with file_lock(self.config.state_dir / "locks" / f"item-{item_id}"):
            existing = N.promises(self.store.notes(item_id), self.trusted(item))
            promise_id = f"p{len(existing) + 1}"
            self._machine_note(item, "promise", " ".join(text.split()), self.actor(role), id=promise_id, due=iso(due))
        return promise_id

    def keep_promise(self, item_id: str, role: str, promise_id: str, text: str) -> None:
        item = self.store.get(item_id)
        found = next((p for p in N.promises(self.store.notes(item_id), self.trusted(item)) if p.id == promise_id), None)
        if not found:
            raise TwinrallyError(f"{item_id} has no promise {promise_id}")
        actor = self.actor(role)
        if actor != found.author and actor not in self.trusted(item):
            self.rules.refuse(
                "owner_only", "promise", role, f"{promise_id} was given by {found.author}; {role} cannot mark it done"
            )
        self._machine_note(item, "promise-done", text, actor, id=promise_id)

    # -- prove, close, reopen ---------------------------------------------------------------------------------------

    def check_for(self, item: Item) -> Check | None:
        if not item.check:
            return None
        if item.check not in self.config.checks:
            raise TwinrallyError(f"{item.id} names check {item.check!r}, which is not in twinrally.toml")
        return self.config.checks[item.check]

    def close(self, item_id: str, role: str, reason: str, folder: Path | None = None) -> Item:
        """Close with proof. If the item names a check, it runs now, here; a claim that it passed is not enough."""
        item = self.store.get(item_id)
        if item.status == CLOSED:
            raise Conflict(f"{item_id} is already closed")
        self.rules.owner_only("close", item, role)
        if item.status == AWAITING and self.finished_commit(item, "ready-to-land"):
            raise Conflict(f"{item_id} has finished work that is not merged yet; `twinrally land` merges and closes it")
        if item.status == AWAITING and self.finished_commit(item, "ready-to-inspect"):
            raise Conflict(
                f"{item_id} has finished work that waits for its inspector; `twinrally inspect {item_id} approve` or "
                "`reject` decides"
            )
        if item.asked_for:
            # The reason is the answer, and an answer may be one word. The rule about proof is for work.
            if not reason.strip():
                raise TwinrallyError("the reason a question is closed with is its answer; it cannot be empty")
        else:
            self.rules.closing_text(item, role, reason)
        self.rules.custom("close", item, role, reason=reason)
        check = self.check_for(item)
        if check and self.config.rule("proof_on_close"):
            result = run_check(check, folder or self.config.root)
            if not result.ok:
                self._machine_note(item, "check-failed", f"{result.line()}\n{result.tail}", self.actor(role))
                self.rules.refuse("proof_on_close", "close", role, f"{result.line()}\n{result.tail}")
            reason = f"{reason.strip()} [{result.line()}]"
        closed = self.store.close(item_id, reason, self._writer(item, role))
        if closed.asked_for:
            self._answered(closed.asked_for)
        return closed

    # -- the inspector --------------------------------------------------------------------------------------------

    def finished_commit(self, item: Item, kind: str) -> str:
        """The commit of the newest agent run, if that run ended in `kind`. Only notes of the holder and the owner count."""
        state, fields = N.run_state(self.store.notes(item.id), self.trusted(item))
        return fields.get("commit", "") if state == kind else ""

    def inspect(self, item_id: str, role: str, approve: bool, reasons: str) -> Item:
        """A person in the inspector's role decides about finished work."""
        item = self.store.get(item_id)
        owner = self.config.role(item.owner) if item.owner in self.config.roles else None
        if not owner or owner.inspector != role:
            who = owner.inspector if owner and owner.inspector else "nobody"
            self.rules.refuse("owner_only", "inspect", role, f"the work of {item.owner or 'nobody'} is inspected by {who}")
        commit = self.finished_commit(item, "ready-to-inspect")
        if item.status != AWAITING or not commit:
            raise Conflict(f"{item_id} has no finished work that waits for an inspection")
        if len(reasons.strip()) < 10:
            raise TwinrallyError("say what you looked at; the next reader has only your words")
        writer = item.assignee or owner.actor
        self.store.add_note(item_id, reasons.strip(), self.actor(role))
        if approve:
            self._machine_note(item, "ready-to-land", f"approved by {role}", writer, commit=commit)
            return self.store.get(item_id)
        self._machine_note(item, "run-failed", f"{role} rejected it: {reasons.strip()}", writer)
        if item.assignee:
            return self.store.release(item_id, item.assignee)
        return self.store.set_status(item_id, OPEN, writer)

    # -- one role asks another ------------------------------------------------------------------------------------

    def ask(self, item_id: str, role: str, to: str, question: str, mid_run: bool = False) -> Item:
        """Park an item behind a question to another role. The answer brings it back by itself.

        `mid_run`: an agent asks in the middle of its work, so the next run goes on from the files it has written.
        """
        item = self.store.get(item_id)
        self.rules.owner_only("ask", item, role)
        if item.status not in (OPEN, IN_PROGRESS):
            raise Conflict(f"{item_id} is {item.status}")
        if to == role:
            raise TwinrallyError("asking yourself is thinking; no item needed")
        question = question.strip()
        if len(question) < 10:
            raise TwinrallyError("ask a question the other role can answer without looking over your shoulder")
        actor = self.actor(role)
        self.actor(to)
        self.rules.custom("ask", item, role, to=to, question=question)
        title = f"Question from {role}: {' '.join(question.split())}"[:120]
        body = f"{question}\n\nAbout {item.id}: {item.title}\n\nThe reason you close this item with is the answer."
        meta = {"twinrally_asked_for": item.id}
        asked = self.store.create(title, body, item.priority, ["question", f"owner:{to}"], meta, actor)
        go_on = "1" if mid_run else ""
        self._machine_note(item, "asked", question, self._writer(item, role), id=asked.id, role=to, resume=go_on)
        if item.assignee:
            self.store.release(item.id, item.assignee)
        self.store.set_status(item.id, BLOCKED, actor)
        return asked

    def _answered(self, item_id: str) -> bool:
        """Put the answers into the waiting item and free it once every question is closed. Safe to repeat."""
        with file_lock(self.config.state_dir / "locks" / f"answers-{item_id}"):  # two questions may close at once
            return self._hand_over(item_id)

    def _hand_over(self, item_id: str) -> bool:
        item = self.store.get(item_id)
        if item.status != BLOCKED:
            return False
        notes = [(note, N.read_marker(note.text)) for note in self.store.notes(item_id)]
        told = {marker[1].get("id") for _, marker in notes if marker and marker[0] == "answered"}
        waiting = False
        for _, marker in notes:
            if not marker or marker[0] != "asked" or marker[1].get("id") in told:
                continue
            question = self.store.get(marker[1]["id"])
            if question.status != CLOSED:
                waiting = True
                continue
            role = question.owner or self.config.role_of_actor(question.assignee)
            writer = self.config.roles[role].actor if role in self.config.roles else question.creator
            self._machine_note(item, "answered", question.close_reason, writer, id=question.id, role=role)
        if not waiting:
            self.store.set_status(item_id, OPEN, item.creator)
            self._machine_note(item, "freed", "", item.creator)
        return not waiting

    def reopen(self, item_id: str, role: str, reason: str) -> Item:
        """The checks come before the write: a reopen without its reason would be a riddle for the next reader."""
        item = self.store.get(item_id)
        if item.status != CLOSED:
            raise Conflict(f"{item_id} is not closed ({item.status})")
        if len(reason.strip()) < 8:
            raise TwinrallyError("say what came back; a different cause is a new item")
        self.rules.custom("reopen", item, role, reason=reason)
        actor = self.actor(role)
        reopened = self.store.reopen(item_id, reason, actor)
        self._machine_note(item, "reopened", reason, actor)
        return reopened

    def await_proof(self, item_id: str, role: str, read: dt.datetime, text: str, check: str = "") -> Item:
        """The work is done, only a dated read is left. The item leaves the pile, but it cannot be forgotten."""
        item = self.store.get(item_id)
        self.rules.owner_only("await", item, role)
        if item.status not in (OPEN, IN_PROGRESS, AWAITING):
            raise Conflict(f"{item_id} is {item.status}")
        if item.status == AWAITING and (
            self.finished_commit(item, "ready-to-land") or self.finished_commit(item, "ready-to-inspect")
        ):
            # Or a dated read would close work that nobody inspected and nothing merged.
            raise Conflict(f"{item_id} has finished work that waits to be inspected or merged; that comes first")
        if read <= self.clock():
            raise TwinrallyError(f"{iso(read)} has passed; read the result now and close the item")
        if check and check not in self.config.checks:
            raise TwinrallyError(f"no check {check!r} in twinrally.toml")
        self.rules.custom("await", item, role, text=text)
        writer = self._writer(item, role)
        # The note first: a status without its read time would wait for ever, a note without its status only repeats itself.
        self._machine_note(item, "await", " ".join(text.split()), writer, read=iso(read), check=check)
        return self.store.set_status(item_id, AWAITING, writer)

    # -- what the clock does ----------------------------------------------------------------------------------------

    def tick(self) -> list[str]:
        """Release claims without progress and judge due proof reads. Safe to run every minute, from cron or a loop."""
        done: list[str] = []
        with file_lock(self.config.state_dir / "locks" / "tick", wait_s=0):
            for item in self.live():
                try:
                    if item.status == IN_PROGRESS:
                        done += self._lapse(item)
                    elif item.status == AWAITING:
                        done += self._judge(item)
                    elif item.status == BLOCKED and self._has_questions(item) and self._answered(item.id):
                        done.append(f"{item.id}: all questions are answered, free again")
                except TwinrallyError as error:
                    done.append(f"{item.id}: {error}")  # one bad item must not stop the others
        return done

    def _has_questions(self, item: Item) -> bool:
        """A question since the item was last freed. Any other block was set by a person, who alone knows when it ends."""
        kinds = [marker[0] for note in self.store.notes(item.id) if (marker := N.read_marker(note.text))]
        return "asked" in kinds and "freed" not in kinds[len(kinds) - kinds[::-1].index("asked") :]

    def _lapse(self, item: Item) -> list[str]:
        rule = self.config.rule("no_progress")
        if not rule or not item.assignee or not self.config.role_of_actor(item.assignee):
            return []
        notes = self.store.notes(item.id)
        marks = [at for at in (item.started_at, N.last_progress(notes, item.assignee)) if at]
        if not marks:
            return []
        promised = [p.due for p in N.promises(notes, self.trusted(item)) if not p.done and p.due > self.clock()]
        if promised:
            return []
        quiet = self.clock() - max(marks)
        if quiet < dt.timedelta(hours=rule["hours"]):
            self.store.heartbeat(item.id, item.assignee)
            return []
        hours = int(quiet.total_seconds() // 3600)
        self._machine_note(item, "lapsed", f"no progress note for {hours} h; the item is free again", item.assignee)
        self.store.release(item.id, item.assignee)
        self.rules._count("no_progress", "tick", self.config.role_of_actor(item.assignee))
        return [f"{item.id}: released, {item.assignee} wrote nothing for {hours} h"]

    def _judge(self, item: Item) -> list[str]:
        proof = N.open_proof(self.store.notes(item.id))
        if not proof or proof.due > self.clock() or not proof.check:
            return []
        check = self.config.checks.get(proof.check)
        if not check:
            return [f"{item.id}: waits for check {proof.check!r}, which is no longer in twinrally.toml"]
        result = run_check(check, self.config.root)
        writer = item.assignee or proof.author
        if result.ok:
            self.store.close(item.id, f"{proof.text} [{result.line()}, dated read]", writer)
            return [f"{item.id}: proven, {result.line()}"]
        self._machine_note(item, "proof-failed", f"{result.line()}\n{result.tail}", writer)
        self.store.set_status(item.id, IN_PROGRESS if item.assignee else OPEN, writer)
        return [f"{item.id}: not proven, {result.line()}"]


__all__ = ["CheckResult", "Ledger", "Refused", "file_lock", "run_check"]
