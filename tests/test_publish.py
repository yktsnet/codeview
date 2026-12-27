"""Check that the publish hash changes with scanned HEADs but not with GitHub Issues,
and that changes are checked at per-account intervals."""

from __future__ import annotations

import json
import subprocess
import time

from conftest import commit, gh_row, git


# Guarantee: The change detection of publish judges that there is no change when nothing in the scan targets moved.
def test_fingerprint_stable_without_changes(site):
    assert site.fingerprint() == site.fingerprint()


# Guarantee: The change detection of publish judges that there is a change when a scanned repo has a new commit.
def test_fingerprint_changes_with_head(site):
    before = site.fingerprint()
    commit(site.home / "own" / "alpha", {"new.py": "n = 1\n"})
    assert site.fingerprint() != before


# Guarantee: The change detection of publish judges that there is no change when only GitHub Issues were updated.
# Guarantee: Taking the hash for the change detection of publish does not query GitHub.
def test_fingerprint_ignores_github_issue_update(site):
    before = site.fingerprint()
    site.set_gh("beta", [gh_row(7, "beta の問い", "2026-03-01T00:00:00Z")])
    assert site.fingerprint() == before
    # Taking the hash alone does not query GitHub
    assert site.gh_calls() == []


# Guarantee: The change detection of publish does not treat uncommitted changes in scanned repos as changes.
def test_fingerprint_ignores_uncommitted(site):
    before = site.fingerprint()
    (site.home / "own" / "alpha" / "scratch.py").write_text("s = 1\n")
    assert site.fingerprint() == before


# Guarantee: publish --dry-run writes public/ and functions/ directly under the repo that holds the config file, and ends without pushing.
def test_publish_writes_into_the_config_repo(site):
    proc = site.run("-m", "codeview", "publish", "--dry-run")
    assert "dry-run" in proc.stdout
    assert (site.config.parent / "public" / "index.html").is_file()
    assert (site.config.parent / "functions" / "_middleware.js").is_file()


