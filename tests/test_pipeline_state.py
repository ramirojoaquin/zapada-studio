"""State of each pipeline step read from disk, what is left to run and the copy before redoing."""
import io
import json
import nturl2path
import os
from dataclasses import replace
from datetime import datetime
from pathlib import PureWindowsPath

import pytest
from mix_work import finish_separation, make_mix_work, write_tone

from zapada import formats
from zapada.audio.analyze_tracks import analyze_tracks, prune_track_spectrograms
from zapada.audio.track_spectrogram import track_spectrogram_dir
from zapada.chords.document import ChordsDocument, ChordSegment, write_chords_file
from zapada.progress import ProgressReporter
from zapada.separation.stems import StemEntry, read_manifest, write_manifest
from zapada.works import pipeline
from zapada.works.pipeline import StageStatus
from zapada.works.work import WorkPaths


def write_file(path, text="x", mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def imported_work(root) -> WorkPaths:
    paths = WorkPaths(root)
    write_file(paths.work_file, json.dumps({"title": "Work", "source_url": "https://example.com/v"}), 1000)
    write_file(paths.video_dir / "original.mkv", "video", 1000)
    write_file(paths.audio_file, "wav", 1000)
    return paths


def test_states_done_missing_outdated_and_not_applicable(tmp_path):
    paths = imported_work(tmp_path)
    write_file(paths.notes_file("piano-stem"), "{}", 2000)
    write_file(paths.midi_file("piano-stem"), "MThd", 2000)
    write_file(paths.analysis_dir / "cqt.json", "{}", 500)
    write_file(paths.beats_file, "{}", 2000)
    states = pipeline.derive_stage_states(paths)
    assert states["fetch"].status == StageStatus.DONE
    assert states["beats"].status == StageStatus.DONE
    assert states["beats"].produced_at == datetime.fromtimestamp(2000)
    assert states["analyze"].status == StageStatus.OUTDATED
    assert states["analyze"].newer_input == paths.audio_file
    assert states["score"].status == StageStatus.MISSING
    assert states["score"].note_source == "piano-stem"


def test_an_empty_work_only_has_fetch_to_do(tmp_path):
    states = pipeline.derive_stage_states(WorkPaths(tmp_path))
    assert all(state.status == StageStatus.MISSING for state in states.values())
    plan = pipeline.plan_remaining(states, set())
    assert plan.steps == []
    assert plan.blocked["separate-stems"] == ["fetch"]


def test_the_remaining_steps_respect_their_dependencies(tmp_path):
    paths = imported_work(tmp_path)
    states = pipeline.derive_stage_states(paths)
    plan = pipeline.plan_remaining(states, set())
    # The spectrograms of the separated tracks come after the separation steps; the score is made on demand.
    assert plan.steps == ["separate-stems", "analyze", "beats", "curate-stems", "separate-vocals", "lyrics",
                          "separate-drums", "separate-others", "analyze-tracks", "transcribe-tracks", "chords",
                          "structure"]
    queued = pipeline.plan_remaining(states, {"separate-stems"})
    assert queued.steps[:3] == ["analyze", "beats", "curate-stems"]


def test_chords_and_sections_join_the_remaining_steps_once(tmp_path):
    paths = imported_work(tmp_path)
    paths.chords_file.parent.mkdir(parents=True, exist_ok=True)
    write_file(paths.chords_file, "{}", 3000)
    plan = pipeline.plan_remaining(pipeline.derive_stage_states(paths), set())
    assert "chords" not in plan.steps and "structure" in plan.steps


def test_what_a_step_needs_is_listed_as_missing(tmp_path):
    paths = imported_work(tmp_path)
    states = pipeline.derive_stage_states(paths)
    assert pipeline.missing_requirements("score", states, set()) == ["transcribe-tracks"]
    assert pipeline.missing_requirements("score", states, {"transcribe-tracks"}) == []


def test_redo_says_what_is_backed_up_and_what_is_not(tmp_path):
    paths = imported_work(tmp_path)
    impact = pipeline.redo_impact(paths, "fetch")
    assert impact.backed_up == (paths.work_file,)
    assert set(impact.replaced_without_backup) == {paths.video_dir / "original.mkv", paths.audio_file}
    write_file(paths.notes_file("piano-stem"), "{}")
    assert pipeline.redo_impact(paths, "transcribe-piano-stem").backed_up == (paths.notes_file("piano-stem"),)


def test_the_backup_keeps_the_relative_paths(tmp_path):
    paths = imported_work(tmp_path)
    write_file(paths.notes_file("piano-stem"), "old notes")
    write_file(paths.midi_file("piano-stem"), "MThd stale")
    destination = pipeline.backup_outputs(paths, "transcribe-piano-stem", datetime(2026, 11, 27, 14, 32, 5))
    assert destination == paths.transcription_dir / "backups" / "20261127-143205-transcribe-piano-stem"
    duplicate = destination / paths.notes_file("piano-stem").relative_to(paths.root)
    assert duplicate.read_text() == "old notes"
    assert (destination / paths.midi_file("piano-stem").relative_to(paths.root)).read_text() == "MThd stale"
    assert pipeline.backup_outputs(paths, "score") is None


def test_arguments_of_each_step(tmp_path):
    paths = imported_work(tmp_path)
    document = pipeline.read_work_document(paths)
    assert pipeline.stage_arguments("analyze", paths, document, False) == ["analyze", str(paths.root)]
    redo = pipeline.stage_arguments("fetch", paths, document, True)
    assert redo == ["fetch", "https://example.com/v", str(paths.root), "--title", "Work", "--force"]
    local = {"title": "L", "source_url": (tmp_path / "my video.mp4").as_uri()}
    assert pipeline.stage_arguments("fetch", paths, local, False)[1] == str(tmp_path / "my video.mp4")


def test_the_score_step_carries_the_draft_texts_it_is_given(tmp_path):
    paths = imported_work(tmp_path)
    document = pipeline.read_work_document(paths)
    labels = pipeline.ScoreDraftLabels("Automatic draft", "{part}, right hand", "{part}, left hand")
    assert pipeline.stage_arguments("score", paths, document, False, labels) == [
        "score", str(paths.root), "--composer", "Automatic draft", "--right-hand", "{part}, right hand",
        "--left-hand", "{part}, left hand"]
    assert pipeline.stage_arguments("score", paths, document, False) == ["score", str(paths.root)]


def test_during_the_video_phase_the_audio_enables_the_steps_that_only_use_it(tmp_path):
    paths = WorkPaths(tmp_path)
    write_file(paths.audio_file, "wav", 1000)
    states = pipeline.derive_stage_states(paths)
    assert states["fetch"].status != StageStatus.DONE
    assert pipeline.fetch_audio_is_ready(states)
    assert pipeline.missing_requirements("separate-stems", states, set()) == []
    assert pipeline.missing_requirements("analyze", states, set()) == []
    assert pipeline.missing_requirements("import-score", states, set()) == ["fetch"]
    plan = pipeline.plan_remaining(states, set())
    assert plan.steps[:2] == ["separate-stems", "analyze"]


def test_without_audio_there_is_no_milestone_and_everything_waits_for_fetch(tmp_path):
    states = pipeline.derive_stage_states(WorkPaths(tmp_path))
    assert not pipeline.fetch_audio_is_ready(states)
    assert pipeline.missing_requirements("analyze", states, set()) == ["fetch"]


def work_with_lyrics(root, language: str, origin: str) -> WorkPaths:
    """Work with the main voice and a lyric made in `language` (set or detected), newer than the voice."""
    paths = imported_work(root)
    write_file(paths.stem_file("lead_vocals"), "voice", 1500)
    write_file(paths.lyrics_file, json.dumps({"language": language, "language_source": origin,
                                            "language_confidence": 0.8 if origin == "detected" else None}), 2000)
    return paths


def test_changing_the_lyrics_language_outdates_the_lyrics(tmp_path):
    paths = work_with_lyrics(tmp_path, "es", "detected")
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE
    pipeline.record_lyrics_language(paths, "en")
    assert json.loads(paths.work_file.read_text())["lyrics_language"] == "en"
    state = pipeline.derive_stage_state(paths, "lyrics")
    assert state.status == StageStatus.OUTDATED
    assert state.outdated_reason == pipeline.OUTDATED_LYRICS_LANGUAGE
    assert state.newer_input == paths.work_file
    # The same language that was detected does not force redoing; the rest of work.json stays the same.
    pipeline.record_lyrics_language(paths, "es")
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE
    assert json.loads(paths.work_file.read_text())["title"] == "Work"
    pipeline.record_lyrics_language(paths, None)
    assert "lyrics_language" not in json.loads(paths.work_file.read_text())
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE


def test_asking_detection_for_fixed_lyrics_outdates_them(tmp_path):
    paths = work_with_lyrics(tmp_path, "hr", "fixed")
    pipeline.record_lyrics_language(paths, "hr")
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE
    pipeline.record_lyrics_language(paths, None)
    assert pipeline.derive_stage_state(paths, "lyrics").outdated_reason == pipeline.OUTDATED_LYRICS_LANGUAGE


def test_an_invalid_language_in_work_json_does_not_break_the_state(tmp_path, caplog):
    paths = work_with_lyrics(tmp_path, "es", "detected")
    document = json.loads(paths.work_file.read_text())
    write_file(paths.work_file, json.dumps({**document, "lyrics_language": 3}), 1000)
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE
    assert "Invalid lyrics language" in caplog.text


def test_the_local_source_of_a_work_is_its_file_on_this_system(tmp_path):
    source = tmp_path / "my songs" / "a%b ñ.mp3"
    assert pipeline.local_source({"source_url": source.as_uri()}) == source
    assert pipeline.local_source({"source_url": "https://example.com/watch?v=1"}) is None


@pytest.mark.parametrize(("uri", "expected"), [
    ("file:///C:/Users/ana/my%20song.mp3", "C:\\Users\\ana\\my song.mp3"),
    ("file://server/share/song.mp3", "\\\\server\\share\\song.mp3"),
])
def test_a_windows_file_uri_keeps_its_drive_or_share(monkeypatch, uri, expected):
    monkeypatch.setattr(pipeline, "url2pathname", nturl2path.url2pathname)
    monkeypatch.setattr(pipeline, "Path", PureWindowsPath)
    path = pipeline.local_source({"source_url": uri})
    assert path == PureWindowsPath(expected) and path.is_absolute()


def test_chords_wait_for_the_curation_and_the_notes_of_the_parts_and_follow_what_they_read(tmp_path):
    """The chords need the curation that says which tracks stayed and wait for the notes of the parts without needing
    them; when separate-others later saves the heads of "other" (curation.json), the notes of the parts change or the
    beats arrive, they are outdated and run again."""
    assert pipeline.prerequisite_stages("chords") == {"fetch", "separate-stems", "curate-stems"}
    assert "transcribe-tracks" in pipeline.STAGES_BY_ID["chords"].runs_after
    assert "chords" not in pipeline.dependent_stages("transcribe-tracks")
    assert pipeline.FOLLOW_UP_TRIGGERS["chords"] == ("separate-others", "transcribe-tracks", "beats")
    paths = imported_work(tmp_path)
    plan = pipeline.plan_remaining(pipeline.derive_stage_states(paths), set())
    assert plan.steps.index("chords") > plan.steps.index("transcribe-tracks") > plan.steps.index("curate-stems")
    assert "separate-others" not in pipeline.missing_requirements("chords", pipeline.derive_stage_states(paths), set())
    write_file(paths.chords_file, "{}", 3000)
    write_file(paths.stem_file("piano"), "x", 4000)
    write_file(paths.stem_file("drums"), "x", 5000)
    state = pipeline.derive_stage_states(paths)["chords"]
    assert state.status == StageStatus.OUTDATED and state.newer_input == paths.stem_file("piano")
    assert pipeline.needs_follow_up(paths, "chords")
    write_file(paths.stem_file("piano"), "x", 1000)
    assert pipeline.derive_stage_states(paths)["chords"].status == StageStatus.DONE
    assert not pipeline.needs_follow_up(paths, "chords")
    write_file(paths.curation_file, "{}", 6000)
    assert pipeline.derive_stage_states(paths)["chords"].newer_input == paths.curation_file
    write_file(paths.curation_file, "{}", 1000)
    write_file(paths.beats_file, "{}", 7000)
    assert pipeline.derive_stage_states(paths)["chords"].newer_input == paths.beats_file


def test_chords_read_from_the_audio_alone_are_outdated_once_a_part_has_notes(tmp_path):
    paths = make_mix_work(tmp_path / "band", seconds=1.0)
    document = ChordsDocument("C major", 440.0, [ChordSegment(0.0, 1.0, "C", 0, None, "")], is_audio_only=True)
    write_chords_file(paths.chords_file, document)
    assert pipeline.derive_stage_state(paths, "chords").status == StageStatus.DONE
    notes_file = paths.notes_file("track-guitar")
    notes_file.parent.mkdir(parents=True, exist_ok=True)
    notes_file.write_text("{}", encoding="utf-8")
    produced = paths.chords_file.stat().st_mtime
    os.utime(notes_file, (produced - 60, produced - 60))
    state = pipeline.derive_stage_state(paths, "chords")
    assert state.status == StageStatus.OUTDATED and state.newer_input == notes_file
    assert state.outdated_reason == pipeline.OUTDATED_CHORDS_AUDIO_ONLY
    assert pipeline.needs_follow_up(paths, "chords")
    write_chords_file(paths.chords_file, replace(document, is_audio_only=False))
    os.utime(notes_file, (produced - 60, produced - 60))
    assert pipeline.derive_stage_state(paths, "chords").status == StageStatus.DONE


def test_the_spectrograms_of_the_tracks_are_a_step_after_the_separation(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0)
    finish_separation(paths)
    assert pipeline.derive_stage_state(paths, "analyze-tracks").status == StageStatus.MISSING
    assert "analyze-tracks" in pipeline.SEPARATION_STEPS
    assert "analyze-tracks" in pipeline.steps_after_separation(paths, wants_lyrics=False)
    assert "analyze-tracks" not in pipeline.ON_DEMAND_STAGES

    analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=1)
    assert pipeline.derive_stage_state(paths, "analyze-tracks").status == StageStatus.DONE

    audio = paths.stems_dir / "bass.wav"
    write_tone(audio, 55.0, 2.0)
    later = audio.stat().st_mtime_ns + 1_000_000_000
    os.utime(audio, ns=(later, later))
    assert pipeline.derive_stage_state(paths, "analyze-tracks").status == StageStatus.OUTDATED


