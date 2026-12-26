"""Check GitHub Issue lists and pages, and per-account fetching, through the generated output."""

from __future__ import annotations

import re
from html.parser import HTMLParser

from conftest import gh_row


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = []

    def handle_starttag(self, tag, attrs):
        self.found += [v for k, v in attrs if k in ("href", "src") and v]


# Guarantee: A GitHub Issue page shows the body and the comments.
# Guarantee: The comments on a GitHub Issue page are ordered oldest first.
# Guarantee: A GitHub Issue page shows no link to a GitHub URL.
def test_github_issue_page_comments_oldest_first(site):
    public, _ = site.build()
    page = (public / "issues" / "work" / "beta" / "7.html").read_text()
    assert "beta の問い" in page
    assert page.index("一つ目") < page.index("二つ目のコメント")
    assert "carol" in page and "bob" in page
    assert "github.com/org" not in page


# Guarantee: The back link, left list, and CSS of an Issue page point by relative paths to files that exist in public/.
def test_issue_pages_link_relatively(site):
    public, _ = site.build()
    page = (public / "issues" / "work" / "beta" / "7.html").read_text()
    # Back link, left list and CSS are page-relative paths to existing files
    assert 'id="back" href="index.html"' in page
    assert 'href="../index.html"' in page
    assert 'href="7.html"' in page
    assert re.search(r'href="\.\./\.\./\.\./style\.[0-9a-f]+\.css"', page)
    for page_path in (public / "issues").rglob("*.html"):
        parser = _Links()
        parser.feed(page_path.read_text())
        for link in parser.found:
            if link.startswith(("http:", "https:", "#", "//")):
                continue
            assert not link.startswith("/"), f"{page_path}: {link}"
            assert (page_path.parent / link.split("#")[0]).resolve().is_file(), f"{page_path}: {link}"


# Guarantee: A GitHub Issue page shows no link to a GitHub URL.
# Guarantee: A GitHub URL in a GitHub Issue body, when it corresponds to a generated page (by the same rules as Markdown bodies; Issues only of the same account), becomes a link to that page.
def test_github_urls_in_issue_body_point_to_generated_pages(site):
    body = (
        "[file](https://github.com/org/beta/blob/main/app.py) "
        "<https://github.com/org/beta/issues/7> "
        "[other account](https://github.com/me/alpha/issues/3) "
        "[pull](https://github.com/org/beta/pull/2)"
    )
    site.set_gh("beta", [gh_row(7, "beta の問い", "2026-02-01T00:00:00Z", body=body)])
    public, _ = site.build()
    page_path = public / "issues" / "work" / "beta" / "7.html"
    parser = _Links()
    parser.feed(page_path.read_text())
    targets = {(page_path.parent / link.split("#")[0]).resolve() for link in parser.found}
    assert (public / "beta" / "app.py.html").resolve() in targets
    assert page_path.resolve() in targets
    # Issues of another account and URLs without a matching page are not linked
    assert (public / "issues" / "me" / "alpha" / "3.html").resolve() not in targets
    assert not any("github.com" in link for link in parser.found)
    assert "other account" in page_path.read_text()


# Guarantee: Raw HTML in a GitHub Issue body and comments is escaped, not emitted as tags.
def test_github_raw_html_is_escaped(site):
    public, _ = site.build()
    page = (public / "issues" / "work" / "beta" / "7.html").read_text()
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page
    # The attribute text may remain as body text. Check that it is not emitted as a tag
    assert "<img" not in page
    assert "&lt;img src=x" in page


# Guarantee: When fetching Issues of one repo fails, build does not stop, and the Issue list shows fetch failed: <repo>.
# Guarantee: A repo whose Issue fetch failed is also printed to standard error.
# Guarantee: When fetching Issues of one repo fails, the Issues of other repos still appear in the Issue list.
def test_github_fetch_failure_does_not_stop_build(site):
    public, proc = site.build()
    listing = (public / "issues" / "work" / "index.html").read_text()
    assert "fetch failed: gamma" in listing
    assert "beta の問い" in listing
    assert "fetch failed: gamma" in proc.stderr


# Guarantee: The Issue lists are separated per account.
# Guarantee: For repos of an account with gh_config_dir set, gh is called with that config dir.
def test_two_accounts_use_their_own_gh_config(site):
    public, _ = site.build()
    assert "alpha の問い" in (public / "issues" / "me" / "index.html").read_text()
    assert "beta の問い" in (public / "issues" / "work" / "index.html").read_text()
    calls = dict(site.gh_calls())
    assert calls["alpha"] == "-"
    assert calls["beta"].endswith("/.config/gh-work")


# Guarantee: For an account with issues = "none" set, gh is not called.
# Guarantee: The Issue pages (/issues/<account>/) of an account with issues = "none" set are not created, and do not appear in the left menu of the top page or the Issue screen.
def test_issues_none_skips_disabled_account(site):
    site.write_config(
        site.config.read_text().replace(
            'groups = ["own"]\n', 'groups = ["own"]\nissues = "none"\n'
        )
    )
    public, _ = site.build()
    calls = dict(site.gh_calls())
    assert "alpha" not in calls
    assert "beta" in calls
    assert not (public / "issues" / "me").exists()
    assert (public / "issues" / "work" / "index.html").is_file()
    top = (public / "index.html").read_text()
    assert '<h2 class="dhead">issues</h2>' in top
    assert "issues/work/index.html" in top
    assert "issues/me/" not in top
    work_page = (public / "issues" / "work" / "index.html").read_text()
    assert "../me/" not in work_page


# Guarantee: For an account with issues = "none" set, gh is not called.
# Guarantee: When every account has issues = "none", public/issues/ is not created and the issues heading does not appear in the left menu of the top page.
def test_issues_none_for_all_accounts_omits_issues_section(site):
    text = site.config.read_text()
    text = text.replace('groups = ["own"]\n', 'groups = ["own"]\nissues = "none"\n')
    text = text.replace('issues = "github"\n', 'issues = "none"\n')
    text = re.sub(r'gh_config_dir = .*\n', "", text)
    site.write_config(text)
    public, _ = site.build()
    assert site.gh_calls() == []
    assert not (public / "issues").exists()
    top = (public / "index.html").read_text()
    assert '<h2 class="dhead">issues</h2>' not in top
    assert "issues/" not in top


def test_issues_none_rejects_gh_config_dir(site):
    site.write_config(
        site.config.read_text().replace('issues = "github"\n', 'issues = "none"\n')
    )
    public, proc = site.build(check=False)
    assert proc.returncode != 0
    assert "gh_config_dir" in proc.stderr
    assert not public.exists()
