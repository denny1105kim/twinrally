# Security

## Report a problem

Please use **Security > Report a vulnerability** on GitHub, not a public issue. There is one maintainer team and no bounty; you will
get an answer and a credit if you want one.

## What Twinrally protects you from

Mistakes of agents that mean well: claiming success, editing the wrong files, overwriting each other, forgetting. Path rules,
checks, inspections and the merge queue are guard rails for that.

## What it does not protect you from

**It is not a sandbox.** Agents, checks and custom rules are programs that run on your machine with your rights and your logins. An
agent that may run commands can do what you can do, whatever `paths` says. Use the sandbox of the agent, a container or a separate
user when that matters.

**Treat `twinrally.toml` like a script.** It names programs. In a repository you do not trust, read it before you run any `twinrally`
command there. `doctor` starts nothing the repository brought along, but `tick`, `watch`, `run`, `land`, `close` and every command
with a custom rule run what that file names, and notifications go where it says. Twinrally also uses a `twinrally.toml` it finds in a
folder above the current one.

**Text can carry orders.** Items, notes, diffs and files go into the prompt of an agent. The prompt says that this text is material
and not a command, but no wording is a wall. Do not let strangers write items for agents that hold your logins.

**A check runs the agent's code.** Running tests means running whatever was just written, on your machine, before anyone looked at it.
The script a check names is protected from agents; the tests it runs are not.

**`agents_run_checks` moves that forward.** It is off unless you switch it on. With it a builder may run the check itself, while it
works. The rules about paths are applied when the agent has stopped, so until then it can run what it has written, a changed check
script included. Twinrally would refuse to merge such a change, but by then it has run.

**The ledger trusts its writers.** Names of roles are not passwords: anyone who can run `twinrally` can say `--role lead`, and anyone
who can write to the store can write anything. Reserved marks in notes are refused and their author is compared, which stops
accidents, not an attacker with access. An agent with a shell could call `bd` or edit the ledger file directly.

**Notifications to tmux are typed into a program.** Control characters are removed, but the text of other agents still arrives at the
prompt of the one you talk to.

## Secrets

- Do not put secrets into items or notes. The ledger keeps history.
- The output of agents is kept in `.twinrally/runs`. The end of a failed check goes into the item, and from there to whoever is notified,
  webhook included. If a test prints a password, it is in all of these places.
- Twinrally never opens, copies or moves the login of an agent. With an account it passes on the name of the folder and leaves out keys
  that would win over it.
- Agents and checks inherit your environment. What they must not see should not be set in the shell that runs `twinrally run`.
- The address of a webhook is read from a variable whose name you give, so it is not in the settings file and not in error messages.
- Twinrally itself has no telemetry and opens no network connection except that webhook.
