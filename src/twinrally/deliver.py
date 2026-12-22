"""Ways to hand lines to a role. Nothing else in Twinrally knows how a message travels.

none     the role asks with `twinrally inbox`
stdout   print
file     append to the file named in `target`
command  run the program in `target`, the text on standard input
webhook  POST {"role": ..., "text": ...} to the URL held by the environment variable named in `target`
tmux     type into the session or pane named in `target`
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shlex
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from .config import Role

KINDS = ("none", "stdout", "file", "command", "webhook", "tmux")


MAX_TYPED = 2000


class NotDelivered(Exception):
    """The lines stay in the queue."""


def deliver(role: Role, lines: list[str], root: Path) -> None:
    senders = {"stdout": _stdout, "file": _file, "command": _command, "webhook": _webhook, "tmux": _tmux}
    if role.notify not in senders:
        raise NotDelivered(f"unknown notify {role.notify!r}; known: {', '.join(KINDS)}")
    senders[role.notify](role, lines, root)


def _stdout(role: Role, lines: list[str], root: Path) -> None:
    print("\n".join(f"[{role.name}] {line}" for line in lines), flush=True)


def _file(role: Role, lines: list[str], root: Path) -> None:
    try:
        path = root / role.target
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write("\n".join(lines) + "\n")
    except OSError as error:
        raise NotDelivered(str(error)) from None


def _command(role: Role, lines: list[str], root: Path) -> None:
    try:
        done = subprocess.run(
            shlex.split(role.target),
            input="\n".join(lines),
            text=True,
            cwd=root,
            timeout=30,
            capture_output=True,
            check=False,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise NotDelivered(str(error)) from None
    if done.returncode:
        raise NotDelivered(f"exit code {done.returncode}: {done.stderr.strip()[:200]}")


def _webhook(role: Role, lines: list[str], root: Path) -> None:
    url = os.environ.get(role.target, "")
    if not url.startswith(("https://", "http://")):
        raise NotDelivered(f"environment variable {role.target or '(target is empty)'} holds no http(s) URL")
    body = json.dumps({"role": role.name, "text": "\n".join(lines)}).encode()
    request = urllib.request.Request(url, body, {"Content-Type": "application/json"})  # noqa: S310 - scheme checked above
    try:
        with urllib.request.urlopen(request, timeout=15):  # noqa: S310 - scheme checked above
            pass
    except urllib.error.HTTPError as error:
        raise NotDelivered(f"the webhook answered {error.code}") from None
    except (OSError, ValueError, http.client.HTTPException):
        # The reason can contain the URL, and a webhook URL is a secret.
        raise NotDelivered("the webhook could not be reached") from None


def _tmux(role: Role, lines: list[str], root: Path) -> None:
    def tmux(*args: str) -> str:
        try:
            done = subprocess.run(["tmux", *args], capture_output=True, text=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise NotDelivered(str(error)) from None
        if done.returncode:
            raise NotDelivered(done.stderr.strip()[:200])
        return done.stdout.strip()

    if tmux("display-message", "-p", "-t", role.target, "#{pane_in_mode}") == "1":
        raise NotDelivered("someone is scrolling in that pane")
    # One line: a line break would submit half a message.
    # No control characters: titles and notes come from others, and a Ctrl-C in one of them would act on the program there.
    text = "[twinrally] " + " | ".join(" ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", line).split()) for line in lines)
    if len(text) > MAX_TYPED:
        text = text[:MAX_TYPED] + f" ... ({len(lines)} lines; the rest: twinrally ready, twinrally board)"
    tmux("send-keys", "-t", role.target, "-l", "--", text)
    time.sleep(0.3)
    tmux("send-keys", "-t", role.target, "Enter")
