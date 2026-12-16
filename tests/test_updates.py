"""The update check: versions, latest.json, the asset of each system and the network kept out (a fake opener)."""
from __future__ import annotations

import base64
import io
import json
import urllib.error

import pytest

from zapada import project
from zapada.runtime import ed25519, updates

SEED = bytes(range(1, 33))
PUBLIC_KEY = base64.b64encode(ed25519.public_key(SEED)).decode()

LATEST = {"version": "1.2.0", "page": "https://github.com/ramirojoaquin/zapada-studio/releases/tag/v1.2.0",
          "assets": {"linux-x86_64": {"url": "https://example.invalid/Zapada-Studio-1.2.0-x86_64.AppImage",
                                      "sha256": "a" * 64, "size": 380_000_000}}}


@pytest.mark.parametrize("older, newer", [("1.4.0", "2.0.0"), ("1.0.0-rc1", "1.0.0"), ("v1.9", "1.10"),
                                          ("1.0", "1.0.1")])
def test_versions_sort_like_releases(older, newer):
    assert updates.version_key(older) < updates.version_key(newer)


def test_a_newer_release_with_an_installer_for_the_system_is_an_update():
    update = updates.find_update("1.0.0", LATEST, "linux-x86_64")
    assert update == updates.Update("1.2.0", LATEST["page"], LATEST["assets"]["linux-x86_64"]["url"], 380_000_000,
                                    "a" * 64, False)
    assert updates.find_update("1.0.0", LATEST, "linux-x86_64", is_authentic=True).is_authentic


def test_the_notes_of_the_release_travel_with_the_update():
    document = {**LATEST, "notes": "### Fixed\n\n- A thing.\n"}
    assert updates.find_update("1.0.0", document, "linux-x86_64").notes == "### Fixed\n\n- A thing."
    assert updates.find_update("1.0.0", LATEST, "linux-x86_64").notes == ""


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

    assert updates.parse_latest(updates.fetch(project.LATEST_RELEASE_URL, opener)) == LATEST
    assert asked == [(project.LATEST_RELEASE_URL, updates.TIMEOUT_SECONDS)]
    assert project.LATEST_RELEASE_URL == (
        "https://github.com/ramirojoaquin/zapada-studio/releases/latest/download/latest.json")


def test_a_document_that_is_not_a_release_is_rejected():
    with pytest.raises(ValueError):
        updates.parse_latest(b'{"tag": 1}')


def test_check_for_update_compares_with_the_running_version():
    update = updates.check_for_update("1.1.0", "linux-x86_64", lambda: updates.Release(LATEST, True))
    assert update.version == "1.2.0" and update.is_authentic


def signed_opener(content: bytes, signature: str | None, asked: list | None = None):
    """Serves latest.json and, if there is one, its signature; no signature is a 404 like on a release without it."""
    def opener(request, timeout):
        if asked is not None:
            asked.append(request.full_url)
        if request.full_url == project.LATEST_RELEASE_URL:
            return io.BytesIO(content)
        if signature is None:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)
        return io.BytesIO(signature.encode())
    return opener


def sign_text(content: bytes, seed: bytes = SEED) -> str:
    return base64.b64encode(ed25519.sign(seed, content)).decode()


def test_the_signature_of_latest_json_is_checked_against_the_given_or_embedded_key(monkeypatch):
    content = json.dumps(LATEST).encode()
    assert updates.is_signature_valid(content, sign_text(content), PUBLIC_KEY)
    assert not updates.is_signature_valid(content + b" ", sign_text(content), PUBLIC_KEY)
    assert not updates.is_signature_valid(content, sign_text(content, bytes(32)), PUBLIC_KEY)
    assert not updates.is_signature_valid(content, "not base64!", PUBLIC_KEY)
    assert not updates.is_signature_valid(content, sign_text(content), "")
    monkeypatch.setattr(project, "UPDATE_PUBLIC_KEY", PUBLIC_KEY)
    assert updates.is_signature_valid(content, sign_text(content))


