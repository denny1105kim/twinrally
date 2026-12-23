<p align="center">
  <img src="https://raw.githubusercontent.com/denny1105kim/twinrally/main/docs/banner.svg" alt="Twinrally: one agent builds, the other inspects" width="100%">
</p>

<p align="center">
  <a href="https://github.com/denny1105kim/twinrally/actions/workflows/ci.yml"><img src="https://github.com/denny1105kim/twinrally/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/twinrally/"><img src="https://img.shields.io/pypi/v/twinrally?color=3776ab" alt="PyPI"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab" alt="Python 3.11+">
  <a href="https://github.com/denny1105kim/twinrally/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-2ea44f" alt="MIT license"></a>
</p>

<p align="center">English · <a href="https://github.com/denny1105kim/twinrally/blob/main/README.ko.md">한국어</a></p>

**Two coding agents on one repository.** One builds, the other inspects. The work goes back and forth until your tests pass and the
inspector agrees, and only then is it merged. A usage limit, a switch of accounts or a crash does not cost you the work: the next
agent goes on from where the last one stopped. Works with Claude Code, Codex CLI, Gemini CLI or any command-line agent.

<p align="center">
  <img src="https://raw.githubusercontent.com/denny1105kim/twinrally/main/docs/demo.svg" alt="Recording of a run: the inspector rejects a change, the builder fixes it, it is merged" width="88%">
  <br><sub>A real run, shortened: Claude Haiku builds, Claude Sonnet inspects.</sub>
</p>

## Quick start

You need Python 3.11+, git, and one agent that is installed and logged in. Linux and macOS.

**1. Install**

```bash
pip install twinrally
```

**2. Set up your repository**

```bash
cd your-repository
twinrally init --crew pair       # you, a builder and an inspector
```

Open `twinrally.toml` and put your test command under `[checks.unit]`. Then:

```bash
git add -A && git commit -m "Add Twinrally"
twinrally doctor                 # is everything in place?
```

**3. Hand out work**

```bash
export TWINRALLY_ROLE=lead
twinrally create "Login fails for names with spaces" --owner builder --check unit
twinrally run --once             # work until nothing is left to start
twinrally board                  # who is doing what
```

> [!NOTE]
> Agents cost money and change files. Start with one item, or look first with `twinrally run --dry-run`. Finished work lands on your
> local base branch. Nothing is ever pushed.

## How it works

<p align="center">
  <img src="https://raw.githubusercontent.com/denny1105kim/twinrally/main/docs/flow.svg" alt="The builder hands work to your tests, then to the inspector; failures and rejections go back to the builder" width="88%">
</p>

