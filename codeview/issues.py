"""issues: collect open Issues per account.

The account setting decides the source. `issues = "github"` takes each repo's open GitHub Issues;
otherwise it is what `issues()` of the named plugin returns. No references across accounts.
"""

from __future__ import annotations

import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import config, plugins
from .repo import account_of, owner_repo

GH_TIMEOUT = 60
GH_FIELDS = "number,title,labels,updatedAt,body,author,createdAt,comments"


@dataclass
class Wait:
    """Dependency on an open Issue of the same account. The package fills in href."""

    repo: str
    ref: str
    href: str = ""


@dataclass
class Comment:
    author: str
    created: int
    body: str


@dataclass
class Issue:
    account: str
    repo: str
    slug: str
    ref: str
    title: str
    kind: str
    state: str
    updated: int
    # URL of the Issue page. Repos with the same name in one account are told apart by slug
    href: str = ""
    labels: list[str] = field(default_factory=list)
    author: str = ""
    created: int = 0
    body: str = ""
    comments: list[Comment] = field(default_factory=list)
    # Whether the body may be emitted with Markdown's raw HTML. False for sources with others' text
    trusted: bool = False
    # Page of the file holding the source Issue (only for sources that keep a ledger in the repo)
    source: str = ""
    waits: list[Wait] = field(default_factory=list)
    # Paths in the repo that the Issue names as targets. Those files' pages link to the Issue
    targets: list[str] = field(default_factory=list)


@dataclass
class Board:
    issues: dict[str, list[Issue]]
    failed: dict[str, list[str]]
    # (slug, path in repo) -> Issues that name something in it as a target
    by_file: dict[tuple[str, str], list[Issue]]


def _gh(owner_repo: str, fields: str, config_dir: Path | None) -> list[dict]:
    # The zsh `gh` function reassigns the config dir by cwd, so call the binary directly and fix it here
    env = dict(os.environ)
    if config_dir is not None:
        env["GH_CONFIG_DIR"] = str(config_dir)
    proc = subprocess.run(
        [
            "gh", "issue", "list", "-R", owner_repo,
            "--state", "open", "--limit", "1000", "--json", fields,
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=GH_TIMEOUT,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"gh exited {proc.returncode}")
    return json.loads(proc.stdout)


def _fetch_github(account: config.Account, repo: Path) -> list[dict]:
    try:
        return _gh(owner_repo(repo), GH_FIELDS, account.gh_config_dir)
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as e:
        raise RuntimeError(str(e)) from e


def _epoch(iso: str) -> int:
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _login(person: dict | None) -> str:
    return (person or {}).get("login") or "ghost"


def _from_github(account: str, repo: Path, slug: str, rows: list[dict]) -> list[Issue]:
    found = []
    for row in rows:
        labels = [label["name"] for label in row.get("labels", [])]
        comments = sorted(
            (
                Comment(
                    _login(c.get("author")),
                    _epoch(c.get("createdAt", "")),
                    c.get("body") or "",
                )
                for c in row.get("comments", [])
            ),
            key=lambda c: c.created,
        )
        updated = _epoch(row.get("updatedAt", ""))
        found.append(
            Issue(
                account=account,
                repo=repo.name,
                slug=slug,
                ref=str(row["number"]),
                title=row["title"],
                kind=", ".join(labels),
                state="Open",
                updated=updated,
                labels=labels,
                author=_login(row.get("author")),
                created=_epoch(row.get("createdAt", "")) or updated,
                body=row.get("body") or "",
                comments=comments,
            )
        )
    return found


def _assign_hrefs(issues: list[Issue]) -> None:
    """URLs use repo.name. Repos with the same name in one account are told apart by slug."""
    names = [i.repo for i in {(i.repo, i.slug): i for i in issues}.values()]
    for issue in issues:
        part = issue.repo if names.count(issue.repo) == 1 else issue.slug.replace("/", "--")
        issue.href = f"/issues/{issue.account}/{part}/{issue.ref}.html"


def _resolve_waits(issues: list[Issue]) -> None:
    """Keep only dependencies listed in the same account, and fill in href."""
    index = {(i.repo, i.ref): i for i in issues}
    for issue in issues:
        waits = []
        for w in issue.waits:
            target = index.get((w.repo, w.ref))
            if target is not None and target is not issue:
                waits.append(Wait(target.repo, target.ref, target.href))
        issue.waits = waits


def collect(ctx: plugins.Context) -> Board:
    active = [a for a in ctx.config.accounts if a.issues != "none"]
    issues: dict[str, list[Issue]] = {a.name: [] for a in active}
    failed: dict[str, list[str]] = {a.name: [] for a in active}

    owned: dict[str, list[plugins.Repo]] = {a.name: [] for a in active}
    for repo in ctx.repos:
        name = account_of(repo.group, repo.path)
        if name in owned:
            owned[name].append(repo)

    for account in active:
        if account.issues != "github":
            issues[account.name].extend(plugins.issues(ctx, account, owned[account.name]))

    def fetch(item):
        account, repo = item
        try:
            return item, _fetch_github(account, repo.path), None
        except RuntimeError as e:
            return item, None, e

    remote = [
        (a, repo) for a in active if a.issues == "github" for repo in owned[a.name]
    ]
    with ThreadPoolExecutor(max_workers=8) as pool:
        for (account, repo), rows, err in pool.map(fetch, remote):
            if err is not None:
                failed[account.name].append(repo.path.name)
                continue
            issues[account.name].extend(
                _from_github(account.name, repo.path, repo.slug, rows)
            )

    by_file: dict[tuple[str, str], list[Issue]] = {}
    for rows in issues.values():
        _assign_hrefs(rows)
        _resolve_waits(rows)
        for issue in rows:
            for path in issue.targets:
                by_file.setdefault((issue.slug, path), []).append(issue)
        rows.sort(key=lambda i: (-i.updated, i.repo, i.ref))
    return Board(issues, failed, by_file)

