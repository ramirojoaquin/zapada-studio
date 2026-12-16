"""What sounds now, in every viewer: each one lights exactly the notes whose [start, end) holds the playback time (the
hits, [start, start + how long they stay lit)), never the next one, at many times and right on every boundary.

The parts are synthetic and cover the shapes that break a lookup: a long note followed by a short one (the reported
Slide case), back-to-back legato, chords with different lengths, a repeated pitch before its release, unsorted input,
very short notes, the longest note first and a note without duration."""
import numpy as np
import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from zapada.app.ui import theme
from zapada.app.viewers.drums.drum_kit import DECAY_SECONDS, kit_state
from zapada.app.viewers.drums.drum_viewer import DRUM_LANES, STRIKE_SECONDS
from zapada.app.viewers.note_index import HandNoteIndex, NoteIndex, sounding_mask
from zapada.app.viewers.notes_modes import SCROLL
from zapada.app.viewers.percussion.percussion_icons import DECAY_SECONDS as SET_DECAY_SECONDS
from zapada.app.viewers.percussion.percussion_icons import LONG_DECAY_LANES, LONG_DECAY_SECONDS, lane_levels
from zapada.app.viewers.percussion.percussion_viewer import (
    LANES_MODE,
    SET_MODE,
    OffscreenPercussion,
    build_percussion_hits,
)
from zapada.app.viewers.piano.falling_roll import OffscreenFallingRoll, build_note_quads
from zapada.app.viewers.roll_lane import (
    ALPHA_FUTURE,
    ALPHA_PAST,
    RollLane,
    build_roll_lane_notes,
    next_positions,
    time_alphas,
)
from zapada.app.viewers.sounding_notes import find_sounding_notes
from zapada.app.viewers.voice.voice_viewer import OffscreenVoice, build_voice_notes
from zapada.app.viewers.winds.fingering_diagrams import PanelContext
from zapada.app.viewers.winds.fingering_lines import (
    BANDONEON_VIEWER,
    PITCH_WRITTEN,
    SLIDE_VIEWER,
    VALVES_VIEWER,
    WOODWIND_VIEWER,
    build_bandoneon_line,
    build_brass_line,
    build_woodwind_line,
)
from zapada.app.viewers.winds.fingering_viewers import FingeringRow, build_fingering_roll_notes, panel_state
from zapada.instruments.catalog import load_catalog
from zapada.instruments.string_notes import build_fretted_notes, build_harmony
from zapada.instruments.tablature import instrument_neck
from zapada.score.score_timing import QuarterClock, ScoreTiming

CATALOG = load_catalog()
EPSILON = 1e-4

# (start, end, pitch) per note.
PARTS = {
    "long then short": [(10.0, 10.24, 64), (10.37, 10.53, 60), (10.64, 10.944, 63), (10.944, 11.072, 61),
                        (11.12, 11.536, 56), (11.584, 11.872, 57), (11.872, 12.608, 56), (12.64, 12.768, 57),
                        (12.768, 12.976, 69), (13.568, 13.792, 66)],
    "legato": [(1.0 + 0.25 * step, 1.25 + 0.25 * step, 55 + step) for step in range(12)],
    "chords": [(2.0, 4.0, 48), (2.0, 2.5, 64), (2.0, 3.0, 67), (2.5, 3.5, 65), (3.0, 3.01, 72), (3.5, 6.0, 60)],
    "repeated pitch": [(1.0, 2.0, 60), (1.5, 2.5, 60), (2.4, 2.45, 60), (3.0, 3.5, 62)],
    "unsorted": [(5.0, 5.5, 62), (1.0, 1.5, 60), (3.0, 3.25, 64), (2.0, 2.75, 67), (4.0, 4.02, 59)],
    "short notes": [(0.5 + 0.03 * step, 0.52 + 0.03 * step, 60 + step % 5) for step in range(20)],
    "longest first": [(0.0, 9.0, 43), (1.0, 1.1, 67), (2.0, 2.2, 69), (8.9, 9.3, 71)],
    "no duration": [(1.0, 1.5, 60), (2.0, 2.0, 62), (2.5, 3.0, 64)],
}


