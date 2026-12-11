"""Prints the version of this checkout (pyproject.toml, its single source) for the installer builds. In a GitHub
Actions run started by a tag it first checks that the tag and CHANGELOG.md agree with it, and fails otherwise, so a
release never ships installers, an app and a latest.json with different versions.

    python scripts/check-release-version.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from zapada import project


def main() -> int:
    if os.environ.get("GITHUB_REF_TYPE") == "tag":
        mismatches = project.find_release_mismatches(os.environ.get("GITHUB_REF_NAME", ""))
        if mismatches:
            print("The release cannot be built: " + "; ".join(mismatches), file=sys.stderr)
            return 1
    print(project.read_pyproject_field("version"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
