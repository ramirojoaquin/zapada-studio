"""The Tracks panel with the groups of the track tree: a group's M, S and volume act on its whole subtree, a
percussion instrument is off until its group plays as MIDI, Join and Split follow the family rule and Play along on a
percussion instrument uses the MIDI fallback. Real clicks on the real panel, wired to the mix player double."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from band_tree import PERCUSSION_LANES, SPLIT_PERCUSSION, band_curated, band_payload, band_tree, split_band_tree
from mix_player_double import FakeMixPlayer
from mix_work import make_mix_work
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyle
from test_mix_ui_e2e import click, drag_slider
from test_multitrack_view import make_lane

from zapada.app.mixer.mixer_dock import MixerDock
from zapada.app.mixer.tracks_panel import TracksPanel
from zapada.app.player.mix_control import MixControlMixin
from zapada.audio.mix_state import PartMode, TrackSource, line_fallback_gains, part_gains
from zapada.audio.track_tree import AudioKind, find_node
from zapada.separation.stems import ALL_STEMS, read_manifest
from zapada.transcription.track_notes import record_track

SHAKERS = "drums/shakers"
JOIN_BRASS = {"key": "other/brass", "action": "join", "at": "2026-12-01T10:00:00"}


class Setup:
    """A panel and a player double wired as MixView does, over the band's tree."""

    def __init__(self, qtbot, *decisions: dict, is_percussion_split: bool = False) -> None:
        self.player = FakeMixPlayer()
        self.curated = band_curated("percussion", *decisions)
        self.tree = split_band_tree(*decisions) if is_percussion_split else band_tree("percussion", *decisions)
        self.player.names = ALL_STEMS
        self.player.curation = self.curated
        self.player.shared = {node.id: node.parent for node in find_node(self.tree, "drums").children
                              if node.audio_kind == AudioKind.SHARED}
        self.requests: list[tuple] = []
        self.panel = TracksPanel()
        qtbot.addWidget(self.panel)
        self.panel.resize(430, 900)
        self.panel.mute_requested.connect(self.player.set_track_muted)
        self.panel.solo_requested.connect(self.player.set_track_solo)
        self.panel.volume_requested.connect(self.player.set_track_volume_percent)
        self.panel.source_requested.connect(self.player.set_track_source)
        self.panel.curation_requested.connect(lambda *request: self.requests.append(request))
        self.player.mix_state_changed.connect(self.panel.apply_state)
        self.panel.set_tree(self.tree, ("vocals", "drums"), self.curated, {})
        self.panel.show()
        qtbot.waitExposed(self.panel)
        self.player.mix_state_changed.emit(self.player.mix_state())

    def row(self, track: str):
        return self.panel.rows[track]

    def gains(self) -> dict[str, float]:
        """The gain each track of the panel is heard with (its volume times its groups', 0 if it does not sound)."""
        return part_gains(self.player.mix_state(), ALL_STEMS, tuple(self.panel.rows), self.player._curated_mix())


@pytest.fixture
def setup(qtbot):
    return Setup(qtbot)


def test_the_tree_shows_each_group_with_its_children_under_it_and_never_other(setup):
    rows = setup.panel.rows
    assert "other" not in rows
    assert {"vocals", "lead_vocals", "backing_vocals", "drums", "bass", "guitar", "piano", "other/brass",
            "other/trumpet", "other/woodwind", "other/flute"} <= rows.keys()
    assert [row for row in rows if row.startswith("drums/")] == [child.id for child in
                                                                 find_node(setup.tree, "drums").children]
    assert len([row for row in rows if row.startswith("drums/")]) == len(PERCUSSION_LANES)
    assert setup.row("lead_vocals").isVisible() and setup.row(SHAKERS).isVisible()
    indent = {track: setup.row(track).layout().contentsMargins().left() for track in ("vocals", "lead_vocals")}
    assert indent["lead_vocals"] > indent["vocals"]
    assert setup.row("vocals").name_label.text() and setup.row("vocals").detail_label.text()


def test_the_mute_of_a_group_silences_its_children(setup):
    assert setup.gains()["lead_vocals"] > 0 and setup.gains()["backing_vocals"] > 0
    click(setup.row("vocals").mute_button)
    assert setup.gains()["lead_vocals"] == 0 and setup.gains()["backing_vocals"] == 0
    assert setup.gains()["guitar"] > 0
    assert setup.row("lead_vocals").mute_button.property("inherited") is True
    assert not setup.row("lead_vocals").mute_button.isEnabled()
    click(setup.row("vocals").mute_button)
    assert setup.gains()["lead_vocals"] > 0


