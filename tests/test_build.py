"""Check scanning, file pages, plugins and config errors through the generated output."""

from __future__ import annotations

import html
import os
import re
import time
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from conftest import commit, gh_row, git
from codeview.render import HTML_FIT_SCRIPT


# Guarantee: A children root scans every git repo directly under it.
# Guarantee: A scanned repo gets pages for the files in its HEAD.
# Guarantee: The top page lists links to the scanned repos.
# Guarantee: Paths that start with an entry of exclude_prefixes get no page.
# Guarantee: Files with an extension in skip_exts get no page.
# Guarantee: Uncommitted files get no page.
# Guarantee: Directories listed in skip_dirs are not scanned.
# Guarantee: A directory whose .git is a file (a worktree) is not scanned.
def test_scans_children_and_skips(site):
    public, _ = site.build()
    alpha = public / "alpha"
    assert (alpha / "main.py.html").is_file()
    assert (alpha / "docs" / "guide.md.html").is_file()
    # exclude_prefixes, skip_exts and uncommitted files are not emitted
    assert not (alpha / "secrets").exists()
    assert not (alpha / "logo.png.html").exists()
    assert not (alpha / "uncommitted.py.html").exists()
    # skip_dirs and worktrees (.git is a file) are not scanned
    assert not (public / "old").exists()
    assert not (public / "wt").exists()
    index = (public / "index.html").read_text()
    assert 'href="alpha/index.html"' in index and 'href="beta/index.html"' in index


# Guarantee: A path root scans only that one repo.
def test_scans_single_repo_path(site):
    text = site.config.read_text().replace(
        '[[roots]]\ngroup = "work"\nchildren = "{0}/work"'.format(site.home),
        '[[roots]]\ngroup = "work"\npath = "{0}/work/beta"'.format(site.home),
    )
    site.write_config(text)
    public, _ = site.build()
    assert (public / "beta" / "app.py.html").is_file()
    assert not (public / "gamma").exists()


REPO_SCAN = """
[scan.repos."alpha"]
skip_exts = [".PY"]
exclude_prefixes = ["docs/"]
"""


def _repo_scan_site(site, extra=REPO_SCAN):
    # Put files with the same extension and path as alpha in beta too
    commit(
        site.home / "own" / "alpha",
        {"README.md": "[g](docs/guide.md) [m](main.py) [l](logo.png)\n"},
    )
    commit(
        site.home / "work" / "beta",
        {
            "main.py": "m = 1\n",
            "docs/guide.md": "# guide\n",
            "logo.png": "not really a png\n",
            "README.md": "[g](docs/guide.md) [m](main.py) [l](logo.png)\n",
        },
    )
    site.write_config(site.config.read_text() + extra)


# Guarantee: The skip_exts and exclude_prefixes written in [scan.repos."<slug>"] apply only to the repo of that slug, in addition to the global [scan] values.
# Guarantee: Files excluded per repo, like files excluded globally, are not Markdown link targets (they are not linked and only the text remains).
def test_repo_scan_adds_to_global_for_that_repo_only(site):
    _repo_scan_site(site)
    public, _ = site.build()
    alpha, beta = public / "alpha", public / "beta"
    # Per-repo exclusions apply only to that repo (extensions are case-insensitive)
    assert not (alpha / "main.py.html").exists()
    assert not (alpha / "docs").exists()
    assert (beta / "main.py.html").is_file()
    assert (beta / "docs" / "guide.md.html").is_file()
    # Global exclusions remain after the additions
    assert not (alpha / "logo.png.html").exists()
    assert not (beta / "logo.png.html").exists()
    assert (alpha / "README.md.html").is_file()
    # Excluded files are not Markdown link targets (only the text remains)
    for page in (alpha / "README.md.html", alpha / "index.html"):
        found = _anchors(page)
        assert "g" not in found and "m" not in found and "l" not in found
    found = _anchors(beta / "README.md.html")
    assert "g" in found and "m" in found and "l" not in found
    _assert_relative_and_resolvable(public)


# Guarantee: A GitHub URL pointing to a file excluded per repo stays an external URL.
def test_repo_scan_excluded_file_is_not_a_github_link_target(site):
    _repo_scan_site(site)
    commit(
        site.home / "own" / "alpha",
        {"README.md": "[m](https://github.com/me/alpha/blob/main/main.py)\n"},
    )
    public, _ = site.build()
    found = _anchors(public / "alpha" / "README.md.html")
    assert found["m"].startswith("https://github.com/")


# Guarantee: If [scan.repos."<slug>"] has a key other than skip_exts and exclude_prefixes, codeview prints error:, exits non-zero, and does not create public/.
def test_repo_scan_unknown_key_stops_before_build(site):
    _repo_scan_site(site, '\n[scan.repos."alpha"]\nskip_dirs = ["x"]\n')
    public, proc = site.build(check=False)
    assert proc.returncode != 0
    assert "error:" in proc.stderr and "skip_dirs" in proc.stderr
    assert not public.exists()


# Guarantee: If a per-slug value of [scan.repos] is not a table, codeview prints error:, exits non-zero, and does not create public/.
def test_repo_scan_must_be_a_table_per_repo(site):
    site.write_config(site.config.read_text() + '\n[scan.repos]\nalpha = ".png"\n')
    public, proc = site.build(check=False)
    assert proc.returncode != 0 and "error:" in proc.stderr
    assert not public.exists()


# Guarantee: Writing in [scan.repos] a slug that is not among the scan targets does not stop build, and the slug is printed to standard error.
def test_repo_scan_unknown_slug_warns_and_continues(site):
    site.write_config(site.config.read_text() + '\n[scan.repos."gone"]\nskip_exts = [".py"]\n')
    public, proc = site.build()
    assert "no such repo: gone" in proc.stderr
    assert (public / "alpha" / "main.py.html").is_file()


