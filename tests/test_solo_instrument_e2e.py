"""A work of a solo instrument in the whole window: it opens straight on the viewer of that instrument (not in the
multitrack, even with a faint leak in another track), the Work panel says which instrument plays alone, and a work of
several instruments or an older work that kept its mode in work.json does not.

It uses the window and the clicks of test_stage_e2e (double player, no audio or models)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from curated_work import write_stem_curation
from test_stage_e2e import click, click_in_popup, english, make_band_work, open_part_menu, open_work, window  # noqa: F401

from zapada.app.viewers.viewer_catalog import native_viewer
from zapada.separation.stems import STEMS_FROM_MIX, StemEntry, StemsManifest, write_manifest
from zapada.transcription.notes_io import write_notes_file
from zapada.works.view_state import DEFAULT_STAGE_SLOTS, StageSlot
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

NOTES = [{"pitch": 52 + index, "start": 0.5 + index * 0.5, "end": 0.9 + index * 0.5, "velocity": 90, "hand": None}
         for index in range(5)]


def make_solo_work(root: Path, levels: dict[str, float], document: dict | None = None) -> WorkPaths:
    """A separated work with the 6 SW tracks at `levels` relative to the mix (the ones not named, silent) and the
    curation that keeps the tracks less than 15 dB below it."""
    levels = {name: levels.get(name, -60.0) for name in STEMS_FROM_MIX}
    paths = WorkPaths(root)
    paths.midi_dir.mkdir(parents=True)
    paths.stems_dir.mkdir()
    paths.work_file.write_text(json.dumps({"title": "Solo", "duration": 10.0, **(document or {})}), encoding="utf-8")
    write_manifest(paths.stems_manifest_file, StemsManifest(44100, [
        StemEntry(name, f"{name}.flac", "BS-Roformer-SW.ckpt", -20.0 + level) for name, level in levels.items()]))
    write_stem_curation(paths, levels, discarded=tuple(name for name, level in levels.items() if level < -15.0))
    return paths


def test_a_solo_guitar_with_a_phantom_bass_opens_on_the_guitar_and_says_so(qtbot, window, tmp_path):
    paths = make_solo_work(tmp_path / "guitar", {"guitar": -0.3, "bass": -14.0})
    write_notes_file(paths.notes_file("track-guitar"), "track-guitar", NOTES, [])
    open_work(qtbot, window, paths.root)
    view = window.work_view
    assert not view.multitrack.is_multitrack() and view.stage.isVisible()
    assert view.stage.slots == (StageSlot(native_viewer("guitar"), "guitar"),)
    caption = view.actions_panel.solo_caption
    assert not caption.isHidden() and caption.text() == "Solo instrument: Guitar"
    assert "original audio" in caption.toolTip()
    # The guitar is the person's part; the Part menu still lists the leak, which opens with a click.
    assert view.stage_slots.my_track() == "guitar"
    menu = open_part_menu(qtbot, window, native_viewer("guitar"))
    assert set(menu.rows) == {"bass", "guitar"}
    click_in_popup(menu.rows["bass"])
    assert view.stage.slots[0].part == "bass"


def test_a_solo_piano_opens_on_the_piano_with_the_notes_of_the_mix(qtbot, window, tmp_path):
    paths = make_solo_work(tmp_path / "piano", {"piano": 0.0})
    write_notes_file(paths.notes_file("audio"), "audio", NOTES, [])
    open_work(qtbot, window, paths.root)
    view = window.work_view
    assert view.stage.slots == DEFAULT_STAGE_SLOTS
    assert view.actions_panel.solo_caption.text() == "Solo instrument: Piano"


@pytest.mark.parametrize("document", [{}, {"mode": {"value": "piano_solo", "chosen_by": "user"}}],
                         ids=["band", "band-with-an-older-mode"])
def test_a_work_of_several_instruments_has_no_solo_caption(qtbot, window, tmp_path, document):
    root = make_band_work(tmp_path / "band")
    work_file = WorkPaths(root).work_file
    work_file.write_text(json.dumps({**json.loads(work_file.read_text(encoding="utf-8")), **document}),
                         encoding="utf-8")
    open_work(qtbot, window, root)
    assert window.work_view.multitrack.is_multitrack()
    assert window.work_view.actions_panel.solo_caption.isHidden()


def test_the_solo_caption_follows_the_language(qtbot, window, tmp_path):
    from zapada.app.i18n import install_language

    paths = make_solo_work(tmp_path / "violin", {"guitar": 0.0})
    open_work(qtbot, window, paths.root)
    install_language("es")
    caption = window.work_view.actions_panel.solo_caption
    qtbot.waitUntil(lambda: caption.text() == "Instrumento solista: Guitarra", timeout=5000)
    assert caption.toolTip().startswith("En esta grabación toca un solo instrumento")
