"""render: Syntax highlighting and Markdown/Mermaid rendering."""

from __future__ import annotations

import html
import posixpath
import re
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

import markdown
from markdown.extensions import Extension
from markdown.extensions.toc import slugify_unicode
from markdown.postprocessors import Postprocessor
from markdown.treeprocessors import Treeprocessor
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_for_filename, guess_lexer
from pygments.util import ClassNotFound

MAX_BYTES = 512 * 1024
HIGHLIGHT_MAX_BYTES = 96 * 1024
CODE_STYLE = "github-dark"

# Images copied into the output for display. Ones that are too large are not copied
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg")
MAX_IMAGE_BYTES = 5 * 1024 * 1024

MERMAID_BLOCK = re.compile(r"```mermaid\s*\n(.*?)```", re.DOTALL)


def is_text(data: bytes) -> bool:
    return b"\0" not in data


def is_image(path: str) -> bool:
    return path.lower().endswith(IMAGE_EXTS)


def human(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def line_count(data: bytes) -> int:
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def render_code(path: str, data: bytes) -> str:
    return render_code_lang(path, data)[0]


def render_code_lang(path: str, data: bytes) -> tuple[str, str | None]:
    """Return highlighted HTML and the language name (None if not highlighted)."""
    text = data.decode("utf-8", "replace")
    if len(data) > HIGHLIGHT_MAX_BYTES:
        return '<pre class="plain">' + html.escape(text) + "</pre>", None
    try:
        lexer = get_lexer_for_filename(path, text)
    except ClassNotFound:
        try:
            lexer = guess_lexer(text)
        except ClassNotFound:
            lexer = None
    if lexer is None:
        return '<pre class="plain">' + html.escape(text) + "</pre>", None
    out = highlight(
        text, lexer, HtmlFormatter(cssclass="hl", linenos="inline", linespans="ln")
    )
    # A "text" lexer guessed from contents is not reported as a language
    lang = None if lexer.name in ("Text only", "Text") else lexer.name
    return out.replace("\n</span>", "</span>"), lang


def is_html(path: str) -> bool:
    return path.lower().endswith((".html", ".htm"))


# The parent cannot measure the content height inside the sandbox, so the content sends it.
# It sends only a number.
# It is appended at the end, so a file ending in an unclosed <script> or <!-- swallows it, and the
# frame keeps the default CSS height
HTML_FIT_SCRIPT = (
    "<script>(()=>{let last=0;const send=()=>{"
    # scrollHeight never drops below the frame height, so when nothing overflows, shrink to the
    # <html> box height
    "const d=document.documentElement;"
    "const h=Math.ceil(d.scrollHeight>innerHeight?d.scrollHeight:d.getBoundingClientRect().height);"
    "if(h!==last){last=h;parent.postMessage({codeviewHeight:h},'*');}};"
    "addEventListener('load',send);"
    "if(window.ResizeObserver){const r=new ResizeObserver(send);"
    "r.observe(document.documentElement);if(document.body)r.observe(document.body);}"
    "send();})();</script>"
)


def render_html_page(path: str, data: bytes) -> tuple[str, str | None]:
    """Return an iframe of the rendered HTML and the collapsed source.

    Without allow-same-origin, scripts inside get an opaque origin and cannot reach
    codeview's cookies or the parent page. `HTML_FIT_SCRIPT`, which reports the height to the parent,
    is appended to the content, and the parent (FILE_SCRIPT) grows the iframe to fit.
    """
    text = data.decode("utf-8", "replace")
    code, lang = render_code_lang(path, data)
    body = (
        '<iframe class="htmlview" sandbox="allow-scripts" '
        f'title="{html.escape(path.split("/")[-1], quote=True)}" '
        f'srcdoc="{html.escape(text + HTML_FIT_SCRIPT, quote=True)}"></iframe>'
        f'<details class="htmlsrc"><summary>Source</summary>{code}</details>'
    )
    return body, lang


# Schemes allowed to stay on links. javascript: and data: are removed
_LINK_SCHEMES = {"", "http", "https", "mailto"}


def _is_github(host: str) -> bool:
    host = host.lower()
    return host == "github.com" or host.endswith((".github.com", ".githubusercontent.com"))


class _Sanitize(Treeprocessor):
    """Turn images into text, and unsafe links and links to GitHub into plain text."""

    def run(self, root):
        for el in root.iter():
            if el.tag == "img":
                alt = el.get("alt") or "image"
                el.attrib.clear()
                el.tag = "span"
                el.set("class", "noimg")
                el.text = f"[{alt}]"
            elif el.tag == "a" and not self._keep(el.get("href", "")):
                el.attrib.clear()
                el.tag = "span"

    @staticmethod
    def _keep(href: str) -> bool:
        # Browsers ignore control characters and spaces, so strip them before checking
        parts = urlsplit(re.sub(r"[\x00-\x20]", "", href))
        if parts.scheme.lower() not in _LINK_SCHEMES:
            return False
        return not _is_github(parts.hostname or "")


@dataclass(frozen=True)
class LinkContext:
    """What is needed to point relative links in a repo's Markdown at the generated pages.

    md_path is the in-repo path of the `.md` being read. Resolve against it, not the location of the
    page that displays it.
    files and dirs are the in-repo paths of files and directories that become pages (root directory is "").
    """

    slug: str
    md_path: str
    files: frozenset[str]
    dirs: frozenset[str]
    # In-repo paths of images copied into the output
    images: frozenset[str] = frozenset()

    def _target(self, raw: str) -> str | None:
        """In-repo path relative to the `.md` (a leading `/` is the repo root). None if outside the repo."""
        if raw.startswith("/"):
            target = posixpath.normpath(raw.lstrip("/") or ".")
        else:
            base = posixpath.dirname(self.md_path)
            target = posixpath.normpath(posixpath.join(base, raw))
        if target == ".":
            target = ""
        if target == ".." or target.startswith("../"):
            return None
        return target

    def resolve(self, href: str) -> str | None:
        """Return the site-absolute path for a link to a page in the repo. External and anchor
        links are returned as is; targets without a page give None."""
        parts = urlsplit(href.strip())
        if parts.scheme or parts.netloc or not parts.path:
            return href
        raw = unquote(parts.path)
        target = self._target(raw)
        if target is None:
            return None
        frag = f"#{parts.fragment}" if parts.fragment else ""
        if not raw.endswith("/") and target in self.files:
            return f"/{self.slug}/{target}.html{frag}"
        if target in self.dirs:
            return f"/{self.slug}/" + (f"{target}/" if target else "") + frag
        return None

    def resolve_image(self, src: str) -> str | None:
        """Return the site-absolute path if src names a copied image, else None (including URLs
        outside the repo)."""
        parts = urlsplit(src.strip())
        if parts.scheme or parts.netloc or not parts.path:
            return None
        target = self._target(unquote(parts.path))
        if target is None or target not in self.images:
            return None
        return f"/{self.slug}/{quote(target)}"


@dataclass(frozen=True)
class GitHubRepo:
    slug: str
    account: str | None
    # Pages are built from this branch's HEAD. URLs to other refs may differ in content, so keep them
    branch: str | None
    files: frozenset[str]
    dirs: frozenset[str]


@dataclass(frozen=True)
class GitHubLinks:
    """What is needed to point GitHub URLs that match generated pages into the site.

    repos maps `owner/repo` (lowercase) to the scanned repo. issues maps (`owner/repo`, number)
    to (account, Issue page).
    """

    repos: dict[str, GitHubRepo]
    issues: dict[tuple[str, str], tuple[str, str]]

    def resolve(self, href: str, account: str | None) -> str | None:
        """Return the site-absolute path of the matching page, or None.

        Issues are linked only within the same account.
        """
        parts = urlsplit(href.strip())
        if parts.scheme.lower() not in ("http", "https"):
            return None
        if (parts.hostname or "") not in ("github.com", "www.github.com"):
            return None
        segs = [unquote(s) for s in parts.path.split("/") if s]
        if len(segs) < 2:
            return None
        key = f"{segs[0]}/{segs[1].removesuffix('.git')}".lower()
        repo = self.repos.get(key)
        if repo is None:
            return None
        rest = segs[2:]
        if not rest:
            return f"/{repo.slug}/"
        if rest[0] == "issues" and len(rest) == 2:
            hit = self.issues.get((key, rest[1]))
            if hit is not None and account is not None and hit[0] == account:
                return hit[1]
            return None
        if rest[0] not in ("blob", "tree") or repo.branch is None:
            return None
        ref = repo.branch.split("/")
        if rest[1 : 1 + len(ref)] != ref:
            return None
        target = "/".join(rest[1 + len(ref) :])
        frag = f"#{parts.fragment}" if parts.fragment else ""
        if rest[0] == "blob" and target in repo.files:
            return f"/{repo.slug}/{target}.html{frag}"
        if target in repo.dirs:
            return f"/{repo.slug}/" + (f"{target}/" if target else "") + frag
        return None


class _ResolveLinks(Treeprocessor):
    """Point links that match generated pages at those pages.

    GitHub URLs are looked up in github. With links, also resolve relative links into the repo,
    and turn targets without a page into plain text.
    """

    def __init__(
        self,
        md,
        links: LinkContext | None,
        github: GitHubLinks | None,
        account: str | None,
    ):
        super().__init__(md)
        self.links = links
        self.github = github
        self.account = account

    def run(self, root):
        for el in root.iter("a"):
            href = el.get("href")
            if href is None:
                continue
            if self.github is not None:
                inner = self.github.resolve(href, self.account)
                if inner is not None:
                    el.set("href", inner)
                    continue
            if self.links is None:
                continue
            new = self.links.resolve(href)
            if new is None:
                el.attrib.clear()
                el.tag = "span"
            else:
                el.set("href", new)


def _noimg(alt: str | None) -> str:
    return f'<span class="noimg">[{html.escape(alt or "image")}]</span>'


class _ResolveImages(Treeprocessor):
    """Point `![]()` at the copied image. Images with no target become `[alt]` text."""

    def __init__(self, md, links: LinkContext):
        super().__init__(md)
        self.links = links

    def run(self, root):
        for el in root.iter("img"):
            new = self.links.resolve_image(el.get("src", ""))
            if new is None:
                alt = el.get("alt") or "image"
                el.attrib.clear()
                el.tag = "span"
                el.set("class", "noimg")
                el.text = f"[{alt}]"
            else:
                el.set("src", new)


_IMG_TAG = re.compile(r"<img\b[^>]*>", re.I)
_ATTR = re.compile(r"""([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")


class _ResolveRawImages(Postprocessor):
    """Point raw-HTML `<img>` at copied images by the same rules as `![]()`.

    Raw HTML is stashed in htmlStash and invisible to a Treeprocessor. Rewriting the whole rendered HTML
    would resolve already-resolved `![]()` srcs again, so rewrite only the stashed chunks.
    """

    def __init__(self, md, links: LinkContext):
        super().__init__(md)
        self.links = links
        # Postprocessors also run when toc renders headings. Do not resolve a rewritten chunk again
        self._done: set[int] = set()

    def run(self, text):
        blocks = self.md.htmlStash.rawHtmlBlocks
        for i, block in enumerate(blocks):
            if i not in self._done:
                self._done.add(i)
                blocks[i] = _IMG_TAG.sub(self._img, block)
        return text

    def _img(self, m: re.Match) -> str:
        attrs = []
        src = alt = None
        for name, dq, sq, bare in _ATTR.findall(m.group(0)[len("<img") : -1].rstrip("/")):
            value = html.unescape(next((v for v in (dq, sq, bare) if v), ""))
            if name.lower() == "src":
                src = value
            else:
                if name.lower() == "alt":
                    alt = value
                attrs.append((name, value))
        new = self.links.resolve_image(src) if src is not None else None
        if new is None:
            return _noimg(alt)
        rest = "".join(f' {n}="{html.escape(v, quote=True)}"' for n, v in attrs)
        return f'<img src="{html.escape(new, quote=True)}"{rest}>'


class _NoRawHtml(Extension):
    """Do not interpret raw HTML; emit it as text. For untrusted input."""

    def extendMarkdown(self, md):
        md.preprocessors.deregister("html_block")
        md.inlinePatterns.deregister("html")
        md.treeprocessors.register(_Sanitize(md), "sanitize", 5)


ISSUE_REF = re.compile(r"(?<![\w/&#\[])#(\d+)\b")
_CODE = re.compile(r"(```.*?```|~~~.*?~~~|`[^`\n]+`)", re.S)


def _link_refs(text: str, refs: dict[str, str]) -> str:
    """Link `#N` outside code when N is in refs.

    python-markdown turns a line-leading `#N` into a heading, so those left unlinked
    are escaped and kept as text.
    """
    parts = _CODE.split(text)
    for i in range(0, len(parts), 2):
        seg = ISSUE_REF.sub(
            lambda m: f"[#{m.group(1)}]({refs[m.group(1)]})"
            if m.group(1) in refs
            else m.group(0),
            parts[i],
        )
        parts[i] = re.sub(r"(?m)^#(?=\d)", r"\\#", seg)
    return "".join(parts)


# For documents with fewer headings than this, a table of contents saves no reading effort
TOC_MIN = 4


def _toc(tokens: list[dict]) -> str:
    """Build a collapsible table of contents from h1-h3 headings. A lone title h1 is not counted."""
    flat: list[tuple[int, str, str]] = []

    def walk(items):
        for t in items:
            if t["level"] <= 3:
                flat.append((t["level"], t["id"], t["name"]))
            walk(t.get("children", []))

    walk(tokens)
    if sum(1 for lv, _, _ in flat if lv == 1) == 1:
        flat = [f for f in flat if f[0] != 1]
    if len(flat) < TOC_MIN:
        return ""
    top = min(lv for lv, _, _ in flat)
    rows = "".join(
        f'<li class="l{lv - top}"><a href="#{html.escape(i, quote=True)}">'
        f"{html.escape(html.unescape(name))}</a></li>"
        for lv, i, name in flat
    )
    return f'<details class="toc"><summary>Contents</summary><ul>{rows}</ul></details>'


def render_markdown(
    data: bytes,
    safe: bool = False,
    refs: dict[str, str] | None = None,
    links: LinkContext | None = None,
    github: GitHubLinks | None = None,
    account: str | None = None,
) -> tuple[str, str]:
    """safe is for untrusted input (no raw HTML execution, no images or GitHub links).

    refs is used only when safe, and maps `#N` to its target.
    links is used only when not safe, to resolve relative links into the repo.
    With github, GitHub URLs that match generated pages point to them, even when safe.
    account is the account of the document being read, used to decide whether to link Issues.
    """
    text = data.decode("utf-8", "replace")
    if len(data) > MAX_BYTES:
        return f'<p class="empty">Too large to display ({human(len(data))})</p>', ""
    if safe:
        text = _link_refs(text, refs or {})

    mermaid_placeholders = []

    def _sub_mermaid(m):
        idx = len(mermaid_placeholders)
        mermaid_placeholders.append(m.group(1).strip())
        return f"\n\nMERMAIDPLACEHOLDERXYZ{idx}XYZ\n\n"

    preprocessed = MERMAID_BLOCK.sub(_sub_mermaid, text)

    # attr_list can inject attributes like {: onclick=… }, so it is not used when safe
    if safe:
        extensions = ["fenced_code", "tables", "sane_lists", "codehilite", _NoRawHtml()]
    else:
        extensions = [
            "fenced_code", "tables", "toc", "attr_list", "sane_lists", "codehilite"
        ]
    md = markdown.Markdown(
        extensions=extensions,
        extension_configs={
            "codehilite": {
                "css_class": "hl",
                "linenums": False,
                "guess_lang": False,
            },
            # The default slugify drops Japanese and yields ids like `_1`, so use one that keeps it
            **({} if safe else {"toc": {"slugify": slugify_unicode}}),
        },
    )
    resolve = links if not safe else None
    if resolve is not None or github is not None:
        # Rewrite before _Sanitize (5) turns GitHub links into text
        md.treeprocessors.register(
            _ResolveLinks(md, resolve, github, account), "resolve_links", 6
        )
    if resolve is not None:
        md.treeprocessors.register(_ResolveImages(md, resolve), "resolve_images", 6)
        # Rewrite before raw_html (30) restores the stashed chunks
        md.postprocessors.register(_ResolveRawImages(md, resolve), "resolve_raw_images", 35)
    html_content = md.convert(preprocessed)

    for idx, code in enumerate(mermaid_placeholders):
        placeholder = f"<p>MERMAIDPLACEHOLDERXYZ{idx}XYZ</p>"
        mermaid_html = f'<pre class="mermaid">{html.escape(code)}</pre>'
        if placeholder in html_content:
            html_content = html_content.replace(placeholder, mermaid_html)
        else:
            html_content = re.sub(
                rf"<p>\s*MERMAIDPLACEHOLDERXYZ{idx}XYZ\s*</p>",
                mermaid_html,
                html_content,
            )

    toc = "" if safe else _toc(getattr(md, "toc_tokens", []))
    body = f'<div class="markdown-body">{toc}{html_content}</div>'

    # Load the bundled mermaid written by build.py. A classic script, so it works over file:// too.
    # layout-elk ships only as ESM, so it is bundled as an IIFE, appended to the same file and exposed
    # as mermaidLayoutElk. As on GitHub, ELK does the layout and keeps the written order
    from codeview import build

    script = (
        f'<script src="{build.MERMAID_HREF}"></script>\n'
        """<script>
mermaid.registerLayoutLoaders(mermaidLayoutElk);
mermaid.initialize({
  startOnLoad: false,
  theme: 'dark',
  layout: 'elk',
  elk: { considerModelOrder: 'NODES_AND_EDGES', nodePlacementStrategy: 'BRANDES_KOEPF' },
  themeVariables: {
    primaryColor: '#222222',
    primaryBorderColor: '#7a7a7a',
    mainBkg: '#222222',
    nodeBorder: '#7a7a7a',
    primaryTextColor: '#e6e6e6',
    lineColor: '#bdbdbd',
    fontSize: '14px'
  },
  flowchart: { wrappingWidth: 130, nodeSpacing: 40, rankSpacing: 50, padding: 22 }
});
mermaid.run({ nodes: document.querySelectorAll('.mermaid') }).catch(function (e) {
  console.error('Mermaid render error:', e);
});
</script>"""
    )
    return body, script
