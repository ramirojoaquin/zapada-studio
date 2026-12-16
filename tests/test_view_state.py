"""View settings per work: defaults, round trip, atomic writing and explicit errors."""
import json

import pytest

from zapada.audio.click import ClickSettings
from zapada.instruments.keyboard_geometry import ManualAlignment
from zapada.works.view_state import (
    LANE_ROLL_VIEWERS,
    StageSlot,
    StringViewerSettings,
    ViewSettings,
    ViewStateError,
    build_view_document,
    default_notes_mode,
    read_view_file,
    resolve_voice_mode,
    song_viewer_option,
    string_viewer_options,
    string_viewer_settings,
    viewer_notes_mode,
    write_view_file,
)


def test_without_a_file_the_settings_are_the_defaults(tmp_path):
    settings = read_view_file(tmp_path / "view.json")
    assert settings == ViewSettings()
    assert settings.roll_mode == "scroll" and settings.keyboard_mode == "full"


def test_round_trip_with_manual_alignment_and_panels(tmp_path):
    path = tmp_path / "Transcription" / "view.json"
    settings = ViewSettings(keyboard_mode="manual", manual_alignment=ManualAlignment(0.01, 0.99, 21, 108),
                            lookahead_seconds=7.5, roll_mode="falling",
                            panels={"spectrogram": True, "inspector": False})
    write_view_file(path, settings)
    assert read_view_file(path) == settings
    assert not list(path.parent.glob("*.tmp"))


def test_the_lookahead_is_limited_to_1_to_12_seconds(tmp_path):
    path = tmp_path / "view.json"
    write_view_file(path, ViewSettings(lookahead_seconds=40))
    assert read_view_file(path).lookahead_seconds == 12
    document = build_view_document(ViewSettings())
    document["roll"]["lookahead_seconds"] = 0.1
    path.write_text(json.dumps(document), encoding="utf-8")
    assert read_view_file(path).lookahead_seconds == 1


def test_a_partial_file_uses_defaults_for_what_is_missing(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "roll": {"mode": "falling"}}), encoding="utf-8")
    settings = read_view_file(path)
    assert settings.roll_mode == "falling" and settings.lookahead_seconds == 4.0 and settings.panels == {}


@pytest.mark.parametrize("content", [
    "not json",
    json.dumps([1, 2]),
    json.dumps({"version": 2}),
    json.dumps({"version": 1, "keyboard": {"mode": "other"}}),
    json.dumps({"version": 1, "roll": {"mode": "other"}}),
    json.dumps({"version": 1, "keyboard": {"mode": "manual", "manual": {"left_x": 0.9, "right_x": 0.1}}}),
    json.dumps({"version": 1, "roll": {"lookahead_seconds": "mucho"}}),
])
def test_an_invalid_file_fails_with_view_state_error(tmp_path, content):
    path = tmp_path / "view.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ViewStateError):
        read_view_file(path)


def test_a_write_error_is_reported(tmp_path):
    blocker = tmp_path / "busy"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(ViewStateError):
        write_view_file(blocker / "view.json", ViewSettings())


def test_without_a_stored_stage_the_default_slots_are_used(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "panels": {"score": True}}), encoding="utf-8")
    settings = read_view_file(path)
    assert settings.stage_slots == ViewSettings().stage_slots == (StageSlot("piano"),)


def test_staff_panel_round_trip(tmp_path):
    path = tmp_path / "view.json"
    write_view_file(path, ViewSettings(panels={"score": True, "roll": False}))
    assert read_view_file(path).panels == {"score": True, "roll": False}


def test_score_layout_and_staff_key_round_trip_and_default(tmp_path):
    assert ViewSettings().score_layout == "notes" and ViewSettings().staff_key == ""
    path = tmp_path / "view.json"
    write_view_file(path, ViewSettings(score_layout="strip", staff_key="F# major"))
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["score_layout"] == "strip" and document["staff_key"] == "F# major"
    settings = read_view_file(path)
    assert settings.score_layout == "strip" and settings.staff_key == "F# major"


@pytest.mark.parametrize("field, value", [("score_layout", "grid"), ("staff_key", "H major"), ("staff_key", 3)])
def test_invalid_score_layout_or_staff_key_is_an_explicit_error(tmp_path, field, value):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, field: value}), encoding="utf-8")
    with pytest.raises(ViewStateError):
        read_view_file(path)


