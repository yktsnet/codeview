"""sessions: example plugin that reads Claude Code sessions via ccreel and adds list and transcript pages.

Usage: copy this file next to `codeview.toml` and list it in the config.

    [plugins]
    modules = ["sessions"]

    [plugins.sessions]
    days = 14

Requires ccreel (https://github.com/yktsnet/ccreel). `list --json` and `show --json` run as external
commands.
If `list` fails for every config dir (including when ccreel is missing), stop with an error before
generating.
Settings are in `[plugins.sessions]`:
    ccreel       ccreel command (default "ccreel"). Give a path if the scheduled run's PATH lacks it
    config_dirs  config dirs to read (default ["~/.claude"])
    days         include sessions updated within this many days (default 30)
    every_hours  how often, in hours, the publish hash may change (default 3)
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

CSS = """
/* ---------- sessions ---------- */
#sq {
  flex: 1 1 14rem; min-width: 0; padding: .3rem .6rem;
  border: 1px solid var(--line); border-radius: var(--r-sm);
  background: var(--card); color: var(--fg); font: .85rem var(--mono);
}
#sq[hidden] { display: none; }
.issue[hidden] { display: none; }
.thread::before { display: none; }
.thread { gap: 2rem; }
.thread > .card {
  border: none; border-radius: 0; background: transparent;
  padding: 1.2rem 0 0;
  border-top: 1px solid var(--line-soft);
}
.thread > .card:first-child { border-top: none; padding-top: 0; }
.thread > .card > .chead {
  background: transparent; border-bottom: none;
  padding: 0 0 .5rem;
  color: var(--faint); font-size: .8rem;
}
.thread > .card > .chead .who {
  color: var(--accent); font-weight: 600;
}
.thread > .card > .cbody { padding: 0; }
.prompt {
  margin: .4rem 0 .9rem; padding: .1rem 0 .1rem .8rem;
  border-left: 2px solid var(--line);
  color: var(--fg);
  white-space: pre-wrap; overflow-wrap: anywhere;
}
.reply { margin-top: .6rem; }
.resume code { color: var(--fg); overflow-wrap: anywhere; }
#copy-cmd {
  margin-left: .5rem; padding: 0 .6rem; border: 1px solid var(--line); border-radius: var(--r-sm);
  background: var(--btn); color: var(--mute); font: 500 .72rem/1.8 var(--mono); cursor: pointer;
}
#copy-cmd[hidden] { display: none; }
#copy-cmd:hover { background: var(--btn-hover); color: var(--fg); }
"""

FILTER_SCRIPT = r"""
<script>
(() => {
  const q = document.getElementById('sq');
  if (!q) return;
  const rows = [...document.querySelectorAll('#issues .issue')];
  const none = document.getElementById('none');
  const day = (ms) => { const d = new Date(ms); d.setHours(0, 0, 0, 0); return d.getTime(); };
  const today = day(Date.now());
  // Match as fzf does: the word's characters must appear in order
  const fuzzy = (hay, needle) => {
    let i = 0;
    for (const c of hay) if (c === needle[i] && ++i === needle.length) return true;
    return false;
  };
  const match = (row, tok) => {
    if (tok.length > 1 && tok[0] === '@') return row.dataset.repo.startsWith(tok.slice(1));
    if (tok.length > 1 && tok[0] === '#') return row.dataset.issue === tok.slice(1).replace(/^0+/, '');
    const m = /^\*(\d+)$/.exec(tok);
    if (m) return Math.round((today - day(row.dataset.ts * 1000)) / 86400000) === +m[1];
    return fuzzy(row.dataset.q, tok);
  };
  const apply = () => {
    const toks = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    let n = 0;
    for (const r of rows) {
      r.hidden = !toks.every((t) => match(r, t));
      if (!r.hidden) n++;
    }
    none.hidden = n > 0;
  };
  q.hidden = false;
  q.value = new URLSearchParams(location.search).get('q') || '';
  q.addEventListener('input', apply);
  apply();
})();
</script>
"""

COPY_SCRIPT = r"""
<script>
(() => {
  const b = document.getElementById('copy-cmd');
  if (!b || !navigator.clipboard) return;
  b.hidden = false;
  b.addEventListener('click', () => {
    navigator.clipboard.writeText(document.getElementById('cmd').textContent).then(() => {
      b.textContent = 'Copied';
      setTimeout(() => { b.textContent = 'Copy'; }, 1500);
    });
  });
})();
</script>
"""

# Transcript pages and the ccreel show output they come from are cached outside public/, which the package
# empties on every build. ccreel calls are the slow part, so even when pages are remade (because package or
# plugin code changed, for example), unchanged sessions are not read again
CACHE_INDEX = "index.json"
SHOW_ARGS = ("--json", "--max-chars", "20000", "--max-total", "0")

# Within one build, side, build and fingerprint share the same list
_cache: dict[str, list[dict]] = {}


def _opts(ctx) -> dict:
    where = "config: [plugins.sessions]"
    opts = {"ccreel": "ccreel", "config_dirs": ["~/.claude"], "days": 30, "every_hours": 3, **ctx.options}

    def fail(msg: str):
        from codeview.config import ConfigError

        raise ConfigError(f"{where}: {msg}")

    if not isinstance(opts["ccreel"], str) or not opts["ccreel"]:
        fail("'ccreel' must be a non-empty string")
    dirs = opts["config_dirs"]
    if not isinstance(dirs, list) or not dirs or not all(isinstance(d, str) and d for d in dirs):
        fail("'config_dirs' must be a non-empty list of strings")
    for key in ("days", "every_hours"):
        if isinstance(opts[key], bool) or not isinstance(opts[key], int) or opts[key] <= 0:
            fail(f"'{key}' must be a positive integer")
    unknown = set(opts) - {"ccreel", "config_dirs", "days", "every_hours"}
    if unknown:
        fail(f"unknown key '{sorted(unknown)[0]}'")
    return opts


def _ccreel(opts: dict, config_dir: str, *args: str) -> str:
    cmd = [os.path.expanduser(opts["ccreel"]), *args, "--config-dir", os.path.expanduser(config_dir)]
    return subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=120).stdout


def _ts(value: str) -> int:
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())


# Fields required in a `list --json` line. A line missing one counts as that config dir's failure
_LIST_FIELDS = ("id", "repo", "title", "prompts", "started", "updated")


def _parse_list(out: str) -> list[dict]:
    rows = []
    for line in out.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError("a line of `list --json` is not an object")
        missing = [k for k in _LIST_FIELDS if k not in row]
        if missing:
            raise ValueError(f"`list --json` has no '{missing[0]}' in a line")
        row["ts"] = _ts(row["updated"])
        row["started_ts"] = _ts(row["started"])
        rows.append(row)
    return rows


def _sessions(ctx) -> list[dict]:
    """Newest-first list merged across config dirs.

    If some config dirs fail, warn and skip them. If all fail (including when ccreel is missing), stop with
    PluginError, so a scheduled run without ccreel on PATH does not publish a site with no sessions.
    """
    if "list" in _cache:
        return _cache["list"]
    opts = _opts(ctx)
    rows: list[dict] = []
    failures: list[tuple[str, str]] = []
    for config_dir in opts["config_dirs"]:
        try:
            out = _ccreel(opts, config_dir, "list", "--json", "--limit", "0", "--since", f"{opts['days']}d")
            found = _parse_list(out)
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError) as e:
            failures.append((config_dir, (getattr(e, "stderr", None) or str(e)).strip()))
            continue
        for row in found:
            row["config_dir"] = config_dir
        rows += found
    if len(failures) == len(opts["config_dirs"]):
        from codeview.plugins import PluginError

        reasons = "".join(f"\n  {d}: {detail}" for d, detail in failures)
        raise PluginError(f"sessions: ccreel list failed for every config dir:{reasons}")
    for config_dir, detail in failures:
        print(f"warning: sessions: ccreel list failed for {config_dir}, skip: {detail}", file=sys.stderr)
    rows.sort(key=lambda r: r["ts"], reverse=True)
    _cache["list"] = rows
    return rows


def _dir_label(ctx, r: dict) -> str | None:
    """Name of the config dir a session came from, or None unless there are several."""
    if len(_opts(ctx)["config_dirs"]) < 2:
        return None
    return Path(r["config_dir"]).name


def _turns(opts: dict, r: dict) -> list[dict] | None:
    sid = r["id"]
    try:
        out = _ccreel(opts, r["config_dir"], "show", sid, *SHOW_ARGS)
        return [json.loads(line) for line in out.splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        detail = getattr(e, "stderr", None) or str(e)
        print(f"warning: sessions: ccreel show {sid} failed: {detail.strip()}", file=sys.stderr)
        return None


def _time(ts: int) -> str:
    # The package's TIME_SCRIPT rewrites it to relative time at view time. Without JS the date stays
    # readable
    stamp = f"{datetime.fromtimestamp(ts):%Y-%m-%d %H:%M}"
    return f'<time data-ts="{ts}" title="{stamp}">{stamp}</time>'


def _issue_href(public: Path, repo: str, num: str) -> str | None:
    """Issue page written by the source plugin, matching numbers without leading zeros. Closed
    Issues have no page."""
    for page in sorted(public.glob(f"issues/*/{repo}/*.html")):
        if page.stem.isdigit() and int(page.stem) == int(num):
            return "/" + page.relative_to(public).as_posix()
    return None


def _repo_slug(ctx, name: str) -> str | None:
    return next((r.slug for r in ctx.repos if r.path.name == name), None)


def css(ctx) -> str:
    # The first hook the package calls: only a ConfigError / PluginError raised here becomes `error:` before
    # public/ is touched. So surface config errors here, and the case where no list can be read
    _sessions(ctx)
    return CSS


def side(ctx) -> str:
    rows = _sessions(ctx)
    if not rows:
        return ""
    return (
        '<h2 class="dhead">sessions</h2>'
        f'<a class="item acct" href="/sessions/"><span class="t">Claude Code</span>'
        f'<span class="m">{len(rows):,}</span></a>'
    )


def _side(rows: list[dict]) -> str:
    from codeview.layout import side_head

    esc = html.escape
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["repo"]] = counts.get(r["repo"], 0) + 1
    items = [
        '<a class="item acct" href="/sessions/"><span class="t">All</span>'
        f'<span class="m">{len(rows):,}</span></a>'
    ]
    # Without JS there is no filtering and everything is shown
    items += [
        f'<a class="item dir" href="/sessions/index.html?q=@{esc(repo, quote=True)}">'
        f'<span class="t">{esc(repo)}</span><span class="m">{n:,}</span></a>'
        for repo, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return side_head('<nav class="crumb"><span>sessions</span></nav>') + '<div id="list">' + "".join(items) + "</div>"


def _page_side() -> str:
    """Left of a transcript page. A count would change every page with each new session and stop reuse."""
    from codeview.layout import side_head

    return (
        side_head('<nav class="crumb"><a href="/sessions/">sessions</a></nav>')
        + '<div id="list"><a class="item acct" href="/sessions/"><span class="t">All sessions</span></a></div>'
    )


def _row(r: dict, label: str | None) -> str:
    esc = html.escape
    title = r["title"] or r.get("first_prompt") or "(no title)"
    title = " ".join(title.split())
    sub = [esc(r["repo"])]
    if r.get("issue"):
        sub.append(f"#{esc(r['issue'])}")
    if label:
        sub.append(esc(label))
    sub += [f"{r['prompts']} prompts", _time(r["ts"])]
    q = " ".join((title, r.get("first_prompt", ""), r["repo"], label or "")).lower()
    return (
        f'<div class="issue" data-repo="{esc(r["repo"].lower(), quote=True)}" '
        f'data-issue="{esc(r.get("issue", "").lstrip("0"), quote=True)}" data-ts="{r["ts"]}" '
        f'data-q="{esc(q, quote=True)}">'
        f'<div class="i-top"><a class="i-title" href="/sessions/{esc(r["id"])}.html">{esc(title)}</a></div>'
        f'<div class="i-sub">{" · ".join(sub)}</div></div>'
    )


def _list_main(ctx, rows: list[dict]) -> str:
    return (
        '<a id="back" href="/">← codeview</a>'
        '<div class="head"><h2>sessions</h2>'
        '<input id="sq" type="search" autocomplete="off" placeholder="@repo #issue *0 words" hidden>'
        f'<span class="meta count">{len(rows):,} sessions</span></div>'
        f'<div id="issues">{"".join(_row(r, _dir_label(ctx, r)) for r in rows)}</div>'
        '<p class="empty" id="none" hidden>No matching sessions</p>'
    )


def _turn_card(t: dict, script_collector: list[str]) -> str:
    from codeview.render import render_markdown

    esc = html.escape
    ts = _ts(t["time"]) if t.get("time") else None
    when = _time(ts) if ts else ""
    head = f'<div class="chead"><b class="who">turn {t["turn"]}</b>{when}</div>'
    prompt = f'<div class="prompt">{esc(t["prompt"])}</div>'

    text = "\n\n".join(m["text"] for m in t.get("messages", []) if m.get("kind") == "text" and m.get("text"))
    if text.strip():
        body, script = render_markdown(text.encode(), safe=True)
        if 'class="mermaid"' in body:
            script_collector.append(script)
        reply = f'<div class="reply">{body}</div>'
    else:
        reply = ""

    return f'<div class="card">{head}<div class="cbody">{prompt}{reply}</div></div>'


def _session_main(r: dict, deps: dict, turns: list[dict] | None) -> tuple[str, str]:
    esc = html.escape
    title = r["title"] or r.get("first_prompt") or "(no title)"
    title = " ".join(title.split())
    scripts: list[str] = []
    sub = [f"<span>{esc(r['repo'])}</span>"]
    if r.get("issue"):
        href = deps["issue_href"]
        sub.append(
            f'<a class="wait" href="{esc(href, quote=True)}">#{esc(r["issue"])}</a>'
            if href
            else f"<span>#{esc(r['issue'])}</span>"
        )
    label = deps["label"]
    if label:
        sub.append(f'<span class="ilabel">{esc(label)}</span>')
    if r.get("branch"):
        sub.append(f'<span class="ilabel">{esc(r["branch"])}</span>')
    sub.append(f"<span>{r['prompts']} prompts</span>")

    links = [
        '<div class="resume"><span class="k">Resume</span>'
        f'<code id="cmd">ccreel resume {esc(r["id"])}</code>'
        '<button id="copy-cmd" type="button" hidden>Copy</button></div>'
    ]
    slug = deps["slug"]
    if slug:
        links.append(f'<div><span class="k">Repo</span><a href="/{esc(slug)}/">{esc(r["repo"])}</a></div>')

    if turns is None:
        thread = '<p class="empty">Could not read this session</p>'
    else:
        cards = [_turn_card(t, scripts) for t in turns]
        thread = f'<div class="thread">{"".join(cards)}</div>'

    main = (
        '<a id="back" href="/sessions/">← sessions</a>'
        f'<div class="ihead"><h2 class="ititle">{esc(title)}</h2>'
        f'<div class="isub">{"".join(sub)}{_time(r["started_ts"])}<span>→</span>{_time(r["ts"])}</div></div>'
        f'<div class="ilinks">{"".join(links)}</div>{thread}'
    )
    return main, scripts[0] if scripts else ""


def _cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "codeview" / "sessions"


def _code_digest() -> str:
    """Hash of this plugin and the package source. If either changes, remake all generated pages."""
    import codeview

    h = hashlib.sha256(Path(__file__).read_bytes())
    root = Path(codeview.__file__).resolve().parent
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" not in path.parts:
            h.update(str(path.relative_to(root)).encode() + b"\0" + path.read_bytes())
    return h.hexdigest()


def _digest(parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _key(r: dict, deps: dict, style: str, code: str) -> str:
    """Include everything that determines a transcript page's content. Same key, same page."""
    return _digest([r, deps, style, code])