# Guarantee: build --incremental rebuilds a repo whose per-repo settings ([scan.repos]) changed.
# Guarantee: The output of build --incremental is the same as that of a rebuild without it.
def test_repo_scan_change_rebuilds_incrementally(site, tmp_path):
    _repo_scan_site(site, "")
    _build_incremental(site)
    site.write_config(site.config.read_text() + REPO_SCAN)
    public, err = _build_incremental(site)
    assert not (public / "alpha" / "main.py.html").exists()
    assert _tree(public) == _tree(_full_build_elsewhere(site, tmp_path / "1"))


# Guarantee: The page of a directory that has a README renders the README below the listing.
# Guarantee: The page of a directory without a README renders the first file of the listing in the same position as a README.
def test_readme_on_directory_page(site):
    public, _ = site.build()
    page = (public / "alpha" / "index.html").read_text()
    assert 'class="readme"' in page
    assert "alpha の説明" in page
    # A directory without a README renders the first file of the listing
    docs = (public / "alpha" / "docs" / "index.html").read_text()
    assert 'class="readme"' in docs
    assert '<a href="guide.md.html">guide.md</a>' in docs
    assert "Select a file" not in docs


# Guarantee: The page of a directory with no files directly in it shows a guide message.
def test_guide_on_directory_page_without_files(site):
    commit(site.home / "own" / "alpha", {"pkg/sub/x.py": "x = 1\n"})
    public, _ = site.build()
    page = (public / "alpha" / "pkg" / "index.html").read_text()
    assert "Select a file" in page


# Guarantee: When no extension is configured, only _middleware.js is written to functions/.
# Guarantee: When no extension is configured, the top page holds only the repo list and counts.
def test_no_plugins_means_plain_top(site):
    public, _ = site.build()
    out = public.parent
    assert sorted(p.name for p in (out / "functions").iterdir()) == ["_middleware.js"]
    index = (public / "index.html").read_text()
    assert "Select a repository" in index
    assert "repos /" in index


# Guarantee: A file page shows the line count and, when the file can be highlighted, the language in its header.
# Guarantee: A file page puts a breadcrumb from the top page in its body.
# Guarantee: A file page shows links to the previous and next files in the same directory (in the same order as the left list).
# Guarantee: The page of a file in a directory with only one file shows no previous and next links.
def test_file_page_navigation(site):
    public, _ = site.build()
    page = (public / "alpha" / "main.py.html").read_text()
    # Line count and language are shown in the header
    assert "1 line · Python · " in page
    # The body breadcrumb leads from the top page
    assert '<nav class="crumb mcrumb"><a href="../index.html">codeview</a>' in page
    assert 'href="index.html"' in page
    # Previous/next in the same directory (same case-insensitive name order as the left list)
    assert 'class="next" href="README.md.html"' in page
    assert 'class="prev"' in page and 'class="prev" href' not in page
    readme = (public / "alpha" / "README.md.html").read_text()
    assert 'class="prev" href="main.py.html"' in readme
    # A directory with one file has no previous/next
    assert 'class="pager"' not in (public / "alpha" / "docs" / "guide.md.html").read_text()



class _Frames(HTMLParser):
    def __init__(self):
        super().__init__()
        self.frames = []

    def handle_starttag(self, tag, attrs):
        if tag == "iframe":
            self.frames.append(dict(attrs))


def _frames(text):
    parser = _Frames()
    parser.feed(text)
    return parser.frames


HTML_DOC = (
    '<!doctype html><html><body><h1 class="t">A &amp; "B"</h1>\n'
    "<script>document.title = 'x' + \"y\";</script>\n</body></html>\n"
)


# Guarantee: The page of an .svg file renders it as code.
# Guarantee: The file page of .html and .htm puts in its body an <iframe> whose srcdoc is the file content with only the script that sends the height to the parent (HTML_FIT_SCRIPT) appended.
# Guarantee: The file page of .html and .htm has a script that grows the iframe to the height sent from its content (without JavaScript the height stays 80% of the screen).
# Guarantee: The sandbox attribute of the iframe on the file page of .html and .htm includes allow-scripts.
# Guarantee: The sandbox attribute of the iframe on the file page of .html and .htm does not include allow-same-origin.
# Guarantee: On the file page of .html and .htm, the highlighted source is also readable without JavaScript (through <details>).
# Guarantee: On the file page of .html and .htm, the header metadata and Copy file are the same as on other code pages, and Copy file copies the source.
# Guarantee: The file page of an .html or .htm file over 512 KiB shows no iframe and shows Too large to display.
# Guarantee: The file page of a binary .html or .htm file shows no iframe and shows Binary.
def test_html_file_page_renders_in_sandboxed_iframe(site):
    alpha = site.home / "own" / "alpha"
    big = "<p>" + "x" * (512 * 1024) + "</p>\n"
    commit(
        alpha,
        {"doc.html": HTML_DOC, "old.htm": HTML_DOC, "big.html": big, "pic.svg": "<svg/>\n"},
    )
    (alpha / "bin.html").write_bytes(b"<p>\0</p>\n")
    git(alpha, "add", "-A")
    git(alpha, "commit", "-qm", "binary html")
    public, _ = site.build()
    out = public / "alpha"
    for name in ("doc.html", "old.htm"):
        page = (out / f"{name}.html").read_text()
        [frame] = _frames(page)
        # HTMLParser decodes attribute entities, so it can be compared with the original
        assert frame["srcdoc"] == HTML_DOC + HTML_FIT_SCRIPT, name
        # The parent grows the iframe to the height sent from inside
        assert "codeviewHeight" in HTML_FIT_SCRIPT and "postMessage" in HTML_FIT_SCRIPT
        assert "addEventListener('message'" in page and "codeviewHeight" in page.split("</iframe>", 1)[1]
        tokens = frame["sandbox"].split()
        assert "allow-scripts" in tokens and "allow-same-origin" not in tokens
        # The source is on the same page, readable without JavaScript
        assert "<details" in page and 'class="hl"' in page
        assert "3 lines · HTML · " in page
        assert 'id="copy-body"' in page
        # Copy file copies source lines: removing line numbers from the lines in <details> gives the
        # original
        src = page.split('<details class="htmlsrc">', 1)[1].split("</details>", 1)[0]
        lines = re.findall(r'<span id="ln-\d+">(.*?)</span>(?=<span id="ln-|</pre>)', src, re.S)
        text = [html.unescape(re.sub(r"<[^>]+>", "", re.sub(r'<span class="linenos">.*?</span>', "", ln))) for ln in lines]
        assert "\n".join(text) + "\n" == HTML_DOC
    big_page = (out / "big.html.html").read_text()
    assert "Too large to display" in big_page and "<iframe" not in big_page
    bin_page = (out / "bin.html.html").read_text()
    assert "Binary" in bin_page and "<iframe" not in bin_page
    svg_page = (out / "pic.svg.html").read_text()
    assert "<iframe" not in svg_page and 'class="hl"' in svg_page