def test_stage_viewers_and_their_ratio_round_trip(tmp_path):
    path = tmp_path / "view.json"
    settings = ViewSettings(stage_slots=(StageSlot("tablature", "bass"), StageSlot("piano")), split_sizes=(420, 300))
    write_view_file(path, settings)
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["stage"] == {"slots": [{"viewer": "tablature", "part": "bass"}, {"viewer": "piano", "part": ""}],
                                 "split_sizes": [420, 300], "part_shares": {}, "tablature_instrument": "",
                                 "viewer_options": {},
                                 "read_as": {},
                                 "multitrack": {"mixer": {"open": False, "height": 0, "maximized": False}}}
    assert read_view_file(path) == settings


def test_the_boundaries_the_person_moved_round_trip_per_work(tmp_path):
    path = tmp_path / "view.json"
    shares = {"top-row": 0.4, "video-width": 0.3, "piano": 0.25, "guitar": 0.5, "woodwind:falling": 0.35,
              "drum-kit:kit-width": 0.3, "voice": 0.7}
    write_view_file(path, ViewSettings(part_shares=shares))
    assert json.loads(path.read_text(encoding="utf-8"))["stage"]["part_shares"] == shares
    assert read_view_file(path).part_shares == shares


def test_the_video_height_share_of_an_older_version_is_ignored(tmp_path):
    path = tmp_path / "view.json"
    stage = {"part_shares": {"video": 0.4, "top-row": 0.3}}
    path.write_text(json.dumps({"version": 1, "stage": stage}), encoding="utf-8")
    assert read_view_file(path).part_shares == {"top-row": 0.3}


def test_a_work_without_saved_boundaries_keeps_the_default_proportions(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "stage": {"split_sizes": [1, 1]}}), encoding="utf-8")
    assert read_view_file(path).part_shares == {}


def test_an_open_part_written_by_an_older_version_is_ignored(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "stage": {"multitrack": {"open_part": "guitar"}}}), encoding="utf-8")
    assert read_view_file(path).is_mixer_open is False
    write_view_file(path, ViewSettings())
    assert "open_part" not in json.loads(path.read_text(encoding="utf-8"))["stage"]["multitrack"]


def test_fingering_viewer_options_round_trip(tmp_path):
    path = tmp_path / "view.json"
    options = {"woodwind": {"instrument": "tenor-sax", "pitch": "concert"}, "harmonica": {"key": "G"}}
    settings = ViewSettings(stage_slots=(StageSlot("woodwind", "other"),), viewer_options=options)
    write_view_file(path, settings)
    assert json.loads(path.read_text(encoding="utf-8"))["stage"]["viewer_options"] == options
    assert read_view_file(path) == settings


@pytest.mark.parametrize("stage", [
    {"part_shares": {"video-width": 0.0}},
    {"part_shares": {"video-width": 1}},
    {"part_shares": {"video-width": True}},
    {"part_shares": {"video-width": "0.5"}},
    {"part_shares": {"banjo": 0.5}},
    {"part_shares": {"piano:falling:extra": 0.5}},
    {"part_shares": [0.5]},
    {"slots": [{"viewer": "banjo"}]},
    {"slots": [{"viewer": "piano"}, {"viewer": "piano"}]},
    {"viewer_options": {"guitar": {"capo": 13}}},
    {"viewer_options": {"guitar": {"capo": True}}},
    {"viewer_options": {"guitar": {"labels": "colors"}}},
    {"viewer_options": {"violin": {"compact": "yes"}}},
    {"slots": [{"viewer": "piano"}, {"viewer": "staff"}, {"viewer": "roll"}]},
    {"slots": [{"viewer": "roll", "part": 3}]},
    {"split_sizes": [0, 0]},
    {"split_sizes": [1, -2]},
    {"split_sizes": [1]},
    {"viewer_options": {"banjo": {"instrument": "banjo-5-string"}}},
    {"viewer_options": {"woodwind": {"instrument": 3}}},
    {"viewer_options": ["woodwind"]},
    "piano",
    {"viewer_options": {"drum-kit": {"layout": "grid"}}},
    {"viewer_options": {"drum-kit": {"hidden_lanes": "ride"}}},
    {"viewer_options": {"drum-kit": {"hidden_lanes": [3]}}},
    {"viewer_options": {"voice": {"lyrics": "yes"}}},
    {"viewer_options": {"staff": {"pitch": "sounding"}}},
])
def test_an_invalid_stage_option_is_an_explicit_error(tmp_path, stage):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "stage": stage}), encoding="utf-8")
    with pytest.raises(ViewStateError) as raised:
        read_view_file(path)
    assert raised.value.info.code == "view-field-invalid"