def _data_key(r: dict) -> str:
    """What determines ccreel show output. The list row changes when the session is updated."""
    return _digest([r, SHOW_ARGS])


def _load_index(cache: Path) -> dict[str, dict]:
    """Index from session ID to {"page": page key, "data": output key}. Unreadable items count as absent."""
    try:
        data = json.loads((cache / CACHE_INDEX).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def _load_turns(cache: Path, sid: str) -> list[dict] | None:
    try:
        turns = json.loads((cache / f"{sid}.json").read_text())
        return turns if isinstance(turns, list) else None
    except (OSError, ValueError):
        return None


def _save_cache(cache: Path, index: dict, keep: set[str]) -> None:
    """Delete entries of sessions gone from the list and rewrite the index. Failure does not stop
    the build."""
    try:
        for f in [*cache.glob("*.html"), *cache.glob("*.json")]:
            if f.name != CACHE_INDEX and f.stem not in keep:
                f.unlink()
        tmp = cache / (CACHE_INDEX + ".tmp")
        tmp.write_text(json.dumps({k: v for k, v in index.items() if k in keep}))
        tmp.replace(cache / CACHE_INDEX)
    except OSError as e:
        print(f"warning: sessions: could not update the cache: {e}", file=sys.stderr)


def build(ctx) -> None:
    from codeview.layout import TIME_SCRIPT, get_style_href, page
    from codeview.style import write

    rows = _sessions(ctx)
    if not rows:
        return
    opts = _opts(ctx)
    write(
        ctx.public / "sessions" / "index.html",
        page(
            "sessions",
            _side(rows),
            _list_main(ctx, rows),
            detail=True,
            extra_script=TIME_SCRIPT + FILTER_SCRIPT,
            width="w-issue",
            path="/sessions/index.html",
        ),
    )

    cache = _cache_dir()
    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"warning: sessions: no cache, rebuild all: {e}", file=sys.stderr)
    index = _load_index(cache)
    style, code = get_style_href(), _code_digest()
    plans = []
    for r in rows:
        deps = {
            "issue_href": _issue_href(ctx.public, r["repo"], r["issue"]) if r.get("issue") else None,
            "slug": _repo_slug(ctx, r["repo"]),
            "label": _dir_label(ctx, r),
        }
        entry = index.get(r["id"], {})
        key, dkey = _key(r, deps, style, code), _data_key(r)
        hit = entry.get("page") == key and (cache / f"{r['id']}.html").is_file()
        plans.append((r, deps, key, dkey, hit))

    turns_of: dict[str, list[dict] | None] = {}
    for r, _, _, dkey, hit in plans:
        if not hit and index.get(r["id"], {}).get("data") == dkey:
            turns_of[r["id"]] = _load_turns(cache, r["id"])
    todo = [r for r, *_, hit in plans if not hit and turns_of.get(r["id"]) is None]
    # ccreel is launched once per session, so run them in parallel
    with ThreadPoolExecutor(max_workers=8) as pool:
        turns_of.update(zip((r["id"] for r in todo), pool.map(lambda r: _turns(opts, r), todo)))

    rebuilt = 0
    for r, deps, key, dkey, hit in plans:
        path = f"/sessions/{r['id']}.html"
        cached = cache / f"{r['id']}.html"
        if hit:
            try:
                write(ctx.public / path.lstrip("/"), cached.read_text())
                continue
            except OSError:
                turns = _load_turns(cache, r["id"])
                turns_of[r["id"]] = turns if turns is not None else _turns(opts, r)
        turns = turns_of[r["id"]]
        rebuilt += 1
        main, script = _session_main(r, deps, turns)
        doc = page(
            f"{r['repo']} {r['title']}",
            _page_side(),
            main,
            detail=True,
            extra_script=script + TIME_SCRIPT + COPY_SCRIPT,
            width="w-issue",
            path=path,
        )
        write(ctx.public / path.lstrip("/"), doc)
        # Do not reuse an unreadable session; reread it on the next build
        if turns is not None:
            try:
                (cache / f"{r['id']}.json").write_text(json.dumps(turns, ensure_ascii=False))
                cached.write_text(doc)
                index[r["id"]] = {"page": key, "data": dkey}
            except OSError:
                index.pop(r["id"], None)
        else:
            index.pop(r["id"], None)
    _save_cache(cache, index, {r["id"] for r in rows})
    print(f"sessions: {len(rows)} pages ({rebuilt} rebuilt, {len(todo)} fetched)", file=sys.stderr)


def fingerprint(ctx) -> str:
    """Round the latest update to every_hours buckets. However much you chat within a bucket, it adds no publish."""
    rows = _sessions(ctx)
    if not rows:
        return "sessions none"
    span = _opts(ctx)["every_hours"] * 3600
    return f"sessions {max(r['ts'] for r in rows) // span}"