def _commit_at(repo, files, when):
    """Commit with a fixed committer date."""
    for name, body in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(body)
    git(repo, "add", "-A")
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-qm", "dated"],
        check=True,
        env={**os.environ, "GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when},
    )


def _head_of(page):
    return re.search(r'<div class="head".*?</span>', page, re.S).group(0)


# Guarantee: A file page header shows, after "line count · size", the date and time of the last commit that touched the file.
# Guarantee: The date written statically in a file page header does not depend on the current time at generation.
# Guarantee: The date and time in a file page header has epoch seconds in the data-ts of <time>, and with JavaScript it is rewritten to a relative time.
# Guarantee: The left list and directory pages show no dates.
def test_file_header_shows_last_modified_not_in_listing(site):
    alpha = site.home / "own" / "alpha"
    _commit_at(alpha, {"main.py": 'print("hello 2")\n'}, "2024-03-05T12:00:00Z")
    _commit_at(alpha, {"docs/guide.md": "# guide 2\n"}, "2025-11-20T12:00:00Z")
    public, _ = site.build()

    # Date of the last commit touching the path. main.py is the 2024-03-05 one, not the initial commit
    main_head = _head_of((public / "alpha" / "main.py.html").read_text())
    assert '<time data-ts="1709640000"' in main_head
    assert "1 line · Python · " in main_head
    guide = (public / "alpha" / "docs" / "guide.md.html").read_text()
    assert '<time data-ts="1763640000"' in _head_of(guide)
    # The static text is a date, not a relative time (independent of the build-time clock)
    text = re.search(r'<time data-ts="1709640000"[^>]*>([^<]*)</time>', main_head).group(1)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", text)
    assert "time[data-ts]" in (public / "alpha" / "main.py.html").read_text()

    # The left list and directory pages show no dates
    for page in (
        public / "alpha" / "main.py.html",
        public / "alpha" / "index.html",
        public / "alpha" / "docs" / "index.html",
    ):
        side = re.search(r'<aside id="side">.*?</aside>', page.read_text(), re.S).group(0)
        assert "<time" not in side
    assert "<time" not in (public / "alpha" / "index.html").read_text()


# Guarantee: In the left list, a directory whose only content is one directory is joined with that child directory into a single a/b/c row.
# Guarantee: A chain of directories in the left list stops where the content is no longer just one directory.
# Guarantee: A joined row in the left list links to the page of the deepest directory of the chain.
# Guarantee: The count on a joined row in the left list is the number of files under the deepest directory of the chain.
# Guarantee: Pages of the intermediate directories that were joined (a/, a/b/) are also written.
# Guarantee: The breadcrumb links to the intermediate directories that were joined.
def test_dir_only_chains_collapse_into_one_row(site):
    alpha = site.home / "own" / "alpha"
    commit(
        alpha,
        {
            "a/b/c/x.txt": "x\n",
            "p/q.txt": "q\n",
            "p/r/s.txt": "s\n",
            "m/n/one.txt": "1\n",
            "m/n/two.txt": "2\n",
        },
    )
    public, _ = site.build()
    top = (public / "alpha" / "index.html").read_text()
    # a is a chain of single directories, so one row covers it down to where the files are
    assert (
        '<a class="item dir" href="a/b/c/index.html"><span class="t">a/b/c</span>'
        '<span class="m">1</span></a>'
    ) in top
    # p holds files, so it is not collapsed. A chain that stops partway collapses only up to there
    assert '<a class="item dir" href="p/index.html"><span class="t">p</span><span class="m">2</span></a>' in top
    assert '<a class="item dir" href="m/n/index.html"><span class="t">m/n</span><span class="m">2</span></a>' in top
    assert '<span class="t">a</span>' not in top and '<span class="t">b</span>' not in top
    # Directories first, names ordered case-insensitively
    names = re.findall(r'<a class="item (?:dir|file)[^"]*" href="[^"]*"><span class="t">([^<]*)', top)
    assert names[:4] == ["a/b/c", "docs", "m/n", "p"]
    assert names[4:] == ["main.py", "README.md", "uncommitted.py"]

    # Pages of the collapsed intermediate directories are written too; there the rest is one row
    a = (public / "alpha" / "a" / "index.html").read_text()
    assert '<a class="item dir" href="b/c/index.html"><span class="t">b/c</span>' in a
    assert (public / "alpha" / "a" / "b" / "index.html").is_file()
    assert (public / "alpha" / "a" / "b" / "c" / "index.html").is_file()
    p = (public / "alpha" / "p" / "index.html").read_text()
    assert '<a class="item dir" href="r/index.html"><span class="t">r</span>' in p
    # The breadcrumb links to intermediate directories
    page = (public / "alpha" / "a" / "b" / "c" / "x.txt.html").read_text()
    assert '<a href="../../index.html">a</a>' in page and '<a href="../index.html">b</a>' in page
    _assert_relative_and_resolvable(public)


