<p align="center">
  <img src="docs/banner.svg" alt="Twinrally: one agent builds, the other inspects" width="100%">
</p>

<p align="center">
  <a href="https://github.com/denny1105kim/denny1105kim-Twinrally/actions/workflows/ci.yml"><img src="https://github.com/denny1105kim/denny1105kim-Twinrally/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab" alt="Python 3.11+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2ea44f" alt="MIT license"></a>
</p>

<p align="center">English · <a href="README.ko.md">한국어</a></p>

Twinrally lets two coding agents work on your repository as a pair. One builds, the other inspects, and they pass the work back and
forth until your tests pass and the inspector agrees. Works with Claude Code, Codex CLI, Gemini CLI or any command-line agent.

```console
$ twinrally create "add() returns the wrong sum" --owner builder --check unit
created tr-nzmfz

$ twinrally run --once
start  tr-nzmfz  builder (claude)  add() returns the wrong sum
ready  tr-nzmfz  Fixed add() in calc.py to return a + b ... approved by inspector (claude)
landed tr-nzmfz  merged; check unit passed in 0.1 s on the merged result
```

## Features

- **Builder and inspector.** Work is merged only after a second agent, or you, approved it. Rejections go back with reasons.
- **Tests run by the tool.** Twinrally runs your check itself, before the review and again after merging.
- **Parallel work.** Every item gets its own git worktree. A merge queue lands them one at a time.
- **Questions between agents.** An agent can ask another role and continue when the answer is there.
- **Account switching.** Change the login while agents are running. Unfinished work is picked up by the next one.
- **Custom rules.** Ten built-in rules you can tune or turn off, plus your own as small scripts.
- **Scheduled checks.** A check that fails twice in a row opens one item, not ten.
- **Notifications.** tmux, webhook, file or any command.

## Install

Requires Python 3.11+, git, and at least one agent that is installed and logged in. Linux and macOS.

```bash
pip install git+https://github.com/denny1105kim/denny1105kim-Twinrally
```

## Quick start

```bash
cd your-repository
twinrally init --crew pair       # you, a builder and an inspector
```

Set your test command under `[checks.unit]` in `twinrally.toml`, then:

```bash
git add -A && git commit -m "Add Twinrally"
twinrally doctor                 # check the setup

export TWINRALLY_ROLE=lead
twinrally create "Login fails for names with spaces" --owner builder --check unit
twinrally run --once             # work until nothing is left to start
twinrally board                  # who is doing what
```

Leave out `--once` to keep it running, with `twinrally tick --every 60` next to it for reminders and scheduled checks.

> [!NOTE]
> Agents cost money and change files. Try one item first, or `twinrally run --dry-run`. Finished work lands on your local base branch
> and is never pushed.

## How it works

```mermaid
sequenceDiagram
    actor You
    participant T as Twinrally
    participant B as Builder
    participant I as Inspector
    You->>T: create item
    T->>B: start in its own worktree
    B-->>I: question (optional)
    I-->>B: answer
    B->>T: done
    T->>T: run the check
    T->>I: review task and diff
    I-->>B: reject with reasons
    B->>T: fixed
    T->>I: review again
    I->>T: approve
    T->>T: merge and check again
    T->>You: closed
```

More in [docs/how-it-works.md](docs/how-it-works.md).

## Configuration

Everything is in `twinrally.toml`.

**Roles.** Mix models as you like. A role without a provider is a person.

```toml
[roles.builder]
provider = "claude"
wip = 2                      # items at the same time
inspector = "inspector"
paths = ["src/**"]           # files this role may change

[roles.inspector]
provider = "codex"
```

**Accounts.** Give a role its own login, and another agent to step in when the usage limit is reached.

```toml
[accounts.work]
provider = "claude"
home = "~/.claude-work"

[roles.builder]
provider = "claude"
account = "work"
fallback = ["codex"]
```

```bash
twinrally account login work     # log in once
twinrally account use work       # switch, no restart needed
twinrally brief                  # handover for a new session
```

Fallbacks have to be a different provider. Twinrally does not rotate several accounts of one provider automatically.

**Rules.** Change them, turn them off, or add your own program. It gets JSON on stdin and exits with 2 to refuse.

```toml
[rules.no_progress]
hours = 12

[rules.owner_only]
enabled = false

[[rules.custom]]
name = "no-weekend-close"
on = ["close"]
command = ["python3", "rules/no_weekend_close.py"]
```

## Supported agents

| Agent | Provider | Status |
|---|---|---|
| Claude Code | `claude` | tested end to end |
| Codex CLI | `codex` | built from its documentation, not tested yet |
| Gemini CLI | `gemini` | built from its documentation, not tested yet |
| Others | [custom](docs/agents.md#another-agent) | anything that reads a prompt from stdin |

## Commands

| | |
|---|---|
| Items | `create` `list` `ready` `show` `claim` `release` `note` `close` `reopen` |
| Teamwork | `ask` `inspect` `board` `inbox` `brief` |
| Reminders | `promise` `keep` `await` |
| Automation | `run` `land` `watch` `tick` `notify` `retry` |
| Setup | `init` `doctor` `account` `rules` `bd` |

All commands support `--json`. See `twinrally <command> --help`.

## Storage

Items are stored in [Beads](https://github.com/gastownhall/beads) (tested with 1.3.4 and 1.4.2) or in a single SQLite file
(`store = "sqlite"`), which needs no extra install.

## Documentation

- [How it works](docs/how-it-works.md)
- [Rules](docs/rules.md)
- [Agents and accounts](docs/agents.md)
- [Security](SECURITY.md)
- [Contributing](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)

## Status

Alpha. The settings format may change before 1.0. No telemetry, no server, no account needed.

## License

[MIT](LICENSE). Not affiliated with Beads, Anthropic, OpenAI or Google. See [third-party notices](THIRD_PARTY_NOTICES.md).