def test_the_volume_of_a_group_scales_its_children(setup):
    slider = setup.row("vocals").volume.slider
    before = setup.gains()
    start_value = slider.value()
    drag_slider(slider, 50)
    # The pixels of the drag land near 50, not on it: the children scale by the value the slider really took.
    taken_value = slider.value()
    assert 40 <= taken_value <= 60 and taken_value < start_value
    # A gain is its volume percent over 100 (linear, mix_state.py): the ratio of the values is that of the gains.
    ratio = taken_value / start_value
    after = setup.gains()
    assert after["backing_vocals"] == pytest.approx(before["backing_vocals"] * ratio, rel=0.05)
    assert after["lead_vocals"] == pytest.approx(before["lead_vocals"] * ratio, rel=0.05)
    assert after["guitar"] == pytest.approx(before["guitar"], rel=0.05)


def test_the_solo_of_a_group_leaves_only_its_children_sounding(setup):
    click(setup.row("other/brass").solo_button)
    gains = setup.gains()
    assert gains["other/trumpet"] > 0 and gains["other/trombone"] > 0
    assert gains["guitar"] == 0 and gains["other/saxophone"] == 0 and gains["lead_vocals"] == 0


def test_a_percussion_instrument_is_off_on_the_original_and_on_with_midi(setup):
    shakers = setup.row(SHAKERS)
    assert not shakers.mute_button.isEnabled() and shakers.solo_button.isEnabled()
    assert not shakers.volume.slider.isEnabled()
    assert shakers.source_button.isHidden()
    reason = shakers.mute_button.toolTip().splitlines()[0]
    assert reason == "Its sound is inside Percussion: play it as MIDI to change it alone"
    assert reason in shakers.volume.slider.toolTip()
    assert "plays this track as MIDI" in shakers.solo_button.toolTip()
    click(setup.row("drums").source_button)
    assert setup.player.state.settings("drums").source == TrackSource.MIDI
    assert shakers.mute_button.isEnabled() and shakers.solo_button.isEnabled() and shakers.volume.slider.isEnabled()
    assert "play it as MIDI" not in shakers.mute_button.toolTip()
    click(shakers.mute_button)
    assert setup.player.state.settings(SHAKERS).is_muted
    assert setup.gains()[SHAKERS] == 0
    assert setup.gains()["drums/congas"] > 0
    click(setup.row("drums").source_button)
    assert not shakers.mute_button.isEnabled()


@pytest.fixture
def split_setup(qtbot):
    return Setup(qtbot, is_percussion_split=True)


def test_split_percussion_shows_each_track_by_its_sound_inside_the_drums(split_setup):
    drums = find_node(split_setup.tree, "drums")
    assert [child.id for child in drums.children] == ["hi_hat", "snare", "toms"]
    assert all(child.audio_kind == AudioKind.OWN for child in drums.children)
    rows = split_setup.panel.rows
    assert not any(row.startswith("drums/") for row in rows) and "kick" not in rows
    names = {track: split_setup.row(track).name_label.text() for track in SPLIT_PERCUSSION}
    assert names == {"toms": "Hand drums", "snare": "Cowbell or agogo", "hi_hat": "Shakers or tambourine"}
    indent = {track: split_setup.row(track).layout().contentsMargins().left() for track in ("drums", "toms")}
    assert indent["toms"] > indent["drums"]


def test_a_split_percussion_track_mutes_on_the_original_with_its_own_audio(split_setup):
    toms = split_setup.row("toms")
    assert split_setup.player.state.settings("drums").source == TrackSource.ORIGINAL
    assert toms.mute_button.isEnabled() and toms.solo_button.isEnabled() and toms.volume.slider.isEnabled()
    assert "play it as MIDI" not in toms.mute_button.toolTip()
    click(toms.mute_button)
    assert split_setup.player.state.settings("toms").is_muted
    gains = split_setup.gains()
    assert gains["toms"] == 0 and gains["snare"] > 0 and gains["hi_hat"] > 0
    click(toms.mute_button)
    assert split_setup.gains()["toms"] > 0


def test_a_split_percussion_track_solos_on_the_original(split_setup):
    click(split_setup.row("hi_hat").solo_button)
    gains = split_setup.gains()
    assert gains["hi_hat"] > 0
    assert gains["toms"] == 0 and gains["snare"] == 0 and gains["guitar"] == 0 and gains["lead_vocals"] == 0
    assert split_setup.player.state.settings("drums").source == TrackSource.ORIGINAL


def test_the_volume_of_a_split_percussion_track_scales_only_it(split_setup):
    slider = split_setup.row("snare").volume.slider
    before = split_setup.gains()
    start_value = slider.value()
    drag_slider(slider, 50)
    ratio = slider.value() / start_value
    assert ratio < 1
    after = split_setup.gains()
    assert after["snare"] == pytest.approx(before["snare"] * ratio, rel=0.05)
    assert after["toms"] == pytest.approx(before["toms"], rel=0.05)
    assert after["hi_hat"] == pytest.approx(before["hi_hat"], rel=0.05)