# Guarantee: A Markdown page with four or more headings (h1 to h3, excluding a single h1 that is the title) shows a collapsible table of contents at the top.
def test_long_markdown_gets_toc(site):
    heads = "".join(f"## 節{i}\n\n本文\n\n" for i in range(4))
    commit(site.home / "own" / "alpha", {"docs/long.md": "# 表題\n\n" + heads})
    public, _ = site.build()
    page = (public / "alpha" / "docs" / "long.md.html").read_text()
    assert '<details class="toc">' in page
    assert 'href="#節0"' in page and 'id="節0"' in page
    # Documents with few headings get none
    assert 'class="toc"' not in (public / "alpha" / "docs" / "guide.md.html").read_text()


# Guarantee: A Markdown page containing a Mermaid diagram does not load scripts from external hosts.
# Guarantee: The scripts loaded by a Markdown page containing a Mermaid diagram are files written to public/.
def test_mermaid_page_loads_only_bundled_script(site):
    md = "# 図\n\n```mermaid\ngraph TD\n  A --> B\n```\n"
    commit(site.home / "own" / "alpha", {"docs/diagram.md": md})
    public, _ = site.build()
    page_dir = public / "alpha" / "docs"
    page = (page_dir / "diagram.md.html").read_text()
    assert 'class="mermaid"' in page
    assert not re.search(r"(src\s*=|import\b[^;\n]*)[\"' (]*https?://", page)
    srcs = re.findall(r'<script\s+src="([^"]+)"', page)
    assert srcs and not any(s.startswith(("/", "http")) for s in srcs)
    for src in srcs:
        assert (page_dir / src).resolve().is_file()


# Guarantee: When the config file is missing, codeview prints error:, exits non-zero, and does not create public/.
def test_missing_config_stops_before_build(site):
    site.config.unlink()
    public, proc = site.build(check=False)
    assert proc.returncode != 0
    assert "error:" in proc.stderr
    assert not public.exists()


# Guarantee: When the config is malformed, codeview prints error:, exits non-zero, and does not create public/.
def test_broken_config_stops_before_build(site):
    site.write_config("[[roots]]\ngroup = 1\n")
    public, proc = site.build(check=False)
    assert proc.returncode != 0
    assert "error:" in proc.stderr
    assert not public.exists()


# Guarantee: When an extension that cannot be loaded is configured, codeview prints its module name, exits non-zero, and does not create public/.
def test_unknown_plugin_stops_before_build(site):
    site.write_config(site.config.read_text() + '\n[plugins]\nmodules = ["plugins.nope"]\n')
    public, proc = site.build(check=False)
    assert proc.returncode != 0
    assert "plugins.nope" in proc.stderr
    assert not public.exists()


# Guarantee: functions/_middleware.js returns 404 to requests whose host is *.pages.dev.
def test_middleware_blocks_pages_dev(site):
    public, _ = site.build()
    js = (public.parent / "functions" / "_middleware.js").read_text()
    assert "host.endsWith('.pages.dev')" in js
    assert "status: 404" in js


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = []

    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if k in ("href", "src") and v is not None:
                self.found.append(v)


_EXTERNAL = ("http:", "https:", "mailto:", "#", "//")

# Links returned by the plugin's home() / side(). They pass through the package page, so become relative
HOMESRC = '''
def home(ctx):
    return '<a class="x" href="/alpha/">home link</a><script>var a = 1 < 2;</script>'


def side(ctx):
    return '<a class="y" href="/beta/docs/">side link</a>'
'''


def _assert_relative_and_resolvable(public):
    checked = 0
    for page in public.rglob("*.html"):
        parser = _Links()
        parser.feed(page.read_text())
        for link in parser.found:
            if link.startswith(_EXTERNAL):
                continue
            assert not link.startswith("/"), f"{page}: {link}"
            target = (page.parent / unquote(link.split("#")[0])).resolve()
            assert target.is_file(), f"{page}: {link}"
            assert public.resolve() in target.parents
            checked += 1
    return checked


# Guarantee: The href and src of pages written by the package, except external URLs and in-page anchors, are relative paths that do not start with /.
# Guarantee: The relative paths in pages written by the package, resolved from the page location, point to files that exist in public/ (links to directories are written down to index.html).
def test_links_are_relative_and_resolve(site):
    commit(
        site.home / "own" / "alpha",
        {
            "docs/code.md": "コード `<a href=\"/x\">` の例\n\n[top](/) [dir](/docs/) [ext](https://example.com/)\n",
            # Includes a collapsed row (a/b/c) and the header date
            "a/b/c/x.txt": "x\n",
        },
    )
    public, _ = site.build()
    assert _assert_relative_and_resolvable(public) > 50
    page = (public / "alpha" / "docs" / "code.md.html").read_text()
    # Escaped code is not rewritten
    assert "&lt;a href=" in page and "/x" in page
    assert 'href="../../index.html"' in page and 'href="index.html"' in page
    assert 'href="https://example.com/"' in page
    # CSS is a relative path matching the depth
    assert re.search(r'<link rel=stylesheet href="\.\./\.\./style\.[0-9a-f]+\.css">', page)
    assert re.search(r'<link rel=stylesheet href="style\.[0-9a-f]+\.css">', (public / "index.html").read_text())


