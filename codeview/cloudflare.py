"""cloudflare: Cloudflare API calls and credential loading.

Credentials come from the env vars `CF_API_TOKEN` and `CF_ACCOUNT_ID`, or else from the dotenv file
that `CF_ENV_FILE` points to. Daily publishing (codeview publish) needs none; only setup and status do.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.cloudflare.com/client/v4"
KEYS = ("CF_API_TOKEN", "CF_ACCOUNT_ID")


def load_env() -> tuple[str, str]:
    values = {k: os.environ.get(k, "") for k in KEYS}
    env_file = os.environ.get("CF_ENV_FILE")
    if not all(values.values()) and env_file:
        for line in Path(env_file).expanduser().read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip().removeprefix("export ").strip()
            if key in values and not values[key]:
                values[key] = value.strip().strip("\"'")
    missing = [k for k, v in values.items() if not v]
    if missing:
        sys.exit(f"error: set {' and '.join(missing)} (or point CF_ENV_FILE at a file with them)")
    return values["CF_API_TOKEN"], values["CF_ACCOUNT_ID"]


def api(token: str, method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        API + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "content-type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        # Cloudflare returns errors[] as JSON even on 4xx, so read and return the body
        return json.load(e)


def github_repo(remote: str, cwd: Path) -> tuple[str, str]:
    """Owner and repo name of the remote that the publish branch is pushed to."""
    url = subprocess.run(
        ["git", "-C", str(cwd), "remote", "get-url", remote],
        capture_output=True,
        text=True,
    ).stdout.strip()
    m = re.search(r"[:/]([^/:]+)/([^/:]+?)(?:\.git)?/?$", url)
    if not m:
        sys.exit(f"error: no owner/repo in remote '{remote}': {url or '(none)'}")
    return m.group(1), m.group(2)