def test_a_recuration_that_adds_a_track_leaves_the_step_missing_until_it_runs(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0, tones={"vocals": 220.0, "bass": 110.0})
    finish_separation(paths)
    analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=1)
    write_tone(paths.stems_dir / "piano.wav", 440.0, 1.0)
    manifest = read_manifest(paths.stems_manifest_file)
    write_manifest(paths.stems_manifest_file, replace(
        manifest, stems=[*manifest.stems, StemEntry("piano", "piano.wav", "test", -20.0)]))
    state = pipeline.derive_stage_state(paths, "analyze-tracks")
    assert state.status != StageStatus.DONE
    analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=1)
    assert pipeline.derive_stage_state(paths, "analyze-tracks").status == StageStatus.DONE
    assert track_spectrogram_dir(paths, "piano").is_dir()


def test_redoing_the_spectrograms_backs_nothing_up_and_a_discarded_track_loses_its_folder(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0)
    analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=1)
    assert pipeline.redo_impact(paths, "analyze-tracks") == pipeline.RedoImpact((), ())
    prune_track_spectrograms(paths, ["vocals", "bass"])
    assert not track_spectrogram_dir(paths, "guitar").exists()


def test_the_track_spectrograms_wait_for_the_curation_and_follow_the_separation():
    analysis = pipeline.STAGES_BY_ID["analyze-tracks"]
    assert analysis.requires == ("curate-stems",)
    order = [stage.id for stage in pipeline.STAGES]
    assert order.index("analyze-tracks") > max(order.index(stage) for stage in pipeline.SEPARATION_STAGES)
    assert order.index("analyze-tracks") < order.index("transcribe-tracks")
    # The spectrogram of the full mix stays early: it only needs the audio of the fetch.
    assert pipeline.STAGES_BY_ID["analyze"].requires == ("fetch",)
    assert order.index("analyze") < order.index("curate-stems")
    # Every step that adds or rewrites tracks asks for the spectrograms again.
    assert set(pipeline.SEPARATION_STAGES) <= set(pipeline.TRACK_SPECTROGRAM_TRIGGERS)
    assert "transcribe-tracks" in pipeline.TRACK_SPECTROGRAM_TRIGGERS