# Guarantee: Links starting with / in the HTML returned by an extension's side() or home() are also turned into relative paths.
def test_extension_home_and_side_links_are_relative(site):
    (site.config.parent / "homesrc.py").write_text(HOMESRC)
    site.write_config(site.config.read_text() + '\n[plugins]\nmodules = ["homesrc"]\n')
    public, _ = site.build()
    index = (public / "index.html").read_text()
    assert 'class="x" href="alpha/index.html"' in index
    assert 'class="y" href="beta/docs/index.html"' in index
    # Script bodies are not rewritten
    assert "var a = 1 < 2;" in index


class _Anchors(HTMLParser):
    """Collect body `<a>` as (text, href)."""

    def __init__(self):
        super().__init__()
        self.anchors: dict[str, str] = {}
        self._href = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag == "a":
            self._href = None

    def handle_data(self, data):
        if self._href is not None:
            self.anchors[data] = self._href


def _anchors(page_path):
    parser = _Anchors()
    parser.feed(page_path.read_text())
    return parser.anchors


def _target(page_path, href):
    """Where href resolves from the page location (without `#` onward)."""
    return (page_path.parent / unquote(href.split("#")[0])).resolve()


README_LINKS = """# alpha

[guide](docs/guide.md) [anchor](docs/guide.md#usage) [src](main.py)
[dir1](docs/) [dir2](docs) [root](/docs/guide.md) [top](.) [enc](docs/guide%2Emd?x=1)
[missing](nothing.md) [skipped](logo.png) [outside](../../x.md)
[ext](https://example.com/) [hash](#見出し)
"""


# Guarantee: In the body of Markdown rendered from a repo file, a relative link pointing to a file in the repo becomes a link to that file's page.
# Guarantee: A link pointing to a file in the repo keeps its anchor from # onward.
# Guarantee: A link pointing to a directory in the repo becomes a link to that directory's page (index.html).
# Guarantee: A Markdown body link starting with / is resolved from the repo root.
# Guarantee: Markdown body links are resolved from the location of the .md file, and point to the same target on the file page and in a README embedded in a directory page.
# Guarantee: When a Markdown body link target has no page in the repo (not in HEAD, excluded, or outside the repo), it is not linked and only the text remains.
def test_markdown_links_point_to_generated_pages(site):
    alpha = site.home / "own" / "alpha"
    commit(
        alpha,
        {
            "README.md": README_LINKS,
            "docs/guide.md": "# guide\n\n[up](../README.md) [far](../../x.md)\n",
        },
    )
    public, _ = site.build()
    out = public / "alpha"
    guide = (out / "docs" / "guide.md.html").resolve()
    main = (out / "main.py.html").resolve()
    docs_index = (out / "docs" / "index.html").resolve()
    for page_path in (out / "README.md.html", out / "index.html"):
        found = _anchors(page_path)
        assert _target(page_path, found["guide"]) == guide
        assert found["anchor"].endswith("guide.md.html#usage")
        assert _target(page_path, found["anchor"]) == guide
        assert _target(page_path, found["src"]) == main
        for name in ("dir1", "dir2"):
            assert _target(page_path, found[name]) == docs_index
        assert _target(page_path, found["root"]) == guide
        assert _target(page_path, found["top"]) == (out / "index.html").resolve()
        # % encoding is decoded for matching, and the query is dropped
        assert _target(page_path, found["enc"]) == guide and "?" not in found["enc"]
        # A target without a page is not linked; only the text remains
        text = page_path.read_text()
        for name in ("missing", "skipped", "outside"):
            assert name not in found and name in text
        assert found["ext"] == "https://example.com/"
        assert found["hash"] == "#見出し"
    # Paths resolve from the .md file, so docs/ can name a file in its parent
    page_path = out / "docs" / "guide.md.html"
    found = _anchors(page_path)
    assert _target(page_path, found["up"]) == (out / "README.md.html").resolve()
    assert "far" not in found and "far" in page_path.read_text()
    _assert_relative_and_resolvable(public)


# Guarantee: A link pointing to a file in the repo keeps its anchor from # onward.
# Guarantee: A Markdown body link starting with / is resolved from the repo root.
# Guarantee: Markdown body links are resolved from the location of the .md file, and point to the same target on the file page and in a README embedded in a directory page.
# Guarantee: When a Markdown body link target has no page in the repo (not in HEAD, excluded, or outside the repo), it is not linked and only the text remains.
def test_markdown_links_resolve_from_md_location_in_subdirectory(site):
    # A subdirectory README points to the same targets on its file page and embedded in docs/index.html
    commit(
        site.home / "own" / "alpha",
        {
            "docs/README.md": (
                "[sib](guide.md) [root](/main.py) [up](../README.md) "
                "[sec](../secrets/token.txt) [q](guide.md?x#a)\n"
            ),
        },
    )
    public, _ = site.build()
    out = public / "alpha"
    for page_path in (out / "docs" / "README.md.html", out / "docs" / "index.html"):
        found = _anchors(page_path)
        guide = (out / "docs" / "guide.md.html").resolve()
        assert _target(page_path, found["sib"]) == guide
        assert _target(page_path, found["root"]) == (out / "main.py.html").resolve()
        assert _target(page_path, found["up"]) == (out / "README.md.html").resolve()
        assert _target(page_path, found["q"]) == guide and found["q"].endswith("#a")
        # Files excluded by exclude_prefixes have no page, so become text
        assert "sec" not in found and "sec" in page_path.read_text()
    _assert_relative_and_resolvable(public)


