"""Whether a newer Zapada Studio was released: the installed app reads `latest.json` of the newest GitHub release
(`zapada.project.LATEST_RELEASE_URL`) when it starts and every day (or when asked), and offers the download of its
system's installer. Nothing is downloaded without the person's choice, except when they turned on "Install updates
automatically" (`decide`).

`latest.json` (written by the release workflow, format in docs/formats.md):
`{"version": "1.2.0", "page": "<release page>", "notes": "<what changed in English, Markdown>",
"notes_by_language": {"es": "<translated>", ...},
"assets": {"linux-x86_64": {"url", "sha256", "size"}, ...}}`.
`notes` is English; `notes_by_language` has the translated notes of every other interface language (the repository's
`release-notes/<version>/<code>.md`, `zapada.runtime.release_notes`). `Update.notes_for` picks the ones of the
interface language: its code, else its base language ("pt" for "pt_BR"), else `notes`.
Next to it the release publishes `latest.json.sig`, the Ed25519 signature of its exact bytes. An update is
`is_authentic` only if that signature checks against the public key embedded in the app (`project.UPDATE_PUBLIC_KEY`);
only an authentic update is ever downloaded and installed by the app itself (`zapada.runtime.update_install`).
Nothing about the machine is sent. Standard library only.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import platform as platform_module
import re
import sys
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from zapada import project
from zapada.runtime import ed25519

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 15
CHECK_INTERVAL_SECONDS = 24 * 60 * 60
USER_AGENT = "zapada-studio-update-check"
# Any value turns the release check off for good, whatever the setting says: for distributions that update the app
# themselves and for machines without network.
NO_UPDATE_CHECK_ENV = "ZAPADA_NO_UPDATE_CHECK"
# What to do with an update the check found (`decide`).
IGNORE = "ignore"
ANNOUNCE = "announce"
INSTALL = "install"
VERSION_PATTERN = re.compile(r"^v?(\d+(?:\.\d+)*)(.*)$")
ASSET_KEYS = {("linux", "x86_64"): "linux-x86_64", ("win32", "AMD64"): "windows-x86_64",
              ("darwin", "arm64"): "macos-arm64"}


@dataclass(frozen=True)
class Update:
    version: str
    page: str
    download_url: str
    size: int
    sha256: str = ""
    is_authentic: bool = False
    notes: str = ""
    notes_by_language: dict[str, str] = field(default_factory=dict)

    def notes_for(self, language: str) -> str:
        return pick_notes(self.notes, self.notes_by_language, language)


@dataclass(frozen=True)
class Release:
    """What `latest.json` says and whether its signature checked."""

    document: dict
    is_authentic: bool


def pick_notes(notes: str, notes_by_language: dict[str, str], language: str) -> str:
    """The notes in `language` ("pt_BR", "es-AR"), else in its base language ("pt"), else the English `notes`."""
    code = language.replace("-", "_")
    for candidate in (code, code.split("_")[0]):
        text = notes_by_language.get(candidate)
        if text:
            return text
    return notes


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


def fetch(url: str, opener: Callable[..., Any] = urllib.request.urlopen) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with opener(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read()


def parse_latest(content: bytes, url: str = project.LATEST_RELEASE_URL) -> dict:
    document = json.loads(content.decode("utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("version"), str):
        raise ValueError(f"{url} is not a release description")
    return document


def is_signature_valid(content: bytes, signature_text: str, public_key_text: str | None = None) -> bool:
    """Whether `signature_text` (base64) is the Ed25519 signature of `content` by the embedded public key (or the
    given one). An empty key, a malformed key or signature and a wrong signature are all False."""
    public_key_text = project.UPDATE_PUBLIC_KEY if public_key_text is None else public_key_text
    try:
        public = base64.b64decode(public_key_text.strip(), validate=True)
        signature = base64.b64decode(signature_text.strip(), validate=True)
    except (binascii.Error, ValueError):
        return False
    return ed25519.verify(public, content, signature)


def read_release(url: str = project.LATEST_RELEASE_URL, signature_url: str = project.LATEST_RELEASE_SIGNATURE_URL,
                 opener: Callable[..., Any] = urllib.request.urlopen) -> Release:
    """`latest.json` with its authenticity. A release without a readable signature is still announced, as not
    authentic."""
    content = fetch(url, opener)
    document = parse_latest(content, url)
    try:
        signature_text = fetch(signature_url, opener).decode("ascii")
    except (OSError, ValueError) as error:
        logger.info("No signature for the release description (%s): the update is only announced", error)
        return Release(document, False)
    return Release(document, is_signature_valid(content, signature_text))


def _read_notes_by_language(document: dict) -> dict[str, str]:
    notes = document.get("notes_by_language")
    if not isinstance(notes, dict):
        return {}
    return {code: text.strip() for code, text in notes.items() if isinstance(text, str) and text.strip()}


def find_update(current: str, document: dict, key: str, is_authentic: bool = False) -> Update | None:
    """The newer release in `document` for the asset `key`, or None if it is not newer or brings nothing for it."""
    if version_key(document["version"]) <= version_key(current):
        return None
    asset = (document.get("assets") or {}).get(key)
    if not isinstance(asset, dict) or not asset.get("url"):
        return None
    page = document.get("page") or f"{project.RELEASES_URL}/tag/v{document['version']}"
    return Update(document["version"], page, asset["url"], int(asset.get("size") or 0),
                  str(asset.get("sha256") or "").lower(), is_authentic,
                  str(document.get("notes") or "").strip(), _read_notes_by_language(document))


def is_update_check_allowed() -> bool:
    """Whether this installation may look for releases at all (NO_UPDATE_CHECK_ENV is not set)."""
    return not os.environ.get(NO_UPDATE_CHECK_ENV)


def check_for_update(current: str | None = None, key: str | None = None,
                     read: Callable[[], Release] = read_release) -> Update | None:
    """The update for this app, or None. A network or format problem raises: the caller logs it and tries again on
    the next check."""
    release = read()
    return find_update(project.read_version() if current is None else current, release.document,
                       asset_key() if key is None else key, release.is_authentic)



def is_skipped(update: Update, skipped_version: str) -> bool:
    """Whether the person chose "Skip this version" for this release or for a later one; only a release newer than the
    skipped one asks again."""
    return bool(skipped_version) and version_key(update.version) <= version_key(skipped_version)


def decide(update: Update, skipped_version: str, is_manual: bool, is_install_automatic: bool,
           can_install: bool) -> str:
    """What the app does with the update a check found. A check the person asked for always shows it, whatever they
    skipped; an automatic check says nothing about a skipped version, installs by itself only when the person turned
    that on and this installation can replace itself (`can_install`), and otherwise announces it."""
    if is_manual:
        return ANNOUNCE
    if is_skipped(update, skipped_version):
        return IGNORE
    return INSTALL if is_install_automatic and can_install else ANNOUNCE
