"""Example plugin examples/plugins/sessions.py: write session pages from the ccreel list and transcripts."""

from __future__ import annotations

import json
import posixpath
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from conftest import ROOT, git

EXAMPLE = ROOT / "examples" / "plugins" / "sessions.py"

# Fake ccreel. `list` returns $FAKE_CCREEL_DIR/list-<config dir name>.jsonl (else list.jsonl) and
# `show <id>` returns <id>.jsonl. Records the received args in calls.log
FAKE_CCREEL = """#!/usr/bin/env python3
import os, sys
d = os.environ["FAKE_CCREEL_DIR"]
with open(os.path.join(d, "calls.log"), "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
config = os.path.basename(sys.argv[sys.argv.index("--config-dir") + 1])
name = sys.argv[2]
if sys.argv[1] == "list":
    name = "list-" + config if os.path.exists(os.path.join(d, "list-" + config + ".jsonl")) else "list"
path = os.path.join(d, name + ".jsonl")
if not os.path.exists(path):
    sys.stderr.write("no session\\n")
    sys.exit(1)
sys.stdout.write(open(path).read())
"""

# Issue source returning one alpha Issue. If a file `closed` sits next to the config, it is closed
# and not returned
SOURCE = '''
from pathlib import Path

from codeview.issues import Issue


def issues(ctx, account, repos):
    if (Path(__file__).parent / "closed").exists():
        return []
    return [
        Issue(
            account=account.name, repo=repo.path.name, slug=repo.slug, ref="01",
            title="first issue", kind="", state="Open", updated=1,
        )
        for repo in repos
        if repo.path.name == "alpha"
    ]
'''

SESSIONS = [
    {
        "id": "aaaa1111-0000-0000-0000-000000000000",
        "repo": "alpha",
        "branch": "claude/1-first",
        "issue": "1",
        "title": "最初の作業",
        "first_prompt": "main.py を直したい",
        "prompts": 3,
        "started": "2026-03-01T00:00:00Z",
        "updated": "2026-03-01T01:00:00Z",
    },
    {
        "id": "bbbb2222-0000-0000-0000-000000000000",
        "repo": "beta",
        "title": "別の相談",
        "first_prompt": "beta について",
        "prompts": 2,
        "started": "2026-02-01T00:00:00Z",
        "updated": "2026-02-01T00:30:00Z",
    },
]

TURNS = [
    {
        "turn": 1,
        "time": "2026-03-01T00:00:00Z",
        "prompt": "main.py を直したい\n2行目",
        "messages": [{"kind": "text", "text": "**直します** <script>alert(1)</script>"}],
    },
    {"turn": 2, "time": "2026-03-01T00:10:00Z", "prompt": "続けて", "messages": []},
]


def _first(name: str = "id") -> str:
    return SESSIONS[0][name]


@pytest.fixture
def ccreel(site, tmp_path: Path) -> Path:
    d = tmp_path / "ccreel"
    d.mkdir()
    (d / "list.jsonl").write_text("".join(json.dumps(s) + "\n" for s in SESSIONS))
    # Make show fail for the beta session (no transcript file)
    (d / f"{_first()}.jsonl").write_text("".join(json.dumps(t) + "\n" for t in TURNS))
    exe = tmp_path / "bin" / "ccreel"
    exe.write_text(FAKE_CCREEL)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    site.env["FAKE_CCREEL_DIR"] = str(d)
    return d


def _use_sessions(site, extra: str = "") -> None:
    """Put the example plugin and an Issue source next to the config, and make the latter the source
    for the account that holds alpha."""
    shutil.copy(EXAMPLE, site.config.parent / "sessions.py")
    (site.config.parent / "issuesrc.py").write_text(SOURCE)
    site.write_config(
        site.config.read_text().replace('groups = ["own"]\n', 'groups = ["own"]\nissues = "issuesrc"\n')
        + '\n[plugins]\nmodules = ["issuesrc", "sessions"]\n'
        + extra
    )


def _page(public: Path, session: dict) -> str:
    return (public / "sessions" / f"{session['id']}.html").read_text()