GITHUB_LINKS = """# alpha

[blob](https://github.com/me/alpha/blob/main/docs/guide.md#usage)
[tree](https://github.com/Me/Alpha/tree/main/docs) [repo](https://github.com/me/alpha)
[cross](https://github.com/org/beta/blob/main/app.py) [issue](https://github.com/me/alpha/issues/3)
[sha](https://github.com/me/alpha/blob/0123abc/main.py) [gone](https://github.com/me/alpha/blob/main/nothing.md)
[skipped](https://github.com/me/alpha/blob/main/logo.png) [closed](https://github.com/me/alpha/issues/99)
[xacct](https://github.com/org/beta/issues/7) [pull](https://github.com/me/alpha/pull/1)
[unknown](https://github.com/me/other/blob/main/x.md)
"""


# Guarantee: A GitHub URL pointing to the top of a scanned repo becomes a link to the repo's page.
# Guarantee: A blob or tree GitHub URL becomes a link to the page of that file or directory when its ref matches the HEAD branch name.
# Guarantee: A GitHub URL turned into a link to a page keeps its anchor from # onward.
# Guarantee: A GitHub Issue URL becomes a link to that Issue's page only for an imported Issue of the same account as the document being read.
# Guarantee: A GitHub URL with no matching page (another ref, a path not in HEAD, an Issue not imported, an Issue of another account, a Pull Request, and so on) stays an external URL.
def test_github_urls_point_to_generated_pages(site):
    commit(site.home / "own" / "alpha", {"README.md": GITHUB_LINKS})
    public, _ = site.build()
    out = public / "alpha"
    for page_path in (out / "README.md.html", out / "index.html"):
        found = _anchors(page_path)
        assert _target(page_path, found["blob"]) == (out / "docs" / "guide.md.html").resolve()
        assert found["blob"].endswith("#usage")
        assert _target(page_path, found["tree"]) == (out / "docs" / "index.html").resolve()
        assert _target(page_path, found["repo"]) == (out / "index.html").resolve()
        # Links to files may cross accounts
        assert _target(page_path, found["cross"]) == (public / "beta" / "app.py.html").resolve()
        assert _target(page_path, found["issue"]) == (public / "issues" / "me" / "alpha" / "3.html").resolve()
        # No matching page, another ref, or an Issue of another account: keep the external URL
        for name in ("sha", "gone", "skipped", "closed", "xacct", "pull", "unknown"):
            assert found[name].startswith("https://github.com/"), name
    _assert_relative_and_resolvable(public)


# 1x1 GIF
GIF = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")

IMAGES_README = """# alpha

![dot](img/dot.gif) ![root](/img/dot.gif) ![space](img/my%20pic.gif) ![svg](icon.svg)
![edge](edge.webp) ![skipped](logo.png) ![hidden](secrets/pic.gif) ![big](big.webp) ![missing](nothing.gif)
![ext](https://example.com/x.png) ![out](../../x.gif)

<img src="img/dot.gif" alt="rawdot" width="10">
<img src="logo.png" alt="rawskipped"> <img src="https://example.com/y.png" alt="rawext">
"""

IMAGES_DOCS_README = """# docs

![up](../img/dot.gif) ![none](dot.gif)

<img src="../img/dot.gif" alt="rawup"> <img src="/img/dot.gif" alt="rawroot"> <img alt="nosrc">
"""


class _Imgs(HTMLParser):
    """Collect body `<img>` (alt, src) and the text emitted in place of images."""

    def __init__(self):
        super().__init__()
        self.imgs: dict[str, str] = {}
        self.noimg: list[str] = []
        self._noimg = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "img":
            self.imgs[a.get("alt", "")] = a.get("src", "")
        self._noimg = tag == "span" and a.get("class") == "noimg"

    def handle_endtag(self, tag):
        self._noimg = False

    def handle_data(self, data):
        if self._noimg:
            self.noimg.append(data)


def _imgs(page_path):
    parser = _Imgs()
    parser.feed(page_path.read_text())
    return parser


