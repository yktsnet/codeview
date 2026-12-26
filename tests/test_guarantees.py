"""Check that docs/guarantees.md matches the Guarantee comments next to the tests."""

from __future__ import annotations

import subprocess
import sys

from conftest import ROOT


def test_guarantee_list_is_up_to_date():
    proc = subprocess.run(
        [sys.executable, str(ROOT / ".claude" / "scripts" / "guarantees.py"), "list", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