def test_string_viewer_options_round_trip(tmp_path):
    path = tmp_path / "view.json"
    guitar = StringViewerSettings(tuning="Drop D", capo=2, position=5, labels="intervals", is_chord_shown=False,
                                  is_lane_shown=False)
    violin = StringViewerSettings(instrument="cello", position=3, labels="notes")
    options = {"guitar": string_viewer_options(guitar), "violin": string_viewer_options(violin),
               "woodwind": {"pitch": "concert"}}
    write_view_file(path, ViewSettings(viewer_options=options))
    document = json.loads(path.read_text(encoding="utf-8"))
    # Only the options that are not the defaults are written, with their type.
    assert document["stage"]["viewer_options"]["guitar"] == {"tuning": "Drop D", "capo": 2, "position": 5,
                                                             "labels": "intervals", "chord_panel": False,
                                                             "lane_shown": False}
    assert document["stage"]["viewer_options"]["violin"] == {"instrument": "cello", "position": 3, "labels": "notes"}
    viewer_options = read_view_file(path).viewer_options
    assert viewer_options == options
    assert string_viewer_settings("guitar", viewer_options["guitar"]) == guitar
    assert string_viewer_settings("ukulele", {}) == StringViewerSettings()


def test_the_old_compact_option_hides_the_panel_and_the_lane():
    """Works saved before the Chord and Lane toggles kept `"compact": true`: it reads as both off."""
    settings = string_viewer_settings("guitar", {"compact": True, "capo": 1})
    assert settings == StringViewerSettings(capo=1, is_chord_shown=False, is_lane_shown=False)
    assert string_viewer_options(settings) == {"capo": 1, "chord_panel": False, "lane_shown": False}
    assert string_viewer_settings("guitar", {"compact": True, "lane_shown": True}).is_lane_shown


def test_default_options_are_not_stored(tmp_path):
    path = tmp_path / "view.json"
    stage = {"viewer_options": {"guitar": {"capo": 0, "labels": "fingers", "compact": False},
                                "woodwind": {"instrument": "", "pitch": "concert"}}}
    path.write_text(json.dumps({"version": 1, "stage": stage}), encoding="utf-8")
    assert read_view_file(path).viewer_options == {"woodwind": {"pitch": "concert"}}


def test_without_string_options_they_are_the_defaults(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "stage": {"slots": [{"viewer": "guitar"}]}}), encoding="utf-8")
    settings = read_view_file(path)
    assert settings.stage_slots == (StageSlot("guitar"),) and settings.viewer_options == {}


def test_drum_voice_and_staff_options_round_trip(tmp_path):
    """Song viewers: one object per viewer in `viewer_options`, like those of strings and fingering, without the
    defaults."""
    path = tmp_path / "view.json"
    stage = {"viewer_options": {"drum-kit": {"layout": "staff", "hidden_lanes": ["ride"]},
                                "voice": {"lyrics": True, "original_curve": False},
                                "staff": {"pitch": "written"}}}
    path.write_text(json.dumps({"version": 1, "stage": stage}), encoding="utf-8")
    options = read_view_file(path).viewer_options
    assert options == {"drum-kit": {"layout": "staff", "hidden_lanes": ["ride"]}, "voice": {"original_curve": False}}
    assert song_viewer_option(options, "drum-kit", "hidden_lanes") == ("ride",)
    assert song_viewer_option(options, "voice", "lyrics") is True
    assert song_viewer_option(options, "staff", "pitch") == "written"
    write_view_file(path, ViewSettings(viewer_options=options))
    assert json.loads(path.read_text(encoding="utf-8"))["stage"]["viewer_options"] == options