def test_no_track_spectrogram_is_planned_before_the_curation(tmp_path):
    states = pipeline.derive_stage_states(imported_work(tmp_path))
    plan = pipeline.plan_remaining(states, set())
    assert plan.steps.index("analyze-tracks") > plan.steps.index("curate-stems")
    assert pipeline.missing_requirements("analyze-tracks", states, set()) == ["curate-stems"]


def test_the_score_is_made_on_demand(tmp_path):
    paths = imported_work(tmp_path)
    score = pipeline.STAGES_BY_ID["score"]
    assert score.is_on_demand and not score.is_in_remaining
    states = pipeline.derive_stage_states(paths)
    assert "score" not in pipeline.plan_remaining(states, set()).steps
    assert "score" not in pipeline.steps_after_separation(paths, wants_lyrics=True)
    # Asked for, it still runs: its arguments are the ones of any step.
    assert pipeline.stage_arguments("score", paths, pipeline.read_work_document(paths), False) == [
        "score", str(paths.root)]


def test_redoing_complete_track_spectrograms_forces_every_track(tmp_path):
    paths = make_mix_work(tmp_path / "work", seconds=1.0)
    finish_separation(paths)
    document = pipeline.read_work_document(paths)
    assert pipeline.stage_arguments("analyze-tracks", paths, document, True) == ["analyze-tracks", str(paths.root)]
    analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=1)
    assert pipeline.stage_arguments("analyze-tracks", paths, document, True) == [
        "analyze-tracks", str(paths.root), "--force"]
    assert pipeline.stage_arguments("analyze-tracks", paths, document, False) == ["analyze-tracks", str(paths.root)]


