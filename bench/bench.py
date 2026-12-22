"""Does an inspector keep wrong code out? Twinrally fixes real SymPy issues; the project's own tests for the fix decide.

    python bench/bench.py fetch DATA
    python bench/bench.py run DATA OUT --count 30 --builder haiku --inspector sonnet
    python bench/bench.py report OUT/results.json

Each issue of SWE-bench Verified becomes one item in a repository of its own. Its check runs the tests the project had at that
time. The tests written for the fix stay outside; they score every version afterwards. The first version that passed the check
is what would have been merged without an inspector. See bench/README.md.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ATTEMPTS = 3
TEST_TIMEOUT_S = 900
ROWS = (
    "https://datasets-server.huggingface.co/rows?dataset=princeton-nlp%2FSWE-bench_Verified"
    "&config=default&split=test&offset={}&length=100"
)
TASK = """{issue}

---
This is an issue from the SymPy project. Fix it in the code and add a test for it. `python bin/test FILE` runs one test file, for
example {files}. Nobody can answer questions about it: decide yourself.
"""
LOOK = (
    "Look for what breaks for the user. You can run commands: reproduce the problem of the task, then try the cases next to it. "
    "Name file and line. Reject only with an input that fails, or a reason you are sure of."
)
CHECK = r'''"""Runs the tests the project already had. Fails when one of them breaks, or when a new test fails."""
import json, os, pathlib, re, subprocess, sys

told = json.loads(pathlib.Path("bench_check.json").read_text())
command = told["room"] if "IN_ROOM" in os.environ else [p.replace("TREE", os.getcwd()) for p in told["sandbox"]]
run = subprocess.run([*command, *told["files"]], capture_output=True, text=True)
seen = dict(re.findall(r"^(test_\w+) (ok|[A-Za-z])\b", run.stdout, re.M))
bad = [name for name, state in seen.items() if state in ("F", "E") and name not in told["broken"]]
bad += [name for name in told["passing"] if name not in seen]
if bad:
    print(run.stdout[-3000:], run.stderr[-1000:])
    sys.exit("failed or missing: " + ", ".join(sorted(set(bad))[:20]))
print(f"{sum(state == 'ok' for state in seen.values())} tests pass")
'''


def sh(*command: str, cwd: Path | None = None, fine: tuple[int, ...] = (0,), given: str | None = None) -> str:
    done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, input=given)
    if done.returncode not in fine:
        raise RuntimeError(f"{' '.join(command[:5])} failed: {done.stdout[-600:]}{done.stderr[-600:]}")
    return done.stdout


def fetch(args) -> None:
    data = Path(args.data)
    data.mkdir(parents=True, exist_ok=True)
    rows = []
    for offset in range(0, 500, 100):
        with urllib.request.urlopen(ROWS.format(offset), timeout=60) as answer:
            rows += [r["row"] for r in json.load(answer)["rows"]]
    rows = [r for r in rows if r["repo"] == "sympy/sympy"]
    (data / "tasks.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    if not (data / "sympy.git").exists():
        sh("git", "clone", "-q", "--bare", "https://github.com/sympy/sympy.git", str(data / "sympy.git"))
    if not (data / "venv").exists():  # the Python the data set uses for this project
        sh("uv", "venv", "-q", "--python", "3.9", str(data / "venv"))
        sh("uv", "pip", "install", "-q", "--python", str(data / "venv/bin/python"), "mpmath==1.3.0")
    print(f"{len(rows)} tasks")


# -- closed rooms -------------------------------------------------------------------------------------------------------


def pythons(data: Path) -> list[Path]:
    """The folders the old Python lives in."""
    base = Path(sh(str(data / "venv/bin/python"), "-c", "import sys; print(sys.base_prefix)").strip())
    return [data.resolve() / "venv", *{base, base.resolve()}]


def sandbox(data: Path) -> list[str]:
    """How tests run: the tree is read-only, no network, none of your files."""
    command = ["bwrap", "--ro-bind", "/usr", "/usr"]
    for name in ("lib", "lib64", "bin"):
        command += ["--symlink", f"usr/{name}", f"/{name}"]
    command += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--ro-bind", "TREE", "/tree", "--chdir", "/tree"]
    for path in pythons(data):
        command += ["--ro-bind", str(path), str(path)]
    command += ["--unshare-all", "--die-with-parent", "--clearenv", "--setenv", "PYTHONDONTWRITEBYTECODE", "1"]
    command += ["--setenv", "PYTHONWARNINGS", "ignore", "--setenv", "PATH", "/usr/bin"]
    return [*command, str(data.resolve() / "venv/bin/python"), "bin/test", "-C", "--verbose"]


def room(data: Path, repo: Path, args) -> list[str]:
    """How an agent runs: any command, but your home folder is empty except for the login, and only the repository and a
    temporary folder can be written."""
    home = Path.home()
    program = Path(os.path.realpath(shutil.which("claude")))
    command = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", str(home)]
    for path in (home / ".claude", home / ".claude.json", repo):
        command += ["--bind", str(path), str(path)]
    extra = [Path(p).resolve() for p in (*args.show, *([args.settings] if args.settings else []))]
    for path in (program, *pythons(data), *extra):
        command += ["--ro-bind", str(path), str(path)]
    command += ["--unshare-pid", "--die-with-parent", "--clearenv"]
    settings = {"HOME": home, "PATH": f"{data.resolve()}/venv/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "IN_ROOM": 1}
    settings |= {"PYTHONDONTWRITEBYTECODE": 1, "PYTHONWARNINGS": "ignore", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": 1}
    for name, value in settings.items():
        command += ["--setenv", name, str(value)]
    return [*command, str(program)]


# -- trees and tests ----------------------------------------------------------------------------------------------------


def tree(data: Path, commit: str, folder: Path) -> Path:
    """The project at that commit, without its history: the fix is in there."""
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    packed = subprocess.run(["git", "--git-dir", str(data / "sympy.git"), "archive", commit], capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(folder)], input=packed.stdout, check=True)
    return folder


def patch(folder: Path, text: str) -> None:
    if text.strip():
        sh("patch", "-p1", "--no-backup-if-mismatch", "--silent", cwd=folder, given=text)


def test(data: Path, folder: Path, files: list[str]) -> dict[str, str]:
    command = [part.replace("TREE", str(folder.resolve())) for part in sandbox(data)]
    there = [name for name in files if (folder / name).exists()]
    try:
        run = subprocess.run([*command, *there], capture_output=True, text=True, timeout=TEST_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {}
    return dict(re.findall(r"^(test_\w+) (ok|[A-Za-z])\b", run.stdout, re.M))


def facts(data: Path, row: dict) -> dict:
    """Can this machine judge the task? The real fix has to pass and the old code has to fail."""
    kept = data / "facts" / f"{row['instance_id']}.json"
    if kept.exists():
        return json.loads(kept.read_text(encoding="utf-8"))
    files = re.findall(r"^\+\+\+ b/(\S*test_\S+\.py)$", row["test_patch"], re.M)
    folder = data / "facts" / row["instance_id"]
    asked, stay = json.loads(row["FAIL_TO_PASS"]), json.loads(row["PASS_TO_PASS"])
    before = test(data, tree(data, row["base_commit"], folder), files)
    patch(folder, row["test_patch"])
    old = test(data, folder, files)
    patch(folder, row["patch"])
    fixed = test(data, folder, files)
    shutil.rmtree(folder)
    told = {
        "good": bool(asked) and all(fixed.get(n) == "ok" for n in asked) and any(old.get(n) != "ok" for n in asked),
        "files": files,
        "passing": sorted(n for n, state in before.items() if state == "ok"),
        "broken": sorted(n for n, state in before.items() if state in ("F", "E")),
        "must_pass": sorted({*asked, *(n for n in stay if fixed.get(n) == "ok")}),
    }
    kept.write_text(json.dumps(told), encoding="utf-8")
    return told


def score(data: Path, row: dict, told: dict, change: str, folder: Path) -> list[str]:
    """The tests of the real fix that this version fails. Its own tests do not count."""
    try:
        patch(tree(data, row["base_commit"], folder), change)
        patch(folder, row["test_patch"])
        seen = test(data, folder, told["files"])
        return [name for name in told["must_pass"] if seen.get(name) != "ok"]
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# -- one task -----------------------------------------------------------------------------------------------------------


def twinrally(repo: Path, *words: str) -> str:
    fine = (0, 1) if words[0] == "run" else (0,)  # 1: an item failed, which is a result here
    return sh(sys.executable, "-m", "twinrally", "--role", "lead", *words, cwd=repo, fine=fine)


def config(data: Path, repo: Path, args) -> str:
    def agent(model: str) -> str:
        command = [*room(data, repo, args), "-p", "--model", model, "--permission-mode", "acceptEdits", "--allowedTools", "Bash"]
        command += ["--setting-sources", "local", "--disable-slash-commands", "--strict-mcp-config", "--no-session-persistence"]
        command += ["--settings", str(Path(args.settings).resolve())] if args.settings else []
        return json.dumps([*command, "--output-format", "json"])

    return f"""[project]
