"""config: read scan targets, accounts and publish destination from a config file (TOML).

The location is the env var `CODEVIEW_CONFIG`, or else `codeview.toml` in the working directory.
An unreadable or malformed file stops with `ConfigError`. Never continue with defaults.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

ENV = "CODEVIEW_CONFIG"
DEFAULT_NAME = "codeview.toml"

MAX_ACCOUNTS = 2


class ConfigError(Exception):
    """Config error. The message is shown to the user as is."""


@dataclass(frozen=True)
class Root:
    group: str
    # `path` is a single repo itself, `children` is every git repo directly below
    path: Path | None = None
    children: Path | None = None


@dataclass(frozen=True)
class Account:
    name: str
    hosts: tuple[str, ...]
    groups: tuple[str, ...]
    # "github", "none", or the module name of a plugin that returns Issues
    issues: str = "github"
    gh_config_dir: Path | None = None
    # Hours between `publish --if-changed` checks of this account's repos. None checks every time
    check_every_hours: int | None = None


@dataclass(frozen=True)
class RepoScan:
    """Additions from `[scan.repos."<slug>"]`, applied on top of the global `[scan]` values."""

    skip_exts: tuple[str, ...] = ()
    exclude_prefixes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Config:
    source: Path
    roots: tuple[Root, ...]
    skip_dirs: frozenset[str] = frozenset()
    exclude_prefixes: tuple[str, ...] = ()
    skip_exts: tuple[str, ...] = ()
    # slug -> exclusions added for that repo only
    repo_scan: dict[str, RepoScan] = field(default_factory=dict)
    accounts: tuple[Account, ...] = ()
    publish_remote: str = "origin"
    publish_branch: str = "deploy"
    # Plugin module names to load (in order) and per-plugin tables (keyed by the last module name part)
    plugins: tuple[str, ...] = ()
    plugin_options: dict = field(default_factory=dict)


def config_path() -> Path:
    env = os.environ.get(ENV)
    return Path(env).expanduser() if env else Path.cwd() / DEFAULT_NAME


def _expand(value: str) -> Path:
    return Path(value).expanduser()


def _table(parent: dict, key: str, where: str) -> dict:
    value = parent.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"{where}: [{key}] must be a table")
    return value


def _array(parent: dict, key: str, where: str, required: bool = False) -> list:
    if key not in parent:
        if required:
            raise ConfigError(f"{where}: missing [[{key}]]")
        return []
    value = parent[key]
    if not isinstance(value, list):
        raise ConfigError(f"{where}: '{key}' must be an array")
    return value


def _str(row: dict, key: str, where: str, required: bool = True) -> str | None:
    if key not in row:
        if required:
            raise ConfigError(f"{where}: missing '{key}'")
        return None
    value = row[key]
    if not isinstance(value, str) or not value:
        raise ConfigError(f"{where}: '{key}' must be a non-empty string")
    return value


def _strs(row: dict, key: str, where: str) -> tuple[str, ...]:
    value = row.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise ConfigError(f"{where}: '{key}' must be an array of non-empty strings")
    return tuple(value)


def _unknown(row: dict, allowed: tuple[str, ...], where: str) -> None:
    extra = sorted(set(row) - set(allowed))
    if extra:
        raise ConfigError(f"{where}: unknown key '{extra[0]}'")


def _roots(data: dict, src: Path) -> tuple[Root, ...]:
    roots = []
    for i, row in enumerate(_array(data, "roots", str(src), required=True), 1):
        where = f"{src}: roots[{i}]"
        if not isinstance(row, dict):
            raise ConfigError(f"{where}: must be a table")
        _unknown(row, ("group", "path", "children"), where)
        group = _str(row, "group", where)
        path = _str(row, "path", where, required=False)
        children = _str(row, "children", where, required=False)
        if (path is None) == (children is None):
            raise ConfigError(f"{where}: set exactly one of 'path' or 'children'")
        roots.append(
            Root(group, _expand(path) if path else None, _expand(children) if children else None)
        )
    if not roots:
        raise ConfigError(f"{src}: [[roots]] is empty")
    groups = [r.group for r in roots]
    dup = next((g for g in groups if groups.count(g) > 1), None)
    if dup:
        raise ConfigError(f"{src}: duplicate roots group '{dup}'")
    return tuple(roots)


def _accounts(data: dict, src: Path, plugins: tuple[str, ...]) -> tuple[Account, ...]:
    accounts = []
    rows = _array(data, "accounts", str(src), required=True)
    if not 1 <= len(rows) <= MAX_ACCOUNTS:
        raise ConfigError(f"{src}: [[accounts]] must have 1 to {MAX_ACCOUNTS} entries")
    for i, row in enumerate(rows, 1):
        where = f"{src}: accounts[{i}]"
        if not isinstance(row, dict):
            raise ConfigError(f"{where}: must be a table")
        _unknown(
            row, ("name", "hosts", "groups", "issues", "gh_config_dir", "check_every_hours"), where
        )
        issues = _str(row, "issues", where, required=False) or "github"
        if issues not in ("github", "none") and issues not in plugins:
            raise ConfigError(
                f"{where}: 'issues' must be \"github\", \"none\", or a module in [plugins] modules"
            )
        gh_dir = _str(row, "gh_config_dir", where, required=False)
        if gh_dir and issues != "github":
            raise ConfigError(f"{where}: 'gh_config_dir' needs issues = \"github\"")
        every = row.get("check_every_hours")
        # bool subclasses int, so reject it first to avoid taking true for 1
        if every is not None and (isinstance(every, bool) or not isinstance(every, int) or every < 1):
            raise ConfigError(f"{where}: 'check_every_hours' must be a positive integer")
        accounts.append(
            Account(
                name=_str(row, "name", where),
                hosts=_strs(row, "hosts", where),
                groups=_strs(row, "groups", where),
                issues=issues,
                gh_config_dir=_expand(gh_dir) if gh_dir else None,
                check_every_hours=every,
            )
        )
    names = [a.name for a in accounts]
    dup = next((n for n in names if names.count(n) > 1), None)
    if dup:
        raise ConfigError(f"{src}: duplicate account '{dup}'")
    return tuple(accounts)


def plugin_key(module: str) -> str:
    """Key of the plugin table `[plugins.<key>]`: the last part of the module name."""
    return module.rsplit(".", 1)[-1]


def _repo_scan(scan: dict, src: Path) -> dict[str, RepoScan]:
    where = f"{src}: [scan.repos]"
    table = _table(scan, "repos", f"{src}: [scan]")
    found = {}
    for slug, row in table.items():
        here = f'{src}: [scan.repos."{slug}"]'
        if not isinstance(row, dict):
            raise ConfigError(f"{where}: \"{slug}\" must be a table")
        _unknown(row, ("skip_exts", "exclude_prefixes"), here)
        found[slug] = RepoScan(
            skip_exts=tuple(e.lower() for e in _strs(row, "skip_exts", here)),
            exclude_prefixes=_strs(row, "exclude_prefixes", here),
        )
    return found


def _plugins(data: dict, src: Path) -> tuple[tuple[str, ...], dict]:
    where = f"{src}: [plugins]"
    table = _table(data, "plugins", str(src))
    modules = _strs(table, "modules", where)
    if len(set(modules)) != len(modules):
        raise ConfigError(f"{where}: duplicate module in 'modules'")
    keys = [plugin_key(m) for m in modules]
    dup = next((k for k in keys if keys.count(k) > 1), None)
    if dup:
        raise ConfigError(f"{where}: modules share the options table name '{dup}'")
    options = {}
    for key, value in table.items():
        if key == "modules":
            continue
        if not isinstance(value, dict):
            raise ConfigError(f"{where}: unknown key '{key}'")
        options[key] = value
    return modules, options


@lru_cache(maxsize=1)
def load() -> Config:
    src = config_path()
    try:
        data = tomllib.loads(src.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(
            f"config not found: {src} (create it, or point {ENV} at one)"
        ) from None
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"cannot read config: {src}: {e}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"invalid TOML in {src}: {e}") from e

    scan = _table(data, "scan", str(src))
    _unknown(scan, ("skip_dirs", "exclude_prefixes", "skip_exts", "repos"), f"{src}: [scan]")
    publish = _table(data, "publish", str(src))
    _unknown(publish, ("remote", "branch"), f"{src}: [publish]")
    plugins, plugin_options = _plugins(data, src)
    accounts = _accounts(data, src, plugins)

    return Config(
        source=src,
        roots=_roots(data, src),
        skip_dirs=frozenset(_strs(scan, "skip_dirs", f"{src}: [scan]")),
        exclude_prefixes=_strs(scan, "exclude_prefixes", f"{src}: [scan]"),
        skip_exts=tuple(e.lower() for e in _strs(scan, "skip_exts", f"{src}: [scan]")),
        repo_scan=_repo_scan(scan, src),
        accounts=accounts,
        publish_remote=_str(publish, "remote", f"{src}: [publish]", required=False) or "origin",
        publish_branch=_str(publish, "branch", f"{src}: [publish]", required=False) or "deploy",
        plugins=plugins,
        plugin_options=plugin_options,
    )
