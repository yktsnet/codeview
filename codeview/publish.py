"""build, then push to the publish branch.

The publishing repo is the one holding the config file; output goes to public/ and functions/ under it.

The publish branch is recreated every time as a single parentless commit. The output is HTML for all
repos and nearly every file changes each time, so keeping history would bloat the repo without limit.
To leave the working tree untouched, build the tree and commit with plumbing on a temporary index.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

from codeview import config, plugins
from codeview.repo import account_of, repos

# Pages serves only the public directory and Functions. The generator is not put on the publish branch
ASSETS = ("public", "functions")

_cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
STATE = _cache / "codeview" / "publish-state"
# Scheduled runs start seconds to tens of seconds off. Subtract that so a run due right at the
# interval does not slip a whole cycle
SLACK = 300


def _site() -> Path:
    where = config.load().source.parent
    try:
        top = subprocess.run(
            ["git", "-C", str(where), "rev-parse", "--show-toplevel"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except subprocess.CalledProcessError:
        raise config.ConfigError(f"{where} is not in a git repository to publish from") from None
    return Path(top)


def _version() -> str:
    try:
        return metadata.version("codeview")
    except metadata.PackageNotFoundError:
        return "source"


def _git(*args: str, env: dict | None = None) -> str:
    result = subprocess.run(
        ["git", "-C", str(_site()), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return result.stdout.strip()


def _tree_of_assets() -> str:
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        # Work branches ignore the output, so force-add it for the publish branch
        _git("add", "--force", "--", *ASSETS, env=env)
        return _git("write-tree", env=env)


def _digest(lines: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(lines)).encode()).hexdigest()


def _head(path: Path) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except subprocess.CalledProcessError:
        return "-"


def _fingerprint(ctx: plugins.Context) -> dict:
    """Publish hash. `accounts` is the HEADs of each account's scanned repos; `global` is the rest
    (plugin lines, the publishing repo's HEAD, the package version).

    GitHub Issues are ignored: Issue-only activity does not publish, and shows up with the next
    publish that a commit triggers.
    Uncommitted changes in the publishing repo are not hashed either: scheduled runs pick up only
    committed state, so local experiments are not published. A manual publish ignores the hash, so
    use that to check them.
    """
    accounts: dict[str, list[str]] = {}
    for group, path in repos():
        # Repos belonging to no account are grouped under "" and checked every time
        name = account_of(group, path) or ""
        accounts.setdefault(name, []).append(f"{group}/{path.name}\t{_head(path)}")
    rest = [f"__plugin__\t{line}" for line in plugins.fingerprint(ctx)]
    rest.append(f"__site__\t{_git('rev-parse', 'HEAD')}")
    rest.append(f"__codeview__\t{_version()}")
    return {
        "global": _digest(rest),
        "accounts": {name: _digest(lines) for name, lines in accounts.items()},
    }


def _load_state() -> dict | None:
    try:
        state = json.loads(STATE.read_text())
    except (OSError, ValueError):
        return None
    # The old format stored only the hash; treat it as no state and publish once more
    if not isinstance(state, dict) or not isinstance(state.get("accounts"), dict):
        return None
    return state


def _due(prev: dict, now: int) -> set[str]:
    """Accounts from the previous state to check now.

    Those whose `check_every_hours` has not elapsed are skipped.
    """
    every = {a.name: a.check_every_hours for a in config.load().accounts}
    due = set()
    for name, entry in prev["accounts"].items():
        hours = every.get(name)
        if not hours or now - entry.get("checked", 0) >= hours * 3600 - SLACK:
            due.add(name)
    return due


def _changed(prev: dict, current: dict, due: set[str]) -> bool:
    if prev.get("global") != current["global"]:
        return True
    old = prev["accounts"]
    # When accounts were added or removed, publish without waiting for the interval
    if set(old) != set(current["accounts"]):
        return True
    return any(old[name].get("digest") != current["accounts"][name] for name in due)


def _save(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, sort_keys=True) + "\n")


def publish(remote: str, branch: str, dry_run: bool, if_changed: bool) -> int:
    ctx = plugins.context()
    plugins.before_publish(ctx)
    # Take it before the build: it is safer for changes made during the build to go out on the next
    # run than to be missed
    fingerprint = _fingerprint(ctx)
    now = int(time.time())
    prev = _load_state() if if_changed else None
    if prev is not None:
        due = _due(prev, now)
        if not _changed(prev, fingerprint, due):
            # Advance only the check time. Keep the last published digest so unseen changes are not missed
            for name in due:
                prev["accounts"][name]["checked"] = now
            _save(prev)
            print("publish skipped: no change in the scan targets")
            return 0

    site = _site()
    # Keep the previous public/ and rebuild only repos whose inputs changed. Output equals a full rebuild
    subprocess.run(
        [sys.executable, "-m", "codeview", "build", "--incremental"],
        check=True,
        env={**os.environ, "CODEVIEW_OUT": str(site)},
    )

    public = site / "public"
    files = sum(1 for p in public.rglob("*") if p.is_file())
    if files == 0:
        print("publish aborted: nothing was generated", file=sys.stderr)
        return 1
    if files > 20000:
        print(f"publish aborted: {files} files exceed the Pages limit", file=sys.stderr)
        return 1

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    message = f"site: {files} files ({stamp})"
    commit = _git("commit-tree", _tree_of_assets(), "-m", message)

    if dry_run:
        print(f"dry-run {commit[:8]} → {remote}/{branch}  {message}")
        return 0

    _git("push", "--force", remote, f"{commit}:refs/heads/{branch}")
    _save(
        {
            "global": fingerprint["global"],
            "accounts": {
                name: {"digest": digest, "checked": now}
                for name, digest in fingerprint["accounts"].items()
            },
        }
    )
    print(f"pushed {commit[:8]} → {remote}/{branch}  {message}")
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        config.load()
        plugins.load()
    except (config.ConfigError, plugins.PluginError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser(prog="codeview publish", description=__doc__.splitlines()[0])
    cfg = config.load()
    parser.add_argument("--remote", default=cfg.publish_remote)
    parser.add_argument("--branch", default=cfg.publish_branch)
    parser.add_argument("-n", "--dry-run", action="store_true")
    parser.add_argument(
        "--if-changed",
        action="store_true",
        help="do nothing if nothing changed since the last publish (for scheduled runs)",
    )
    args = parser.parse_args(argv)
    try:
        return publish(args.remote, args.branch, args.dry_run, args.if_changed)
    except config.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