store = "sqlite"

[providers.builds]
command = {agent(args.builder)}

[providers.inspects]
command = {agent(args.inspector)}

[roles.lead]

[roles.builder]
provider = "builds"
inspector = "inspector"

[roles.inspector]
provider = "inspects"
instructions = {json.dumps(LOOK)}

[checks.project]
command = ["python3", "bench_check.py"]
timeout = {TEST_TIMEOUT_S}

[run]
timeout_minutes = 40
base = "main"

[rules.attempts]
max = {ATTEMPTS}

[rules.protected_paths]
paths = ["twinrally.toml", ".twinrally/**", "bench_check.json"]
"""


def change_at(repo: Path, ref: str) -> str:
    """What the agent changed in the code. Tests are left out: the project's own ones decide."""
    first = sh("git", "rev-list", "--max-parents=0", "main", cwd=repo).split()[0]
    return sh("git", "diff", f"{first}..{ref}", "--", "sympy", ":(exclude,glob)**/tests/**", cwd=repo)


def solve(data: Path, out: Path, row: dict, args) -> dict:
    name = row["instance_id"].split("__")[-1]
    told = facts(data, row)
    repo = tree(data, row["base_commit"], out / "repos" / name)
    settings = {k: told[k] for k in ("files", "passing", "broken")}
    settings |= {"room": ["python", "bin/test", "-C", "--verbose"], "sandbox": sandbox(data)}
    (repo / "bench_check.py").write_text(CHECK, encoding="utf-8")
    (repo / "bench_check.json").write_text(json.dumps(settings), encoding="utf-8")
    (repo / "twinrally.toml").write_text(config(data, repo.resolve(), args), encoding="utf-8")
    with (repo / ".gitignore").open("a", encoding="utf-8") as ignore:
        ignore.write("\n.twinrally/\n__pycache__/\n")
    sh("git", "init", "-q", "-b", "main", ".", cwd=repo)
    sh("git", "config", "user.name", "bench", cwd=repo)
    sh("git", "config", "user.email", "bench@localhost", cwd=repo)
    sh("git", "add", "-A", cwd=repo)
    sh("git", "commit", "-q", "-m", "SymPy", cwd=repo)
    issue = row["problem_statement"].strip()
    text = TASK.format(issue=issue, files=" ".join(told["files"]))
    made = twinrally(
        repo, "create", issue.splitlines()[0][:120], "-d", text, "--owner", "builder", "--check", "project", "--json"
    )
    item = json.loads(made)["id"]
    entry = {"level": row["difficulty"], "landed": False, "failed": [], "versions": []}
    seen = 0
    for turn in range(1, ATTEMPTS + 1):
        twinrally(repo, "run", "--once")
        shown = json.loads(twinrally(repo, "show", item, "--all", "--json"))
        fresh = [n["text"] for n in shown["notes"][seen:] if "[twinrally:run-failed" in n["text"]]
        seen = len(shown["notes"])
        for note in fresh:
            why = note.split("]", 1)[-1].strip()
            if " rejected it:" in why:
                why = why.split(" rejected it:", 1)[1].strip()
                change = change_at(repo, f"twinrally/{item}")
                entry["versions"].append({"round": turn, "verdict": "rejected", "why": why, "change": change})
            else:
                entry["failed"].append(why.splitlines()[0][:300])  # the rest can name folders of your machine
        if shown["status"] == "closed":
            entry["landed"] = True
            entry["versions"].append({"round": turn, "verdict": "approved", "why": "", "change": change_at(repo, "main")})
            break
    for version in entry["versions"]:
        version["fails"] = score(data, row, told, version["change"], out / "score" / f"{name}-{version['round']}")
    entry["spent"] = spent(repo)
    (out / "tasks" / f"{name}.json").write_text(json.dumps(entry, indent=1), encoding="utf-8")
    words = ["wrong" if v["fails"] else "right" for v in entry["versions"]]
    print(f"{time.strftime('%H:%M')} {name}: {'merged' if entry['landed'] else 'not merged'}, versions {words}", flush=True)
    return entry


