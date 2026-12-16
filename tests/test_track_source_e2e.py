"""The source of each track (Original or MIDI) with real clicks over the real player: the toggle of the mixer strip, the
one of the Tracks panel row, the "all tracks" actions of the Audio panel and of the transport bar, and what is
restored when the work is opened again."""
from __future__ import annotations

from pathlib import Path

import pytest
from test_mix_ui_e2e import click, open_tracks_panel, panel
from test_mixer_e2e import dock, open_mixer, strip
from test_multitrack_e2e import band_work, english, open_band_work, percussion_work, window  # noqa: F401
from test_part_midi_e2e import choose_listening

from zapada.app.player.listening import ListeningMode
from zapada.app.work.work_listening import WorkListeningMixin
from zapada.audio.mix_state import TrackSource, load_mix_state
from zapada.errors import ErrorInfo
from zapada.works.work import WorkPaths

pytestmark = pytest.mark.usefixtures("process_pool")

SAVE_TIMEOUT_MS = 3000


@pytest.fixture(autouse=True)
def no_midi_render(monkeypatch):
    """The work has no notes to render: the sources are the subject here, and a failed render would send every track
    back to its recording (the rendering has its own test, test_part_midi_e2e.py)."""
    monkeypatch.setattr(WorkListeningMixin, "_prepare_midi_audio", lambda self: None)


def controller(window):
    return window.work_view.controller


def sources(window) -> dict[str, TrackSource]:
    state = controller(window).mix_state()
    return {track: state.settings(track).source for track in controller(window).mix_track_ids()}


def midi_tracks(window) -> set[str]:
    return {track for track, source in sources(window).items() if source == TrackSource.MIDI}


def open_panel(window, name: str) -> None:
    sidebar = window.work_view.sidebar
    if sidebar.current_page() != name or sidebar.is_collapsed():
        click(sidebar._buttons[name])
    assert sidebar.current_page() == name and not sidebar.is_collapsed()


def row_source_button(window, track: str):
    return window.work_view.mix.panel.rows[track].source_button


def choose_all(window, mode: ListeningMode) -> None:
    """The option of the Audio panel, with a real click."""
    open_panel(window, "audio")
    click(window.work_view.audio_panel.sources.button(mode.value))


