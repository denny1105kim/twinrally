"""The `twinrally` command. Thin on purpose: it reads arguments, calls the ledger, prints, and picks the exit code."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import __version__
from . import notes as N
from .accounts import Accounts
from .config import FILE, find_root, load
from .doctor import CREW_NAMES, doctor, init
from .inbox import Inbox
from .ledger import Ledger
from .model import AWAITING, BLOCKED, CLOSED, IN_PROGRESS, Conflict, Item, Refused, TwinrallyError, iso, now
from .runner import Runner
from .store import open_store
from .watch import Watches

EXITS = "exit codes: 0 done, 1 failed, 2 settings or arguments, 3 refused by a rule, 4 no such item, 5 held by someone else"

# What `twinrally bd` passes on. A list of what is allowed, because a list of what is dangerous would never be complete.
BD_ALLOWED = {
    "blocked", "children", "comments", "count", "dep", "diff", "graph", "history", "info", "label", "lint", "list",
    "priority", "query", "ready", "search", "show", "stale", "stats", "status", "statuses", "types", "version",
}  # fmt: skip


def when(text: str) -> dt.datetime:
    """`+30m`, `+2h`, `+3d`, or an ISO time. A time without a zone is local time."""
    match = re.fullmatch(r"\+(\d+)([mhd])", text)
    if match:
        unit = {"m": "minutes", "h": "hours", "d": "days"}[match.group(2)]
        try:
            return now() + dt.timedelta(**{unit: int(match.group(1))})
        except OverflowError:
            raise argparse.ArgumentTypeError(f"{text!r} is too far away") from None
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(dt.UTC)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a time; use +30m, +2h, +3d or 2030-01-31T09:00") from None


def line(item: Item) -> str:
    holder = f" held by {item.assignee}" if item.assignee and item.status != CLOSED else ""
    return f"{item.id:12} P{item.priority} {item.status:14} {item.owner or '-':10} {item.title[:80]}{holder}"


def build() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="twinrally", description="A rally between two coding agents: build, inspect, prove.", epilog=EXITS
    )
    parser.add_argument("--version", action="version", version=f"twinrally {__version__}")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--role", default="", help="who you are (or set TWINRALLY_ROLE)")
    verbs = parser.add_subparsers(dest="verb", required=True, metavar="command")

    def verb(name: str, text: str, item: bool = False) -> argparse.ArgumentParser:
        p = verbs.add_parser(name, help=text, description=text)
        # Also after the command, where people type them. SUPPRESS keeps a value given in front.
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        p.add_argument("--role", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        if item:
            p.add_argument("id")
        return p

    p = verb("init", "write twinrally.toml and the agent instructions")
    p.add_argument("--store", choices=["bd", "sqlite"], default="")
    help_text = "solo: you and a builder; pair: builder and inspector; squad: two builders and an inspector"
    p.add_argument("--crew", choices=CREW_NAMES, default="pair", help=help_text)
    verb("doctor", "check everything the crew depends on")

    p = verb("create", "add an item")
    p.add_argument("title")
    p.add_argument("-d", "--description", default="")
    p.add_argument("-o", "--owner", default="", help="the role that does it")
    p.add_argument("-p", "--priority", type=int, default=2, help="0 (highest) to 4")
    p.add_argument("-l", "--label", action="append", default=[])
    p.add_argument("--check", default="", help="name of a check from twinrally.toml that must pass")
    p.add_argument("--touches", action="append", default=[], help="files it will change, as a glob; keeps clashing work apart")
    p.add_argument("--key", default="", help="the incident this is about: a live item with the same key takes it as a note")
    p.add_argument("--cause", default="", help="failure text; with --key, a closed item only comes back for the same cause")
    p = verb("list", "list items")
    p.add_argument("--all", action="store_true", help="closed items too")
    p.add_argument("--mine", action="store_true", help="only what your role owns or holds")
    verb("ready", "what your role can start now")
    verb("board", "who does what, and who waits for whom")
    p = verb("show", "one item: state, decisions, last notes", item=True)
    p.add_argument("--all", action="store_true", help="every note")
    p.add_argument("--last", type=int, default=10)

    verb("claim", "take an item", item=True)
    p = verb("release", "give an item back", item=True)
    p.add_argument("reason")
    p = verb("note", "leave a note", item=True)
    p.add_argument("text")
    p = verb("ask", "park an item behind a question to another role", item=True)
    p.add_argument("to", metavar="role")
    p.add_argument("question")
    p = verb("inspect", "decide about finished work (when the inspector is a person)", item=True)
    p.add_argument("verdict", choices=["approve", "reject"])
    p.add_argument("reasons")
    p = verb("promise", "name a time and be reminded", item=True)
    p.add_argument("due", type=when)
    p.add_argument("text")
    p = verb("keep", "mark a promise done", item=True)
    p.add_argument("promise")
    p.add_argument("text", nargs="?", default="")
    p = verb("await", "done, only a dated result is left to read", item=True)
    p.add_argument("read", type=when)
    p.add_argument("text", help="what to read, and what makes it good")
    p.add_argument("--check", default="", help="a check that `tick` runs at that time")
    p = verb("close", "close with proof", item=True)
    p.add_argument("reason")
    p.add_argument("--dir", type=Path, default=None, help="folder in which the check runs (default: the repository)")
    p = verb("reopen", "the same problem is back", item=True)
    p.add_argument("reason")
    p = verb("retry", "let agents try an item again after too many failures", item=True)
    p.add_argument("reason")

    verb("brief", "everything a new session, account or model needs to go on")
    p = verb("account", "logins: list them, log in, or switch while the work goes on")
    p.add_argument("action", nargs="?", choices=["list", "login", "use", "resume", "reset"], default="list")
    p.add_argument("name", nargs="?", default="", help="an account from twinrally.toml, or a provider for its normal login")
    p.add_argument("--for", dest="for_role", default="", metavar="ROLE", help="with use or reset: only for this role")
    verb("inbox", "what changed for your role since you last asked")
    verb("notify", "send due lines to the roles")
    p = verb("watch", "run the inspector's scheduled checks that are due")
    p.add_argument("--now", action="store_true", help="all of them, due or not")
    p = verb("tick", "release silent claims, judge due proofs, run due watches, send lines; run it every minute")
    p.add_argument("--every", type=int, default=0, metavar="SECONDS", help="keep running")
    p = verb("run", "start agents on ready items, in parallel")
    p.add_argument("--only", default="", metavar="ROLE")
    p.add_argument("--once", action="store_true", help="stop when nothing is left to start")
    p.add_argument("--no-land", action="store_true", help="do not merge finished work")
    p.add_argument("--dry-run", action="store_true", help="show what would start")
    verb("land", "merge finished work, one by one, each checked again")
    p = verb("rules", "which rules fire, and which never do")
    p.add_argument("--days", type=int, default=28)
    verbs.add_parser("bd", help="pass a command to Beads, without the ones that destroy data", add_help=False)
    return parser


def beads(args: list[str], root: Path) -> int:
    """The command has to come first: an option in front of it could hide which command it really is."""
    if not args or args[0] not in BD_ALLOWED:
        raise TwinrallyError(
            f"`twinrally bd` passes on: {', '.join(sorted(BD_ALLOWED))}. Changes to items go through twinrally itself, "
            "or call bd yourself if you mean it"
        )
    try:
        return subprocess.run(["bd", *args], cwd=root, check=False).returncode
    except FileNotFoundError:
        raise TwinrallyError("the `bd` command was not found") from None


def show(ledger: Ledger, args) -> dict | str:
    item = ledger.store.get(args.id)
    notes = ledger.store.notes(args.id)
    view = N.View(notes, 0, 0) if args.all else N.short_view(notes, args.last)
    promises = [p for p in N.promises(notes, ledger.trusted(item)) if not p.done]
    if args.json:
        rows = [{"author": n.author, "at": iso(n.at), "text": n.text} for n in view.shown]
        return {**item.as_dict(), "description": item.description, "notes": rows, "notes_hidden": view.hidden}
    out = [line(item), ""]
    if item.description:
        out += [item.description, ""]
    if item.check:
        out.append(f"check: {item.check}")
    if item.close_reason:
        out.append(f"closed: {item.close_reason}")
    out += [f"promise {p.id}: {iso(p.due)} {p.text}" for p in promises]
    if view.hidden:
        out.append(f"({view.hidden} older notes are not shown, {view.hidden_machine} of them written by Twinrally: --all)")
    out += [N.format_note(note) for note in view.shown]
    return "\n".join(out)


def brief(ledger: Ledger, role: str) -> str:
    """The handover. Everything is in the ledger, so whoever reads this can go on: another session, account or model."""
    actor = ledger.actor(role)
    live = ledger.live()
    held = [i for i in live if i.assignee == actor and i.status == IN_PROGRESS]
    out = [f"You are {role}. This is where your work stands.", ""]
    if not held:
        out.append("You hold nothing.")
    for item in held:
        notes = ledger.store.notes(item.id)
        out += [f"## You hold {line(item)}", "", item.description or "(no description)", ""]
        out += [f"You promised {p.id} for {iso(p.due)}: {p.text}" for p in N.promises(notes, {actor}) if not p.done]
        out += [N.format_note(note) for note in N.short_view(notes).shown] + [""]
    asked = [i for i in ledger.ready(role) if i.asked_for]
    out += [f"Somebody waits for your answer: {i.id} {i.title}" for i in asked]
    waiting = [i for i in live if i.owner == role and i.status == BLOCKED]
    out += [f"Waits for an answer: {i.id} {i.title}" for i in waiting]
    ready = [i for i in ledger.ready(role) if not i.asked_for]
    out += [f"Ready to start: {i.id} P{i.priority} {i.title}" for i in ready[:5]]
    return "\n".join(out).rstrip()


def account(ledger: Ledger, args) -> int:
    accounts = Accounts(ledger.config, ledger.clock)
    if args.action == "list":
        rows = accounts.rows()
        if args.json:
            return emit(args, rows)
        return emit(args, [f"{r['name']:14} {r['provider']:8} {', '.join(r['used_by']) or '-':24} {r['state']}" for r in rows])
    if args.action == "reset":
        if args.name:
            raise TwinrallyError(
                "`account reset` takes no name: it forgets every choice of `account use`, or one with --for ROLE"
            )
        return emit(args, accounts.reset(args.for_role))
    if not args.name:
        raise TwinrallyError(f"which one? `twinrally account {args.action} NAME`; `twinrally account` lists them")
    if args.action == "login":
        return accounts.login(args.name)
    if args.action == "resume":
        return emit(args, accounts.resume(args.name))
    return emit(args, accounts.use(args.name, args.for_role))


def board(ledger: Ledger, as_json: bool) -> dict | list[str]:
    live = ledger.live()
    rows: dict[str, dict[str, list]] = {}
    for name in ledger.config.roles:
        actor = ledger.actor(name)
        own = [i for i in live if i.owner == name or i.assignee == actor]
        rows[name] = {
            "doing": [i for i in own if i.status == IN_PROGRESS],
            "waits for an answer": [i for i in own if i.status == BLOCKED],
            "to inspect": [
                i
                for i in live
                if i.status == AWAITING
                and i.owner in ledger.config.roles
                and ledger.config.roles[i.owner].inspector == name
                and ledger.finished_commit(i, "ready-to-inspect")
            ],
            "done, not proven": [i for i in own if i.status == AWAITING],
            "ready": ledger.ready(name),
        }
    if as_json:
        return {role: {k: [i.id for i in v] for k, v in parts.items()} for role, parts in rows.items()}
    out = []
    for name, parts in rows.items():
        role = ledger.config.roles[name]
        eyes = f", inspected by {role.inspector}" if role.inspector else ""
        out.append(f"{name} ({role.provider or 'a person'}{eyes})")
        filled = [(k, v) for k, v in parts.items() if v]
        out += [f"  {kind}: " + "; ".join(f"{i.id} {i.title[:50]}" for i in items[:5]) for kind, items in filled]
        out += [] if filled else ["  nothing"]
    free = [i for i in live if not i.owner and not i.assignee]
    return out + ([f"no owner: {'; '.join(f'{i.id} {i.title[:50]}' for i in free[:5])}"] if free else [])


def act(args) -> int:
    if args.verb == "init":
        return emit(args, init(Path.cwd(), args.store, args.crew))
    root = find_root(Path.cwd())
    config = load(root)
    ledger = Ledger(config, open_store(config.store, root, config.state_dir))
    role = args.role or os.environ.get("TWINRALLY_ROLE", "")

    def me() -> str:
        if not role:
            raise TwinrallyError(f"who are you? Give --role or set TWINRALLY_ROLE; known: {', '.join(config.roles)}")
        return config.role(role).name

    match args.verb:
        case "doctor":
            found = doctor(ledger)
            emit(args, [{"level": a, "text": b} for a, b in found] if args.json else [f"{a:4} {b}" for a, b in found])
            return 1 if any(level == "FAIL" for level, _ in found) else 0
        case "create":
            item, action = ledger.create(
                args.title,
                me(),
                owner=args.owner,
                description=args.description,
                priority=args.priority,
                labels=args.label,
                check=args.check,
                key=args.key,
                cause=args.cause,
                touches=args.touches,
            )
            return emit(args, {**item.as_dict(), "action": action} if args.json else f"{action} {item.id}")
        case "list" | "ready":
            if args.verb == "ready":
                items = ledger.ready(me())
            else:
                items = ledger.store.list(closed=args.all)
                if args.mine:
                    actor = config.role(me()).actor
                    items = [i for i in items if i.owner == role or i.assignee == actor]
            return emit(args, [i.as_dict() for i in items] if args.json else [line(i) for i in items] or ["nothing"])
        case "show":
            return emit(args, show(ledger, args))
        case "claim":
            return emit_item(args, ledger.claim(args.id, me()), "claimed")
        case "release":
            return emit_item(args, ledger.release(args.id, me(), args.reason), "released")
        case "note":
            ledger.note(args.id, me(), args.text)
            return emit_item(args, ledger.store.get(args.id), "noted")
        case "ask":
            asked = ledger.ask(args.id, me(), args.to, args.question)
            return emit_item(args, asked, f"{args.id} waits for {args.to}:")
        case "inspect":
            item = ledger.inspect(args.id, me(), args.verdict == "approve", args.reasons)
            return emit_item(args, item, "approved, waits for landing:" if args.verdict == "approve" else "sent back")
        case "board":
            return emit(args, board(ledger, args.json))
        case "watch":
            return emit(args, Watches(ledger).look(all_now=args.now) or ([] if args.json else ["nothing is due"]))
        case "promise":
            number = ledger.promise(args.id, me(), args.due, args.text)
            return emit(args, {"id": args.id, "promise": number} if args.json else f"{number} on {args.id}: {iso(args.due)}")
        case "keep":
            ledger.keep_promise(args.id, me(), args.promise, args.text)
            return emit(args, {"id": args.id, "promise": args.promise} if args.json else f"{args.promise} is done")
        case "await":
            return emit_item(args, ledger.await_proof(args.id, me(), args.read, args.text, args.check), "awaiting proof")
        case "close":
            return emit_item(args, ledger.close(args.id, me(), args.reason, args.dir), "closed")
        case "reopen":
            return emit_item(args, ledger.reopen(args.id, me(), args.reason), "reopened")
        case "retry":
            item = ledger.store.get(args.id)
            if config.role(me()).provider:
                raise Refused("attempts", "agents cannot lift their own limit; a role without a provider can")
            ledger.store.add_note(args.id, N.mark("retry", args.reason), config.role(me()).actor)
            return emit_item(args, item, "agents may try again")
        case "brief":
            text = brief(ledger, me())
            return emit(args, {"role": role, "brief": text} if args.json else text)
        case "account":
            return account(ledger, args)
        case "inbox":
            return emit(args, Inbox(ledger).pull(me()) or ([] if args.json else ["nothing new"]))
        case "notify":
            return emit(args, Inbox(ledger).push())
        case "tick":
            while True:
                try:
                    report = ledger.tick() + Inbox(ledger).push()  # quick things first: a watch can take minutes
                    if config.watches:
                        report += Watches(ledger).look() + Inbox(ledger).push()
                    emit(args, report)
                except Conflict as error:
                    print(f"twinrally: {error}; that one does the work", file=sys.stderr)
                except TwinrallyError as error:
                    if not args.every:
                        raise
                    print(f"twinrally: {error}", file=sys.stderr)  # a loop outlives one bad minute
                if not args.every:
                    return 0
                time.sleep(args.every)
        case "run":
            runner = Runner(ledger, say=lambda text: print(text, file=sys.stderr if args.json else sys.stdout, flush=True))
            if args.only:
                config.role(args.only)
            if args.dry_run:
                return emit(
                    args,
                    [f"{item.id}  {r.name} ({r.provider})  {item.title}" for item, r in runner.choose({}, args.only)],
                )
            for name in (signal.SIGTERM, signal.SIGHUP):  # a closed terminal is a polite way to say stop
                signal.signal(name, signal.default_int_handler)
            outcomes = runner.run(only=args.only, once=args.once, land=not args.no_land)
            if args.json:
                emit(args, [o.__dict__ for o in outcomes])
            return 0 if all(o.ok for o in outcomes) else 1
        case "land":
            outcomes = Runner(ledger).land()
            emit(
                args,
                [o.__dict__ for o in outcomes]
                if args.json
                else [f"{'landed' if o.ok else 'not in'} {o.item}  {o.text}" for o in outcomes],
            )
            return 0 if all(o.ok for o in outcomes) else 1
        case "rules":
            stats = ledger.rules.stats(args.days)
            if args.json:
                return emit(args, stats)
            rows = [f"{count:6}  {name}" for name, count in sorted(stats["hits"].items(), key=lambda kv: -kv[1])]
            rows.append(
                f"refusals and releases in {args.days} days; the log starts {stats['log_starts'] or 'with the first one'}"
            )
            rows.append(
                "A rule with 0 may be useless, or it guards something rare. Ask what it prevented before you switch it off."
            )
            return emit(args, rows)
    raise AssertionError(args.verb)


def emit(args, value) -> int:
    if args.json:
        print(json.dumps(value, ensure_ascii=False, indent=2))
    elif isinstance(value, list):
        if value:
            print("\n".join(str(row) for row in value), flush=True)
    else:
        print(value)
    return 0


def emit_item(args, item: Item, what: str) -> int:
    return emit(args, item.as_dict() if args.json else f"{what} {item.id}")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = None
    try:
        if argv[:1] == ["bd"]:  # everything behind it belongs to Beads, options included
            return beads(argv[1:], find_root(Path.cwd()))
        args = build().parse_args(argv)
        return act(args)
    except TwinrallyError as error:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(error), "code": error.code}))
        print(f"twinrally: {error}", file=sys.stderr)
        return error.code
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        return 130


__all__ = ["AWAITING", "FILE", "main"]
