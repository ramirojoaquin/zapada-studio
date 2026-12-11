"""View settings per work: defaults, round trip, atomic writing and explicit errors."""
import json

import pytest

from zapada.instruments.keyboard_geometry import ManualAlignment
from zapada.works.view_state import (
    StageSlot,
    StringViewerSettings,
    ViewSettings,
    ViewStateError,
    build_view_document,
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
    "no es json",
    json.dumps([1, 2]),
    json.dumps({"version": 2}),
    json.dumps({"version": 1, "keyboard": {"mode": "otro"}}),
    json.dumps({"version": 1, "roll": {"mode": "otro"}}),
    json.dumps({"version": 1, "keyboard": {"mode": "manual", "manual": {"left_x": 0.9, "right_x": 0.1}}}),
    json.dumps({"version": 1, "roll": {"lookahead_seconds": "mucho"}}),
])
def test_an_invalid_file_fails_with_view_state_error(tmp_path, content):
    path = tmp_path / "view.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ViewStateError):
        read_view_file(path)


def test_a_write_error_is_reported(tmp_path):
    blocker = tmp_path / "ocupado"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(ViewStateError):
        write_view_file(blocker / "view.json", ViewSettings())


def test_old_score_roll_mode_becomes_scroll_with_staff_visible(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "roll": {"mode": "score"}, "panels": {"video": False}}), encoding="utf-8")
    settings = read_view_file(path)
    assert settings.roll_mode == "scroll"
    assert settings.panels == {"video": False, "score": True}


def test_old_score_mode_keeps_an_explicit_staff_panel(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "roll": {"mode": "score"}, "panels": {"score": False}}), encoding="utf-8")
    assert read_view_file(path).panels == {"score": False}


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
                                 "split_sizes": [420, 300], "tablature_instrument": "", "viewer_options": {},
                                 "multitrack": {"open_part": "",
                                                "mixer": {"open": False, "height": 0, "maximized": False}}}
    assert read_view_file(path) == settings


def test_the_open_multitrack_part_round_trips_inside_the_stage(tmp_path):
    path = tmp_path / "view.json"
    settings = ViewSettings(open_part_track="guitar")
    write_view_file(path, settings)
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["stage"]["multitrack"] == {"open_part": "guitar",
                                               "mixer": {"open": False, "height": 0, "maximized": False}}
    assert "multitrack" not in document
    assert read_view_file(path).open_part_track == "guitar"


def test_an_open_part_that_is_not_text_is_an_explicit_error(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "stage": {"multitrack": {"open_part": 3}}}), encoding="utf-8")
    with pytest.raises(ViewStateError) as raised:
        read_view_file(path)
    assert raised.value.info.code == "view-field-invalid"


def test_fingering_viewer_options_round_trip(tmp_path):
    path = tmp_path / "view.json"
    options = {"woodwind": {"instrument": "tenor-sax", "pitch": "concert"}, "harmonica": {"key": "G"}}
    settings = ViewSettings(stage_slots=(StageSlot("woodwind", "other"),), viewer_options=options)
    write_view_file(path, settings)
    assert json.loads(path.read_text(encoding="utf-8"))["stage"]["viewer_options"] == options
    assert read_view_file(path) == settings


def test_without_a_stored_stage_it_is_built_from_the_legacy_panels(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "panels": {"score": True, "keyboard": False, "roll": True}}),
                    encoding="utf-8")
    assert read_view_file(path).stage_slots == (StageSlot("staff"), StageSlot("piano"))
    path.write_text(json.dumps({"version": 1, "panels": {"keyboard": False, "roll": False}}), encoding="utf-8")
    assert read_view_file(path).stage_slots == ()
    assert ViewSettings().stage_slots == (StageSlot("piano"),)


@pytest.mark.parametrize("stage", [
    {"slots": [{"viewer": "banjo"}]},
    {"slots": [{"viewer": "piano"}, {"viewer": "piano"}]},
    {"viewer_options": {"guitar": {"capo": 13}}},
    {"viewer_options": {"guitar": {"capo": True}}},
    {"viewer_options": {"guitar": {"labels": "colors"}}},
    {"viewer_options": {"violin": {"compact": "yes"}}},
    {"string_viewers": {"guitar": {"capo": 13}}},
    {"string_viewers": {"piano": {}}},
    {"slots": [{"viewer": "piano"}, {"viewer": "staff"}, {"viewer": "roll"}]},
    {"slots": [{"viewer": "roll", "part": 3}]},
    {"split_sizes": [0, 0]},
    {"split_sizes": [1, -2]},
    {"split_sizes": [1]},
    {"viewer_options": {"banjo": {"instrument": "banjo-5-string"}}},
    {"viewer_options": {"woodwind": {"instrument": 3}}},
    {"viewer_options": ["woodwind"]},
    "piano",
])
def test_an_invalid_stage_is_an_explicit_error(tmp_path, stage):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "stage": stage}), encoding="utf-8")
    with pytest.raises(ViewStateError) as raised:
        read_view_file(path)
    assert raised.value.info.code == "view-field-invalid"


def test_string_viewer_options_round_trip(tmp_path):
    path = tmp_path / "view.json"
    guitar = StringViewerSettings(tuning="Drop D", capo=2, position=5, labels="intervals", is_compact=True)
    violin = StringViewerSettings(instrument="cello", position=3, labels="notes")
    options = {"guitar": string_viewer_options(guitar), "violin": string_viewer_options(violin),
               "woodwind": {"pitch": "concert"}}
    write_view_file(path, ViewSettings(viewer_options=options))
    document = json.loads(path.read_text(encoding="utf-8"))
    # Only the options that are not the defaults are written, with their type.
    assert document["stage"]["viewer_options"]["guitar"] == {"tuning": "Drop D", "capo": 2, "position": 5,
                                                             "labels": "intervals", "compact": True}
    assert document["stage"]["viewer_options"]["violin"] == {"instrument": "cello", "position": 3, "labels": "notes"}
    viewer_options = read_view_file(path).viewer_options
    assert viewer_options == options
    assert string_viewer_settings("guitar", viewer_options["guitar"]) == guitar
    assert string_viewer_settings("ukulele", {}) == StringViewerSettings()