def test_a_release_with_a_good_signature_is_authentic(monkeypatch):
    monkeypatch.setattr(project, "UPDATE_PUBLIC_KEY", PUBLIC_KEY)
    content = json.dumps(LATEST).encode()
    asked = []
    release = updates.read_release(opener=signed_opener(content, sign_text(content), asked))
    assert release == updates.Release(LATEST, True)
    assert asked == [project.LATEST_RELEASE_URL, project.LATEST_RELEASE_SIGNATURE_URL]
    assert project.LATEST_RELEASE_SIGNATURE_URL == project.LATEST_RELEASE_URL + ".sig"


@pytest.mark.parametrize("signature", [None, "AAAA", "garbage"])
def test_a_release_with_a_missing_or_bad_signature_is_announced_but_not_authentic(monkeypatch, signature):
    monkeypatch.setattr(project, "UPDATE_PUBLIC_KEY", PUBLIC_KEY)
    content = json.dumps(LATEST).encode()
    release = updates.read_release(opener=signed_opener(content, signature))
    assert release.document == LATEST and not release.is_authentic


def test_a_signature_of_another_text_is_not_authentic(monkeypatch):
    monkeypatch.setattr(project, "UPDATE_PUBLIC_KEY", PUBLIC_KEY)
    content = json.dumps(LATEST).encode()
    other = json.dumps({**LATEST, "version": "9.9.9"}).encode()
    assert not updates.read_release(opener=signed_opener(content, sign_text(other))).is_authentic


def test_without_an_embedded_key_nothing_is_authentic():
    assert project.UPDATE_PUBLIC_KEY == "" or len(base64.b64decode(project.UPDATE_PUBLIC_KEY)) == 32
    content = json.dumps(LATEST).encode()
    assert not updates.is_signature_valid(content, sign_text(content), "")


NOTES_BY_LANGUAGE = {"es": "### Corregido\n\n- Una cosa.", "pt_BR": "### Corrigido\n\n- Uma coisa.",
                     "pt": "### Corrigido PT\n\n- Uma coisa.", "zh_CN": "### 修复\n\n- 一件事。"}


def test_the_notes_of_each_language_travel_with_the_update():
    document = {**LATEST, "notes": "English.", "notes_by_language": {**NOTES_BY_LANGUAGE, "de": "  ", "fr": 3, "x": ""}}
    update = updates.find_update("1.0.0", document, "linux-x86_64")
    assert update.notes_by_language == NOTES_BY_LANGUAGE
    assert updates.find_update("1.0.0", LATEST, "linux-x86_64").notes_by_language == {}


@pytest.mark.parametrize(("language", "expected"), [
    ("es", NOTES_BY_LANGUAGE["es"]),
    ("pt_BR", NOTES_BY_LANGUAGE["pt_BR"]),
    ("pt-BR", NOTES_BY_LANGUAGE["pt_BR"]),
    ("es_AR", NOTES_BY_LANGUAGE["es"]),
    ("es-AR", NOTES_BY_LANGUAGE["es"]),
    ("zh_TW", "English."),
    ("fr", "English."),
    ("en", "English."),
    ("", "English."),
])
def test_the_notes_come_in_the_language_then_its_base_language_then_english(language, expected):
    assert updates.pick_notes("English.", NOTES_BY_LANGUAGE, language) == expected


def test_an_update_without_translated_notes_shows_the_english_ones():
    update = updates.find_update("1.0.0", {**LATEST, "notes": "English."}, "linux-x86_64")
    assert update.notes_for("es") == "English."
    translated = updates.find_update("1.0.0", {**LATEST, "notes": "English.", "notes_by_language": NOTES_BY_LANGUAGE},
                                     "linux-x86_64")
    assert translated.notes_for("es") == NOTES_BY_LANGUAGE["es"] and translated.notes_for("it") == "English."
