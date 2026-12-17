"""Curation of the 6 SW tracks end to end: the main window with the real player (mpv with ao=null) and
the mixer in its process with the null output (conftest.py), over a synthetic band work whose piano sounds 35 dB
below the mix. The curation is written by the real curate-stems functions (no GPU or models).

With real clicks: recover the discarded piano from Discarded; raise the Sensitivity so that it comes back by itself and
lower it so that it goes away, with the mixer changing the tracks live; and answer whether the doubtful drums are a
drum kit or orchestral percussion."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from curated_work import read_decisions, write_curation
from fixtures.fake_separator import DRUMS_SCORES
from mix_work import make_mix_work, write_tone
from PySide6.QtCore import QSettings
from test_mix_integration_e2e import TONES, open_band_work, open_tracks_panel
from test_mix_ui_e2e import click
from test_stem_naming import make_track

from zapada.app import main_window
from zapada.app.settings import AppSettings
from zapada.app.viewers.viewer_catalog import native_viewer
from zapada.audio.mix_state import MixPreset
from zapada.separation import recuration, stem_naming
from zapada.separation.stems import STEMS_FROM_MIX, read_manifest
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool", "english")

WORK_ID = "band-sw-curated"
SECONDS = 20.0
QUIET_PIANO_DB = -35.0
# Far from the tones of the other tracks: if it shared bands with Others, from High on it would be a leak of its own.
PIANO_FREQUENCY = 3000.0
RECURATION_TIMEOUT_MS = 15000


def make_sw_curated_work(tmp_path: Path, drums: dict | None = None) -> Path:
    """Band work with the Mega curation and the SW one, truly measured on the tones: the piano stays empty at
    Normal sensitivity (floor of -30 dB) and comes back from High (-40 dB). `drums` is what the classifier heard."""
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id=WORK_ID, with_video=True)
    write_curation(paths, SECONDS)
    write_tone(paths.audio_file, 440.0, SECONDS)
    piano = paths.stems_dir / "piano.wav"
    write_tone(piano, PIANO_FREQUENCY, SECONDS)
    _scale(piano, 10 ** (QUIET_PIANO_DB / 20))
    manifest = read_manifest(paths.stems_manifest_file)
    mix_part, features = recuration.measure_mix_stems(paths.audio_file, paths.stems_dir, manifest)
    recuration.write_features(recuration.stem_features_file(paths.stems_dir), features)
    recuration.write_stem_curation(paths.stems_dir, manifest, mix_part, features, drums)
    return paths.root


@pytest.fixture
def sw_curated_work(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    return make_sw_curated_work(tmp_path)


@pytest.fixture
def doubtful_drums_work(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    return make_sw_curated_work(tmp_path, {"level_db": 0.0, "model": "mn10_as_mAP_471.pt",
                                           "scores": DRUMS_SCORES["doubtful"], "windows": 2})


def _scale(path: Path, factor: float) -> None:
    import soundfile
    signal, rate = soundfile.read(str(path), dtype="float32")
    soundfile.write(str(path), signal * factor, rate, subtype="FLOAT")


@pytest.fixture
def window(qtbot, tmp_path):
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    window = main_window.MainWindow(settings)
    # The jobs still running (the spectrograms a curation change queues) are cancelled by the conftest before pytest-qt
    # closes the window, so closing never asks whether to quit.
    qtbot.addWidget(window)
    window.resize(1600, 1000)
    window.show()
    yield window
    window.work_view.mix.popover.hide()
    window.work_view.shutdown()


def panel(window):
    return window.work_view.mix.panel


def rows(window):
    return panel(window).rows


def saved_sensitivity(root: Path) -> str:
    return json.loads(WorkPaths(root).curation_file.read_text(encoding="utf-8"))["sensitivity"]


def choose_sensitivity(qtbot, window, level: str) -> None:
    """Chooses the sensitivity with real clicks: the control is a button with the current level and a menu with the
    others."""
    control = panel(window).curation_section.sensitivity_control
    click(control.dropdown)
    menu = control.dropdown_menu
    qtbot.waitUntil(menu.isVisible, timeout=3000)
    click(menu, menu.actionGeometry(control._menu_actions[level]).center())


def test_a_discarded_sw_track_is_recovered_from_the_tracks_panel(qtbot, window, sw_curated_work):
    root = sw_curated_work
    open_band_work(qtbot, window, root)
    open_tracks_panel(window)
    section = panel(window).curation_section
    assert "piano" not in rows(window) and {"vocals", "drums", "bass", "guitar", "other/woodwind"} <= set(rows(window))
    assert "other" not in rows(window)
    click(section.discarded_toggle)
    row = section.discarded_rows["mix/piano"]
    assert row.name_label.text() == "Piano" and row.recover_button.toolTip() == "Bring it back as a track of the mixer"
    click(row.recover_button)
    qtbot.waitUntil(lambda: "piano" in rows(window), timeout=5000)
    assert rows(window)["piano"].isVisible() and "mix/piano" not in section.discarded_rows
    assert [(item["key"], item["action"]) for item in read_decisions(root)] == [("mix/piano", "recover")]
    assert "piano" in window.work_view.controller.mix_track_ids()

    # On reopening, the piano is still in the mixer.
    window.show_library()
    open_band_work(qtbot, window, root)
    open_tracks_panel(window)
    assert "piano" in rows(window)


def test_the_sensitivity_sorts_the_tracks_again_without_separating(qtbot, window, sw_curated_work):
    root = sw_curated_work
    open_band_work(qtbot, window, root)
    open_tracks_panel(window)
    section = panel(window).curation_section
    control = section.sensitivity_control
    assert section.sensitivity_caption.isVisible() and control.dropdown.isVisible()
    assert control.current() == "normal" and control.dropdown.text().startswith("Normal")
    assert "piano" not in rows(window)

    choose_sensitivity(qtbot, window, "high")
    qtbot.waitUntil(lambda: "piano" in rows(window), timeout=RECURATION_TIMEOUT_MS)
    qtbot.waitUntil(control.isEnabled, timeout=RECURATION_TIMEOUT_MS)
    assert saved_sensitivity(root) == "high" and control.dropdown.text().startswith("High")
    assert "mix/piano" not in section.discarded_rows and read_decisions(root) == []

    choose_sensitivity(qtbot, window, "normal")
    qtbot.waitUntil(lambda: "piano" not in rows(window), timeout=RECURATION_TIMEOUT_MS)
    qtbot.waitUntil(control.isEnabled, timeout=RECURATION_TIMEOUT_MS)
    assert saved_sensitivity(root) == "normal" and "mix/piano" in section.discarded_rows


def test_the_doubtful_drums_question_is_answered_with_a_click(qtbot, window, doubtful_drums_work):
    root = doubtful_drums_work
    open_band_work(qtbot, window, root)
    open_tracks_panel(window)
    section = panel(window).curation_section
    card = section.cards["mix/drums"]
    assert card.isVisible() and next(iter(section.cards)) == "mix/drums"
    assert set(card.buttons) == {"Drum kit", "Percussion"}
    assert (card.buttons["Drum kit"].text(), card.buttons["Percussion"].text()) == ("Drum kit", "Percussion")
    # While nobody answers, the closest match applies (here, by a small margin, percussion): a single row, without
    # pieces, named by the doubtful verdict.
    assert rows(window)["drums"].name_label.text() == "Drum kit or percussion (doubtful)"
    assert rows(window)["drums"].expand_button is None
    click(card.buttons["Drum kit"])
    qtbot.waitUntil(lambda: "mix/drums" not in section.cards, timeout=5000)
    assert [(item["key"], item["action"], item["choice"]) for item in read_decisions(root)] == [
        ("mix/drums", "answer", "Drum kit")]
    drums = rows(window)["drums"]
    assert drums.name_label.text() == "Drum kit" and drums.expand_button is not None


@pytest.fixture
def piano_heard_as_bandoneon_work(tmp_path, monkeypatch) -> Path:
    """Band work (sensitivity High, so the quiet piano track stays) whose piano track the classifier hears as an
    accordion or bandoneon, not as keyboards."""
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    root = make_sw_curated_work(tmp_path)
    paths = WorkPaths(root)
    payload = json.loads(paths.curation_file.read_text(encoding="utf-8"))
    track = make_track({"accordion": 0.8, "keys": 0.2}, name="accordion", confidence=0.8)
    payload["mix"]["naming"] = {"model": "fake-classifier", "tracks": {
        "mix/piano": stem_naming.judge_stem("piano", track)}}
    paths.curation_file.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    recuration.recurate_work(paths.stems_dir, "high")
    return root


def test_a_piano_track_heard_as_a_bandoneon_asks_and_becomes_a_bandoneon(qtbot, window, piano_heard_as_bandoneon_work):
    root = piano_heard_as_bandoneon_work
    open_band_work(qtbot, window, root)
    open_tracks_panel(window)
    section = panel(window).curation_section
    card = section.cards["mix/piano"]
    assert card.isVisible() and rows(window)["piano"].name_label.text() == "Piano"
    assert card.question_label.text() == "The model hears accordion or bandoneon in this track, not piano. Which " \
                                         "instrument is it?"
    assert next(iter(card.buttons)) == "Piano" and {"Bandoneon", "Button accordion", "Concertina"} <= set(card.buttons)
    click(card.buttons["Bandoneon"])
    qtbot.waitUntil(lambda: "mix/piano" not in section.cards, timeout=5000)
    answer = next(item for item in read_decisions(root) if item["action"] == "answer")
    assert (answer["key"], answer["choice"], answer["instrument"]) == ("mix/piano", "Bandoneon", "bandoneon")
    assert native_viewer(answer["instrument"]) == "bandoneon"
    assert rows(window)["piano"].name_label.text() == "Bandoneon"
    piano = next(part for part in window.work_view.stage_slots.parts if part.track == "piano")
    assert piano.instrument == "bandoneon"

    # On reopening, the answer holds and the question does not come back.
    window.show_library()
    open_band_work(qtbot, window, root)
    open_tracks_panel(window)
    assert "mix/piano" not in panel(window).curation_section.cards
    assert rows(window)["piano"].name_label.text() == "Bandoneon"


@pytest.fixture
def lone_piano_work(tmp_path, monkeypatch) -> Path:
    """Separated work of which only the piano remained: the other 5 tracks sound 45 dB below the mix (Discarded)."""
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    tones = {name: 200.0 + 450.0 * index for index, name in enumerate(STEMS_FROM_MIX)}
    paths = make_mix_work(tmp_path / "piano", seconds=SECONDS, tones=tones, work_id="piano-sola", with_video=True)
    write_tone(paths.audio_file, 440.0, SECONDS)
    for name in STEMS_FROM_MIX:
        if name != "piano":
            _scale(paths.stems_dir / f"{name}.wav", 10 ** (-45.0 / 20))
    manifest = read_manifest(paths.stems_manifest_file)
    mix_part, features = recuration.measure_mix_stems(paths.audio_file, paths.stems_dir, manifest)
    recuration.write_features(recuration.stem_features_file(paths.stems_dir), features)
    recuration.write_stem_curation(paths.stems_dir, manifest, mix_part, features, None)
    return paths.root


def test_play_along_waits_for_a_second_kept_track_and_turns_on_when_one_is_recovered(qtbot, window, lone_piano_work):
    open_band_work(qtbot, window, lone_piano_work)
    view = window.work_view
    control = view.mix.control
    assert list(rows(window)) == ["piano"]
    assert control.isVisible() and not control.switch.isEnabled() and not control.part_button.isEnabled()
    assert control.switch.toolTip().startswith("Play along needs at least 2 tracks")
    assert view.sidebar._buttons["tracks"].isVisible()
    open_tracks_panel(window)
    presets = panel(window).presets
    assert presets.button(MixPreset.ALL).isEnabled() and not presets.button(MixPreset.WITHOUT_MY_PART).isEnabled()
    assert presets.button(MixPreset.ONLY_MY_PART).toolTip().startswith("Play along needs at least 2 tracks")
    with qtbot.waitSignal(view.mix.message_posted) as message:
        window.actions_by_id["toggle_play_along"].trigger()
    assert message.args[0].startswith("Play along needs at least 2 tracks")
    assert not view.controller.mix_state().is_your_part_enabled

    section = panel(window).curation_section
    click(section.discarded_toggle)
    click(section.discarded_rows["mix/bass"].recover_button)
    qtbot.waitUntil(lambda: "bass" in rows(window), timeout=5000)
    assert control.switch.isEnabled() and control.part_button.isEnabled()
    assert presets.button(MixPreset.WITHOUT_MY_PART).isEnabled()
    assert control.switch.toolTip().startswith("Play along: your part goes quiet")
    click(control.part_button)
    assert view.mix.popover.isVisible()
