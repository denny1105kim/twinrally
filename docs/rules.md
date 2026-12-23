# Rules

Every rule is on by default. `enabled = false` switches it off; the other keys change it.

| Rule | Refuses or does | Keys (default) |
|---|---|---|
| `wip_cap` | a claim above the role's `wip` | |
| `owner_only` | claiming, closing or parking another role's item; marking another role's promise done | |
| `proof_on_close` | a closing reason that says nothing; closing while the item's check fails | `min_chars` (20), `labels` ([]), `pattern` (`\d`) |
| `note_on_closed` | a note on a closed item, because nobody would read it | |
| `one_incident` | a second live item with the same `--key`: the news becomes a note on the first | |
| `return_to_item` | a new item for an incident closed less than `days` ago with the same cause: the old one comes back | `days` (3) |
| `no_progress` | releases a claim whose holder wrote no note for `hours`. A promise that is still ahead protects it | `hours` (24) |
| `attempts` | more agent runs on an item after `max` failures, or more than `max_questions` questions, until a person says `twinrally retry` | `max` (3), `max_questions` (5) |
| `role_paths` | agent work outside the role's `paths` | |
| `protected_paths` | agent work that changes these files, whatever the role | `paths` (`twinrally.toml`, `.twinrally/**`, `.github/workflows/**`), `checks` (true): also every file named in a check or a custom rule |
| `generated_files` | removes new files that tools write while they run, before an agent's work is committed | `paths` (`**/__pycache__/**`, `**/*.pyc`, `**/.pytest_cache/**`, `**/.mypy_cache/**`, `**/.ruff_cache/**`, `**/node_modules/**`, `**/.DS_Store`) |

With `labels` in `proof_on_close`, items that carry one of them need a reason that matches `pattern`. The default pattern asks for a
digit: a number somebody measured.

Setting `paths` for `protected_paths` replaces the default list. Keep `twinrally.toml` in it, or an agent can rewrite the rules.
With `checks = true` an agent cannot edit `ci.sh` when a check runs `./ci.sh`. It can still edit the tests that script starts:
judging those is what the inspector is for.

A path without `*` names a file, or a folder with everything in it: `server`, `server/` and `server/**` mean the same.

## Your own rules

```toml
[[rules.custom]]
name = "ticket-in-reason"
on = ["close"]                 # create claim note ask close reopen await run land
command = ["python3", "rules/ticket.py"]
timeout = 20
```

The program gets one JSON object on standard input:

```json
{"verb": "close", "role": "builder", "item": {"id": "tr-x7k2p", "title": "...", "labels": []}, "reason": "..."}
```

`create` adds `title`, `owner`, `priority` and `labels`; `note` and `await` add `text`; `ask` adds `to` and `question`; `run` adds
`files` and `summary`; `land` adds `files`.

| Exit code | Meaning |
|---|---|
| 0 | fine |
| 2 | refused; standard output is the reason |
| anything else, or no answer in time | the rule is broken, and that refuses as well |

It runs in the top folder of the repository, on your machine, with your rights.

## Fewer rules

Every rule made sense on the day it was added. `twinrally rules` counts how often each one fired in the last 28 days. A rule that
never fired is either useless or guards something rare. Ask what it prevented before you switch it off, and ask the same before you
add the next one.