def test_the_sections_follow_the_lyrics_unless_corrected_by_hand(tmp_path):
    """The sections read the words of the lyrics to name the parts: the lyrics, which arrive after the chords, make
    them run again, but sections the person corrected are never replaced by themselves."""
    assert pipeline.FOLLOW_UP_TRIGGERS["structure"] == ("lyrics", "chords")
    paths = imported_work(tmp_path)
    write_file(paths.chords_file, "{}", 2000)
    structure = {"version": formats.STRUCTURE_VERSION, "sections": []}
    write_file(paths.structure_file, json.dumps(structure), 3000)
    assert not pipeline.needs_follow_up(paths, "structure")
    write_file(paths.lyrics_file, "{}", 4000)
    assert pipeline.needs_follow_up(paths, "structure")
    write_file(paths.structure_file, json.dumps({**structure, "is_edited": True}), 3000)
    assert not pipeline.needs_follow_up(paths, "structure")


def test_the_track_spectrograms_wait_for_the_last_fine_separation_and_cover_every_final_track(tmp_path):
    """The graph on a work with fine separations: the spectrograms are not done while a separation that adds tracks is
    pending, each follow-up computes only the new tracks, and in the end every track the mixer shows has its own."""
    from curated_work import write_curation, write_stem_curation
    from test_mix_integration_e2e import TONES

    from zapada.audio.analyze_tracks import pending_tracks
    from zapada.audio.track_spectrogram import TrackSpectrogramStatus, spectrogram_tracks, track_spectrogram_status

    paths = make_mix_work(tmp_path / "band", seconds=1.0, tones=TONES)
    write_curation(paths, 1.0)
    write_stem_curation(paths, dict.fromkeys(TONES, -12.0))
    pending = pipeline.pending_separation_stages(paths)
    assert {"separate-vocals", "separate-drums"} <= pending

    analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=1)
    # Every track that exists has its spectrogram, yet the step is not done: the fine separations will add more.
    assert not pending_tracks(paths)
    assert not pipeline.needs_follow_up(paths, "analyze-tracks")
    assert pipeline.derive_stage_state(paths, "analyze-tracks").status == StageStatus.MISSING

    manifest = read_manifest(paths.stems_manifest_file)
    manifest.split_sources.extend(["vocals", "drums"])
    write_manifest(paths.stems_manifest_file, manifest)
    assert not pipeline.pending_separation_stages(paths) & {"separate-vocals", "separate-drums"}

    analyze_tracks(paths, ProgressReporter(io.StringIO()), workers=1)
    remaining = pipeline.pending_separation_stages(paths)
    state = pipeline.derive_stage_state(paths, "analyze-tracks").status
    assert (state == StageStatus.DONE) == (not remaining)
    nodes = spectrogram_tracks(paths)
    assert nodes
    assert all(track_spectrogram_status(paths, node.id) == TrackSpectrogramStatus.READY for node in nodes)
