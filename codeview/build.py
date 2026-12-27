"""Convert a set of local git repositories into a static HTML code browser.

Writes public/ and functions/ under `CODEVIEW_OUT` (env var), or else under the working directory.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import html
import json
import os
import shutil
import sys
import time
from importlib import resources
from pathlib import Path
from urllib.parse import quote

from codeview import config, plugins
from codeview.issues import collect
from codeview.layout import (
    FILE_SCRIPT,
    TIME_SCRIPT,
    build_index,
    crumb,
    file_head,
    issues_pages,
    listing,
    page,
    pager,
    side_head,
)
from codeview.render import (
    MAX_BYTES,
    MAX_IMAGE_BYTES,
    GitHubLinks,
    GitHubRepo,
    LinkContext,
    human,
    is_html,
    is_image,
    is_text,
    line_count,
    render_code_lang,
    render_html_page,
    render_markdown,
)
from codeview.repo import (
    account_of,
    branch,
    head,
    last_modified,
    markdown_mentions,
    owner_repo,
    read_blobs,
    remote_host,
    tracked_blobs,
)
from codeview.style import MIDDLEWARE, build_style, write

# As on GitHub, render the directory's README below the listing, preferring Markdown
README_ORDER = (".md", ".markdown", "", ".txt", ".rst")
MERMAID_HREF = "/mermaid.js"


def build_mermaid(out_root: Path) -> str:
    global MERMAID_HREF
    data = resources.files("codeview").joinpath("assets/mermaid.min.js").read_bytes()
    digest = hashlib.sha256(data).hexdigest()[:10]
    MERMAID_HREF = f"/mermaid.{digest}.js"
    target = out_root / f"mermaid.{digest}.js"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return MERMAID_HREF


def _lines(data: bytes) -> str:
    n = line_count(data)
    return f"{n:,} line" + ("" if n == 1 else "s")


def _readme_of(children: dict) -> str | None:
    found = {}
    for child, (kind, _) in children.items():
        stem, dot, ext = child.partition(".")
        if kind == "file" and stem.lower() == "readme":
            found.setdefault((dot + ext).lower(), child)
    for ext in README_ORDER:
        if ext in found:
            return found[ext]
    return None


def _page_entries(repo: Path, slug: str) -> list[tuple[str, str]]:
    """(path, blob sha) to turn into pages: files at HEAD minus excluded paths and extensions.

    The exclusions are the global `[scan]` plus that repo's `[scan.repos."<slug>"]`.
    """
    cfg = config.load()
    extra = cfg.repo_scan.get(slug, config.RepoScan())
    prefixes = cfg.exclude_prefixes + extra.exclude_prefixes
    exts = cfg.skip_exts + extra.skip_exts
    return [
        (path, sha)
        for path, sha in tracked_blobs(repo)
        if not path.startswith(prefixes) and not path.lower().endswith(exts)
    ]


def github_links(repos: list[plugins.Repo], board) -> GitHubLinks:
    """Index the scanned repos that are on GitHub and the Issues imported from GitHub.

    A repo whose account takes its Issues from GitHub counts as being on GitHub even if its remote
    is not github.com (an ssh alias, for example).
    """
    accounts = {a.name: a for a in config.load().accounts}
    found: dict[str, GitHubRepo] = {}
    by_slug: dict[str, str] = {}
    for group, path, slug in repos:
        account = account_of(group, path)
        on_github = remote_host(path) == "github.com" or (
            account is not None and accounts[account].issues == "github"
        )
        if not on_github:
            continue
        try:
            key = owner_repo(path).lower()
        except RuntimeError:
            continue
        files = frozenset(p for p, _ in _page_entries(path, slug))
        dirs = {""}
        for f in files:
            parts = f.split("/")[:-1]
            dirs.update("/".join(parts[: i + 1]) for i in range(len(parts)))
        found[key] = GitHubRepo(slug, account, branch(path), files, frozenset(dirs))
        by_slug[slug] = key

    issues: dict[tuple[str, str], tuple[str, str]] = {}
    for name, rows in board.issues.items():
        if accounts[name].issues != "github":
            continue
        for issue in rows:
            key = by_slug.get(issue.slug)
            if key is not None:
                issues[(key, issue.ref)] = (name, issue.href)
    return GitHubLinks(found, issues)


def build_repo(
    repo: Path,
    slug: str,
    out_root: Path,
    by_file: dict,
    github: GitHubLinks | None = None,
    account: str | None = None,
) -> int:
    entries = _page_entries(repo, slug)
    blobs = read_blobs(repo, [sha for _, sha in entries])
    name = slug.split("/")[-1]
    home = str(Path.home())
    local_root = str(repo)
    if local_root == home or local_root.startswith(home + "/"):
        local_root = "~" + local_root[len(home):]

    modified = last_modified(repo)
    tree = {}
    dir_files = {}
    for path, sha in entries:
        parts = path.split("/")
        for depth in range(len(parts)):
            parent = "/".join(parts[:depth])
            child = parts[depth]
            if depth == len(parts) - 1:
                tree.setdefault(parent, {})[child] = ("file", len(blobs.get(sha, b"")))
            else:
                tree.setdefault(parent, {})[child] = ("dir", 0)
                full = "/".join(parts[: depth + 1])
                dir_files[full] = dir_files.get(full, 0) + 1

    def children_of(parent):
        """(display name, kind, count or size). Directories that only hold one directory share a row."""
        prefix = f"{parent}/" if parent else ""
        rows = []
        for c, (k, s) in tree.get(parent, {}).items():
            full = prefix + c
            if k == "file":
                rows.append((c, k, s))
                continue
            name = c
            while True:
                kids = tree[full]
                if len(kids) != 1:
                    break
                (sub, (sub_kind, _)), = kids.items()
                if sub_kind != "dir":
                    break
                name += f"/{sub}"
                full += f"/{sub}"
            rows.append((name, k, dir_files[full]))
        return rows

    # Previous/next file links follow the order of the left listing (case-insensitive names)
    siblings: dict[str, list[str]] = {}
    for parent_dir, kids in tree.items():
        siblings[parent_dir] = sorted(
            (c for c, (k, _) in kids.items() if k == "file"), key=str.lower
        )

    # Only files left in entries become pages. Markdown never links to excluded ones
    file_set = frozenset(path for path, _ in entries)
    dir_set = frozenset(tree)

    # Images to copy. Only these can be targets of Markdown `![]()` / `<img>`
    images = frozenset(
        path
        for path, sha in entries
        if is_image(path) and sha in blobs and len(blobs[sha]) <= MAX_IMAGE_BYTES
    )

    def links_for(md_path: str) -> LinkContext:
        return LinkContext(slug, md_path, file_set, dir_set, images)

    def file_href(parent_dir: str, child: str) -> str:
        return f"/{slug}/" + (f"{parent_dir}/" if parent_dir else "") + f"{child}.html"

    def file_body(path: str, data: bytes) -> tuple[str, str, str, list[str], bool]:
        """(body, scripts to add, width, meta info, whether the body can be copied)."""
        fname = path.split("/")[-1]
        extra_script = ""
        copy_body = False
        width = "w-md"
        meta = [human(len(data))]
        if is_image(path) and not fname.lower().endswith(".svg"):
            if path in images:
                body = (
                    f'<img class="imgfile" src="/{slug}/{quote(path)}" '
                    f'alt="{html.escape(fname, quote=True)}">'
                )
            else:
                body = f'<p class="empty">Too large to display ({human(len(data))})</p>'
        elif len(data) > MAX_BYTES:
            body = f'<p class="empty">Too large to display ({human(len(data))})</p>'
        elif not is_text(data):
            body = f'<p class="empty">Binary ({human(len(data))})</p>'
        elif fname.lower().endswith((".md", ".markdown")):
            body, extra_script = render_markdown(
                data, links=links_for(path), github=github, account=account
            )
            meta.insert(0, _lines(data))
        else:
            render = render_html_page if is_html(path) else render_code_lang
            body, lang = render(path, data)
            copy_body = True
            width = "w-code"
            meta[:0] = [_lines(data)] + ([lang] if lang else [])
        return body, extra_script, width, meta, copy_body

    for path, sha in entries:
        data = blobs.get(sha, b"")
        parts = path.split("/")
        parent = "/".join(parts[:-1])
        fname = parts[-1]

        if path in images:
            target = out_root / slug / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        body, extra_script, width, meta, copy_body = file_body(path, data)

        files = siblings.get(parent, [])
        i = files.index(fname)
        prev = (files[i - 1], file_href(parent, files[i - 1])) if i > 0 else None
        nxt = (
            (files[i + 1], file_href(parent, files[i + 1]))
            if i + 1 < len(files)
            else None
        )
        main = (
            crumb(slug, parts, True, home=True)
            + file_head(
                fname,
                " · ".join(meta),
                f"{local_root}/{path}",
                copy_body,
                by_file.get((slug, path), ()),
                modified.get(path, 0),
            )
            + body
            + pager(prev, nxt)
        )
        side = side_head(crumb(slug, parts, True)) + listing(
            slug, parent, children_of(parent), current=fname
        )
        write(
            out_root / slug / (path + ".html"),
            page(
                f"{slug}/{path}",
                side,
                main,
                detail=True,
                extra_script=extra_script + FILE_SCRIPT + TIME_SCRIPT,
                width=width,
                path=f"/{slug}/{path}.html",
            ),
        )

    for parent in tree:
        rel_parts = parent.split("/") if parent else []
        title = f"{name}/{parent}" if parent else name
        side = side_head(crumb(slug, rel_parts, False)) + listing(
            slug, parent, children_of(parent)
        )
        readme = _readme_of(tree.get(parent, {}))
        # Without a README, render the first file of the listing in the README's place
        top = None if readme else next(iter(siblings.get(parent, [])), None)
        extra_script = ""
        width = "w-md"
        if top is not None:
            tpath = f"{parent}/{top}" if parent else top
            body, extra_script, width, _, _ = file_body(
                tpath, blobs.get(dict(entries).get(tpath, ""), b"")
            )
            main = (
                f'<div class="readme-head"><a href="/{slug}/{tpath}.html">'
                f"{html.escape(top)}</a></div>{body}"
            )
        elif readme is None:
            main = f'<p class="empty">{html.escape(title)}<br>Select a file</p>'
        else:
            rpath = f"{parent}/{readme}" if parent else readme
            data = blobs.get(dict(entries).get(rpath, ""), b"")
            if readme.lower().endswith((".md", ".markdown")):
                body, extra_script = render_markdown(
                    data, links=links_for(rpath), github=github, account=account
                )
            else:
                body = '<pre class="plain">' + html.escape(data.decode("utf-8", "replace")) + "</pre>"
            main = (
                f'<div class="readme-head"><a href="/{slug}/{rpath}.html">'
                f"{html.escape(readme)}</a></div>{body}"
            )
        write(
            out_root / slug / parent / "index.html",
            page(
                title,
                side,
                main,
                detail=False,
                extra_script=extra_script,
                width=width if readme or top else "",
                readme=readme is not None or top is not None,
                path=f"/{slug}/" + (f"{parent}/" if parent else "") + "index.html",
            ),
        )
    return len(entries)


# Record for incremental builds. Kept in the output directory, outside public/, so it is not published
STATE_NAME = ".codeview-build.json"


def _digest(obj) -> str:
    text = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def _code_digest() -> str:
    """Hash the package's files, because the version number doesn't change during development."""
    root = Path(__file__).resolve().parent
    h = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix in (".py", ".js") and "__pycache__" not in path.parts:
            h.update(str(path.relative_to(root)).encode() + b"\0" + path.read_bytes())
    return h.hexdigest()


def _github_digest(github: GitHubLinks) -> str:
    return _digest(
        {
            "repos": {
                k: [r.slug, r.account, r.branch, sorted(r.files)]
                for k, r in github.repos.items()
            },
            "issues": [[*k, *v] for k, v in sorted(github.issues.items())],
        }
    )


def _issues_digest(issues) -> str:
    return _digest([dataclasses.asdict(i) for i in issues])


def _load_state(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _clear(public: Path, keep: set[str]) -> None:
    """Delete everything in public/ except the pages of the repos (slugs) to keep."""
    if not public.is_dir():
        return
    tops = {slug.split("/")[0] for slug in keep}
    for child in public.iterdir():
        if child.name in tops:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    # For group/name slugs, delete only the repos of that group that are not kept
    for top in tops:
        for child in (public / top).iterdir():
            if child.is_dir() and f"{top}/{child.name}" not in keep and top not in keep:
                shutil.rmtree(child)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="codeview build", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--incremental",
        action="store_true",
        help="rebuild only the repos whose inputs changed since the last incremental build",
    )
    args = parser.parse_args(argv)
    # Load config and plugins before generating. If they are wrong, stop without touching public/
    site = Path(os.environ.get("CODEVIEW_OUT") or Path.cwd())
    public = site / "public"
    try:
        config.load()
        ctx = plugins.context(public, site / "functions")
        extra_css = plugins.css(ctx)
    except (config.ConfigError, plugins.PluginError) as e:
        raise SystemExit(f"error: {e}") from None

    counts = ctx.counts
    slugged = ctx.repos
    # File pages link to Issues, so collect them for all repos before writing any page
    board = collect(ctx)
    github = github_links(slugged, board)
    # Settings left over for a removed repo do not stop the build
    known = {slug for _, _, slug in slugged}
    for slug in config.load().repo_scan:
        if slug not in known:
            print(f"warning: [scan.repos] no such repo: {slug}", file=sys.stderr)
    for account, failed in board.failed.items():
        for name in failed:
            print(f"  issues/{account}: fetch failed: {name}", file=sys.stderr)

    # A repo page's inputs are: its HEAD, its account, the Issues that target it, the package and config,
    # and, if its Markdown contains GitHub URLs, the GitHub index (other repos' contents)
    state = {
        "global": _digest([_code_digest(), config.load().source.read_text(), extra_css]),
        "github": _github_digest(github),
        "board": _issues_digest(i for rows in board.issues.values() for i in rows),
        "failed": board.failed,
        # Plugin pages are written on every run, apart from repo pages, but a run with no changes is
        # skipped entirely, so plugin changes count here too
        "plugins": plugins.fingerprint(ctx),
        "repos": {},
    }
    # Links to the Issues that target a file, shown in that file page's header
    by_slug: dict[str, list] = {}
    for (slug, path), rows in board.by_file.items():
        by_slug.setdefault(slug, []).extend((path, i.repo, i.ref, i.href) for i in rows)
    for group, repo, slug in slugged:
        state["repos"][slug] = {
            "head": head(repo),
            # File pages show the repo's path on disk
            "path": str(repo),
            "account": account_of(group, repo),
            "issues": _digest(sorted(by_slug.get(slug, ()))),
        }

    state_path = site / STATE_NAME
    prev = _load_state(state_path) if args.incremental else None
    keep: dict[str, int] = {}
    if prev and public.is_dir() and prev.get("global") == state["global"]:
        github_same = prev.get("github") == state["github"]
        for group, repo, slug in slugged:
            old = prev.get("repos", {}).get(slug)
            if (
                old
                and old.get("files")
                and all(old.get(k) == v for k, v in state["repos"][slug].items())
                and (public / slug).is_dir()
                and (github_same or not markdown_mentions(repo, "github.com/"))
            ):
                keep[slug] = old["files"]
        same = {k: prev.get(k) for k in ("board", "failed", "plugins")} == {
            k: state[k] for k in ("board", "failed", "plugins")
        }
        if same and len(keep) == len(slugged) and set(prev.get("repos", {})) == set(state["repos"]):
            print("build skipped: no change since the last build", file=sys.stderr)
            return

    _clear(public, set(keep))
    build_style(public, extra_css)
    build_mermaid(public)

    for group, repo, slug in slugged:
        if slug in keep:
            n = keep[slug]
            state["repos"][slug]["files"] = n
            counts.setdefault(group, []).append((slug, repo.name, n))
            print(f"  {slug}: unchanged", file=sys.stderr)
            continue
        n = build_repo(
            repo, slug, public, board.by_file, github, account_of(group, repo)
        )
        state["repos"][slug]["files"] = n
        if n == 0:
            print(f"  {slug}: skip (empty)", file=sys.stderr)
            continue
        counts.setdefault(group, []).append((slug, repo.name, n))
        print(f"  {slug}: {n} files", file=sys.stderr)

    # Use CODEVIEW_BUILT_AT if set, so tests can compare --incremental output with a full rebuild.
    # SOURCE_DATE_EPOCH is not used: the nix develop shell sets it to a 1980 value
    built = int(os.environ.get("CODEVIEW_BUILT_AT") or time.time())
    build_index(
        counts, public, board, plugins.home(ctx), plugins.side(ctx), built
    )
    issues_pages(board, public, github)
    plugins.build(ctx)
    write(site / "functions" / "_middleware.js", MIDDLEWARE)
    if args.incremental:
        state_path.write_text(json.dumps(state, ensure_ascii=False) + "\n")

    total = sum(1 for p in public.rglob("*") if p.is_file())
    print(f"{total} files -> {public}", file=sys.stderr)
    if total > 20000:
        print(
            "warning: over the Cloudflare Pages limit of 20,000 files",
            file=sys.stderr,
        )

