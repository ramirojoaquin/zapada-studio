"""The update check: versions, latest.json, the asset of each system and the network kept out (a fake opener)."""
from __future__ import annotations

import io
import json

import pytest

from zapada import project
from zapada.runtime import updates

LATEST = {"version": "1.2.0", "page": "https://github.com/ramirojoaquin/zapada-studio/releases/tag/v1.2.0",
          "assets": {"linux-x86_64": {"url": "https://example.invalid/Zapada-Studio-1.2.0-x86_64.AppImage",
                                      "sha256": "a" * 64, "size": 380_000_000}}}


@pytest.mark.parametrize("older, newer", [("0.1.0", "1.0.0"), ("1.0.0-rc1", "1.0.0"), ("v1.9", "1.10"),
                                          ("1.0", "1.0.1")])
def test_versions_sort_like_releases(older, newer):
    assert updates.version_key(older) < updates.version_key(newer)


def test_a_newer_release_with_an_installer_for_the_system_is_an_update():
    update = updates.find_update("1.0.0", LATEST, "linux-x86_64")
    assert update == updates.Update("1.2.0", LATEST["page"], LATEST["assets"]["linux-x86_64"]["url"], 380_000_000)


def test_the_same_version_an_older_one_or_another_system_is_not():
    assert updates.find_update("1.2.0", LATEST, "linux-x86_64") is None
    assert updates.find_update("2.0.0", LATEST, "linux-x86_64") is None
    assert updates.find_update("1.0.0", LATEST, "macos-arm64") is None


def test_each_system_has_its_asset():
    assert updates.asset_key("linux", "x86_64") == "linux-x86_64"
    assert updates.asset_key("win32", "AMD64") == "windows-x86_64"
    assert updates.asset_key("darwin", "arm64") == "macos-arm64"
    assert updates.asset_key("darwin", "x86_64") == ""


def test_latest_json_is_read_from_the_project_release_address():
    asked = []

    def opener(request, timeout):
        asked.append((request.full_url, timeout))
        return io.BytesIO(json.dumps(LATEST).encode())

    assert updates.read_latest(opener=opener) == LATEST
    assert asked == [(project.LATEST_RELEASE_URL, updates.TIMEOUT_SECONDS)]
    assert project.LATEST_RELEASE_URL == (
        "https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/latest.json")


def test_a_document_that_is_not_a_release_is_rejected():
    with pytest.raises(ValueError):
        updates.read_latest(opener=lambda request, timeout: io.BytesIO(b'{"tag": 1}'))


def test_check_for_update_compares_with_the_running_version():
    assert updates.check_for_update("1.1.0", "linux-x86_64", lambda: LATEST).version == "1.2.0"