def spent(repo: Path) -> dict[str, dict[str, float]]:
    """Time and list price of the agents of one item, as the program reports them."""
    total = {kind: {"usd": 0.0, "seconds": 0.0} for kind in ("builder", "inspector")}
    for log in (repo / ".twinrally" / "runs").glob("*.log"):
        mine = total["inspector" if log.name.endswith(".review.log") else "builder"]
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                told = json.loads(line)
                mine["usd"] += told["total_cost_usd"]
                mine["seconds"] += told["duration_ms"] / 1000
            except (ValueError, TypeError, KeyError):
                pass  # not the report line
    return {kind: {name: round(value, 3) for name, value in mine.items()} for kind, mine in total.items()}


# -- all tasks ----------------------------------------------------------------------------------------------------------


def run(args) -> None:
    for program in ("bwrap", "claude"):
        if not shutil.which(program):
            raise SystemExit(f"{program} is needed; code written by a model must not run unprotected")
    data, out = Path(args.data), Path(args.out).resolve()
    (data / "facts").mkdir(exist_ok=True)
    (out / "tasks").mkdir(parents=True)
    rows = sorted(json.loads((data / "tasks.json").read_text(encoding="utf-8")), key=lambda r: r["instance_id"])
    random.Random(args.seed).shuffle(rows)
    rows = rows[args.skip : args.skip + args.count]

    def one(row):
        try:
            return solve(data, out, row, args)
        except Exception as error:  # one broken task must not end the run, and must not be hidden either
            print(f"{row['instance_id']}: ERROR {error}", flush=True)
            return {"error": str(error)[:500]}

    with ThreadPoolExecutor(args.parallel) as pool:
        usable = [row for row, told in zip(rows, pool.map(lambda r: facts(data, r), rows), strict=True) if told["good"]]
        print(f"{len(usable)} of {len(rows)} tasks can be judged on this machine", flush=True)
        found = dict(zip([r["instance_id"] for r in usable], pool.map(one, usable), strict=True))
    setup = {k: v for k, v in vars(args).items() if k not in ("data", "out", "do", "settings", "show")}
    told = {"setup": setup, "not_judgeable": [r["instance_id"] for r in rows if r not in usable], "tasks": found}
    (out / "results.json").write_text(json.dumps(told, indent=1), encoding="utf-8")
    report([out / "results.json"])