# Guarantee: Images with a target extension (.png .jpg .jpeg .gif .webp .ico .svg) that are not excluded and are 5 MiB or less are copied as is to public/<slug>/<path in repo>.
# Guarantee: Excluded images and images over 5 MiB are not copied.
# Guarantee: The page of an image file displays the image with <img>.
# Guarantee: The page of an image over 5 MiB shows no image and shows Too large to display.
# Guarantee: The page of an .svg file renders it as code.
# Guarantee: In the body of Markdown rendered from a repo file, the src of ![]() and raw HTML <img> pointing to a copied image in the repo becomes a relative path to that image.
# Guarantee: The base for resolving an image src and the handling of a leading / are the same as for links, pointing to the same target on the file page and in an embedded README.
# Guarantee: A ![]() or <img> whose target image does not exist (not in HEAD, excluded, over 5 MiB, or outside the repo) becomes the text [alt] instead of an image.
# Guarantee: A ![]() or <img> pointing to a URL outside the repo becomes the text [alt] instead of an image.
def test_images_are_copied_and_shown(site):
    alpha = site.home / "own" / "alpha"
    for name, data in {
        "img/dot.gif": GIF,
        "img/my pic.gif": GIF + b"\0",
        "secrets/pic.gif": GIF,
        "big.webp": b"\0" * (5 * 1024 * 1024 + 1),
        "edge.webp": b"\0" * (5 * 1024 * 1024),
        "icon.svg": b'<svg xmlns="http://www.w3.org/2000/svg"/>\n',
    }.items():
        (alpha / name).parent.mkdir(parents=True, exist_ok=True)
        (alpha / name).write_bytes(data)
    git(alpha, "add", "-A")
    git(alpha, "commit", "-qm", "images")
    commit(alpha, {"README.md": IMAGES_README, "docs/README.md": IMAGES_DOCS_README})
    public, _ = site.build()
    out = public / "alpha"

    # Only non-excluded images of 5 MiB or less (including exactly 5 MiB) are copied as is
    assert (out / "edge.webp").stat().st_size == 5 * 1024 * 1024
    assert (out / "img" / "dot.gif").read_bytes() == GIF
    assert (out / "img" / "my pic.gif").read_bytes() == GIF + b"\0"
    assert (out / "icon.svg").is_file()
    for gone in ("logo.png", "secrets/pic.gif", "big.webp"):
        assert not (out / gone).exists(), gone

    # An image file page displays it with <img>. Too-large images are not shown. svg stays as code
    page = out / "img" / "dot.gif.html"
    shown = _imgs(page).imgs
    assert _target(page, shown["dot.gif"]) == (out / "img" / "dot.gif").resolve()
    assert 'class="imgfile"' in page.read_text()
    assert "Too large to display" in (out / "big.webp.html").read_text()
    assert "<img" not in (out / "big.webp.html").read_text()
    svg_page = (out / "icon.svg.html").read_text()
    assert 'class="hl"' in svg_page and "<img" not in svg_page

    # Body src is relative to the page location and points to the copied image
    gif = (out / "img" / "dot.gif").resolve()
    for page in (out / "README.md.html", out / "index.html"):
        found = _imgs(page)
        for alt in ("dot", "root", "rawdot"):
            assert _target(page, found.imgs[alt]) == gif, alt
        assert _target(page, found.imgs["edge"]) == (out / "edge.webp").resolve()
        assert _target(page, found.imgs["space"]) == (out / "img" / "my pic.gif").resolve()
        assert _target(page, found.imgs["svg"]) == (out / "icon.svg").resolve()
        assert 'width="10"' in page.read_text()
        # Images without a page or outside the repo become [alt] text, not <img>
        assert found.noimg == [
            f"[{n}]"
            for n in ("skipped", "hidden", "big", "missing", "ext", "out", "rawskipped", "rawext")
        ]
        assert "example.com" not in page.read_text()
    # The base is the .md location. File page and embedded README point to the same target
    for page in (out / "docs" / "README.md.html", out / "docs" / "index.html"):
        found = _imgs(page)
        for alt in ("up", "rawup", "rawroot"):
            assert _target(page, found.imgs[alt]) == gif, alt
        assert found.noimg == ["[none]", "[nosrc]"]
    _assert_relative_and_resolvable(public)


# Guarantee: build --incremental rebuilds only the repos whose inputs changed since the previous --incremental.
# Guarantee: The output of build --incremental is the same as that of a rebuild without it.
def test_incremental_build_copies_images_like_full_build(site, tmp_path):
    alpha = site.home / "own" / "alpha"
    _build_incremental(site)
    # A commit that adds an image takes the path that rebuilds alpha
    (alpha / "dot.gif").write_bytes(GIF)
    git(alpha, "add", "-A")
    git(alpha, "commit", "-qm", "image")
    commit(alpha, {"README.md": "![dot](dot.gif)\n"})
    public, err = _build_incremental(site)
    assert "alpha: unchanged" not in err and "beta: unchanged" in err
    assert (public / "alpha" / "dot.gif").read_bytes() == GIF
    assert _tree(public) == _tree(_full_build_elsewhere(site, tmp_path / "1"))

    # After a commit removing the image, the copy is gone too
    git(alpha, "rm", "-q", "dot.gif")
    commit(alpha, {"README.md": "![dot](dot.gif)\n"})
    public, err = _build_incremental(site)
    assert "alpha: unchanged" not in err
    assert not (public / "alpha" / "dot.gif").exists()
    assert _tree(public) == _tree(_full_build_elsewhere(site, tmp_path / "2"))


def _build_incremental(site):
    proc = site.run("-m", "codeview", "build", "--incremental")
    return Path(site.env["CODEVIEW_OUT"]) / "public", proc.stderr


def _full_build_elsewhere(site, tmp_path):
    out = tmp_path / "full"
    subprocess.run(
        [sys.executable, "-m", "codeview", "build"],
        cwd=site.config.parent,
        env={**site.env, "CODEVIEW_OUT": str(out)},
        check=True,
        capture_output=True,
    )
    return out / "public"


def _tree(public):
    return {
        str(p.relative_to(public)): p.read_bytes()
        for p in public.rglob("*")
        if p.is_file()
    }


# Guarantee: The record of build --incremental is kept outside public/.
# Guarantee: build --incremental ends without writing anything when none of the repos, Issues, and extension fingerprint() changed.
def test_incremental_build_skips_when_nothing_changed(site):
    public, _ = _build_incremental(site)
    page = public / "beta" / "app.py.html"
    before = page.stat().st_mtime_ns
    _, err = _build_incremental(site)
    assert "build skipped" in err
    assert page.stat().st_mtime_ns == before
    # The record is kept outside public/ (not published)
    assert not any(p.name == ".codeview-build.json" for p in public.rglob("*"))