@pytest.fixture(scope="module", autouse=True)
def application():
    return QApplication.instance() or QApplication([])


def arrays(part):
    starts, ends, pitches = (np.array(column) for column in zip(*part, strict=True))
    return starts.astype(float), ends.astype(float), pitches.astype(int)


def probe_times(starts, ends) -> list[float]:
    """Every boundary, a hair before and after it, and a fine grid over the whole part."""
    edges = np.concatenate([starts, ends])
    grid = np.arange(edges.min() - 0.5, edges.max() + 0.5, 0.007)
    return sorted({*edges.tolist(), *(edges - EPSILON).tolist(), *(edges + EPSILON).tolist(), *grid.tolist()})


def sounding(starts, ends, seconds) -> np.ndarray:
    """The reference: the notes whose [start, end) holds `seconds`."""
    return np.array([start <= seconds < end for start, end in zip(starts, ends, strict=True)], dtype=bool)


def as_notes(starts, ends, pitches) -> list[dict]:
    return [{"start": float(start), "end": float(end), "pitch": int(pitch), "velocity": 90}
            for start, end, pitch in zip(starts, ends, pitches, strict=True)]


def note_set(starts, ends, pitches, mask) -> list[tuple[float, float, int]]:
    return sorted(zip(np.asarray(starts)[mask].tolist(), np.asarray(ends)[mask].tolist(),
                      np.asarray(pitches)[mask].tolist(), strict=True))


@pytest.mark.parametrize("name", PARTS)
def test_the_shared_rule_and_the_note_index_light_only_what_sounds(name):
    starts, ends, pitches = arrays(PARTS[name])
    index, hand_index = NoteIndex(as_notes(starts, ends, pitches)), HandNoteIndex(as_notes(starts, ends, pitches))
    for seconds in probe_times(starts, ends):
        expected = sounding(starts, ends, seconds)
        assert sounding_mask(starts, ends, seconds).tolist() == expected.tolist(), seconds
        assert index.sounding_pitches(seconds) == set(pitches[expected].tolist()), seconds
        assert hand_index.sounding_pitches(seconds) == set(pitches[expected].tolist()), seconds


@pytest.mark.parametrize("name", PARTS)
def test_the_roll_lights_and_glows_only_what_sounds_and_frames_only_what_comes(name):
    starts, ends, pitches = arrays(PARTS[name])
    lane = RollLane("test")
    lane.set_notes(build_roll_lane_notes(starts, ends, pitches, np.zeros(len(starts), dtype=int),
                                         (QColor(theme.ACCENT),)))
    notes = lane.notes
    for seconds in probe_times(starts, ends):
        expected = sounding(starts, ends, seconds)
        lit = lane.sounding_positions(seconds)
        assert note_set(notes.starts, notes.ends, notes.pitches, lit) == note_set(starts, ends, pitches, expected)
        alphas = time_alphas(notes.starts, notes.ends, seconds)
        is_lit = np.zeros(len(notes), dtype=bool)
        is_lit[lit] = True
        assert np.all(alphas[is_lit] == 1.0) and np.all(np.isin(alphas[~is_lit], (ALPHA_PAST, ALPHA_FUTURE)))
        coming = next_positions(notes.starts, notes.lines, seconds)
        assert np.all(notes.starts[coming] > seconds) and not set(coming.tolist()) & set(lit.tolist())


@pytest.mark.parametrize("name", PARTS)
def test_the_falling_notes_glow_only_while_they_sound(name):
    starts, ends, pitches = arrays(PARTS[name])
    falling = OffscreenFallingRoll()
    falling.place_offscreen(1200, 400, 1.0, 0.0)
    index = HandNoteIndex(as_notes(starts, ends, pitches))
    for seconds in probe_times(starts, ends):
        visible = index.take(index.visible_positions(seconds, seconds + 4.0))
        quads = build_note_quads(visible, falling._key_columns(), seconds, 400.0, 4.0, 0, False,
                                 falling._note_colors())
        glows = 0 if quads is None else len(quads.glow_rects)
        assert glows == int(sounding(starts, ends, seconds).sum()), seconds


