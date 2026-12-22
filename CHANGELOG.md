# Changelog

## 0.1.0

First public version.

- Items in Beads (1.3.4 to 1.4.2) or in one SQLite file
- Crews of builders, inspectors and people; `solo`, `pair` and `squad` to start from
- Agents in parallel, each in its own git worktree: Claude Code, Codex CLI, Gemini CLI, or any program
- Proof instead of promises: checks run by Twinrally, inspection by another role, a merge queue that checks again
- Accounts: a login per role, a switch without a restart, another maker as a fallback, and unfinished work that survives a limit
- `twinrally brief`: the handover for a new session
- Watches that turn a red check into one item, and questions between roles
- Ten built-in rules, custom rules as programs, and a count of which ones fire
- A benchmark on 69 real SymPy issues, with all results
- Reminders and notifications with a cooldown: tmux, webhook, file, command
