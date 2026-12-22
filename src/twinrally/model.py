"""Plain data shared by every part of Twinrally, and the errors a command can end with."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

UTC = dt.UTC

OPEN = "open"
IN_PROGRESS = "in_progress"
BLOCKED = "blocked"
AWAITING = "awaiting_proof"
CLOSED = "closed"
LIVE = (OPEN, IN_PROGRESS, BLOCKED, AWAITING)


class TwinrallyError(Exception):
    """Something the caller can act on. `code` is the process exit code."""

    code = 1


class ConfigError(TwinrallyError):
    code = 2


class NotFound(TwinrallyError):
    code = 4


class Conflict(TwinrallyError):
    """Another actor holds the item, or its state changed in between."""

    code = 5


class Refused(TwinrallyError):
    """A rule said no. `rule` names it, so the caller can look it up or switch it off."""

    code = 3

    def __init__(self, rule: str, message: str):
        super().__init__(f"[{rule}] {message}")
        self.rule = rule
        self.reason = message


def now() -> dt.datetime:
    return dt.datetime.now(UTC)


def parse_time(text: str | None) -> dt.datetime | None:
    """ISO 8601 to an aware UTC datetime. A value without a zone is read as UTC."""
    if not text:
        return None
    value = text.strip().replace("Z", "+00:00")
    # Nanoseconds from some stores: Python keeps six digits.
    value = re.sub(r"(\.\d{6})\d+", r"\1", value)
    parsed = dt.datetime.fromisoformat(value)
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)


def iso(value: dt.datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Note:
    id: str
    item: str
    author: str
    text: str
    at: dt.datetime


@dataclass
class Item:
    id: str
    title: str
    status: str
    priority: int = 2
    labels: list[str] = field(default_factory=list)
    assignee: str = ""
    creator: str = ""
    description: str = ""
    meta: dict = field(default_factory=dict)
    created_at: dt.datetime | None = None
    updated_at: dt.datetime | None = None
    started_at: dt.datetime | None = None
    closed_at: dt.datetime | None = None
    close_reason: str = ""
    note_count: int = 0

    @property
    def owner(self) -> str:
        """The role that owns the item: its `owner:<role>` label."""
        return next((label[6:] for label in self.labels if label.startswith("owner:")), "")

    @property
    def check(self) -> str:
        return str(self.meta.get("twinrally_check") or "")

    @property
    def key(self) -> str:
        return str(self.meta.get("twinrally_key") or "")

    @property
    def asked_for(self) -> str:
        """The item that waits for the answer, if this one is a question."""
        return str(self.meta.get("twinrally_asked_for") or "")

    @property
    def touches(self) -> list[str]:
        raw = self.meta.get("twinrally_touches") or ""
        return [part.strip() for part in str(raw).split(",") if part.strip()]

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "priority": self.priority,
            "owner": self.owner,
            "assignee": self.assignee,
            "creator": self.creator,
            "labels": self.labels,
            "check": self.check,
            "key": self.key,
            "touches": self.touches,
            "asked_for": self.asked_for,
            "created_at": iso(self.created_at) if self.created_at else None,
            "closed_at": iso(self.closed_at) if self.closed_at else None,
            "close_reason": self.close_reason,
        }