# Guarantee: The sessions example extension calls ccreel list --json --limit 0 --since <days>d --config-dir <dir> for each of the config_dirs in [plugins.sessions].
# Guarantee: The sessions example extension merges the lists of all config dirs and writes them newest first to public/sessions/index.html.
# Guarantee: The sessions example extension writes the transcript of each session from ccreel show <id> --json to public/sessions/<id>.html.
# Guarantee: A session transcript page shows the text of the prompts and responses.
# Guarantee: A session transcript page shows the ccreel resume <id> line.
def test_list_and_session_pages(site, ccreel):
    _use_sessions(site)
    public, _ = site.build()
    listing = (public / "sessions" / "index.html").read_text()
    assert "最初の作業" in listing and "別の相談" in listing
    assert 'data-repo="alpha"' in listing and 'data-issue="1"' in listing
    # Newest first
    assert listing.index("最初の作業") < listing.index("別の相談")
    page = _page(public, SESSIONS[0])
    assert "main.py を直したい\n2行目" in page
    assert "続けて" in page
    assert f"ccreel resume {_first()}" in page
    calls = (ccreel / "calls.log").read_text().splitlines()
    assert f"list --json --limit 0 --since 30d --config-dir {site.home}/.claude" in calls
    assert any(c.startswith(f"show {_first()} --json ") for c in calls)


# Guarantee: A session transcript page renders the response Markdown without emitting raw HTML or <script>.
def test_reply_markdown_is_safe(site, ccreel):
    _use_sessions(site)
    public, _ = site.build()
    page = _page(public, SESSIONS[0])
    assert "<strong>直します</strong>" in page
    # Raw HTML in responses is not executed
    assert "<script>alert(1)</script>" not in page


# Guarantee: If the issue of a session points to an Issue in the list, it is made a link to that Issue's page, ignoring leading zeros.
# Guarantee: If the repo of a session is a scanned repo, the session page links to the repo's page.
def test_links_to_issue_and_repo(site, ccreel):
    _use_sessions(site)
    public, _ = site.build()
    page = _page(public, SESSIONS[0])
    # Issue 01 appears as 1 in ccreel. Match ignoring leading zeros
    assert 'href="../issues/me/alpha/01.html"' in page
    assert 'href="../alpha/index.html"' in page
    # A session without an Issue has no Issue link
    other = _page(public, SESSIONS[1])
    assert "issues/" not in other.split('class="isub"')[1].split("</div>")[0]
    assert 'href="../beta/index.html"' in other


# Guarantee: When the issue of a session points to an Issue not in the list, it is not made a link.
# Guarantee: When the repo of a session is not among the scan targets, it is not made a link.
def test_unlinked_when_issue_or_repo_is_missing(site, ccreel):
    # An Issue number not in the list is plain text. A repo outside the scan is not linked
    rows = [dict(SESSIONS[0], issue="9"), dict(SESSIONS[1], repo="elsewhere", issue="2")]
    (ccreel / "list.jsonl").write_text("".join(json.dumps(s) + "\n" for s in rows))
    _use_sessions(site)
    public, _ = site.build()
    page = _page(public, SESSIONS[0])
    assert "<span>#9</span>" in page and "issues/me/alpha/09.html" not in page
    other = _page(public, SESSIONS[1])
    assert "<span>#2</span>" in other and "../elsewhere/" not in other and 'class="k">Repo<' not in other


# Guarantee: A session whose show failed still gets a transcript page, which shows Could not read this session.
def test_unreadable_session_still_gets_a_page(site, ccreel):
    _use_sessions(site)
    public, proc = site.build()
    # An unreadable session still gets a page, so the list link does not break
    assert "Could not read this session" in _page(public, SESSIONS[1])
    assert "Could not read this session" not in _page(public, SESSIONS[0])
    assert f"ccreel show {SESSIONS[1]['id']} failed" in proc.stderr


# Guarantee: The sessions example extension puts a link to sessions and the count in the left menu of the top page.
# Guarantee: The sessions example extension does not show session titles on the top page.
def test_top_menu_links_sessions_without_titles(site, ccreel):
    _use_sessions(site)
    public, _ = site.build()
    top = (public / "index.html").read_text()
    assert 'href="sessions/index.html"' in top
    assert '<span class="m">2</span>' in top
    assert "最初の作業" not in top and "別の相談" not in top


# Guarantee: The sessions example extension calls ccreel list --json --limit 0 --since <days>d --config-dir <dir> for each of the config_dirs in [plugins.sessions].
def test_passes_config_dir_and_period(site, ccreel):
    _use_sessions(site, '\n[plugins.sessions]\nconfig_dirs = ["~/.claude-x"]\ndays = 7\n')
    public, _ = site.build()
    calls = (ccreel / "calls.log").read_text().splitlines()
    first = next(c for c in calls if c.startswith("list "))
    assert "--since 7d" in first
    assert f"--config-dir {site.home}/.claude-x" in first
    # With one config dir, the origin of a session is not shown
    assert ".claude-x" not in (public / "sessions" / "index.html").read_text()