@pytest.mark.parametrize("name", PARTS)
def test_the_staff_never_lights_a_note_before_it_starts(name):
    """The staff keeps a note its minimum figure and a short release on purpose, but never shows one ahead."""
    starts, ends, pitches = arrays(PARTS[name])
    index = HandNoteIndex(as_notes(starts, ends, pitches))
    for seconds in probe_times(starts, ends):
        shown = {pitch for pitch, _hand in find_sounding_notes(index, seconds, False, minimum_seconds=0.0)}
        started = set(pitches[starts <= seconds].tolist())
        assert shown <= started and set(pitches[sounding(starts, ends, seconds)].tolist()) <= shown, seconds


@pytest.mark.parametrize("name", PARTS)
def test_the_score_lights_only_what_sounds_while_playing_and_after_seeking_back(name):
    starts, ends, _pitches = arrays(PARTS[name])
    notes = [{"score_id": f"n{position}", "start": float(start), "end": float(end)}
             for position, (start, end) in enumerate(zip(starts, ends, strict=True))]
    timing = ScoreTiming([], QuarterClock([0, 4], [0.0, 2.0]), notes)
    times = probe_times(starts, ends)
    for seconds in [*times, *reversed(times[::7])]:
        expected = {f"n{position}" for position in np.flatnonzero(sounding(starts, ends, seconds))}
        assert timing.active_ids(seconds) == expected, seconds


def test_a_score_note_without_duration_from_the_time_map_never_stays_lit():
    timemap = [{"measureOn": "m1", "on": ["a"], "qstamp": 0}, {"off": ["a"], "on": ["grace", "b"], "qstamp": 2},
               {"off": ["grace"], "qstamp": 2}, {"off": ["b"], "qstamp": 4}]
    timing = ScoreTiming(timemap, QuarterClock([0, 4], [0.0, 2.0]))
    assert timing.active_ids(1.5) == {"b"}
    assert timing.active_ids(2.5) == frozenset()


@pytest.mark.parametrize("name", PARTS)
def test_the_strings_light_only_what_sounds(name):
    starts, ends, pitches = arrays(PARTS[name])
    harmony = build_harmony(starts, ends, pitches, 0)
    guitar = CATALOG.get("guitar")
    fretted = build_fretted_notes(starts, ends, pitches, guitar, 0, instrument_neck(guitar))
    for seconds in probe_times(starts, ends):
        assert sorted(harmony.sounding_pitches(seconds)) == sorted(pitches[sounding(starts, ends, seconds)].tolist())
        expected = np.flatnonzero(sounding(fretted.starts, fretted.ends, seconds))
        assert sorted(fretted.sounding(seconds).tolist()) == expected.tolist(), seconds


@pytest.mark.parametrize("name", PARTS)
def test_the_voice_lights_only_what_sounds(name):
    starts, ends, pitches = arrays(PARTS[name])
    scene = OffscreenVoice()
    scene.set_voice(build_voice_notes(starts, ends, pitches, CATALOG.get("tenor")), None)
    notes = scene.voice_notes
    for seconds in probe_times(starts, ends):
        expected = notes.pitches[sounding(notes.starts, notes.ends, seconds)]
        assert scene._sounding_pitches(seconds) == frozenset(expected.tolist()), seconds


@pytest.mark.parametrize("name", PARTS)
@pytest.mark.parametrize(("viewer", "instrument_id"), [(SLIDE_VIEWER, "trombone-tenor"),
                                                       (VALVES_VIEWER, "trumpet-bb"),
                                                       (WOODWIND_VIEWER, "alto-sax")])
