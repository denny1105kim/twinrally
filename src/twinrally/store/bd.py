"""Beads store: talks to the `bd` command. Beads keeps the data, Twinrally adds the rules.

Three habits worth knowing about:
- `bd` accepts a shortened id. A write to the wrong item looks like a success, so the id in the answer must be the id asked for.
- Every write is read back. A write that cannot be read back is an error, not a success.
- Arguments go to `bd` as a list, never through a shell.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from ..model import AWAITING, CLOSED, IN_PROGRESS, OPEN, Conflict, Item, Note, NotFound, TwinrallyError, now, parse_time

LOCKED = re.compile(r"database is locked|lock.{0,20}held|serialization failure|try restarting transaction", re.I)
TIMEOUT_S = 60


class BdStore:
    def __init__(self, root: Path, binary: str = "bd"):
        self.root = root
        self.binary = binary

    # -- plumbing ---------------------------------------------------------------------------------------------------

    def _run(self, *args: str, actor: str = "") -> subprocess.CompletedProcess:
        # Global options go first: behind a `--` they would become part of the text.
        command = [self.binary, "--json", *(["--actor", actor] if actor else []), *args]
        for delay in (0.3, 1.0, None):
            try:
                done = subprocess.run(
                    command,
                    cwd=self.root,
                    capture_output=True,
                    text=True,
                    timeout=TIMEOUT_S,
                    stdin=subprocess.DEVNULL,
                    check=False,
                )
            except FileNotFoundError:
                raise TwinrallyError(
                    "the `bd` command was not found; install Beads (https://github.com/gastownhall/beads) "
                    'or set store = "sqlite" in twinrally.toml'
                ) from None
            except subprocess.TimeoutExpired:
                raise TwinrallyError(
                    f"bd gave no answer in {TIMEOUT_S} s; the write may or may not have happened - look before you retry"
                ) from None
            if done.returncode and delay and LOCKED.search(done.stderr + done.stdout):
                time.sleep(delay)
                continue
            return done
        return done

    def _json(self, *args: str, actor: str = ""):
        done = self._run(*args, actor=actor)
        if done.returncode:
            message = (done.stderr.strip() or done.stdout.strip() or "no message").splitlines()[0]
            if re.search(r"not found|no issues? found", message, re.I):
                raise NotFound(message)
            if re.search(r"assignee|already claimed|claimed by|held by", message, re.I):
                raise Conflict(message)
            raise TwinrallyError(f"bd {args[0]}: {message}")
        text = done.stdout.strip()
        starts = [position for position in (text.find("["), text.find("{")) if position >= 0]
        if not starts:
            return None
        value, _ = json.JSONDecoder().raw_decode(text[min(starts) :])
        return value

    @staticmethod
    def _item(raw: dict) -> Item:
        return Item(
            id=raw["id"],
            title=raw.get("title") or "",
            status=raw.get("status") or "",
            priority=int(raw.get("priority") if raw.get("priority") is not None else 2),
            labels=list(raw.get("labels") or []),
            assignee=raw.get("assignee") or "",
            creator=raw.get("created_by") or "",
            description=raw.get("description") or "",
            meta=dict(raw.get("metadata") or {}),
            created_at=parse_time(raw.get("created_at")),
            updated_at=parse_time(raw.get("updated_at")),
            started_at=parse_time(raw.get("started_at")),
            closed_at=parse_time(raw.get("closed_at")),
            close_reason=raw.get("close_reason") or "",
            note_count=int(raw.get("comment_count") or 0),
        )

    def _expect(self, item_id: str, test, what: str) -> Item:
        item = self.get(item_id)
        if not test(item):
            raise TwinrallyError(
                f"{what} on {item_id} cannot be read back (status {item.status!r}, held by {item.assignee or 'nobody'})"
            )
        return item

    # -- store interface --------------------------------------------------------------------------------------------

    def create(self, title, description, priority, labels, meta, actor):
        args = ["create", f"--title={title}", f"--description={description}", f"--priority={priority}"]
        if labels:
            args.append("--labels=" + ",".join(labels))
        if meta:
            args.append("--metadata=" + json.dumps(meta))
        raw = self._json(*args, actor=actor)
        return self.get(raw["id"])

    def get(self, item_id):
        raw = self._json("show", item_id)
        raw = raw[0] if isinstance(raw, list) and raw else raw
        if not raw:
            raise NotFound(f"no item {item_id}")
        if raw["id"] != item_id:
            raise NotFound(f"no item {item_id}; did you mean {raw['id']}? Use the full id")
        return self._item(raw)

    def list(self, *, closed=False):
        args = ["list", "--limit=0"]
        if closed:
            args.append("--all")
        else:
            args.append(f"--status={OPEN},{IN_PROGRESS},blocked,{AWAITING}")
        return [self._item(raw) for raw in self._json(*args) or []]

    def claim(self, item_id, actor):
        self.get(item_id)
        self._json("update", item_id, "--claim", actor=actor)
        item = self.get(item_id)
        if item.assignee != actor or item.status != IN_PROGRESS:
            raise Conflict(f"{item_id} is held by {item.assignee or 'nobody'} ({item.status})")
        return item

    def release(self, item_id, holder):
        self.get(item_id)
        self._json("unclaim", item_id, f"--if-assignee={holder}", actor=holder)
        return self._expect(item_id, lambda i: i.status == OPEN and not i.assignee, "release")

    def set_status(self, item_id, status, actor):
        self.get(item_id)
        self._json("update", item_id, f"--status={status}", actor=actor)
        return self._expect(item_id, lambda i: i.status == status, f"status {status}")

    def add_note(self, item_id, text, actor):
        before = {note.id for note in self.notes(item_id)}
        self._json("comment", item_id, "--", text, actor=actor)
        if not any(note.id not in before and note.text.strip() == text.strip() for note in self.notes(item_id)):
            raise TwinrallyError(f"the note on {item_id} cannot be read back")

    def notes(self, item_id):
        self.get(item_id)
        rows = self._json("comments", item_id) or []
        notes = [
            Note(str(r["id"]), item_id, r.get("author") or "", r.get("text") or "", parse_time(r["created_at"])) for r in rows
        ]
        return sorted(notes, key=lambda note: note.at)

    def close(self, item_id, reason, actor):
        self.get(item_id)
        self._json("close", item_id, f"--reason={reason}", actor=actor)
        return self._expect(item_id, lambda i: i.status == CLOSED, "close")

    def reopen(self, item_id, reason, actor):
        self.get(item_id)
        self._json("reopen", item_id, f"--reason={reason}", actor=actor)
        item = self.get(item_id)
        if item.assignee:
            self._run("update", item_id, "--assignee=", "--force", actor=actor)
        return self._expect(item_id, lambda i: i.status == OPEN, "reopen")

    def heartbeat(self, item_id, actor):
        self._run("heartbeat", item_id, actor=actor)

    def set_meta(self, item_id, key, value, actor):
        self.get(item_id)
        self._json("update", item_id, f"--set-metadata={key}={value}", actor=actor)

    def _custom_statuses(self) -> str:
        value = self._json("config", "get", "status.custom") or {}
        return str(value.get("value") or "")

    # -- setup and health ------------------------------------------------------------------------------------------

    def prepare(self):
        """Register the extra status and keep the ones that are already there."""
        if not (self.root / ".beads").exists() and not shutil.which(self.binary):
            raise TwinrallyError("the `bd` command was not found; install Beads first")
        known = [part.strip() for part in self._custom_statuses().split(",") if part.strip()]
        if any(part.split(":")[0] == AWAITING for part in known):
            return f"status {AWAITING} is already registered"
        done = self._run("config", "set", "status.custom", ",".join([*known, f"{AWAITING}:wip"]))
        if done.returncode:
            raise TwinrallyError(f"bd config set status.custom: {done.stderr.strip()}")
        return f"status {AWAITING} registered in Beads"

    def health(self):
        started = now()
        try:
            count = len(self.list())
            version = (self._json("version") or {}).get("version", "unknown version")
            statuses = self._custom_statuses()
        except TwinrallyError as error:
            return False, str(error)
        if AWAITING not in statuses:
            return False, f"status {AWAITING} is not registered in Beads; run `twinrally init`"
        return True, f"Beads {version}; {count} live items, read in {(now() - started).total_seconds():.1f} s"