def test_the_strip_toggle_changes_only_its_track(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_mixer(qtbot, window)
    assert midi_tracks(window) == set()
    click(strip(window, "piano").source_button)
    assert midi_tracks(window) == {"piano"}
    assert strip(window, "piano").source_button.isChecked()
    assert not strip(window, "bass").source_button.isChecked()
    assert controller(window).midi_track_count() == (1, len(controller(window).mix_track_ids()))
    click(strip(window, "piano").source_button)
    assert midi_tracks(window) == set()
    assert not strip(window, "piano").source_button.isChecked()


def test_the_row_toggle_in_the_tracks_panel_and_the_strip_stay_in_step(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_panel(window, "tracks")
    click(row_source_button(window, "bass"))
    assert midi_tracks(window) == {"bass"}
    open_mixer(qtbot, window)
    assert dock(window).isVisible() and strip(window, "bass").source_button.isChecked()
    assert not strip(window, "piano").source_button.isChecked()
    click(strip(window, "bass").source_button)
    assert midi_tracks(window) == set()
    assert not row_source_button(window, "bass").isChecked()


def test_the_all_tracks_actions_of_the_audio_panel_and_the_transport(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    total = len(controller(window).mix_track_ids())
    choose_all(window, ListeningMode.TRANSCRIPTION)
    assert midi_tracks(window) == set(controller(window).mix_track_ids())
    assert view.transport.listening.current() == ListeningMode.TRANSCRIPTION.value
    assert view.audio_panel.summary_label.text() == "Every track plays as MIDI."
    choose_all(window, ListeningMode.ORIGINAL)
    assert midi_tracks(window) == set()
    assert view.audio_panel.summary_label.text() == "Every track plays its recording."
    choose_listening(qtbot, view.transport, ListeningMode.TRANSCRIPTION)
    assert controller(window).midi_track_count() == (total, total)
    choose_listening(qtbot, view.transport, ListeningMode.ORIGINAL)
    assert midi_tracks(window) == set()


def test_mixed_sources_leave_no_option_checked(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    open_panel(window, "tracks")
    click(row_source_button(window, "bass"))
    view = window.work_view
    assert view.transport.listening.current() == ""
    assert view.audio_panel.sources.current() == ""
    assert view.audio_panel.summary_label.text().startswith("1 track")


def test_the_sources_are_saved_and_restored_when_the_work_opens_again(qtbot, window, band_work: Path):
    open_band_work(qtbot, window, band_work)
    open_panel(window, "tracks")
    click(row_source_button(window, "bass"))
    click(row_source_button(window, "piano"))
    expected = sources(window)
    qtbot.waitUntil(lambda: load_mix_state(WorkPaths(band_work)) == controller(window).mix_state(),
                    timeout=SAVE_TIMEOUT_MS)
    window.show_library()
    open_band_work(qtbot, window, band_work)
    assert sources(window) == expected
    open_panel(window, "tracks")
    assert row_source_button(window, "bass").isChecked() and row_source_button(window, "piano").isChecked()
    assert not row_source_button(window, "guitar").isChecked()
    assert window.work_view.transport.listening.current() == ""


def test_a_failed_render_keeps_the_chosen_sources_and_names_the_tracks(qtbot, window, band_work):
    open_band_work(qtbot, window, band_work)
    view = window.work_view
    open_panel(window, "tracks")
    click(row_source_button(window, "bass"))
    messages: list[str] = []
    view.message_posted.connect(messages.append)
    view._on_parts_render_failed(ErrorInfo("midi-render-source-missing", {"path": "x.mid"}))
    assert midi_tracks(window) == {"bass"}
    assert controller(window).listening_mode == ListeningMode.TRANSCRIPTION
    assert row_source_button(window, "bass").isChecked()
    assert any("could not be rendered" in text and "Bass" in text for text in messages)
    qtbot.waitUntil(lambda: load_mix_state(WorkPaths(band_work)).settings("bass").source == TrackSource.MIDI,
                    timeout=SAVE_TIMEOUT_MS)


def test_a_percussion_instrument_strip_is_locked_until_its_group_plays_as_midi(qtbot, window, percussion_work):
    """The congas sound inside the drums file: on Original their strip cannot change them alone and says why; with the
    drums on MIDI each instrument sounds apart and the strip gives its controls back."""
    open_band_work(qtbot, window, percussion_work)
    open_mixer(qtbot, window)
    congas = strip(window, "drums/congas")
    controls = (congas.mute_button, congas.solo_button, congas.pan, congas.fader, congas.eq_button)
    locked = (congas.mute_button, congas.pan, congas.fader, congas.eq_button)
    reason = "Its sound is inside Percussion: play it as MIDI to change it alone"
    assert all(not widget.isEnabled() and widget.toolTip().startswith(reason) for widget in locked)
    assert congas.solo_button.isEnabled()
    assert congas.source_button.isHidden()
    click(strip(window, "drums").source_button)
    assert midi_tracks(window) == {"drums"}
    assert all(widget.isEnabled() for widget in controls)
    click(congas.mute_button)
    assert controller(window).mix_state().tracks["drums/congas"].is_muted
    click(strip(window, "drums").source_button)
    assert midi_tracks(window) == set()
    assert not congas.mute_button.isEnabled()


def test_the_percussion_group_keeps_its_own_controls_in_the_tracks_panel(qtbot, window, percussion_work):
    """The drums play their own file: with the multitrack open, their row keeps M, S and volume like every group (its
    instruments fold there), while a single track with a lane (the bass) is mixed from its lane."""
    open_band_work(qtbot, window, percussion_work)
    open_tracks_panel(window)
    rows = panel(window).rows
    assert "drums" in panel(window).lane_tracks and rows["drums"].node.children
    for track, is_in_row in (("drums", True), ("vocals", True), ("bass", False), ("guitar", False)):
        controls = (rows[track].mute_button, rows[track].solo_button, rows[track].volume)
        assert all(control.isVisible() == is_in_row for control in controls), track
    click(rows["drums"].mute_button)
    assert controller(window).mix_state().tracks["drums"].is_muted
