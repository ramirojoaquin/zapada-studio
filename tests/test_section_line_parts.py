"""The lines of a section in the rest of the work: Part menu, lanes, mixer tree and mix
sources."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile
from curated_work import write_stem_curation
from test_section_split import tone

from zapada.audio.mix_proxy import mix_source_paths
from zapada.audio.part_audio import list_note_parts
from zapada.audio.track_tree import build_track_tree, find_node, selectable_parts
from zapada.separation.curated_tracks import record_curation_decision
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.transcription.section_split import line_files, section_lines_of, split_section
from zapada.transcription.track_notes import read_tracks_manifest, record_track, track_notes_file, write_track_notes
from zapada.works.multitrack import build_lanes
from zapada.works.parts import REASON_LINE, available_parts
from zapada.works.work import WorkPaths

SAMPLE_RATE = 22050
SECTION = "backing_vocals"
STEMS = ("vocals", "lead_vocals", "backing_vocals", "bass")


def make_choir(tmp_path) -> WorkPaths:
    """A separated work with 2-voice choirs already transcribed and split into lines by the user."""
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    paths.stems_dir.mkdir(parents=True)
    entries = []
    for name in STEMS:
        audio = tone(72, 4.0) + tone(64, 4.0)
        soundfile.write(paths.stems_dir / f"{name}.flac", np.stack([audio, audio], axis=1), SAMPLE_RATE)
        entries.append(StemEntry(name, f"{name}.flac", "test", -20.0))
    write_manifest(paths.stems_manifest_file, StemsManifest(sample_rate=SAMPLE_RATE, stems=entries))
    notes = [{"pitch": pitch, "start": step * 0.5, "end": step * 0.5 + 0.45, "velocity": 90}
             for step in range(8) for pitch in (72, 64)]
    write_track_notes(track_notes_file(paths, SECTION), "track-backing_vocals", notes, None)
    record_track(paths, SECTION, {"source": "track-backing_vocals", "instrument": "choir", "engine": "basic-pitch",
                                  "origin": {"kind": "stem", "files": ["Transcription/stems/backing_vocals.flac"]}})
    assert split_section(paths, SECTION) == 2
    write_stem_curation(paths, {name: -6.0 for name in STEMS})
    record_curation_decision(paths.curation_file, SECTION, "split")
    return paths


def test_lines_follow_their_section_in_the_part_menu_and_are_not_transcribed_alone(tmp_path):
    paths = make_choir(tmp_path)
    parts = available_parts(paths.root)
    tracks = [part.track for part in parts]
    at = tracks.index(SECTION)
    assert tracks[at + 1:at + 3] == ["backing_vocals~1", "backing_vocals~2"]
    first = parts[at + 1]
    assert (first.section, first.line, first.instrument, first.has_notes) == (SECTION, 1, "choir", True)
    assert not first.can_transcribe and first.reason == REASON_LINE


def test_lines_are_not_lanes_but_have_their_midi_render(tmp_path):
    paths = make_choir(tmp_path)
    assert all("~" not in lane.track for lane in build_lanes(paths.root))
    note_parts = {part.track: part for part in list_note_parts(paths.root)}
    assert note_parts["backing_vocals~2"].reference_audio.name == "line-2.flac"


def test_the_mixer_tree_shows_lines_under_their_section_and_lets_you_pick_them(tmp_path):
    paths = make_choir(tmp_path)
    lines, _dirty = section_lines_of(read_tracks_manifest(paths), {SECTION})
    manifest = StemsManifest(sample_rate=SAMPLE_RATE, stems=[StemEntry(name, f"{name}.flac", "t", -20.0)
                                                             for name in STEMS])
    tree = build_track_tree(manifest, frozenset(lines), None, lines)
    section = find_node(tree, SECTION)
    assert [(child.id, child.line, child.parent) for child in section.children] == [
        ("backing_vocals~1", 1, SECTION), ("backing_vocals~2", 2, SECTION)]
    assert find_node(tree, "backing_vocals~2").ancestors == (SECTION, "vocals")
    parts = selectable_parts(tree)
    assert parts.index("backing_vocals~1") == parts.index(SECTION) + 1


def test_mix_sources_include_the_audio_of_each_line_of_a_present_section(tmp_path):
    paths = make_choir(tmp_path)
    manifest = StemsManifest(sample_rate=SAMPLE_RATE, stems=[StemEntry(name, f"{name}.flac", "t", -20.0)
                                                             for name in STEMS])
    files = line_files(read_tracks_manifest(paths), {SECTION})
    sources = mix_source_paths(paths, manifest, None, files)
    assert Path(sources["backing_vocals~1"]).as_posix().endswith("stems/lines/backing_vocals/line-1.flac")
    without_section = StemsManifest(sample_rate=SAMPLE_RATE, stems=[StemEntry("bass", "bass.flac", "t", -20.0)])
    assert "backing_vocals~1" not in mix_source_paths(paths, without_section, None, files)


def test_a_section_the_user_did_not_split_stays_one_part_and_joining_hides_its_lines_again(tmp_path):
    paths = make_choir(tmp_path)
    record_curation_decision(paths.curation_file, SECTION, "join")
    tracks = [part.track for part in available_parts(paths.root)]
    assert SECTION in tracks and not any("~" in track for track in tracks)
    record_curation_decision(paths.curation_file, SECTION, "split")
    assert "backing_vocals~2" in [part.track for part in available_parts(paths.root)]
