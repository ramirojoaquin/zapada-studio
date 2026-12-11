"""Whether a newer Zapada Studio was released: the installed app reads `latest.json` of the newest GitHub release
(`zapada.project.LATEST_RELEASE_URL`) when it starts and every day, and offers the download of its system's installer.

`latest.json` (written by the release workflow, format in docs/formats.md):
`{"version": "1.2.0", "page": "<release page>", "assets": {"linux-x86_64": {"url", "sha256", "size"}, ...}}`.
Only the version and the address are read; nothing about the machine is sent. Standard library only.
"""
from __future__ import annotations

import json
import os
import platform as platform_module
import re
import sys
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from zapada import project

TIMEOUT_SECONDS = 15
CHECK_INTERVAL_SECONDS = 24 * 60 * 60
USER_AGENT = "zapada-studio-update-check"
# Any value turns the release check off for good, whatever the setting says: for distributions that update the app
# themselves and for machines without network.
NO_UPDATE_CHECK_ENV = "ZAPADA_NO_UPDATE_CHECK"
VERSION_PATTERN = re.compile(r"^v?(\d+(?:\.\d+)*)(.*)$")
ASSET_KEYS = {("linux", "x86_64"): "linux-x86_64", ("win32", "AMD64"): "windows-x86_64",
              ("darwin", "arm64"): "macos-arm64"}


@dataclass(frozen=True)
class Update:
    version: str
    page: str
    download_url: str
    size: int


def version_key(text: str) -> tuple[tuple[int, ...], int]:
    """A sortable version: its numbers, and 1 for a final release over 0 for a pre-release (`1.0.0-rc1`)."""
    match = VERSION_PATTERN.match(text.strip())
    if match is None:
        return (), 0
    return tuple(int(part) for part in match[1].split(".")), 0 if match[2] else 1


def asset_key(platform: str | None = None, machine: str | None = None) -> str:
    platform = sys.platform if platform is None else platform
    platform = "linux" if platform.startswith("linux") else platform
    return ASSET_KEYS.get((platform, platform_module.machine() if machine is None else machine), "")


def read_latest(url: str = project.LATEST_RELEASE_URL,
                opener: Callable[..., Any] = urllib.request.urlopen) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with opener(request, timeout=TIMEOUT_SECONDS) as response:
        document = json.loads(response.read().decode("utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("version"), str):
        raise ValueError(f"{url} is not a release description")
    return document


def find_update(current: str, document: dict, key: str) -> Update | None:
    """The newer release in `document` for the asset `key`, or None if it is not newer or brings nothing for it."""
    if version_key(document["version"]) <= version_key(current):
        return None
    asset = (document.get("assets") or {}).get(key)
    if not isinstance(asset, dict) or not asset.get("url"):
        return None
    page = document.get("page") or f"{project.RELEASES_URL}/tag/v{document['version']}"
    return Update(document["version"], page, asset["url"], int(asset.get("size") or 0))


def is_update_check_allowed() -> bool:
    """Whether this installation may look for releases at all (NO_UPDATE_CHECK_ENV is not set)."""
    return not os.environ.get(NO_UPDATE_CHECK_ENV)


def check_for_update(current: str | None = None, key: str | None = None,
                     read: Callable[[], dict] = read_latest) -> Update | None:
    """The update for this app, or None. A network or format problem raises: the caller logs it and tries again on
    the next check."""
    return find_update(project.read_version() if current is None else current, read(),
                       asset_key() if key is None else key)

