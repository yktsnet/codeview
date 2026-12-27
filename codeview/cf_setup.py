"""Create the Cloudflare Pages project, custom domain, and Access. Run once.

    codeview cf-setup code.example.net [--project NAME]

Pages watches the publish branch of the `[publish]` remote (GitHub) in the config. The project name
defaults to that repo's name. Daily publishing doesn't need this: the `codeview publish` push deploys.
See codeview/cloudflare.py for how to pass credentials.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import urllib.parse

from codeview import config
from codeview.cloudflare import api, github_repo, load_env


def step(label: str, result: dict) -> dict:
    if result.get("success"):
        print(f"ok    {label}")
    else:
        messages = "; ".join(m.get("message", "") for m in result.get("errors", []))
        print(f"NG    {label}: {messages}")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="codeview cf-setup", description="Create the Pages project, domain and Access app.")
    parser.add_argument("host", help="custom domain, e.g. code.example.net")
    parser.add_argument("--project", help="Pages project name (default: the repo name)")
    args = parser.parse_args(argv)
    host = args.host
    zone_name = host.split(".", 1)[1]

    try:
        cfg = config.load()
    except config.ConfigError as e:
        sys.exit(f"error: {e}")
    branch = cfg.publish_branch
    owner, repo = github_repo(cfg.publish_remote, cfg.source.parent)
    project_name = args.project or repo

    token, account = load_env()
    acc = f"/accounts/{account}"

    verify = api(token, "GET", "/user/tokens/verify")
    if not verify.get("success"):
        sys.exit("error: invalid API token")
    print("ok    token")

    zones = api(token, "GET", "/zones?" + urllib.parse.urlencode({"name": zone_name}))
    results = zones.get("result") or []
    if not results:
        sys.exit(f"error: zone not found: {zone_name}")
    zone_id = results[0]["id"]

    step(
        "pages project",
        api(
            token,
            "POST",
            f"{acc}/pages/projects",
            {
                "name": project_name,
                "production_branch": branch,
                "source": {
                    "type": "github",
                    "config": {
                        "owner": owner,
                        "repo_name": repo,
                        "production_branch": branch,
                        "deployments_enabled": True,
                        # main has no public/, so preview builds always fail
                        "preview_deployment_setting": "none",
                    },
                },
                "build_config": {"destination_dir": "public"},
            },
        ),
    )

    # Apply to an existing project too (creation settings do not take effect on a rerun)
    step(
        "disable preview",
        api(
            token,
            "PATCH",
            f"{acc}/pages/projects/{project_name}",
            {
                "source": {
                    "type": "github",
                    "config": {
                        "owner": owner,
                        "repo_name": repo,
                        "production_branch": branch,
                        "deployments_enabled": True,
                        "preview_deployment_setting": "none",
                    },
                }
            },
        ),
    )

    step(
        "custom domain",
        api(token, "POST", f"{acc}/pages/projects/{project_name}/domains", {"name": host}),
    )

    # If the project name is taken, Cloudflare adds a suffix (like `<project>-xxx.pages.dev`).
    # Hardcoding <project>.pages.dev would create a CNAME pointing to someone else's project
    project = api(token, "GET", f"{acc}/pages/projects/{project_name}").get("result") or {}
    subdomain = project.get("subdomain")
    if not subdomain:
        sys.exit("error: cannot read the project's subdomain")
    print(f"ok    subdomain {subdomain}")

    # With proxied: false, requests bypass Access
    existing = (
        api(
            token,
            "GET",
            f"/zones/{zone_id}/dns_records?"
            + urllib.parse.urlencode({"name": host, "type": "CNAME"}),
        ).get("result")
        or []
    )
    record = {"type": "CNAME", "name": host, "content": subdomain, "proxied": True}
    if existing:
        step(
            "dns",
            api(
                token,
                "PUT",
                f"/zones/{zone_id}/dns_records/{existing[0]['id']}",
                record,
            ),
        )
    else:
        step("dns", api(token, "POST", f"/zones/{zone_id}/dns_records", record))

    apps = api(token, "GET", f"{acc}/access/apps").get("result") or []
    app_id = next((a["id"] for a in apps if a.get("domain") == host), None)
    if app_id:
        print("ok    access app (exists)")
    else:
        app = api(
            token,
            "POST",
            f"{acc}/access/apps",
            {
                "name": project_name,
                "domain": host,
                "type": "self_hosted",
                "session_duration": "24h",
                # An empty array means "allow all configured IdPs", so no IdP id lookup is needed
                "allowed_idps": [],
                "auto_redirect_to_identity": False,
            },
        )
        step("access app", app)
        app_id = (app.get("result") or {}).get("id")

    if app_id:
        policies = (
            api(token, "GET", f"{acc}/access/apps/{app_id}/policies").get("result")
            or []
        )
        if policies:
            print(f"ok    policy ({len(policies)} existing)")
        else:
            email = subprocess.run(
                ["git", "config", "user.email"], capture_output=True, text=True
            ).stdout.strip()
            step(
                f"policy ({email})",
                api(
                    token,
                    "POST",
                    f"{acc}/access/apps/{app_id}/policies",
                    {
                        "name": "owner only",
                        "decision": "allow",
                        "include": [{"email": {"email": email}}],
                    },
                ),
            )

    print(
        f"\nCheck in a private window:\n"
        f"  https://{host}  -> asks you to log in\n"
        f"  https://{subdomain}  -> 404\n"
        f"  after login, the site is readable\n"
        f"Do not share the URL until all three hold."
    )
    return 0