def test_the_fingering_panel_and_its_roll_show_the_step_that_sounds(name, viewer, instrument_id):
    """The panel, the chips and the roll of a wind read the same line: the step lit is the one whose [start, end)
    holds the time, and the roll lights that same block."""
    starts, ends, pitches = arrays(PARTS[name])
    instrument = CATALOG.get(instrument_id)
    build = build_woodwind_line if viewer == WOODWIND_VIEWER else build_brass_line
    line = build(starts, ends, pitches, instrument)
    context = PanelContext(viewer, instrument, PITCH_WRITTEN, "C", theme.ACCENT.rgba())
    lane = RollLane(viewer)
    lane.set_notes(build_fingering_roll_notes(viewer, (FingeringRow("", line, context),)))
    for seconds in probe_times(starts, ends):
        expected = np.flatnonzero(sounding(line.starts, line.ends, seconds))
        assert len(expected) <= 1
        position = line.sounding_index(seconds)
        assert ([position] if position >= 0 else []) == expected.tolist(), seconds
        step, is_coming = panel_state(viewer, line, seconds)
        if len(expected):
            assert step is line.steps[expected[0]] and not is_coming, seconds
        elif step is not None:
            upcoming = line.next_index(seconds)
            assert is_coming and step is line.steps[upcoming] and line.starts[upcoming] > seconds, seconds
        lit = lane.sounding_positions(seconds)
        assert lane.notes.starts[lit].tolist() == line.starts[expected].tolist(), seconds


@pytest.mark.parametrize("name", PARTS)
def test_the_bandoneon_lights_every_button_that_sounds(name):
    starts, ends, pitches = arrays(PARTS[name])
    line = build_bandoneon_line(starts, ends, pitches, CATALOG.get("bandoneon"))
    for seconds in probe_times(starts, ends):
        expected = np.flatnonzero(sounding(line.note_starts, line.note_ends, seconds))
        lit = [int(np.searchsorted(line.note_steps, step, side="left")) + note
               for step, note in line.sounding_notes(seconds)]
        assert sorted(lit) == expected.tolist(), seconds
        if len(expected):
            assert panel_state(BANDONEON_VIEWER, line, seconds)[1] is False


# Percussion: claves, cowbell and hand drums together, a shaker roll after them and the snare a beat later.
HITS = [(20.0, 110, 100), (20.3, 110, 60), (20.76, 109, 97), (20.76, 110, 99), (20.76, 111, 102), (20.91, 109, 40),
        (20.96, 110, 55), (21.02, 108, 1), (21.06, 108, 58), (21.11, 108, 20), (21.2, 110, 90), (21.68, 38, 87),
        (21.82, 109, 98), (22.3, 111, 90)]


def percussion_scene(mode: str) -> OffscreenPercussion:
    scene = OffscreenPercussion()
    scene.set_hits(build_percussion_hits(np.array([hit[0] for hit in HITS]), np.array([hit[1] for hit in HITS]),
                                         np.array([hit[2] for hit in HITS]), mode=mode))
    return scene


def hit_times(starts, decays) -> list[float]:
    """As `probe_times`, without the exact end of each light: a fading light and the reference only differ there by a
    rounding error (the light is 0 anyway)."""
    lit_ends = starts + decays
    return [seconds for seconds in probe_times(starts, lit_ends) if not np.isclose(lit_ends, seconds, rtol=0,
                                                                                   atol=1e-9).any()]


def lit_names(levels: dict[str, float]) -> set[str]:
    """The lights that show: a fading light reaches 0 at the end of its decay up to a rounding error."""
    return {name for name, level in levels.items() if level > 1e-9}


def test_the_percussion_lanes_light_a_hit_only_from_its_start_and_ring_only_what_comes():
    scene = percussion_scene(LANES_MODE)
    hits = scene.hits
    for seconds in hit_times(hits.starts, STRIKE_SECONDS):
        expected = np.flatnonzero(sounding(hits.starts, hits.starts + STRIKE_SECONDS, seconds))
        assert scene.struck_positions(seconds).tolist() == expected.tolist(), seconds
        assert scene.struck_lanes(seconds) == {hits.lane_ids[int(lane)] for lane in hits.lanes[expected]}
        coming = scene.next_hits(seconds)
        assert np.all(hits.starts[coming] > seconds) and not set(coming.tolist()) & set(expected.tolist())


