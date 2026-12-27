"""Check a plugin placed next to the config, and the settings for account count and Issue source."""

from __future__ import annotations

import re
import textwrap
from pathlib import Path

# Issue source outside the package. Returns one Issue per repo; the second waits on the first
SOURCE = '''
from codeview.issues import Issue, Wait


def issues(ctx, account, repos):
    found = []
    for repo in repos:
        first = Issue(
            account=account.name, repo=repo.path.name, slug=repo.slug, ref="1",
            title="ext first " + ctx.options["label"], kind="", state="Open", updated=2,
            body="<b>raw</b>", targets=["main.py"],
        )
        second = Issue(
            account=account.name, repo=repo.path.name, slug=repo.slug, ref="2",
            title="ext second", kind="", state="Draft", updated=1,
            waits=[Wait(repo.path.name, "1"), Wait(repo.path.name, "99")],
        )
        found += [first, second]
    return found
'''


def _use_source(site, module: str) -> None:
    text = site.config.read_text().replace(
        'groups = ["own"]\n', f'groups = ["own"]\nissues = "{module}"\n'
    )
    site.write_config(text + f'\n[plugins]\nmodules = ["{module}"]\n\n[plugins.{module}]\nlabel = "ok"\n')


# Guarantee: When an extension module placed next to the config file is listed in an account's issues, the Issues returned by its issues(ctx, account, repos) appear in the list and pages.
# Guarantee: An extension can read the [plugins.<name>] table through ctx.options.
# Guarantee: Among the waits of an Issue returned by an extension, a dependency on an Issue in the list appears on the Issue page as waits on <repo> #<number>.
# Guarantee: The waits entry shown for an Issue returned by an extension is a link to the page of the awaited Issue.
# Guarantee: Among the waits of an Issue returned by an extension, a dependency on an Issue not in the list is not shown.
# Guarantee: Unless an extension sets trusted, the HTML in an Issue body is escaped.
# Guarantee: The page of a file listed in the targets of an Issue returned by an extension shows a link to that Issue.
def test_issue_source_next_to_config(site):
    (site.config.parent / "extsrc.py").write_text(SOURCE)
    _use_source(site, "extsrc")
    public, _ = site.build()
    listing = (public / "issues" / "me" / "index.html").read_text()
    assert "ext first ok" in listing and "ext second" in listing
    second = (public / "issues" / "me" / "alpha" / "2.html").read_text()
    assert "waits on alpha #1" in second
    m = re.search(r'<a class="wait" href="([^"]+)">waits on alpha #1</a>', second)
    assert m and (public / "issues" / "me" / "alpha" / m.group(1)).resolve() == (
        public / "issues" / "me" / "alpha" / "1.html"
    ).resolve()
    # Dependencies on targets not in the list are dropped
    assert "#99" not in second
    # Unless the source sets trusted, body HTML is escaped
    first = (public / "issues" / "me" / "alpha" / "1.html").read_text()
    assert "<b>raw</b>" not in first
    assert "../issues/me/alpha/1.html" in (public / "alpha" / "main.py.html").read_text()


# Guarantee: Listing in an account's issues a module that is not in [plugins] modules prints error:, exits non-zero, and does not create public/.
def test_issue_source_must_be_listed_plugin(site):
    site.write_config(
        site.config.read_text().replace('groups = ["own"]\n', 'groups = ["own"]\nissues = "extsrc"\n')
    )
    public, proc = site.build(check=False)
    assert proc.returncode != 0
    assert "error:" in proc.stderr and "issues" in proc.stderr
    assert not public.exists()


# Guarantee: If an extension listed in issues has no issues(), codeview prints no issues(), exits non-zero, and does not create public/.
def test_issue_source_needs_issues_function(site):
    (site.config.parent / "noissues.py").write_text("def css(ctx):\n    return ''\n")
    _use_source(site, "noissues")
    public, proc = site.build(check=False)
    assert proc.returncode != 0
    assert "no issues()" in proc.stderr
    assert not public.exists()


# Guarantee: With three or more [[accounts]], codeview exits non-zero with an error containing 1 to 2, and does not create public/.
def test_at_most_two_accounts(site):
    site.write_config(
        site.config.read_text()
        + textwrap.dedent(
            """
            [[accounts]]
            name = "third"
            hosts = ["example.invalid"]
            """
        )
    )
    public, proc = site.build(check=False)
    assert proc.returncode != 0
    assert "1 to 2" in proc.stderr
    assert not public.exists()


# Guarantee: Writing gh_config_dir in an account whose issues is not github makes codeview exit non-zero.
def test_gh_config_dir_only_for_github(site):
    site.write_config(
        site.config.read_text().replace(
            'groups = ["own"]\n', 'groups = ["own"]\nissues = "extsrc"\ngh_config_dir = "/tmp/x"\n'
        )
        + '\n[plugins]\nmodules = ["extsrc"]\n'
    )
    (site.config.parent / "extsrc.py").write_text(SOURCE)
    public, proc = site.build(check=False)
    assert proc.returncode != 0
    assert "gh_config_dir" in proc.stderr


# Guarantee: build --incremental, when the targets of an Issue returned by an extension change, rebuilds the pages of that repo even if the repo HEAD is the same.
def test_incremental_build_follows_issue_targets(site):
    # If a plugin Issue's targets change, rebuild that repo's pages even with the same HEAD
    (site.config.parent / "extsrc.py").write_text(SOURCE)
    _use_source(site, "extsrc")
    site.run("-m", "codeview", "build", "--incremental")
    (site.config.parent / "extsrc.py").write_text(SOURCE.replace('targets=["main.py"]', 'targets=["README.md"]'))
    proc = site.run("-m", "codeview", "build", "--incremental")
    assert "alpha: unchanged" not in proc.stderr
    out = Path(site.env["CODEVIEW_OUT"]) / "public" / "alpha"
    assert "issues/me/alpha/1.html" not in (out / "main.py.html").read_text()
    assert "issues/me/alpha/1.html" in (out / "README.md.html").read_text()