def test_the_docked_mixer_round_trips_and_a_file_without_it_opens_it_closed(tmp_path):
    path = tmp_path / "view.json"
    settings = ViewSettings(is_mixer_open=True, mixer_height=260, is_mixer_maximized=True)
    write_view_file(path, settings)
    assert read_view_file(path) == settings
    path.write_text(json.dumps({"version": 1, "stage": {"multitrack": {"open_part": "guitar"}}}), encoding="utf-8")
    bare = read_view_file(path)
    assert (bare.is_mixer_open, bare.mixer_height, bare.is_mixer_maximized) == (False, 0, False)


def test_an_invalid_mixer_value_is_an_explicit_error(tmp_path):
    path = tmp_path / "view.json"
    for mixer in ({"open": "si"}, {"height": -5}, {"height": True}, {"maximized": 1}, 3):
        path.write_text(json.dumps({"version": 1, "stage": {"multitrack": {"mixer": mixer}}}), encoding="utf-8")
        with pytest.raises(ViewStateError) as raised:
            read_view_file(path)
        assert raised.value.info.code == "view-field-invalid"


def test_the_voice_mode_round_trips_and_automatic_is_not_stored(tmp_path):
    path = tmp_path / "view.json"
    stage = {"viewer_options": {"voice": {"mode": "karaoke"}}}
    path.write_text(json.dumps({"version": 1, "stage": stage}), encoding="utf-8")
    options = read_view_file(path).viewer_options
    assert options == {"voice": {"mode": "karaoke"}}
    assert song_viewer_option(options, "voice", "mode") == "karaoke"
    write_view_file(path, ViewSettings(viewer_options=options))
    assert json.loads(path.read_text(encoding="utf-8"))["stage"]["viewer_options"] == options
    path.write_text(json.dumps({"version": 1, "stage": {"viewer_options": {"voice": {"mode": ""}}}}), encoding="utf-8")
    assert read_view_file(path).viewer_options == {}
    assert song_viewer_option({}, "voice", "mode") == ""


def test_an_unknown_voice_mode_is_an_explicit_error(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "stage": {"viewer_options": {"voice": {"mode": "sideways"}}}}),
                    encoding="utf-8")
    with pytest.raises(ViewStateError) as raised:
        read_view_file(path)
    assert raised.value.info.code == "view-field-invalid"


def test_automatic_voice_mode_is_both_with_lyrics_and_roll_without():
    assert resolve_voice_mode("", True) == "both" and resolve_voice_mode("", False) == "roll"
    assert resolve_voice_mode("karaoke", False) == "karaoke" and resolve_voice_mode("roll", True) == "roll"


@pytest.mark.parametrize("viewer", ["guitar", "violin", "woodwind", "valves", "bandoneon", "drum-kit", "voice", "roll"])
def test_the_notes_mode_of_each_viewer_round_trips(tmp_path, viewer):
    path = tmp_path / "view.json"
    options = {viewer: {"notes": "falling"}}
    write_view_file(path, ViewSettings(viewer_options=options))
    assert json.loads(path.read_text(encoding="utf-8"))["stage"]["viewer_options"] == options
    assert read_view_file(path).viewer_options == options
    assert viewer_notes_mode(read_view_file(path).viewer_options, viewer) == "falling"


def test_only_a_notes_mode_other_than_the_default_is_stored(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "stage": {"viewer_options": {
        "guitar": {"notes": "scroll", "capo": 2}, "valves": {"notes": ""}, "roll": {"notes": ""},
        "drum-kit": {"notes": "scroll"}}}}), encoding="utf-8")
    assert read_view_file(path).viewer_options == {"guitar": {"capo": 2}, "valves": {"notes": ""},
                                                   "drum-kit": {"notes": "scroll"}}


@pytest.mark.parametrize("viewer", LANE_ROLL_VIEWERS)
def test_the_viewers_with_a_lane_start_in_the_scroll_roll(viewer):
    assert default_notes_mode(viewer) == viewer_notes_mode({}, viewer) == "scroll"
    assert viewer_notes_mode({viewer: {"notes": ""}}, viewer) == ""


@pytest.mark.parametrize("viewer", ["roll", "drum-kit", "voice"])
def test_the_other_viewers_start_in_their_own_representation(viewer):
    assert default_notes_mode(viewer) == viewer_notes_mode({}, viewer) == ""