def test_default_options_are_not_stored(tmp_path):
    path = tmp_path / "view.json"
    stage = {"viewer_options": {"guitar": {"capo": 0, "labels": "fingers", "compact": False},
                                "woodwind": {"instrument": "", "pitch": "concert"}}}
    path.write_text(json.dumps({"version": 1, "stage": stage}), encoding="utf-8")
    assert read_view_file(path).viewer_options == {"woodwind": {"pitch": "concert"}}


def test_string_options_stored_apart_are_still_read(tmp_path):
    """Older work folders saved the string options in `stage.string_viewers`, with all the options: they are read as
    `viewer_options`, which wins if both have the same viewer, and are saved again only there."""
    path = tmp_path / "view.json"
    legacy = {"guitar": {"instrument": "", "tuning": "", "capo": 3, "position": 0, "labels": "notes", "lane": "",
                         "pattern": "suggested", "compact": False},
              "violin": {"instrument": "cello", "tuning": "", "capo": 0, "position": 0, "labels": "fingers",
                         "lane": "", "pattern": "suggested", "compact": False}}
    stage = {"slots": [{"viewer": "guitar"}], "string_viewers": legacy,
             "viewer_options": {"violin": {"instrument": "viola"}, "harmonica": {"key": "G"}}}
    path.write_text(json.dumps({"version": 1, "stage": stage}), encoding="utf-8")
    settings = read_view_file(path)
    assert settings.viewer_options == {"guitar": {"capo": 3, "labels": "notes"}, "violin": {"instrument": "viola"},
                                       "harmonica": {"key": "G"}}
    write_view_file(path, settings)
    saved = json.loads(path.read_text(encoding="utf-8"))["stage"]
    assert "string_viewers" not in saved and saved["viewer_options"] == settings.viewer_options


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


def test_f9c_options_stored_in_options_are_still_read(tmp_path):
    """Older work folders saved in `stage.options` all the drums, voice and staff options: they are read as
    `viewer_options`, which wins if both have the same viewer, and are saved again only there."""
    path = tmp_path / "view.json"
    stage = {"options": {"drum-kit": {"layout": "lanes", "hidden_lanes": ["crash", "ride"]},
                         "voice": {"lyrics": False, "original_curve": True}, "staff": {"pitch": "concert"}},
             "viewer_options": {"staff": {"pitch": "written"}, "woodwind": {"pitch": "concert"}}}
    path.write_text(json.dumps({"version": 1, "stage": stage}), encoding="utf-8")
    settings = read_view_file(path)
    assert settings.viewer_options == {"drum-kit": {"hidden_lanes": ["crash", "ride"]}, "voice": {"lyrics": False},
                                       "woodwind": {"pitch": "concert"}}
    write_view_file(path, settings)
    saved = json.loads(path.read_text(encoding="utf-8"))["stage"]
    assert "options" not in saved and saved["viewer_options"] == settings.viewer_options


@pytest.mark.parametrize("stage", [
    {"viewer_options": {"drum-kit": {"layout": "grid"}}},
    {"viewer_options": {"drum-kit": {"hidden_lanes": "ride"}}},
    {"viewer_options": {"drum-kit": {"hidden_lanes": [3]}}},
    {"viewer_options": {"voice": {"lyrics": "yes"}}},
    {"viewer_options": {"staff": {"pitch": "sounding"}}},
    {"options": {"voice": {"original_curve": 1}}},
    {"options": {"guitar": {"capo": 2}}},
    {"options": "drum-kit"},
])
def test_an_invalid_drum_voice_or_staff_option_is_an_explicit_error(tmp_path, stage):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "stage": stage}), encoding="utf-8")
    with pytest.raises(ViewStateError) as raised:
        read_view_file(path)
    assert raised.value.info.code == "view-field-invalid"


def test_the_docked_mixer_round_trips_and_an_old_file_opens_it_closed(tmp_path):
    path = tmp_path / "view.json"
    settings = ViewSettings(is_mixer_open=True, mixer_height=260, is_mixer_maximized=True)
    write_view_file(path, settings)
    assert read_view_file(path) == settings
    path.write_text(json.dumps({"version": 1, "stage": {"multitrack": {"open_part": "guitar"}}}), encoding="utf-8")
    old = read_view_file(path)
    assert (old.is_mixer_open, old.mixer_height, old.is_mixer_maximized) == (False, 0, False)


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
    path.write_text(json.dumps({"version": 1, "stage": {"viewer_options": {"voice": {"mode": "ambos"}}}}),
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


def test_the_own_notes_mode_is_not_stored(tmp_path):
    path = tmp_path / "view.json"
    path.write_text(json.dumps({"version": 1, "stage": {"viewer_options": {"guitar": {"notes": "", "capo": 2}}}}),
                    encoding="utf-8")
    assert read_view_file(path).viewer_options == {"guitar": {"capo": 2}}
    assert viewer_notes_mode({}, "guitar") == ""


@pytest.mark.parametrize("value", ["rollo", 3, True])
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


def test_an_older_view_json_takes_the_guitar_capo(tmp_path):
    path = tmp_path / "view.json"
    document = {"version": 1, "stage": {"viewer_options": {"guitar": {"capo": 2}}}}
    path.write_text(json.dumps(document), encoding="utf-8")
    assert read_view_file(path).chord_capo == 2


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