def test_the_mute_of_split_percussion_silences_its_tracks(split_setup):
    click(split_setup.row("drums").mute_button)
    gains = split_setup.gains()
    assert gains["toms"] == 0 and gains["snare"] == 0 and gains["hi_hat"] == 0 and gains["bass"] > 0


def test_the_solo_of_a_percussion_instrument_in_the_panel_plays_only_it_as_midi(setup):
    shakers = setup.row(SHAKERS)
    click(shakers.solo_button)
    state = setup.player.mix_state()
    assert state.settings(SHAKERS).is_soloed and state.settings(SHAKERS).source == TrackSource.MIDI
    assert state.settings("drums").source == TrackSource.ORIGINAL
    gains = setup.gains()
    assert gains[SHAKERS] == 1.0
    assert {track for track, gain in gains.items() if gain > 0 and track.startswith("drums/")} == {SHAKERS}
    assert gains["guitar"] == 0 and gains["lead_vocals"] == 0
    assert shakers.mute_button.isEnabled() and shakers.volume.slider.isEnabled()
    click(shakers.solo_button)
    assert setup.gains()["guitar"] > 0 and setup.gains()["drums/congas"] > 0
    assert setup.player.mix_state().settings("drums").source == TrackSource.ORIGINAL


@pytest.mark.parametrize("track,sibling", [("other/trumpet", "other/trombone"), ("lead_vocals", "backing_vocals")])
def test_the_solo_of_a_family_or_voices_child_in_the_panel_plays_only_that_child(setup, track, sibling):
    click(setup.row(track).solo_button)
    gains = setup.gains()
    assert gains[track] == 1.0 and gains[sibling] == 0 and gains["guitar"] == 0 and gains[SHAKERS] == 0


def test_a_percussion_instrument_set_to_midi_by_itself_is_enabled_too(setup):
    assert setup.row(SHAKERS).source_button.isHidden()
    setup.player.set_track_source(SHAKERS, "midi")
    assert setup.row(SHAKERS).mute_button.isEnabled()


def test_a_family_the_separation_tells_apart_is_split_and_asks_nothing(setup):
    assert setup.panel.curation_section.split_cards == {}
    assert find_node(setup.tree, "other/brass").unit.is_split
    assert "other/trumpet" in setup.panel.rows


def test_join_and_split_of_a_family_from_its_row_menu(qtbot, setup):
    brass = setup.row("other/brass")
    click(brass.options_button)
    menu = setup.panel.options_menu
    texts = [action.text() for action in menu.actions()]
    assert "Join its instruments into one track" in texts
    action = next(action for action in menu.actions() if action.text() == "Join its instruments into one track")
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     menu.actionGeometry(action).center())
    assert setup.requests == [("other/brass", "join", None)]


def test_a_joined_family_offers_to_split_and_its_card_asks_for_it(qtbot):
    setup = Setup(qtbot, JOIN_BRASS)
    card = setup.panel.curation_section.split_cards["other/brass"]
    assert not setup.panel.rows.get("other/trumpet")
    click(card.split_button)
    assert setup.requests == [("other/brass", "split", None)]
    click(setup.row("other/brass").options_button)
    texts = [action.text() for action in setup.panel.options_menu.actions()]
    assert "Split into instruments" in texts


def test_brass_and_woodwinds_are_never_one_family(setup):
    brass, woodwind = find_node(setup.tree, "other/brass"), find_node(setup.tree, "other/woodwind")
    assert brass.parent is None and woodwind.parent is None
    assert {child.id for child in brass.children} == {"other/trumpet", "other/trombone"}
    assert {child.id for child in woodwind.children} == {"other/saxophone", "other/flute"}
    joined = [command.menu_text for node in ("other/brass", "other/woodwind")
              for command in setup.panel.row_commands(node)]
    assert not any("Winds" in text for text in joined)


def test_play_along_on_a_percussion_instrument_uses_the_midi_fallback(setup):
    setup.player.set_play_along(True)
    setup.player.set_my_part(SHAKERS)
    setup.player.set_part_mode(PartMode.MUTED)
    fallback = line_fallback_gains(setup.player.mix_state(), ALL_STEMS, setup.player._curated_mix())
    assert SHAKERS not in fallback
    assert fallback["drums/congas"] > 0 and fallback["drums/timbales"] > 0
    assert setup.row(SHAKERS).property("mine") is True
    assert "you play it" in setup.row(SHAKERS).detail_label.text()
    assert setup.gains()[SHAKERS] == 0