@pytest.mark.parametrize("value", ["sideways", 3, True])
def test_an_invalid_notes_mode_is_an_explicit_error(tmp_path, value):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "stage": {"viewer_options": {"guitar": {"notes": value}}}}),
                    encoding="utf-8")
    with pytest.raises(ViewStateError) as raised:
        read_view_file(path)
    assert raised.value.info.code == "view-field-invalid"


def test_chord_options_round_trip_and_default_to_audio_names_full(tmp_path):
    path = tmp_path / "view.json"
    defaults = read_view_file(path)
    assert (defaults.chord_source, defaults.chord_style, defaults.is_chord_simplified) == ("audio", "names", False)
    defaults.chord_source, defaults.chord_style, defaults.is_chord_simplified = "notes", "both", True
    write_view_file(path, defaults)
    saved = read_view_file(path)
    assert (saved.chord_source, saved.chord_style, saved.is_chord_simplified) == ("notes", "both", True)


def test_the_chord_level_defaults_to_general_round_trips_and_an_invalid_one_fails(tmp_path):
    path = tmp_path / "view.json"
    settings = read_view_file(path)
    assert not settings.is_chord_expanded
    settings.is_chord_expanded = True
    write_view_file(path, settings)
    assert read_view_file(path).is_chord_expanded
    path.write_text(json.dumps({"version": 1, "chords": {"expanded": "yes"}}), encoding="utf-8")
    with pytest.raises(ViewStateError) as raised:
        read_view_file(path)
    assert raised.value.info.code == "view-field-invalid"


def test_the_work_capo_round_trips_and_an_invalid_one_fails(tmp_path):
    path = tmp_path / "view.json"
    settings = read_view_file(path)
    assert settings.chord_capo == 0
    settings.chord_capo = 3
    write_view_file(path, settings)
    assert read_view_file(path).chord_capo == 3
    path.write_text(json.dumps({"version": 1, "chords": {"capo": 13}}), encoding="utf-8")
    with pytest.raises(ViewStateError) as raised:
        read_view_file(path)
    assert raised.value.info.code == "view-field-invalid"


@pytest.mark.parametrize("chords", [{"source": "radio"}, {"style": "latin"}, {"simplified": "yes"}, "names"])
def test_an_invalid_chord_option_fails_with_view_state_error(tmp_path, chords):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "chords": chords}), encoding="utf-8")
    with pytest.raises(ViewStateError):
        read_view_file(path)


@pytest.mark.parametrize(("document", "field"), [
    ({"keyboard": []}, "keyboard"), ({"roll": "x"}, "roll"), ({"panels": [1]}, "panels"),
    ({"stage": {"multitrack": []}}, "stage.multitrack"), ({"stage": []}, "stage")])
def test_a_block_of_the_wrong_type_is_view_field_invalid(tmp_path, document, field):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, **document}), encoding="utf-8")
    with pytest.raises(ViewStateError) as caught:
        read_view_file(path)
    assert caught.value.info.code == "view-field-invalid" and caught.value.info.params["field"] == field


def test_the_click_and_the_count_in_round_trip_and_an_old_file_opens_with_the_defaults(tmp_path):
    path = tmp_path / "view.json"
    settings = ViewSettings(click=ClickSettings(is_enabled=True, volume_percent=35, is_muted=True, count_in_bars=2,
                                                bpm=92.5))
    write_view_file(path, settings)
    assert json.loads(path.read_text(encoding="utf-8"))["click"] == {
        "enabled": True, "volume": 35, "muted": True, "count_in": 2, "bpm": 92.5}
    assert read_view_file(path) == settings
    path.write_text(json.dumps({"version": 1}), encoding="utf-8")
    assert read_view_file(path).click == ClickSettings()


def test_an_invalid_click_value_is_an_explicit_error(tmp_path):
    path = tmp_path / "view.json"
    for click in ({"enabled": "si"}, {"volume": "alto"}, {"count_in": None}, {"bpm": "fast"}, 3):
        path.write_text(json.dumps({"version": 1, "click": click}), encoding="utf-8")
        with pytest.raises(ViewStateError) as raised:
            read_view_file(path)
        assert raised.value.info.code == "view-field-invalid"
