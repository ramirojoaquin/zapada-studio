"""The installed app's folder: PATH, the libraries opened with ctypes, certificates and the bundled soundfont."""
from __future__ import annotations

import ctypes.util
import os
from pathlib import Path

import pytest

from zapada.audio import soundfont
from zapada.runtime import bundle


@pytest.fixture
def fake_bundle(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "Zapada Studio"
    for name in ("libmpv.so.2", "libzapada-stretch.so", "libsfizz.so.1"):
        (root / "lib").mkdir(parents=True, exist_ok=True)
        (root / "lib" / name).write_bytes(b"\x7fELF")
    (root / "bin").mkdir()
    (root / "share" / "soundfonts").mkdir(parents=True)
    (root / "share" / "soundfonts" / "MuseScore_General.sf3").write_bytes(b"sf")
    monkeypatch.setattr(bundle, "_original_find_library", None)
    monkeypatch.setattr(ctypes.util, "find_library", ctypes.util.find_library)
    return root


def test_a_checkout_is_not_a_bundle_and_nothing_changes():
    environ = {"PATH": "/usr/bin"}
    assert bundle.activate(environ) is None
    assert environ == {"PATH": "/usr/bin"}
    assert bundle.soundfont_candidates(environ) == ()


def test_the_bundle_comes_first_for_programs_and_libraries(fake_bundle, monkeypatch):
    # The system resolver is a stand-in: what it finds depends on the machine (macOS answers None for "c").
    monkeypatch.setattr(ctypes.util, "find_library", lambda name: f"/system/lib{name}")
    environ = {"ZAPADA_BUNDLE_DIR": str(fake_bundle), "PATH": "/usr/bin", "ZAPADA_LIBSFIZZ": "/mine/libsfizz.so"}
    assert bundle.activate(environ, "linux") == fake_bundle
    assert environ["PATH"].split(os.pathsep)[0] == str(fake_bundle / "bin")
    assert environ["ZAPADA_LIBSTRETCH"] == str(fake_bundle / "lib" / "libzapada-stretch.so")
    assert environ["ZAPADA_LIBSFIZZ"] == "/mine/libsfizz.so"
    assert environ["SSL_CERT_FILE"].endswith(".pem")
    assert ctypes.util.find_library("mpv") == str(fake_bundle / "lib" / "libmpv.so.2")
    assert ctypes.util.find_library("c") == "/system/libc"
    bundle.activate(environ, "linux")
    assert environ["PATH"].count(str(fake_bundle / "bin")) == 1


def test_on_windows_the_libraries_folder_also_goes_on_path(fake_bundle):
    environ = {"ZAPADA_BUNDLE_DIR": str(fake_bundle), "PATH": r"C:\Windows"}
    bundle.activate(environ, "win32")
    assert environ["PATH"].split(";" if ";" in environ["PATH"] else ":")[:2] == [
        str(fake_bundle / "lib"), str(fake_bundle / "bin")]


def test_the_bundled_soundfont_comes_after_generaluser_and_before_the_system_ones(fake_bundle, tmp_path, monkeypatch):
    environ = {"ZAPADA_BUNDLE_DIR": str(fake_bundle), "ZAPADA_SOUNDS_DIR": str(tmp_path / "sounds")}
    bundled = fake_bundle / "share" / "soundfonts" / "MuseScore_General.sf3"
    system = tmp_path / "system.sf2"
    system.write_bytes(b"sf")
    monkeypatch.setattr(soundfont, "SOUNDFONT_CANDIDATES", (system,))
    assert soundfont.find_soundfont_file(environ) == bundled
    generaluser = tmp_path / "sounds" / soundfont.GENERALUSER_SOUNDFONT
    generaluser.parent.mkdir(parents=True)
    generaluser.write_bytes(b"sf")
    assert soundfont.find_soundfont_file(environ) == generaluser
    assert bundle.engine_manifests_dir(environ) == fake_bundle / "share" / "engines"


def test_a_bundled_program_is_the_file_in_bin_and_nothing_from_a_checkout(fake_bundle):
    environ = {"ZAPADA_BUNDLE_DIR": str(fake_bundle)}
    assert bundle.bundled_program("deno", environ, "linux") is None
    (fake_bundle / "bin" / "deno").write_text("")
    (fake_bundle / "bin" / "ffmpeg.exe").write_text("")
    assert bundle.bundled_program("deno", environ, "linux") == fake_bundle / "bin" / "deno"
    assert bundle.bundled_program("ffmpeg", environ, "win32") == fake_bundle / "bin" / "ffmpeg.exe"
    assert bundle.bundled_program("deno", {}, "linux") is None
