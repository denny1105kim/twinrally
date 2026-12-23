# Changelog

## 0.2.0

Found by running the less travelled paths with real agents, and by three more reviews.

- An agent that asks a question goes on from the files it had written, instead of starting again
- A killed runner no longer leaves agents behind that write into the worktree of the next one
- Whatever step a runner is killed in, the next run frees what it held: an approved item, a half-filed question, a claim
- Files that tools generate (`__pycache__`, `node_modules` and the like) are removed before an agent's work is committed. Inspectors
  sent good work back for them
- A login whose program is not installed, or whose account has no folder yet, is passed over like one on a break. The run says so
  when another login steps in, and nothing is built that nobody could inspect
- Limits of Gemini CLI are recognised. An agent that only writes about rate limits or logins is not taken for one that ran into
  them, and an item that sends a login on a break again although it worked for others in between counts as failed instead
- With `--once`, a fallback steps in within the same run
- New, and off unless you switch it on: `agents_run_checks = true` lets a builder run the check of its item itself (Claude Code)
- `twinrally account reset`. `account use` works for a provider that is only a fallback. The output says `paused` and `asked`
- One item that cannot be closed no longer holds up the merge queue, and a reopened item that waits for a dated read is not closed by it
- Short answers to questions are accepted. Work that waits for its inspector or for the merge cannot be closed or parked past them

Settings: `limit_pause_minutes` below 1, and a `limit_pattern` or `login_pattern` that matches ordinary text, are refused now.
`401 unauthorized` and `invalid api key` alone are no longer taken for a lost login. For Codex CLI and Gemini CLI a lost login is
recognised only by the words in `login_pattern`; set it if your version says it differently.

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
