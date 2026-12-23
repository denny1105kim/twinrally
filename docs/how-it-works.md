# How it works

## The parts

```mermaid
flowchart TB
    CLI[twinrally command] --> Ledger
    Runner[runner: agents in parallel, merge queue] --> Ledger
    Watch[watches: scheduled checks] --> Ledger
    Ledger[ledger: every action, with its rules] --> Rules
    Ledger --> Store{{store: Beads or SQLite}}
    Inbox[inbox: who needs to know what] --> Store
    Inbox --> Deliver{{delivery: tmux, webhook, file, command}}
    Runner --> Agents{{agents: claude, codex, gemini, yours}}
```

The six-sided boxes can be exchanged. The rest does not know what is behind them.

`twinrally.toml` holds every name, limit and command and belongs into git. `.twinrally/` holds what this machine is doing: worktrees,
logs, queues. It is ignored by git and can be deleted while nothing runs. With `store = "sqlite"` the ledger itself is in there
too: back it up.

## The life of an item

| State | Meaning | Leaves it by |
|---|---|---|
| `open` | free | `claim`, or the runner |
| `in_progress` | somebody works on it now | `close`, `release`, `await`, `ask`, or no progress for 24 hours |
| `blocked` | waits for the answer to a question | the answer |
| `awaiting_proof` | the work is done; a merge, an inspection or a dated result is missing | that result |
| `closed` | proven | `reopen`, or the same incident coming back |

## One run of an agent

1. The runner takes the most urgent free item whose role has room and whose files clash with nothing that is under way.
2. It claims the item, creates the branch `twinrally/<id>` in its own worktree and starts the agent there. The task goes in on
   standard input: the item, its decisions and last notes, the rules, and the form of the answer.
3. The agent edits files and writes `.twinrally-result.json`: `done`, `blocked`, or `ask`.
4. The runner looks at the facts: is the branch the same, is history intact, did anything change, are all files allowed?
5. It runs the item's check in the worktree. If you allowed it, the builder has run the same command before, to see for itself.
6. It gives task and diff to the inspector, who writes `.twinrally-review.json`: `approve` or `reject`.
7. The commit joins the merge queue.

If one step fails, the reason goes into the item, the unfinished branch is kept until the item lands, and the item is free again.
The next attempt reads that reason and starts fresh. After `attempts.max` failures it needs a person.

New files that tools write while they run, compiled Python files or test caches for example, are removed from the worktree before
the commit. An inspector would send good work back for them. The rule is `generated_files` in [rules.md](rules.md); change its
`paths` if your item really adds such a file.

An interruption is something else: a usage limit, a lost login, Ctrl-C. It does not count as a failure, and the next run gets the
unfinished files and goes on, with whichever login or model is free. Two exceptions keep an item from running for ever: when the
runner itself was killed, and from the fourth long run on that ended in a limit, it counts, but the files are still handed on. An item
only starts when its builder and its inspector both have a login that is not on a break. A break does not end a `run --once`:
if another login is in line, the item goes on with it at once.

## The merge queue

For each finished item, by priority: a fresh worktree at the tip of the base branch, merge, path rules, check. Only then the base
branch moves, and only forward. If it is checked out somewhere, that checkout must have no uncommitted changes, and nothing of yours
may be in the way, ignored files included; otherwise the item stays in the queue. Twinrally never pushes.

## Questions

`twinrally ask ID ROLE "..."`, or an agent answering `ask`, creates an item for the other role and parks the first one. Closing the
question is answering it: the closing reason is copied into the waiting item, which becomes free when its last question is closed.
Agents that answer get a worktree to read in; what they change there is thrown away. An agent that asked in the middle of its
work goes on from the files it had written. An answer may be as short as it likes, and it is not inspected, so a question does not
wait for anybody's inspector.

## Watches

A check on a schedule. `red_after` failures in a row file one item for the owner, in the inspector's name, with the failure text.
The same cause is not told twice; another cause is a note on the same item. After `green_after` passes in a row the item closes if
nobody holds it. If somebody does, they are told, and it stays theirs: a check that is green again does not say why.

## Notifications

`inbox` pulls, `notify` pushes. Each role hears about its own items, never about its own words. Urgent lines (new P0 and P1 items,
notes on P0 items, promises, due proofs) go at once and take waiting lines along. Everything else is held back until
`cooldown_minutes` have passed since the last delivery. A line leaves the queue only after the delivery succeeded, so a line may
arrive twice after a crash, but it does not get lost.

## What survives a crash

Every write to the ledger is read back. State files are replaced in one step. Locks belong to the process and end with it. What a
killed runner leaves behind is repaired: the next `twinrally run` ends agents that are still running, so that two never write into
one worktree, puts unfinished files on their branch and frees the items it held, whatever step it died in. Items you claimed by hand
are left alone. `land`
closes what was merged but not closed, and `tick` copies an answer that did not arrive. Files git cannot commit are set aside in
`.twinrally/worktrees/<id>.kept-<time>`, never deleted.
