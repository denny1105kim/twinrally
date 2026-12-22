# Agents and accounts

Twinrally starts an agent as a program, gives it the task on standard input, and waits for one small JSON file. That is the whole
contract, so any command-line agent that can edit files will do.

## Built in

| Provider | Command |
|---|---|
| `claude` | `claude -p --permission-mode acceptEdits` |
| `codex` | `codex exec --sandbox workspace-write -` |
| `gemini` | `gemini --approval-mode auto_edit -p "Do the task given on standard input."` |

`model = "..."` in the role adds `--model ...`. The commands let the agent edit files but not run whatever it likes. That is enough:
the check is run by Twinrally, not by the agent. If your agents should run commands themselves, change the command, and read
[SECURITY.md](../SECURITY.md) first:

```toml
[providers.claude]
command = ["claude", "-p", "--permission-mode", "acceptEdits", "--allowedTools", "Bash(npm test)"]
```

## Another agent

```toml
[providers.mine]
command = ["my-agent", "--non-interactive"]
model_flag = "--model"         # leave it out if there is none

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

**When a login runs into its limit**, or is logged out, Twinrally sees it by the words at the end of the output, and only when the agent
failed. The login gets a break of `run.limit_pause_minutes` (30), then it is tried again. The attempt does not count, the unfinished
files stay on the branch of the item, and the next run is told to go on from them. (If several long runs on one item end like this,
they do count: then the words probably mean something else.) Whoever takes over can be another account or another
model. The words are a pattern you can change if your program says it differently:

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
