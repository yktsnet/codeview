"""plugins: load the plugin modules listed in `[plugins] modules` and call them through fixed hooks.

A plugin is a Python module that defines whichever of these functions it needs. Missing ones are not called.

    css(ctx) -> str              appended to the package CSS
    side(ctx) -> str             block inserted at the top of the top page's left menu
    home(ctx) -> str | None      HTML shown on the right of the top page. None shows nothing
    build(ctx) -> None           writes its own pages into public/ and functions/
    before_publish(ctx) -> None  called before the publish hash is taken
    fingerprint(ctx) -> str      one line added to the publish hash
    issues(ctx, account, repos) -> list[Issue]
                                 when an account's `issues` names this module, return the open
                                 Issues of that account's repos (a sequence of `Repo`)

The package moves any <script> in the `home` HTML to the end of the page.
Plugin settings go in `[plugins.<last part of module name>]` of the config file; read them via
`ctx.options`.
Plugin modules can also be imported from the directory of the config file.
"""

from __future__ import annotations

import importlib
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import ModuleType
from typing import NamedTuple

from . import config
from .repo import read_blobs, repos, tracked_blobs


class PluginError(Exception):
    """Failure to load a plugin. The message is shown to the user as is."""


class Repo(NamedTuple):
    group: str
    path: Path
    slug: str


@dataclass
class Context:
    config: config.Config
    repos: list[Repo]
    public: Path | None = None
    functions: Path | None = None
    # Filled in by the package during generation. group name -> [(slug, repo name, file count)]
    counts: dict = field(default_factory=dict)
    # Settings table of the plugin being called. Swapped on every call
    options: dict = field(default_factory=dict)

    @property
    def stats(self) -> str:
        total = sum(n for items in self.counts.values() for _, _, n in items)
        repo_count = sum(len(items) for items in self.counts.values())
        return f"{repo_count} repos / {total:,} files"

    def find(self, group: str, name: str) -> Repo | None:
        for repo in self.repos:
            if repo.group == group and repo.path.name == name:
                return repo
        return None

    def read(self, repo: Repo, path: str) -> bytes | None:
        """Read a file at repo's HEAD. None if absent."""
        sha = dict(tracked_blobs(repo.path)).get(path)
        if sha is None:
            return None
        return read_blobs(repo.path, [sha]).get(sha, b"")


def _slugged() -> list[Repo]:
    """Return the scan targets with slugs. Only duplicate repo names get a group-qualified slug."""
    found = repos()
    names = [path.name for _, path in found]
    return [
        Repo(group, path, path.name if names.count(path.name) == 1 else f"{group}/{path.name}")
        for group, path in found
    ]


def context(public: Path | None = None, functions: Path | None = None) -> Context:
    return Context(
        config=config.load(),
        repos=_slugged(),
        public=public,
        functions=functions,
    )


_loaded: list[tuple[str, ModuleType]] | None = None


def load() -> list[tuple[str, ModuleType]]:
    """Load plugins in config order. PluginError if any one fails."""
    global _loaded
    if _loaded is None:
        loaded = []
        # Even when installed as a package, allow importing plugins placed next to the config
        base = str(config.load().source.parent)
        if base not in sys.path:
            sys.path.insert(0, base)
        for name in config.load().plugins:
            try:
                loaded.append((name, importlib.import_module(name)))
            except Exception as e:
                raise PluginError(f"cannot load plugin '{name}': {e}") from e
        modules = dict(loaded)
        for account in config.load().accounts:
            source = modules.get(account.issues)
            if account.issues not in ("github", "none") and not callable(getattr(source, "issues", None)):
                raise PluginError(
                    f"plugin '{account.issues}' has no issues() for account '{account.name}'"
                )
        _loaded = loaded
    return _loaded


def _with_options(ctx: Context, name: str) -> Context:
    return replace(ctx, options=ctx.config.plugin_options.get(config.plugin_key(name), {}))


def _each(ctx: Context, func: str):
    for name, module in load():
        fn = getattr(module, func, None)
        if callable(fn):
            yield fn(_with_options(ctx, name))


def css(ctx: Context) -> str:
    return "\n".join(out for out in _each(ctx, "css") if out)


def side(ctx: Context) -> str:
    return "".join(out for out in _each(ctx, "side") if out)


def home(ctx: Context) -> list[str]:
    return [out for out in _each(ctx, "home") if out]


def build(ctx: Context) -> None:
    for _ in _each(ctx, "build"):
        pass


def before_publish(ctx: Context) -> None:
    for _ in _each(ctx, "before_publish"):
        pass


def fingerprint(ctx: Context) -> list[str]:
    return [out for out in _each(ctx, "fingerprint") if out]


def issues(ctx: Context, account: config.Account, owned: list[Repo]) -> list:
    module = dict(load())[account.issues]
    return module.issues(_with_options(ctx, account.issues), account, owned)