# Guarantee: The sessions example extension merges the lists of all config dirs and writes them newest first to public/sessions/index.html.
# Guarantee: The sessions example extension writes the transcript of each session from ccreel show <id> --json to public/sessions/<id>.html.
def test_merges_config_dirs(site, ccreel):
    work = {
        "id": "cccc3333-0000-0000-0000-000000000000",
        "repo": "gamma",
        "title": "仕事の相談",
        "first_prompt": "gamma の件",
        "prompts": 4,
        "started": "2026-02-15T00:00:00Z",
        "updated": "2026-02-15T00:30:00Z",
    }
    (ccreel / "list-.claude-work.jsonl").write_text(json.dumps(work) + "\n")
    _use_sessions(site, '\n[plugins.sessions]\nconfig_dirs = ["~/.claude", "~/.claude-work"]\n')
    public, _ = site.build()
    listing = (public / "sessions" / "index.html").read_text()
    # Merged newest update first
    order = [listing.index(t) for t in ("最初の作業", "仕事の相談", "別の相談")]
    assert order == sorted(order)
    assert ".claude-work" in listing
    calls = (ccreel / "calls.log").read_text().splitlines()
    assert f"show {work['id']} --json --max-chars 20000 --max-total 0 --config-dir {site.home}/.claude-work" in calls
    assert (public / "sessions" / f"{work['id']}.html").is_file()


# Guarantee: When list fails for some config dirs, the sessions example extension prints a warning, skips them, and does not stop generation.
def test_build_survives_one_failing_config_dir(site, ccreel):
    _use_sessions(site, '\n[plugins.sessions]\nconfig_dirs = ["~/.claude", "~/.claude-broken"]\n')
    (ccreel / "list-.claude-broken.jsonl").write_text("not json\n")
    public, proc = site.build()
    assert "最初の作業" in (public / "sessions" / "index.html").read_text()
    assert "warning: sessions: ccreel list failed for ~/.claude-broken" in proc.stderr


def _assert_build_stops(site, *reasons: str) -> None:
    _, proc = site.build(check=False)
    assert proc.returncode != 0
    assert "error:" in proc.stderr
    for reason in reasons:
        assert reason in proc.stderr
    assert not (Path(site.env["CODEVIEW_OUT"]) / "public").exists()


# Guarantee: When list fails for every config dir (including when ccreel is missing), codeview build prints error: and the reason for each config dir, exits non-zero, and does not create public/.
def test_build_stops_without_ccreel(site, ccreel):
    _use_sessions(site, '\n[plugins.sessions]\nccreel = "/nonexistent/ccreel"\n')
    _assert_build_stops(site, "~/.claude", "/nonexistent/ccreel")


# Guarantee: When list fails for every config dir (including when ccreel is missing), codeview build prints error: and the reason for each config dir, exits non-zero, and does not create public/.
def test_build_stops_when_every_list_fails(site, ccreel):
    _use_sessions(site, '\n[plugins.sessions]\nconfig_dirs = ["~/.claude", "~/.claude-broken"]\n')
    (ccreel / "list.jsonl").unlink()
    (ccreel / "list-.claude-broken.jsonl").write_text("not json\n")
    # A reason appears per config dir. The first is the fake ccreel's stderr, the second a JSON error
    _assert_build_stops(site, "~/.claude: no session", "~/.claude-broken: ")


# Guarantee: If a line of list lacks any of id, repo, title, prompts, started, or updated, it is treated as a failure of list for that config dir.
@pytest.mark.parametrize("field", ["id", "repo", "title", "prompts", "started", "updated"])
def test_build_stops_when_a_list_row_lacks_a_field(site, ccreel, field):
    row = {k: v for k, v in SESSIONS[0].items() if k != field}
    (ccreel / "list.jsonl").write_text(json.dumps(row) + "\n")
    _use_sessions(site)
    _assert_build_stops(site, "~/.claude", f"'{field}'")


# Guarantee: When list succeeds with zero entries, the sessions example extension does not stop, and generation ends without writing session pages.
def test_build_with_empty_list_is_not_an_error(site, ccreel):
    (ccreel / "list.jsonl").write_text("")
    _use_sessions(site)
    public, _ = site.build()
    assert (public / "index.html").is_file()
    assert not (public / "sessions").exists()


