#!/usr/bin/env python3
"""Refuses to let private details into the repository or into a release file.

Looks into every tracked file, every commit (author, message, content) and, with --dist, into the built packages:
secrets by their known shapes, private addresses, home folders, e-mail addresses, compiled files.
`--words FILE` adds your own list, one word per line. Keep that list OUTSIDE the repository: it is itself a secret.

    python3 scripts/leakcheck.py [--dist dist] [--words ~/private-words.txt]
"""

from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ALLOWED_MAIL = re.compile(
    rb"^(?:[\w.+-]+@(?:[\w-]+\.)*(?:invalid|localhost|example\.(?:com|org))|git@github\.com|[\w.+-]+@users\.noreply\.github\.com|a@b)$",
    re.I,
)
PATTERNS = {
    "private key": rb"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "cloud or API key": rb"\b(?:AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{36,}"
    rb"|github_pat_[A-Za-z0-9_]{40,}|xox[abprs]-[A-Za-z0-9-]{10,}|glpat-[A-Za-z0-9_-]{20,}|npm_[A-Za-z0-9]{36}"
    rb"|pypi-[A-Za-z0-9_-]{40,})",
    "token in a URL": rb"\b[a-z][a-z0-9+.-]*://[^/\s:@\"'<>{}$]+:[^/\s@\"'<>{}$]+@",
    "webhook address": rb"hooks\.slack\.com/services/T|discord(?:app)?\.com/api/webhooks/\d",
    "private network address": rb"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b",
    "home folder": rb"(?:/home/|/Users/)(?!runner\b|you\b|user\b)[A-Za-z0-9._-]+",
}
MAIL = re.compile(rb"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b", re.I)


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def look(where: str, data: bytes, words: list[bytes]) -> list[str]:
    found = []
    if where.endswith((".pyc", ".db", ".sqlite")) or b"\0" in data[:4000]:
        found.append(f"{where}: a compiled or binary file; those carry paths and names nobody reads")
    for name, pattern in PATTERNS.items():
        if match := re.search(pattern, data):
            line = data[: match.start()].count(b"\n") + 1
            found.append(f"{where}:{line}: {name}")  # what was found is not printed: CI logs are public
    for match in MAIL.finditer(data):
        if not ALLOWED_MAIL.match(match.group(0)):
            found.append(f"{where}:{data[: match.start()].count(chr(10).encode()) + 1}: e-mail address")
            break
    lower = data.lower()
    for number, word in enumerate(words, 1):
        if re.search(rb"(?<![a-z0-9])" + re.escape(word) + rb"(?![a-z0-9])", lower):
            line = lower[: lower.index(word)].count(b"\n") + 1
            found.append(f"{where}:{line}: private word number {number}")
    return found


def packages(folder: Path):
    for path in sorted(folder.iterdir()):
        if path.suffix == ".whl":
            with zipfile.ZipFile(path) as archive:
                yield from ((f"{path.name}!{name}", archive.read(name)) for name in archive.namelist())
        elif path.name.endswith(".tar.gz"):
            with tarfile.open(fileobj=io.BytesIO(path.read_bytes())) as archive:
                for member in archive.getmembers():
                    if member.isfile():
                        yield f"{path.name}!{member.name}", archive.extractfile(member).read()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--words", type=Path)
    args = parser.parse_args()
    words = []
    if args.words:
        lines = args.words.read_text(encoding="utf-8").splitlines()
        words = [w.strip().lower().encode() for w in lines if w.strip() and not w.startswith("#")]
    found: list[str] = []
    names = [name.decode() for name in git("ls-files", "-z").split(b"\0") if name]
    for name in names:
        if Path(name).is_file():
            found += look(name, Path(name).read_bytes(), words)
        found += look(f"the file name {name}", name.encode(), words)
    commits = 0
    if subprocess.run(["git", "rev-parse", "--quiet", "--verify", "HEAD"], capture_output=True, check=False).returncode == 0:
        # Removing a secret in a later commit does not remove it: every version that ever existed is read.
        commits = len(git("rev-list", "--all").split())
        found += look("the history (authors and messages)", git("log", "--all", "--format=%an%n%ae%n%cn%n%ce%n%B"), words)
        for line in git("rev-list", "--all", "--objects").decode(errors="replace").splitlines():
            blob, _, name = line.partition(" ")
            if name and git("cat-file", "-t", blob).strip() == b"blob":
                found += look(f"{name} (version {blob[:10]})", git("cat-file", "blob", blob), words)
    if args.dist:
        for name, data in packages(args.dist):
            found += look(name, data, words)
    for line in sorted(set(found)):
        print(line)
    print(f"leakcheck: {len(names)} files, {commits} commits, {len(words)} private words: ", end="")
    print("clean" if not found else f"{len(set(found))} findings")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
