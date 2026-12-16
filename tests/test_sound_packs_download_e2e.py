"""The sounds download in Settings with real clicks against a fake HTTP server: Download queues the job, the install
step the job runs (`install-sounds <pack>`) downloads in chunks and verifies the sha256, the row turns to Downloaded
and Remove deletes what the pack brought. Nothing reaches the real network or the real sounds folder."""
from __future__ import annotations

import functools
import hashlib
import http.server
import threading

import pytest
from test_stage_e2e import click, window  # noqa: F401

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.runtime import sound_downloads
from zapada.runtime.model_downloads import ModelFile

pytestmark = pytest.mark.usefixtures("process_pool")

SFZ = b"<region> sample=Samples/note.flac key=60\n"
SAMPLE = bytes(range(256)) * 4096


@pytest.fixture
def fake_server(tmp_path):
    served = tmp_path / "served"
    (served / "Samples").mkdir(parents=True)
    (served / "kit.sfz").write_bytes(SFZ)
    (served / "Samples" / "note.flac").write_bytes(SAMPLE)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(served))
    handler.log_message = lambda *arguments: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_settings_downloads_verifies_and_removes_a_pack_from_a_fake_server(qtbot, window, tmp_path, monkeypatch,
                                                                           fake_server):
    monkeypatch.setenv("ZAPADA_SOUNDS_DIR", str(tmp_path / "sounds"))
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    files = (ModelFile("drums/fake-kit/kit.sfz", hashlib.sha256(SFZ).hexdigest(), len(SFZ),
                       (f"{fake_server}/kit.sfz",)),
             ModelFile("drums/fake-kit/Samples/note.flac", hashlib.sha256(SAMPLE).hexdigest(), len(SAMPLE),
                       (f"{fake_server}/Samples/note.flac",)))
    pack = sound_downloads.SoundPack("fake-kit", "Fake kit", ("fake-kit",), files)
    monkeypatch.setattr(sound_downloads, "load_packs", lambda: {"fake-kit": pack})
    dialog = SettingsDialog(window.settings, window, sound_packs=window.sound_packs)
    qtbot.addWidget(dialog)
    dialog.show()
    row = dialog.sound_packs_section.rows[0]
    assert row.status_label.text() == "Not downloaded" and row.button.text() == "Download"

    click(row.button)
    jobs = [job for job in window.queue.jobs if job.stage == "install-sounds"]
    assert [job.arguments for job in jobs] == [["install-sounds", "fake-kit"]]
    assert row.status_label.text() == "Downloading..." and not row.button.isEnabled()

    assert sound_downloads.run_install_sounds(jobs[0].arguments[1:]) == 0
    window.queue.cancel(jobs[0])
    row.refresh()
    sounds = tmp_path / "sounds" / "drums" / "fake-kit"
    assert (sounds / "Samples" / "note.flac").read_bytes() == SAMPLE and (sounds / "kit.sfz").read_bytes() == SFZ
    assert row.status_label.text() == "Downloaded" and row.button.text() == "Remove"

    click(row.button)
    assert not sounds.exists() and row.status_label.text() == "Not downloaded"


def test_a_file_the_server_changed_is_refused_and_nothing_is_left_installed(tmp_path, monkeypatch, fake_server):
    monkeypatch.setenv("ZAPADA_SOUNDS_DIR", str(tmp_path / "sounds"))
    wrong = ModelFile("drums/fake-kit/kit.sfz", hashlib.sha256(b"another").hexdigest(), len(SFZ),
                      (f"{fake_server}/kit.sfz",))
    pack = sound_downloads.SoundPack("fake-kit", "Fake kit", ("fake-kit",), (wrong,))
    monkeypatch.setattr(sound_downloads, "load_packs", lambda: {"fake-kit": pack})
    assert sound_downloads.run_install_sounds(["fake-kit"]) != 0
    assert not sound_downloads.is_installed(pack)


def test_settings_downloads_every_missing_pack_in_one_job_with_the_size_of_what_is_missing(qtbot, window, tmp_path,
                                                                                         monkeypatch):
    monkeypatch.setenv("ZAPADA_SOUNDS_DIR", str(tmp_path / "sounds"))
    monkeypatch.setattr(window.queue, "_schedule", lambda: None)
    packs = {}
    for name, content in (("kit", b"k" * 3_000_000), ("lead", b"l" * 2_000_000), ("pad", b"p" * 1_000_000)):
        files = (ModelFile(f"{name}/x.sfz", hashlib.sha256(content).hexdigest(), len(content), ("file:///unused",)),)
        packs[name] = sound_downloads.SoundPack(name, name, (name,), files)
    installed = tmp_path / "sounds" / "pad"
    installed.mkdir(parents=True)
    (installed / "x.sfz").write_bytes(b"p" * 1_000_000)
    monkeypatch.setattr(sound_downloads, "load_packs", lambda: packs)
    dialog = SettingsDialog(window.settings, window, sound_packs=window.sound_packs)
    qtbot.addWidget(dialog)
    dialog.show()
    button = dialog.sound_packs_section.download_all_button
    assert button.text() == "Download all missing (5 MB)" and button.isEnabled()
    assert [row.name_label.text() for row in dialog.sound_packs_section.rows] == [
        "kit (3 MB)", "lead (2 MB)", "pad (1 MB)"]

    click(button)
    jobs = [job for job in window.queue.jobs if job.stage == "install-sounds"]
    assert [job.arguments for job in jobs] == [["install-sounds", "kit", "lead"]]
    assert [row.status_label.text() for row in dialog.sound_packs_section.rows] == [
        "Downloading...", "Downloading...", "Downloaded"]
    assert not button.isEnabled() and button.text() == "Downloading..."
    assert window.sound_packs.install_missing() is None


def test_settings_says_all_sounds_are_installed_instead_of_a_zero_size_when_nothing_is_missing(qtbot, window, tmp_path,
                                                                                            monkeypatch):
    monkeypatch.setenv("ZAPADA_SOUNDS_DIR", str(tmp_path / "sounds"))
    content = b"p" * 1_000_000
    files = (ModelFile("pad/x.sfz", hashlib.sha256(content).hexdigest(), len(content), ("file:///unused",)),)
    monkeypatch.setattr(sound_downloads, "load_packs", lambda: {"pad": sound_downloads.SoundPack("pad", "pad", ("pad",),
                                                                                              files)})
    (tmp_path / "sounds" / "pad").mkdir(parents=True)
    (tmp_path / "sounds" / "pad" / "x.sfz").write_bytes(content)
    dialog = SettingsDialog(window.settings, window, sound_packs=window.sound_packs)
    qtbot.addWidget(dialog)
    dialog.show()
    button = dialog.sound_packs_section.download_all_button
    assert button.text() == "All sounds are installed" and "MB" not in button.text() and not button.isEnabled()