Twinrally runs the tests itself, so "all tests pass" is a fact and not a claim. Approved work goes through a merge queue, where the
tests run once more on the merged result.
[More about how it works](https://github.com/denny1105kim/twinrally/blob/main/docs/how-it-works.md)

**Tried with real agents.** Every one of these was run with Claude Code, not only with a fake: build, reject, fix, merge; a
question to the other agent and its answer; an account that is logged out, and a switch to another; Ctrl-C and a killed runner in the
middle of the work; a person as inspector. What we could not try on purpose is a real usage limit. That path is tested against the
messages users of the three programs have reported. [What breaks, and what happens then](https://github.com/denny1105kim/twinrally/blob/main/docs/how-it-works.md#what-survives-a-crash)

**How much does the inspector help?** We measured it on 69 real SymPy issues, with Claude Haiku building and Claude Sonnet
inspecting. It sent back six changes; by our own check, four of them came back better and none worse. But most changes that fail
the project's own later tests got past it: 17 without an inspector, 16 with one. It is a second reader, not a replacement for good
tests.
[Method and all results](https://github.com/denny1105kim/twinrally/blob/main/bench/README.md)

## Features

| Feature | What it does |
|---|---|
| **Builder and inspector** | Nothing is merged before a second agent, or you, approved it. |
| **Nothing is lost** | After a usage limit, a logged-out account, Ctrl-C or a killed runner, the next agent goes on from the files that were written. |
| **Account switching** | Change the login while agents run, or name another agent that steps in at a limit. |
| **Questions** | An agent can ask another role, and goes on from its work when the answer is there. |
| **Parallel work** | Every item has its own git worktree. Finished work is merged one at a time. |
| **Your rules** | Eleven built-in rules to tune or turn off, and your own as small scripts. |
| **Scheduled checks** | A check that fails twice in a row opens one item, not ten. |
| **Notifications** | tmux, webhook, file, or any command. |

| Agent | Provider | Status |
|---|---|---|
| Claude Code | `claude` | tested end to end |
| Codex CLI | `codex` | built from its documentation, not tested yet |
| Gemini CLI | `gemini` | built from its documentation, not tested yet |
| Others | [your own](https://github.com/denny1105kim/twinrally/blob/main/docs/agents.md#another-agent) | anything that reads a prompt from stdin |

## Configuration

Everything is in `twinrally.toml`.

<details>
<summary><b>Roles</b>: who works, with which model</summary>

A role without a provider is a person.

```toml
[roles.builder]
provider = "claude"
model = "haiku"
wip = 2                      # items at the same time
inspector = "inspector"
paths = ["src/**"]           # files this role may change

[roles.inspector]
provider = "codex"
```

</details>

<details>
<summary><b>Accounts</b>: switch the login without losing work</summary>

```toml
[accounts.work]
provider = "claude"
home = "~/.claude-work"

[roles.builder]
provider = "claude"
account = "work"
fallback = ["codex"]         # steps in when the usage limit is reached
```

```bash
twinrally account login work     # once
twinrally account use work       # switch, no restart needed
twinrally brief                  # handover for a new session
```

A fallback has to be a different provider. Twinrally does not rotate several accounts of one provider automatically.

</details>

<details>
<summary><b>Rules</b>: change them, turn them off, add your own</summary>

Your own rule is any program. It gets JSON on stdin and exits with 2 to refuse.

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

</details>

<details>
<summary><b>Storage</b>: Beads or SQLite</summary>

Items live in [Beads](https://github.com/gastownhall/beads) (tested with 1.3.4 and 1.4.2), or in one SQLite file with
`store = "sqlite"`, which needs no extra install.

</details>

<details>
<summary><b>All commands</b></summary>

| Area | Commands |
|---|---|
| Items | `create` `list` `ready` `show` `claim` `release` `note` `close` `reopen` |
| Teamwork | `ask` `inspect` `board` `inbox` `brief` |
| Reminders | `promise` `keep` `await` |
| Automation | `run` `land` `watch` `tick` `notify` `retry` |
| Setup | `init` `doctor` `account` `rules` `bd` |

Leave out `--once` to keep `twinrally run` going, with `twinrally tick --every 60` next to it for reminders and scheduled checks.
All commands support `--json`.

</details>

## Documentation

[How it works](https://github.com/denny1105kim/twinrally/blob/main/docs/how-it-works.md) ·
[Rules](https://github.com/denny1105kim/twinrally/blob/main/docs/rules.md) ·
[Agents and accounts](https://github.com/denny1105kim/twinrally/blob/main/docs/agents.md) ·
[Benchmark](https://github.com/denny1105kim/twinrally/blob/main/bench/README.md) ·
[Security](https://github.com/denny1105kim/twinrally/blob/main/SECURITY.md) ·
[Contributing](https://github.com/denny1105kim/twinrally/blob/main/CONTRIBUTING.md) ·
[Changelog](https://github.com/denny1105kim/twinrally/blob/main/CHANGELOG.md)

Alpha: the settings format may change before 1.0. No telemetry, no server, no sign-up.

[MIT](https://github.com/denny1105kim/twinrally/blob/main/LICENSE). Not affiliated with Beads, Anthropic, OpenAI or Google.
[Third-party notices](https://github.com/denny1105kim/twinrally/blob/main/THIRD_PARTY_NOTICES.md)
