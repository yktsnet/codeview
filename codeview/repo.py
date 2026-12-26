"""repo — Git repository scanning and blob extraction."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import config


def repos() -> list[tuple[str, Path]]:
    """Return the repositories to scan as (group name, path)."""
    found = []
    cfg = config.load()
    for root in cfg.roots:
        if root.path is not None:
            if (root.path / ".git").is_dir():
                found.append((root.group, root.path))
            continue
        if not root.children.is_dir():
            continue
        for path in sorted(root.children.iterdir()):
            if path.name.startswith(".") or path.name in cfg.skip_dirs:
                continue
            if (path / ".git").is_dir():
                found.append((root.group, path))
    return found


def tracked_blobs(repo: Path) -> list[tuple[str, str]]:
    """Return (path, blob sha) for HEAD. Empty if there are no commits."""
    proc = subprocess.run(
        ["git", "ls-tree", "-r", "-z", "HEAD"],
        cwd=repo,
        capture_output=True,
    )
    if proc.returncode != 0:
        return []
    entries = []
    for record in proc.stdout.split(b"\0"):
        if not record:
            continue
        meta, _, path = record.partition(b"\t")
        parts = meta.split()
        if len(parts) < 3 or parts[1] != b"blob":
            continue
        entries.append((path.decode("utf-8", "replace"), parts[2].decode()))
    return entries


def last_modified(repo: Path) -> dict[str, int]:
    """Time of the last commit touching each path, walking from HEAD (committer date, epoch seconds).

    Calls `git log` only once per repo. Empty without commits. In a shallow clone, limited to the
    reachable range.
    """
    proc = subprocess.run(
        ["git", "log", "-z", "--no-renames", "--format=%x01%ct", "--name-only", "HEAD"],
        cwd=repo,
        capture_output=True,
    )
    if proc.returncode != 0:
        return {}
    found: dict[str, int] = {}
    ts = 0
    after_header = False
    for token in proc.stdout.split(b"\0"):
        if token.startswith(b"\x01"):
            ts = int(token[1:])
            after_header = True
            continue
        # Only the name right after a header starts with the newline inserted by the format
        if after_header and token.startswith(b"\n"):
            token = token[1:]
        after_header = False
        if token:
            found.setdefault(token.decode("utf-8", "replace"), ts)
    return found


def read_blobs(repo: Path, shas: list[str]) -> dict[str, bytes]:
    """Read blobs in one batch. sha -> bytes."""
    blobs = {}
    if not shas:
        return blobs
    proc = subprocess.Popen(
        ["git", "cat-file", "--batch"],
        cwd=repo,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        for sha in shas:
            proc.stdin.write(sha.encode() + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if len(header) < 3:
                continue
            size = int(header[2])
            blobs[sha] = proc.stdout.read(size)
            proc.stdout.read(1)
    finally:
        proc.stdin.close()
        proc.wait()
    return blobs


def head(repo: Path) -> str | None:
    """The HEAD commit. None if there are no commits."""
    proc = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip() or None


def markdown_mentions(repo: Path, word: str) -> bool:
    """Whether any Markdown file at HEAD contains word (case-insensitive)."""
    proc = subprocess.run(
        ["git", "grep", "-q", "-I", "-i", "-F", "-e", word, "HEAD", "--", "*.md", "*.markdown"],
        cwd=repo,
        capture_output=True,
    )
    return proc.returncode == 0


def branch(repo: Path) -> str | None:
    """Name of the branch HEAD points to. None if detached."""
    proc = subprocess.run(
        ["git", "symbolic-ref", "-q", "--short", "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip() or None


def remote_host(repo: Path) -> str | None:
    """Extract the host name from the `origin` URL. None without a remote."""
    proc = subprocess.run(
        ["git", "config", "--get", "remote.origin.url"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    url = proc.stdout.strip()
    # Both scp form (`git@github.com:o/r.git`, `work:o/r.git`) and URL form
    m = re.match(r"^[a-z+]+://(?:[^@/]+@)?([^/:]+)", url) or re.match(
        r"^(?:[^@/:]+@)?([^/:]+):", url
    )
    return m.group(1) if m else None


def owner_repo(repo: Path) -> str:
    proc = subprocess.run(
        ["git", "config", "--get", "remote.origin.url"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    url = proc.stdout.strip()
    # Accept both scp form (`<host>:<owner>/<repo>.git`) and https form
    m = re.search(r"[:/]([^/:]+/[^/:]+?)(?:\.git)?/?$", url)
    if not m:
        raise RuntimeError(f"no owner/repo in remote: {url or '(none)'}")
    return m.group(1)


def account_of(group: str, repo: Path) -> str | None:
    """Name of the account whose Issue ledger applies. The remote host decides, else the location group.

    None if neither matches (excluded from Issue collection).
    """
    accounts = config.load().accounts
    host = remote_host(repo)
    if host:
        for account in accounts:
            if host in account.hosts:
                return account.name
    for account in accounts:
        if group in account.groups:
            return account.name
    return None
