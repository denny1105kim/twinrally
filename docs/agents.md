# Agents and accounts

Twinrally starts an agent as a program, gives it the task on standard input, and waits for one small JSON file. That is the whole
contract, so any command-line agent that can edit files will do.

## Built in

| Provider | Command |
|---|---|
| `claude` | `claude -p --permission-mode acceptEdits` |
| `codex` | `codex exec --sandbox workspace-write -` |
| `gemini` | `gemini --approval-mode auto_edit -p "Do the task given on standard input."` |

`model = "..."` in the role adds `--model ...`. The commands let the agent edit files but not run anything. That is enough: the check
is run by Twinrally, not by the agent.

It is slower, though: a builder learns that its tests fail only from the next attempt. With `agents_run_checks = true` under `[run]`
a builder may run the check of its item itself. Claude Code is then started with `--allowedTools "Bash(<the check>)"`; Codex CLI
runs commands in its own sandbox already; for Gemini CLI nothing is passed on. Know what you switch on: the rules about paths look at
the files after the agent has stopped, so with this setting an agent can run what it has just written, a changed test script
included, before any rule saw it. The inspector is never given this: it reads what somebody else wrote. A check whose command holds
quotes, a star or brackets is not passed on, and the option is put at the end of the command, so set `allow_flag = []` for a
provider whose command is a wrapper of your own.

If your agents should run more than that, change the command, and read [SECURITY.md](../SECURITY.md) first:

```toml
[providers.claude]
command = ["claude", "-p", "--permission-mode", "acceptEdits", "--allowedTools", "Bash(npm test)"]
```

## Another agent

```toml
[providers.mine]
command = ["my-agent", "--non-interactive"]
model_flag = "--model"         # leave it out if there is none
allow_flag = ["--allow", "{command}"]   # how it is told that it may run the check; leave it out if it cannot be told

[roles.builder]
provider = "mine"
```

If it takes the task only as an argument or a file, put a few lines of shell in between:

```sh
#!/bin/sh
# rules/my-agent.sh - used as: command = ["sh", "rules/my-agent.sh"]
task=$(mktemp) && cat > "$task" && exec my-agent --task-file "$task"
```

Commands run in the worktree of the item, so paths to your own scripts work when the script is in git.

## Accounts

An account is a folder in which the agent program keeps one login. Twinrally starts the agent with the variable that points there:

| Provider | Variable | Keys that are not passed on |
|---|---|---|
| `claude` | `CLAUDE_CONFIG_DIR` | `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` |
| `codex` | `CODEX_HOME` | `OPENAI_API_KEY`, `CODEX_API_KEY` |
| `gemini` | `GEMINI_CLI_HOME` | `GEMINI_API_KEY`, `GOOGLE_API_KEY` |

The last column matters for your bill: a key in your shell would win over the login you chose. Without an `account`, a role runs
exactly as the program does in your terminal, keys included. The folder also holds the settings and history of the program, so a new
account starts with none of your settings.

Which login a role gets, first match wins: `twinrally account use NAME --for ROLE`, `twinrally account use NAME`, `account` in the
settings, your normal login. If that one is on a break, the first `fallback` that is not. `account use` is kept in `.twinrally/`, so it
changes this machine and not the settings of the team. A provider's own name stands for its normal login: `account use claude`.
`twinrally account reset` forgets these choices again, with `--for ROLE` for one role only.

A login that cannot be used is passed over like one on a break: its program is not installed, or its account has no folder yet.
`twinrally account` says which, and the run says so when another login steps in. No builder starts while its inspector has no
login, so nothing is built that nobody could inspect.

**When a login runs into its limit**, or is logged out, Twinrally sees it by the words at the end of the output, and only when the agent
failed. The login gets a break of `run.limit_pause_minutes` (30), then it is tried again. The attempt does not count, the unfinished
files stay on the branch of the item, and the next run is told to go on from them. (If several long runs on one item end like this,
they do count: then the words probably mean something else. And when a login has worked for the same role since an item last sent
it on a break, the next such end of that item is a failure of the item, and the login stays in use. To let that show, the item
that caused a break starts behind the others the next time.) Whoever takes over can be
another account or another model, and with a fallback in line it takes over at once, also in a `run --once`.

We did not reach a real usage limit on purpose. The patterns are tested against what Claude Code, Codex CLI and Gemini CLI print,
as their users have reported it, and against agents that only write about rate limits or logins. They are patterns you can change if
your program says it differently:

```toml
[providers.mine]
command = ["my-agent"]
home_var = "MY_AGENT_HOME"      # needed for accounts
login = ["my-agent", "login"]   # needed for `account login`
limit_pattern = "out of credits"
login_pattern = "session expired"
```

**Sessions you talk to** are yours to start; Twinrally cannot move them. Open the new one and let it read the handover:

```bash
export TWINRALLY_ROLE=lead
CLAUDE_CONFIG_DIR=~/.claude-private claude "Run 'twinrally brief' and go on from there."
```

What a session knows but never wrote down is lost with it. That is why `twinrally note ID "STATE: ..."` after each step is worth it.

## What the agent writes

In the top folder of its worktree, `.twinrally-result.json`:

```json
{"status": "done", "summary": "what changed and why"}
{"status": "ask", "role": "inspector", "question": "a question that can be answered without seeing the screen"}
{"status": "blocked", "summary": "what is missing and who could give it"}
```

An inspector writes `.twinrally-review.json`:

```json
{"verdict": "approve", "reasons": "..."}
{"verdict": "reject", "reasons": "what is wrong, with file and line"}
```

Twinrally tells the agent all of this in the task. You do not have to teach it. A missing or broken file is a failed attempt.

## People and agents you talk to

A role without a `provider` is a person, or an agent session you started yourself. It uses the same commands (`twinrally inbox`,
`claim`, `note`, `close`, ...). `twinrally init` writes a short instruction block into `AGENTS.md`, and into `CLAUDE.md` and
`GEMINI.md` if they exist.

```toml
[roles.lead]
notify = "tmux"                # or webhook, file, command, stdout
target = "work:0.1"            # session and pane; for a webhook: the NAME of the variable that holds the address
```