def test_the_percussion_set_lights_each_instrument_only_after_its_hit():
    scene = percussion_scene(SET_MODE)
    hits = scene.hits
    lanes = [hits.lane_ids[int(lane)] for lane in hits.lanes]
    decays = np.array([LONG_DECAY_SECONDS if lane in LONG_DECAY_LANES else SET_DECAY_SECONDS for lane in lanes])
    for seconds in hit_times(hits.starts, decays):
        expected = {lanes[position] for position in np.flatnonzero(sounding(hits.starts, hits.starts + decays,
                                                                            seconds))}
        assert lit_names(scene.lane_levels_at(seconds)) == expected, seconds
        assert lit_names(lane_levels(hits.starts, hits.velocities, hits.lanes, hits.lane_ids, seconds)) == expected


def test_the_drum_kit_lights_each_piece_only_after_its_hit():
    starts = np.array([1.0, 1.0, 1.5, 1.6, 2.0])
    lanes = np.array([DRUM_LANES.index(lane) for lane in ("kick", "hihat", "snare", "hihat", "crash")])
    names = [DRUM_LANES[int(lane)] for lane in lanes]
    decays = np.array([DECAY_SECONDS[name] for name in names])
    for seconds in hit_times(starts, decays):
        state = kit_state(starts, np.full(5, 100), lanes, np.zeros(5, dtype=int), np.zeros(5, dtype=bool), seconds,
                          DRUM_LANES)
        expected = {names[position] for position in np.flatnonzero(sounding(starts, starts + decays, seconds))}
        assert lit_names(state.levels) == expected, seconds


def test_a_long_note_followed_by_a_short_one_glows_and_the_short_one_only_carries_its_frame():
    """The reported case, drawn: inside a long note the slide roll lights that note (its glow around it) and the short
    note after it keeps its own color inside a thin frame, darker than the one that sounds."""
    from zapada.app.viewers.viewer_engine import QuadFrame, render_frame
    from zapada.app.viewers.winds.fingering_viewers import OffscreenFingering

    starts, ends, pitches = arrays(PARTS["long then short"])
    instrument = CATALOG.get("trombone-tenor")
    scene = OffscreenFingering(SLIDE_VIEWER)
    scene.set_line(build_brass_line(starts, ends, pitches, instrument),
                   PanelContext(SLIDE_VIEWER, instrument, PITCH_WRITTEN, "C", theme.ACCENT.rgba()))
    scene.set_notes_mode(SCROLL)
    scene.set_roll_help(False)
    now = 12.3  # inside the long Ab3 (11.872 to 12.608), before the short A3 (12.64 to 12.768)
    image = render_frame(QuadFrame(scene), 1366, 560, now)
    rect = scene.lane_rect()
    _plot, _row, _start, _scale, positions, rects = scene.roll_lane._scroll_geometry(rect, now, scene.window_seconds)
    starts_shown = scene.roll_lane.notes.starts[positions]
    long_rect = rects[np.flatnonzero(np.isclose(starts_shown, 11.872))[0]]
    short_rect = rects[np.flatnonzero(np.isclose(starts_shown, 12.64))[0]]

    def pixel(x, y):
        return image.pixelColor(round(x), round(y))

    glow = QColor(theme.NOTE_GLOW)
    above_long = pixel(long_rect[0] + long_rect[2] / 2, long_rect[1] - 1.0)
    above_short = pixel(short_rect[0] + short_rect[2] / 2, short_rect[1] - 1.0)
    assert above_long.lightness() >= glow.lightness() - 10
    assert above_short.lightness() < glow.lightness() - 60
    inside_long = pixel(long_rect[0] + 20, long_rect[1] + long_rect[3] / 2 + 3)
    inside_short = pixel(short_rect[0] + short_rect[2] - 3, short_rect[1] + short_rect[3] - 2)
    assert inside_long.lightness() > inside_short.lightness()