def chance(better: int, worse: int) -> float:
    """Exact McNemar test, two-sided: how likely a split this uneven is if the inspector made no difference."""
    n = better + worse
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(better, worse) + 1)) / 2**n) if n else 1.0


def report(paths: list[Path]) -> None:
    everything = [t for path in paths for t in json.loads(path.read_text(encoding="utf-8"))["tasks"].values()]
    tasks = [t for t in everything if "error" not in t]
    passed = [t for t in tasks if t["versions"]]
    landed = [t for t in tasks if t["landed"]]
    judged = [v for t in tasks for v in t["versions"]]
    wrong = [v for v in judged if v["fails"]]
    right = [v for v in judged if not v["fails"]]
    before = [bool(t["versions"][0]["fails"]) for t in passed]
    after = [bool(t["landed"] and t["versions"][-1]["fails"]) for t in passed]
    kept_out = sum(b and not a for b, a in zip(before, after, strict=True))
    let_in = sum(a and not b for b, a in zip(before, after, strict=True))
    print(f"tasks                              {len(tasks)}  (errors {len(everything) - len(tasks)})")
    print(f"without inspector                  merged {len(passed)}, right {len(passed) - sum(before)}, wrong {sum(before)}")
    print(f"with inspector                     merged {len(landed)}, right {len(landed) - sum(after)}, wrong {sum(after)}")
    print(f"wrong ones kept out / let in       {kept_out} / {let_in}   p = {chance(kept_out, let_in):.3f}")
    print(f"wrong versions rejected            {sum(v['verdict'] == 'rejected' for v in wrong)} of {len(wrong)}")
    print(f"right versions rejected            {sum(v['verdict'] == 'rejected' for v in right)} of {len(right)}")
    for kind in ("builder", "inspector"):
        usd, seconds = (sum(t["spent"][kind][unit] for t in tasks) for unit in ("usd", "seconds"))
        print(f"{kind:<10} list price ${usd:.2f}, {seconds / 60:.0f} agent minutes")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    verbs = parser.add_subparsers(dest="do", required=True)
    verbs.add_parser("fetch").add_argument("data", help="a new folder for the tasks, the project and an old Python")
    one = verbs.add_parser("run")
    one.add_argument("data")
    one.add_argument("out", help="a new folder")
    one.add_argument("--count", type=int, default=30)
    one.add_argument("--skip", type=int, default=0, help="leave out this many, for example the ones a trial has used")
    one.add_argument("--seed", type=int, default=1)
    one.add_argument("--builder", default="haiku")
    one.add_argument("--inspector", default="sonnet")
    one.add_argument("--parallel", type=int, default=4)
    one.add_argument(
        "--settings", default="", help="a Claude Code settings file for every agent, for example with your own hooks"
    )
    one.add_argument("--show", nargs="*", default=[], help="more paths the agents may read, for example what those hooks need")
    verbs.add_parser("report").add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    if args.do == "report":
        report(args.files)
    else:
        {"fetch": fetch, "run": run}[args.do](args)


if __name__ == "__main__":
    main()