# Guarantee: build --incremental rebuilds only the repos whose inputs changed since the previous --incremental.
# Guarantee: build --incremental, when another repo that Markdown points to by GitHub URL changes, also rebuilds the repo that points to it.
# Guarantee: The output of build --incremental is the same as that of a rebuild without it.
# Guarantee: build --incremental leaves no pages of removed repos.
def test_incremental_build_matches_full_build(site, tmp_path):
    _build_incremental(site)
    alpha = site.home / "own" / "alpha"
    beta = site.home / "work" / "beta"
    commit(alpha, {"README.md": "[app](https://github.com/org/beta/blob/main/app.py) [x](docs/guide.md)\n"})
    public, err = _build_incremental(site)
    assert "beta: unchanged" in err and "alpha: 4 files" in err
    assert _tree(public) == _tree(_full_build_elsewhere(site, tmp_path / "1"))

    # Even if only beta changes, alpha, which points at beta's contents by GitHub URL, is rebuilt
    (beta / "app.py").unlink()
    commit(beta, {"lib.py": "w = 5\n", "a/b/c/x.txt": "x\n"})
    public, err = _build_incremental(site)
    assert "alpha: unchanged" not in err
    assert _tree(public) == _tree(_full_build_elsewhere(site, tmp_path / "2"))

    # Pages of a removed repo do not remain
    shutil.rmtree(site.home / "work" / "gamma")
    public, err = _build_incremental(site)
    assert not (public / "gamma").exists()
    assert _tree(public) == _tree(_full_build_elsewhere(site, tmp_path / "3"))


# Guarantee: The top left of the top page shows the generation time as built <time data-ts>.
# Guarantee: The generation time takes the value of CODEVIEW_BUILT_AT when it is set.
# Guarantee: The text of the generation time readable without JavaScript is YYYY-MM-DD HH:MM, and with JavaScript it is rewritten to a relative time.
# Guarantee: The generation time is not shown on pages other than the top page.
def test_index_shows_build_time_only_on_top(site):
    public, _ = site.build()
    index = (public / "index.html").read_text()
    m = re.search(r'<p class="built">built <time data-ts="(\d+)"[^>]*>([^<]+)</time>', index)
    assert m and m.group(1) == site.env["CODEVIEW_BUILT_AT"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", m.group(2))
    assert "time[data-ts]" in index
    assert 'class="built"' not in (public / "alpha" / "index.html").read_text()
    assert 'class="built"' not in (public / "beta" / "app.py.html").read_text()


# Guarantee: The generation time is not derived from SOURCE_DATE_EPOCH.
def test_build_time_ignores_source_date_epoch(site):
    # The nix develop shell sets SOURCE_DATE_EPOCH to a 1980 value
    site.env.pop("CODEVIEW_BUILT_AT")
    site.env["SOURCE_DATE_EPOCH"] = "315532800"
    before = int(time.time())
    public, _ = site.build()
    m = re.search(r'<p class="built">built <time data-ts="(\d+)"', (public / "index.html").read_text())
    assert m and int(m.group(1)) >= before


FP_PLUGIN = '''
import os
from codeview.style import write


def fingerprint(ctx):
    return os.environ.get("FP", "")


def build(ctx):
    write(ctx.public / "fp.html", os.environ.get("FP", ""))
'''


# Guarantee: build --incremental reuses repo pages when only an extension's fingerprint() changed.
# Guarantee: build --incremental rewrites extension pages when only an extension's fingerprint() changed.
def test_incremental_build_follows_plugin_fingerprint(site):
    (site.config.parent / "fp.py").write_text(FP_PLUGIN)
    site.write_config(site.config.read_text() + '\n[plugins]\nmodules = ["fp"]\n')
    site.env["FP"] = "1"
    _build_incremental(site)
    _, err = _build_incremental(site)
    assert "build skipped" in err
    # A changed plugin hash rewrites plugin pages while reusing repo pages
    site.env["FP"] = "2"
    public, err = _build_incremental(site)
    assert "build skipped" not in err and "beta: unchanged" in err
    assert (public / "fp.html").read_text() == "2"


# Guarantee: build --incremental rebuilds a repo whose location changed.
def test_incremental_build_follows_repo_location(site, tmp_path):
    site.write_config(site.config.read_text().replace(f'children = "{site.home}/own"', 'children = "~/own"'))
    _build_incremental(site)
    moved = tmp_path / "moved"
    moved.mkdir()
    shutil.copytree(site.home / "own", moved / "own", symlinks=True)
    site.env["HOME"] = str(moved)
    _, err = _build_incremental(site)
    assert "alpha: unchanged" not in err and "beta: unchanged" in err


# Guarantee: build --incremental rebuilds a repo whose owning account changed.
def test_incremental_build_follows_account(site):
    _build_incremental(site)
    git(site.home / "own" / "alpha", "remote", "set-url", "origin", "github-work:org/alpha.git")
    _, err = _build_incremental(site)
    assert "alpha: unchanged" not in err and "beta: unchanged" in err


# Guarantee: build --incremental rebuilds all repos when the package code changed.
def test_incremental_build_follows_code(site, tmp_path):
    root = tmp_path / "code"
    shutil.copytree(Path(site.env["PYTHONPATH"]) / "codeview", root / "codeview",
                    ignore=shutil.ignore_patterns("__pycache__"))
    site.env["PYTHONPATH"] = str(root)
    _build_incremental(site)
    with open(root / "codeview" / "layout.py", "a") as f:
        f.write("\n# changed\n")
    _, err = _build_incremental(site)
    assert "build skipped" not in err


# Guarantee: build --incremental rebuilds all repos when a setting other than [scan.repos] changed.
def test_incremental_build_follows_other_config(site):
    _build_incremental(site)
    site.write_config(site.config.read_text().replace('skip_exts = [".png"]', 'skip_exts = [".png", ".txt"]'))
    _, err = _build_incremental(site)
    assert "alpha: unchanged" not in err and "beta: unchanged" not in err

