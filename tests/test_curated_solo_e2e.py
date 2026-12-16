"""The children of a curated family (Woodwinds of the sample work, subdivision.explained 0.61) are tracks of their own:
M, S, volume, pan and Play along of the clarinet or the sax take effect from the first touch, and the family arrow only
folds or unfolds its rows. Real clicks on the main window on each surface where the child appears: multitrack
lane, Tracks panel row and Play along."""
from __future__ import annotations

from pathlib import Path

import pytest
from curated_work import write_curation
from mix_work import make_mix_work
from test_curated_tracks_e2e import SECONDS, WORK_ID, controller, gains, lane, panel, rows, window  # noqa: F401
from test_mix_integration_e2e import TONES, open_band_work, open_tracks_panel
from test_mix_ui_e2e import click, drag_slider

from zapada.audio.mix_state import MixState, TrackSettings, part_gains, part_term

pytestmark = pytest.mark.usefixtures("english")

CLARINET, SAXOPHONE, WIND = "other/clarinet", "other/saxophone", "other/woodwind"


@pytest.fixture
def wind_work(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("ZAPADA_PROXY_ROOT", str(tmp_path / "proxies"))
    paths = make_mix_work(tmp_path / "band", seconds=SECONDS, tones=TONES, work_id=WORK_ID, with_video=True)
    write_curation(paths, SECONDS, explained=0.61)
    return paths.root


def assert_only_sounds(window, track: str) -> None:
    result = gains(window)
    assert result[track] == 1.0
    assert all(value == 0.0 for name, value in result.items() if name != track), result


def open_wind(qtbot, window, root: Path) -> None:
    open_band_work(qtbot, window, root)
    open_tracks_panel(window)
    # Other is never a row: Woodwinds stands at the top level and what is left of Other plays as a hidden source.
    assert "other" not in rows(window)
    assert rows(window)[WIND].is_expanded() and rows(window)[CLARINET].isVisible()
    assert gains(window)["other"] == 1.0


@pytest.mark.parametrize("track,other", [(CLARINET, SAXOPHONE), (SAXOPHONE, CLARINET)])
def test_solo_on_a_lane_of_a_wind_plays_only_that_instrument(qtbot, window, wind_work, track, other):
    open_wind(qtbot, window, wind_work)
    click(lane(window, track).solo_button)
    assert_only_sounds(window, track)
    assert controller(window).mix_state().tracks[track].is_soloed and WIND not in controller(window).mix_state().tracks
    assert controller(window).undo_mix()
    assert controller(window).mix_state().tracks == {}
    assert gains(window)["other"] == 1.0 and gains(window)[track] == 0.0
    assert controller(window).redo_mix()
    assert_only_sounds(window, track)
    assert controller(window).undo_mix()
    assert gains(window)[other] == 0.0 and gains(window)["other"] == 1.0


def test_mute_on_a_lane_of_a_wind_child_takes_it_out_of_other(qtbot, window, wind_work):
    open_wind(qtbot, window, wind_work)
    click(lane(window, CLARINET).mute_button)
    result = gains(window)
    assert result["other"] == 1.0 and result[CLARINET] == -1.0 and result[SAXOPHONE] == 0.0 and result[WIND] == 0.0


def test_mute_and_solo_of_the_wind_family_rule_its_children(qtbot, window, wind_work):
    open_wind(qtbot, window, wind_work)
    click(rows(window)[WIND].mute_button)
    result = gains(window)
    assert result[WIND] == -1.0 and result[CLARINET] == 0.0 and result[SAXOPHONE] == 0.0 and result["other"] == 1.0
    click(rows(window)[WIND].mute_button)
    click(rows(window)[WIND].solo_button)
    result = gains(window)
    assert result[WIND] == 1.0 and result["other"] == 0.0 and result[CLARINET] == 0.0 and result[SAXOPHONE] == 0.0
    assert controller(window).current_meter_gains()[CLARINET] == 1.0


def test_volume_and_pan_on_a_lane_of_a_wind_child_count(qtbot, window, wind_work):
    open_wind(qtbot, window, wind_work)
    drag_slider(lane(window, CLARINET).volume.slider, 40)
    volume = controller(window).mix_state().tracks[CLARINET].volume_percent
    assert gains(window)[CLARINET] == pytest.approx(volume / 100 - 1.0)
    controller(window).undo_mix()
    assert controller(window).mix_state().tracks == {}
    controller(window).set_track_pan_percent(SAXOPHONE, 50)
    assert controller(window).current_source_pans()[SAXOPHONE] == pytest.approx(0.5)


def test_folding_and_unfolding_the_wind_arrow_only_moves_rows(qtbot, window, wind_work):
    open_wind(qtbot, window, wind_work)
    click(lane(window, CLARINET).solo_button)
    before_gains, before_state = gains(window), controller(window).mix_state()
    for is_expanded in (False, True, False, True):
        click(rows(window)[WIND].expand_button)
        assert rows(window)[WIND].is_expanded() == is_expanded
        assert rows(window)[CLARINET].isVisible() == is_expanded
        assert gains(window) == before_gains and controller(window).mix_state() == before_state
        assert lane(window, CLARINET) is not None


def test_a_wind_family_with_children_is_open_by_default_and_a_wind_without_children_has_no_arrow(
        qtbot, window, wind_work):
    open_band_work(qtbot, window, wind_work)
    open_tracks_panel(window)
    assert rows(window)[WIND].is_expanded()
    assert rows(window)[CLARINET].expand_button is None


def test_choosing_a_wind_child_as_my_part_mutes_only_it(qtbot, window, wind_work):
    open_wind(qtbot, window, wind_work)
    popover = window.work_view.mix.popover
    click(window.work_view.mix.control.part_button)
    click(popover.track_carets[WIND])
    click(popover.option(f"track:{CLARINET}"))
    popover.hide()
    click(window.work_view.mix.control.switch)
    assert controller(window).mix_state().your_part.track == CLARINET
    result = gains(window)
    assert result[CLARINET] == -1.0 and result["other"] == 1.0 and result[SAXOPHONE] == 0.0 and result[WIND] == 0.0
    assert controller(window).undo_mix()
    assert gains(window)[CLARINET] == 0.0


def test_the_midi_render_of_a_wind_child_follows_its_solo(qtbot, window, wind_work):
    open_wind(qtbot, window, wind_work)
    curated = controller(window)._curated_mix
    stems = controller(window).track_names()
    tracks = (CLARINET, SAXOPHONE, "other/organ")
    click(lane(window, CLARINET).solo_button)
    result = part_gains(controller(window).mix_state(), stems, tracks, curated)
    assert result == {CLARINET: 1.0, SAXOPHONE: 0.0, "other/organ": 0.0}
    assert part_gains(MixState(tracks={SAXOPHONE: TrackSettings(is_muted=True)}), stems, tracks,
                      curated) == {CLARINET: 1.0, SAXOPHONE: 0.0, "other/organ": 1.0}
    assert part_term(CLARINET) != CLARINET