def _with_remote(site, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(site.config.parent, "remote", "add", "origin", str(remote))
    return remote


# Guarantee: publish pushes the publish branch as a single commit with no parent.
# Guarantee: The tree of the commit that publish pushes holds only public/ and functions/.
def test_publish_pushes_single_commit_of_assets(site, tmp_path):
    remote = _with_remote(site, tmp_path)
    site.run("-m", "codeview", "publish")
    assert git(remote, "rev-list", "--parents", "-n1", "deploy").count(" ") == 0
    assert git(remote, "ls-tree", "--name-only", "deploy").split() == ["functions", "public"]


# Guarantee: publish --if-changed ends without pushing when there is no change since the previous publish.
def test_publish_if_changed_skips_without_changes(site, tmp_path):
    remote = _with_remote(site, tmp_path)
    site.run("-m", "codeview", "publish", "--if-changed")
    first = git(remote, "rev-parse", "deploy")
    proc = site.run("-m", "codeview", "publish", "--if-changed")
    assert "skipped" in proc.stdout
    assert git(remote, "rev-parse", "deploy") == first


# Guarantee: publish --if-changed does not push for updates to Issues only.
def test_publish_if_changed_skips_issue_only_change(site, tmp_path):
    remote = _with_remote(site, tmp_path)
    site.run("-m", "codeview", "publish", "--if-changed")
    first = git(remote, "rev-parse", "deploy")
    site.set_gh("beta", [gh_row(7, "beta の問い", "2026-03-01T00:00:00Z")])
    proc = site.run("-m", "codeview", "publish", "--if-changed")
    assert "skipped" in proc.stdout
    assert git(remote, "rev-parse", "deploy") == first


def _state(site, tmp_path) -> Path:
    return tmp_path / "cache" / "codeview" / "publish-state"


# Guarantee: publish does not look at changes in repos of an account with check_every_hours until the interval minus 5 minutes has passed since it last looked at that account.
# Guarantee: publish, allowing for startup drift of scheduled runs, looks at an account with check_every_hours once a time 5 minutes shorter than the interval has passed, and publishes if there is a change.
# Guarantee: publish publishes changes of an account without an interval on the next run.
def test_publish_checks_account_at_its_interval(site, tmp_path):
    site.write_config(
        site.config.read_text().replace(
            'gh_config_dir = "', 'check_every_hours = 2\ngh_config_dir = "', 1
        )
    )
    remote = _with_remote(site, tmp_path)
    site.run("-m", "codeview", "publish", "--if-changed")
    first = git(remote, "rev-parse", "deploy")

    # A commit in an account whose interval has not elapsed does not publish
    commit(site.home / "work" / "beta", {"new.py": "n = 1\n"})
    proc = site.run("-m", "codeview", "publish", "--if-changed")
    assert "skipped" in proc.stdout
    assert git(remote, "rev-parse", "deploy") == first

    # A commit in an account without an interval publishes at once
    commit(site.home / "own" / "alpha", {"new.py": "n = 1\n"})
    proc = site.run("-m", "codeview", "publish", "--if-changed")
    assert "pushed" in proc.stdout
    second = git(remote, "rev-parse", "deploy")
    assert second != first

    # Once the interval elapses, that account's commit publishes. The check comes early
    # to allow for start-time drift
    commit(site.home / "work" / "beta", {"more.py": "m = 1\n"})
    path = _state(site, tmp_path)
    state = json.loads(path.read_text())
    state["accounts"]["work"]["checked"] = int(time.time()) - 2 * 3600 + 60
    path.write_text(json.dumps(state))
    proc = site.run("-m", "codeview", "publish", "--if-changed")
    assert "pushed" in proc.stdout
    assert git(remote, "rev-parse", "deploy") != second


# Guarantee: publish, allowing for startup drift of scheduled runs, looks at an account with check_every_hours once a time 5 minutes shorter than the interval has passed, and publishes if there is a change.
def test_publish_check_allows_five_minutes_of_startup_drift(site, tmp_path):
    site.write_config(
        site.config.read_text().replace(
            'gh_config_dir = "', 'check_every_hours = 2\ngh_config_dir = "', 1
        )
    )
    remote = _with_remote(site, tmp_path)
    site.run("-m", "codeview", "publish", "--if-changed")
    first = git(remote, "rev-parse", "deploy")
    commit(site.home / "work" / "beta", {"new.py": "n = 1\n"})
    path = _state(site, tmp_path)

    # More than 5 minutes short of the interval: not checked yet
    state = json.loads(path.read_text())
    state["accounts"]["work"]["checked"] = int(time.time()) - 2 * 3600 + 5 * 60 + 30
    path.write_text(json.dumps(state))
    proc = site.run("-m", "codeview", "publish", "--if-changed")
    assert "skipped" in proc.stdout
    assert git(remote, "rev-parse", "deploy") == first

    # Within 5 minutes short of the interval: checked
    state = json.loads(path.read_text())
    state["accounts"]["work"]["checked"] = int(time.time()) - 2 * 3600 + 5 * 60 - 30
    path.write_text(json.dumps(state))
    proc = site.run("-m", "codeview", "publish", "--if-changed")
    assert "pushed" in proc.stdout
    assert git(remote, "rev-parse", "deploy") != first


# Guarantee: publish --if-changed treats a state file in the old format as absent, and publishes.
def test_publish_if_changed_republishes_over_old_state(site, tmp_path):
    # Old-format state holding only the hash is treated as absent, and publishes
    remote = _with_remote(site, tmp_path)
    path = _state(site, tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("0" * 64 + "\n")
    proc = site.run("-m", "codeview", "publish", "--if-changed")
    assert "pushed" in proc.stdout
    assert git(remote, "rev-parse", "deploy")


# Guarantee: check_every_hours accepts only positive integers, and anything else stops as a config error.
def test_check_every_hours_must_be_positive_integer(site):
    for bad in ("0", "1.5", "true", '"2"'):
        site.write_config(
            site.config.read_text().replace(
                'gh_config_dir = "', f'check_every_hours = {bad}\ngh_config_dir = "', 1
            )
        )
        proc = site.run("-m", "codeview", "publish", "--dry-run", check=False)
        assert proc.returncode != 0
        assert "check_every_hours" in proc.stderr
        site.write_config(
            site.config.read_text().replace(f"check_every_hours = {bad}\n", "", 1)
        )


# Guarantee: publish generates with build --incremental, rebuilds only the repos that changed since the previous publish, and reuses the pages of unchanged repos.
def test_publish_rebuilds_only_changed_repos(site, tmp_path):
    _with_remote(site, tmp_path)
    site.run("-m", "codeview", "publish", "--if-changed")
    commit(site.home / "work" / "beta", {"lib.py": "w = 5\n"})
    proc = site.run("-m", "codeview", "publish", "--if-changed")
    assert "pushed" in proc.stdout
    assert "alpha: unchanged" in proc.stderr and "beta: unchanged" not in proc.stderr
    assert (site.config.parent / "public" / "beta" / "lib.py.html").is_file()