# Guarantee: When list fails for every config dir, codeview publish --if-changed exits non-zero without pushing.
def test_publish_if_changed_does_not_push_when_list_fails(site, ccreel, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(site.config.parent, "remote", "add", "origin", str(remote))
    _use_sessions(site, '\n[plugins.sessions]\nccreel = "/nonexistent/ccreel"\n')
    proc = site.run("-m", "codeview", "publish", "--if-changed", check=False)
    assert proc.returncode != 0
    assert "/nonexistent/ccreel" in proc.stderr
    assert git(remote, "branch", "--list", "deploy") == ""


# Guarantee: If [plugins.sessions] has a key other than ccreel, config_dirs, days, and every_hours, or a type error, codeview prints error: and exits non-zero.
@pytest.mark.parametrize(
    "extra, message",
    [
        ("everyhours = 3", "unknown key 'everyhours'"),
        ('days = "7"', "'days' must be a positive integer"),
        ("every_hours = 0", "'every_hours' must be a positive integer"),
        ("config_dirs = []", "'config_dirs' must be a non-empty list of strings"),
        ('ccreel = ""', "'ccreel' must be a non-empty string"),
    ],
)
def test_rejects_bad_options(site, ccreel, extra, message):
    _use_sessions(site, f"\n[plugins.sessions]\n{extra}\n")
    _, proc = site.build(check=False)
    assert proc.returncode != 0
    assert "error:" in proc.stderr and message in proc.stderr


# Guarantee: The fingerprint() of the sessions example extension rounds the latest update time to every_hours buckets, and does not change on updates within a bucket.
def test_fingerprint_moves_only_across_windows(site, ccreel):
    _use_sessions(site)

    def at(newest: str, older: str = "2026-02-01T00:30:00Z") -> str:
        rows = [dict(SESSIONS[0], updated=newest), dict(SESSIONS[1], updated=older)]
        (ccreel / "list.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        return site.fingerprint()

    # Default every_hours is 3. Unchanged while the latest update stays in the same bucket (00:00-03:00)
    assert at("2026-03-01T00:10:00Z") == at("2026-03-01T02:50:00Z")
    assert at("2026-03-01T02:50:00Z") != at("2026-03-01T03:10:00Z")
    # Activity in the older session changes nothing unless it passes the latest; then it counts as latest
    assert at("2026-03-01T01:00:00Z") == at("2026-03-01T01:00:00Z", older="2026-02-20T00:00:00Z")
    assert at("2026-03-01T01:00:00Z") != at("2026-03-01T01:00:00Z", older="2026-03-05T00:00:00Z")


# Guarantee: The fingerprint() of the sessions example extension rounds the latest update time to every_hours buckets, and does not change on updates within a bucket.
def test_fingerprint_follows_every_hours(site, ccreel):
    _use_sessions(site, "\n[plugins.sessions]\nevery_hours = 24\n")
    (ccreel / "list.jsonl").write_text(json.dumps(dict(SESSIONS[0], updated="2026-03-01T03:10:00Z")) + "\n")
    inside = site.fingerprint()
    (ccreel / "list.jsonl").write_text(json.dumps(dict(SESSIONS[0], updated="2026-03-01T23:50:00Z")) + "\n")
    assert site.fingerprint() == inside
    (ccreel / "list.jsonl").write_text(json.dumps(dict(SESSIONS[0], updated="2026-03-02T00:10:00Z")) + "\n")
    assert site.fingerprint() != inside


def _shows(ccreel: Path) -> list[str]:
    log = ccreel / "calls.log"
    lines = log.read_text().splitlines() if log.exists() else []
    log.unlink(missing_ok=True)
    return [line.split()[1] for line in lines if line.startswith("show ")]


def _cache(site) -> Path:
    return Path(site.env["XDG_CACHE_HOME"]) / "codeview" / "sessions"


# Guarantee: A second generation reuses the page of a session whose content is unchanged without calling show, but reads again a session whose previous show failed.
def test_second_build_reuses_unchanged_pages(site, ccreel):
    _use_sessions(site)
    public, _ = site.build()
    first = _page(public, SESSIONS[0])
    assert set(_shows(ccreel)) == {SESSIONS[0]["id"], SESSIONS[1]["id"]}
    public, proc = site.build()
    # Readable ones are not reread. Unreadable ones are not reused and are reread every time
    assert _shows(ccreel) == [SESSIONS[1]["id"]]
    assert _page(public, SESSIONS[0]) == first
    assert "sessions: 2 pages (1 rebuilt, 1 fetched)" in proc.stderr


# Guarantee: The page of an updated session is rebuilt.
# Guarantee: show is called again only when the session was updated or its previous show failed.
def test_updated_session_is_rebuilt(site, ccreel):
    _use_sessions(site)
    site.build()
    _shows(ccreel)
    rows = [dict(s) for s in SESSIONS]
    rows[0]["updated"] = "2026-03-02T00:00:00Z"
    turns = TURNS + [{"turn": 3, "time": "2026-03-02T00:00:00Z", "prompt": "追記した発言", "messages": []}]
    (ccreel / "list.jsonl").write_text("".join(json.dumps(s) + "\n" for s in rows))
    (ccreel / f"{_first()}.jsonl").write_text("".join(json.dumps(t) + "\n" for t in turns))
    public, _ = site.build()
    assert _first() in _shows(ccreel)
    assert "追記した発言" in _page(public, SESSIONS[0])


# Guarantee: The page of a session whose Issue state changed is rebuilt.
# Guarantee: show is called again only when the session was updated or its previous show failed.
def test_issue_link_follows_issue_state(site, ccreel):
    _use_sessions(site)
    site.build()
    _shows(ccreel)
    # Once Issue 01 is closed its page disappears, so drop the link instead of reusing. Sessions are
    # unchanged, so no ccreel call
    (site.config.parent / "closed").write_text("")
    public, _ = site.build()
    assert _first() not in _shows(ccreel)
    page = _page(public, SESSIONS[0])
    assert "issues/me/alpha/01.html" not in page
    assert "<span>#1</span>" in page


# Guarantee: When only the session pages are rebuilt because the Issue state or the package code changed, the cached show output is used.
# Guarantee: show is called again only when the session was updated or its previous show failed.
def test_rebuilt_page_reuses_cached_show(site, ccreel):
    _use_sessions(site)
    public, _ = site.build()
    first = (public / "sessions" / f"{_first()}.html").read_text()
    _shows(ccreel)
    # As after a package or plugin code change, only the page keys stop matching
    index_path = _cache(site) / "index.json"
    index = json.loads(index_path.read_text())
    for entry in index.values():
        entry["page"] = "stale"
    index_path.write_text(json.dumps(index))
    public, proc = site.build()
    # Readable ones are rebuilt from saved output. Unreadable ones are reread as before
    assert _first() not in _shows(ccreel)
    assert (public / "sessions" / f"{_first()}.html").read_text() == first
    assert "(2 rebuilt, 1 fetched)" in proc.stderr


# Guarantee: The cache of a session that disappeared from the list is deleted.
def test_expired_sessions_leave_the_cache(site, ccreel):
    _use_sessions(site)
    site.build()
    assert (_cache(site) / f"{_first()}.html").is_file()
    (ccreel / "list.jsonl").write_text(json.dumps(SESSIONS[1]) + "\n")
    public, _ = site.build()
    assert not (_cache(site) / f"{_first()}.html").exists()
    assert not (_cache(site) / f"{_first()}.json").exists()
    assert not (public / "sessions" / f"{_first()}.html").exists()
    assert _first() not in json.loads((_cache(site) / "index.json").read_text())


# Guarantee: The left list of a session page shows no counts.
def test_session_page_side_has_no_counts(site, ccreel):
    _use_sessions(site)
    public, _ = site.build()
    side = _page(public, SESSIONS[0]).split('<aside id="side">')[1].split("</aside>")[0]
    assert "All sessions" in side
    assert 'class="m"' not in side


_LINK = re.compile(r"""<[^>]+?\s(?:href|src)="([^"]*)\"""")


# Guarantee: The href and src of pages generated by the sessions example extension are relative paths, like those of package pages, and point to targets that exist in public/.
def test_links_are_relative_and_resolve(site, ccreel):
    _use_sessions(site)
    public, _ = site.build()
    pages = list((public / "sessions").glob("*.html"))
    assert len(pages) == 3
    # The second run writes out reused pages. Both meet the same conditions
    site.build()
    for page in pages:
        here = posixpath.dirname(page.relative_to(public).as_posix())
        for target in _LINK.findall(page.read_text()):
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            assert not target.startswith("/"), (page.name, target)
            path = target.split("#")[0].split("?")[0]
            resolved = posixpath.normpath(posixpath.join(here, path))
            assert (public / resolved).is_file(), (page.name, target)