def test_a_top_level_row_puts_its_controls_under_the_name_only_when_the_panel_is_narrow(qtbot, setup):
    woodwind = setup.row("other/woodwind")
    setup.panel.resize(700, 900)
    qtbot.waitUntil(lambda: not woodwind.is_stacked)
    assert woodwind.controls.geometry().y() < woodwind.name_label.geometry().bottom()
    setup.panel.resize(340, 900)
    qtbot.waitUntil(lambda: woodwind.is_stacked)
    assert woodwind.controls.geometry().y() >= woodwind.name_label.geometry().bottom()
    assert woodwind.name_label.text() == "Woodwinds"
    for button in (woodwind.mute_button, woodwind.solo_button):
        assert button.isVisible() and button.mapTo(setup.panel, QPoint(0, 0)).x() + button.width() <= 340


def test_a_row_at_the_edge_of_its_width_does_not_flip_when_the_vertical_bar_comes_and_goes(qtbot, setup):
    """Stacking a row changes its height and can show or hide the panel's vertical bar, which changes the row's width
    by the bar: a width between the two must leave the row as it is, not flip it on every layout."""
    woodwind = setup.row("other/woodwind")
    setup.panel.resize(700, 900)
    qtbot.waitUntil(lambda: not woodwind.is_stacked)
    edge = woodwind.inline_minimum_width()
    bar = woodwind.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, woodwind)
    states = []
    for width in (edge - 2, edge + bar - 2, edge - 2, edge + bar - 2, edge + bar):
        woodwind.resize(width, woodwind.height())
        states.append(woodwind.is_stacked)
    assert states == [True, True, True, True, False]


def test_a_locked_strip_of_the_docked_mixer_is_off_and_gives_its_controls_back(qtbot):
    dock = MixerDock()
    qtbot.addWidget(dock)
    dock.set_lanes([make_lane("drums"), make_lane(SHAKERS, "drums")])
    dock.resize(900, 420)
    dock.show()
    qtbot.waitExposed(dock)
    reason = "Its sound is inside Percussion: play it as MIDI to change it alone"
    dock.set_locked_tracks({SHAKERS: reason})
    locked, free = dock.strips[SHAKERS], dock.strips["drums"]
    for widget in (locked.mute_button, locked.pan, locked.fader, locked.eq_button):
        assert not widget.isEnabled()
        assert widget.toolTip().startswith(reason)
    assert locked.solo_button.isEnabled() and "plays this track as MIDI" in locked.solo_button.toolTip()
    assert locked.source_button.isHidden()
    assert free.mute_button.isEnabled() and free.fader.isEnabled() and not free.source_button.isHidden()
    muted = []
    dock.mute_toggled.connect(lambda track, is_muted: muted.append(track))
    QTest.mouseClick(locked.mute_button, Qt.MouseButton.LeftButton)
    assert muted == []
    dock.set_locked_tracks({})
    for widget in (locked.mute_button, locked.solo_button, locked.pan, locked.fader, locked.eq_button):
        assert widget.isEnabled()
        assert reason not in widget.toolTip()
    assert "plays this track as MIDI" not in locked.solo_button.toolTip()
    assert not locked.source_button.isHidden()
    click(locked.mute_button)
    assert muted == [SHAKERS]


def test_the_player_reads_the_percussion_instruments_as_tracks_inside_the_drums(tmp_path):
    paths = make_mix_work(tmp_path / "work", tones={name: 200.0 + 30 * number for number, name in enumerate(ALL_STEMS)})
    paths.curation_file.write_text(json.dumps(band_payload()), encoding="utf-8")
    record_track(paths, "drums", {"origin": {"kind": "stem"}, "lanes": PERCUSSION_LANES})

    class Host(MixControlMixin):
        def __init__(self) -> None:
            self._stem_names = [stem.name for stem in read_manifest(paths.stems_manifest_file).stems]
            self._mix_paths = paths
            self._mix_state = SimpleNamespace(tracks={}, your_part=SimpleNamespace(track=None, instrument=None))
            self.errors = []

        def _report_error(self, error) -> None:
            self.errors.append(error)

    host = Host()
    host._read_curation()
    shared = host._curated_mix.shared
    assert shared == {f"drums/{lane}": "drums" for lane in PERCUSSION_LANES}
    assert set(shared) <= set(host.mix_track_ids())
    assert len(host.mix_track_ids()) == len(set(host.mix_track_ids()))
    assert host.errors == []


def test_joining_the_brass_never_joins_it_with_the_woodwinds(qtbot):
    setup = Setup(qtbot, JOIN_BRASS)
    brass, woodwind = find_node(setup.tree, "other/brass"), find_node(setup.tree, "other/woodwind")
    assert brass.children == () and {child.id for child in woodwind.children} == {"other/saxophone", "other/flute"}
    assert brass.parent is None and woodwind.parent is None
    assert {member.key for member in brass.unit.members}.isdisjoint(member.key for member in woodwind.unit.members)
    commands = {node.id: [command.action for command in setup.panel.split_commands(node)] for node in (brass, woodwind)}
    assert commands == {"other/brass": ["split"], "other/woodwind": ["join"]}
