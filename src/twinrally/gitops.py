"""The few git actions the runner and the lander need. They never touch the files of a checkout you work in."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .model import TwinrallyError

# Agents commit without a person at the keyboard: nobody could type the passphrase of a signing key.
QUIET = ["-c", "commit.gpgsign=false", "-c", "core.quotepath=off"]
NOBODY = ["-c", "user.name=twinrally", "-c", "user.email=twinrally@localhost"]


class GitError(TwinrallyError):
    pass


def git(folder: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    done = subprocess.run(
        ["git", *args],
        cwd=folder,
        capture_output=True,
        text=True,
        errors="replace",
        stdin=subprocess.DEVNULL,
        check=False,
    )
    if check and done.returncode:
        raise GitError(f"git {args[0]}: {(done.stderr.strip() or done.stdout.strip())[:400]}")
    return done


def rev(folder: Path, name: str) -> str:
    done = git(folder, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", check=False)
    return done.stdout.strip() if done.returncode == 0 else ""


def identity(folder: Path) -> list[str]:
    """Options for a commit: your name if git knows it."""
    return QUIET if git(folder, "config", "user.email", check=False).stdout.strip() else [*QUIET, *NOBODY]


def add_worktree(root: Path, path: Path, base: str, branch: str = "", resume: bool = False) -> None:
    """A folder at `base`: detached, on a new `branch`, or with `resume` on the branch that `base` names."""
    remove_worktree(root, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # --force: a folder that vanished without `worktree remove` is still registered. (`prune` would also hit your own.)
    git(
        root,
        "worktree",
        "add",
        "--force",
        "--quiet",
        *(["-b", branch] if branch else [] if resume else ["--detach"]),
        str(path),
        base,
    )


def remove_worktree(root: Path, path: Path) -> None:
    """Only for folders Twinrally made: they all live below .twinrally/worktrees."""
    if ".twinrally" not in path.parts:
        raise GitError(f"refusing to remove {path}: it is not a Twinrally worktree")
    if path.exists():
        git(root, "worktree", "remove", "--force", str(path), check=False)
        shutil.rmtree(path, ignore_errors=True)


def commit_all(folder: Path, message: str) -> bool:
    git(folder, "add", "--all")
    if git(folder, "diff", "--cached", "--quiet", check=False).returncode == 0:
        return False
    git(folder, *identity(folder), "commit", "--quiet", "--no-verify", "-m", message)
    return True


def changed_files(folder: Path, base: str) -> list[str]:
    """Files that differ from the point where the branch left `base`. Both names of a rename are listed."""
    out = git(folder, "diff", "--name-only", "--no-renames", "-z", f"{base}...HEAD").stdout
    return [name for name in out.split("\0") if name]


def checkout_of(root: Path, branch: str) -> Path | None:
    for block in git(root, "worktree", "list", "--porcelain").stdout.split("\n\n"):
        lines = block.splitlines()
        if f"branch refs/heads/{branch}" in lines:
            return Path(lines[0].removeprefix("worktree "))
    return None


def can_advance(root: Path, branch: str) -> None:
    """Say no before an expensive check runs, not after it."""
    where = checkout_of(root, branch)
    if where and git(where, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise GitError(f"{branch} is checked out in {where} with uncommitted changes; commit or stash them, then land again")


def advance(root: Path, branch: str, new: str, old: str) -> None:
    """Move `branch` from `old` to `new`, a descendant. A checkout of it follows, but never over files of yours."""
    if rev(root, branch) != old:
        raise GitError(f"{branch} moved while the merge was checked; it is tried again next time")
    can_advance(root, branch)
    where = checkout_of(root, branch)
    if where is None:
        git(root, "update-ref", f"refs/heads/{branch}", new, old)
        return
    # Git protects untracked files, but it overwrites ignored ones (a local .env!) without a word.
    added = git(root, "diff", "--name-only", "--no-renames", "--diff-filter=A", "-z", old, new).stdout.split("\0")
    yours = [name for name in added if name and os.path.lexists(where / name)]
    if yours:
        raise GitError(f"it would overwrite files of yours in {where}: {', '.join(yours[:5])}")
    git(where, "merge", "--quiet", "--ff-only", new)
