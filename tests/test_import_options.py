"""Options of the new work dialog in the pipeline: video or audio only and optional lyrics (work.json
`is_video_wanted` and `is_lyrics_wanted`), what is queued and the audio-only fetch on a local video."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from zapada.works import fetch, pipeline
from zapada.works.media import MediaKind
from zapada.works.work import WorkPaths

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def make_paths(root: Path, document: dict | None = None) -> WorkPaths:
    paths = WorkPaths(root)
    paths.transcription_dir.mkdir(parents=True)
    paths.work_file.write_text(json.dumps({"version": 1, "title": "Work", "kind": "audio", **(document or {})}),
                               encoding="utf-8")
    return paths


def test_the_flags_default_to_wanted_when_absent():
    assert pipeline.is_video_wanted({}) and pipeline.is_lyrics_wanted({})
    assert not pipeline.is_video_wanted({"is_video_wanted": False})
    assert not pipeline.is_lyrics_wanted({"is_lyrics_wanted": False})
    assert pipeline.is_lyrics_wanted({"is_lyrics_wanted": True})


def test_separation_steps_drop_only_the_lyrics_when_declined():
    assert pipeline.separation_steps() == list(pipeline.SEPARATION_STEPS)
    declined = pipeline.separation_steps(wants_lyrics=False)
    assert "lyrics" not in declined
    assert declined == [stage for stage in pipeline.SEPARATION_STEPS if stage != "lyrics"]


def test_steps_after_separation_skip_the_lyrics_when_declined(tmp_path):
    paths = make_paths(tmp_path / "work")
    assert "lyrics" in pipeline.steps_after_separation(paths)
    declined = pipeline.steps_after_separation(paths, wants_lyrics=False)
    assert "lyrics" not in declined and "separate-vocals" in declined


@pytest.mark.parametrize(("document", "wants_lyrics"), [({}, True), ({"is_lyrics_wanted": False}, False),
                                                    ({"is_others_separation_wanted": False}, True)],
                         ids=["everything", "without-lyrics", "other-on-demand"])
def test_the_import_always_ends_with_the_chords_and_the_sections(tmp_path, document, wants_lyrics):
    paths = make_paths(tmp_path / "work", document)
    assert pipeline.steps_after_separation(paths, wants_lyrics)[-2:] == ["chords", "structure"]
    announced = pipeline.separation_steps(wants_lyrics, pipeline.is_others_separation_wanted(document))
    assert announced[-2:] == ["chords", "structure"]


def test_run_what_is_missing_skips_a_declined_lyrics_but_keeps_it_available(tmp_path):
    declined = make_paths(tmp_path / "declined", {"is_lyrics_wanted": False})
    assert pipeline.derive_stage_state(declined, "lyrics", MediaKind.AUDIO).is_declined
    states = pipeline.derive_stage_states(declined, MediaKind.AUDIO)
    assert "lyrics" not in pipeline.plan_remaining(states, {"fetch", "separate-stems", "separate-vocals"}).steps
    wanted = make_paths(tmp_path / "wanted")
    assert not pipeline.derive_stage_state(wanted, "lyrics", MediaKind.AUDIO).is_declined


def test_fetch_arguments_carry_the_choices(tmp_path):
    paths = make_paths(tmp_path / "a", {"source_url": "https://example.com/v", "is_video_wanted": False,
                                        "is_lyrics_wanted": False})
    arguments = pipeline.stage_arguments("fetch", paths, pipeline.read_work_document(paths), False)
    assert "--audio-only" in arguments and "--no-lyrics" in arguments
    plain = make_paths(tmp_path / "b", {"source_url": "https://example.com/v"})
    arguments = pipeline.stage_arguments("fetch", plain, pipeline.read_work_document(plain), False)
    assert "--audio-only" not in arguments and "--no-lyrics" not in arguments


def make_video(path: Path) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=1",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-shortest", "-pix_fmt", "yuv420p",
                    str(path)], check=True)


@needs_ffmpeg
def test_a_local_video_imported_as_audio_only_has_no_video_or_proxy(tmp_path):
    source = tmp_path / "clip.mp4"
    make_video(source)
    root = tmp_path / "work"
    fetch.main([str(source), str(root), "--title", "Clip", "--audio-only", "--no-lyrics"])
    paths = WorkPaths(root)
    document = pipeline.read_work_document(paths)
    assert document["kind"] == "audio" and document["proxy"] == ""
    assert document["is_video_wanted"] is False and document["is_lyrics_wanted"] is False
    assert (root / "Video" / fetch.AUDIO_TRACK_ORIGINAL).is_file()
    assert not list(root.rglob("*.mp4"))
    assert paths.audio_file.is_file()


@needs_ffmpeg
def test_the_default_fetch_writes_no_choice_keys(tmp_path):
    source = tmp_path / "tone.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(source)],
                   check=True)
    root = tmp_path / "work"
    fetch.main([str(source), str(root), "--title", "Tone"])
    document = pipeline.read_work_document(WorkPaths(root))
    assert "is_video_wanted" not in document and "is_lyrics_wanted" not in document


def test_other_left_on_demand_is_not_queued_nor_waited_for_but_stays_offered(tmp_path):
    """A work imported with "other" on demand (work.json `is_others_separation_wanted` false): the import and "Separate
    instruments" leave it out, "Complete missing steps" skips it, the fetch keeps the choice and the Steps panel lists
    it as on demand."""
    from zapada.works.step_versions import report_steps

    assert pipeline.is_others_separation_wanted({})
    assert pipeline.separation_steps(wants_others=False) == [stage for stage in pipeline.SEPARATION_STEPS
                                                             if stage != "separate-others"]
    paths = make_paths(tmp_path / "work", {"source_url": "https://example.com/v",
                                           "is_others_separation_wanted": False})
    assert "separate-others" not in pipeline.steps_after_separation(paths)
    state = pipeline.derive_stage_state(paths, "separate-others", MediaKind.AUDIO)
    assert state.status == pipeline.StageStatus.MISSING and state.is_declined
    assert "--others-on-demand" in pipeline.stage_arguments("fetch", paths, pipeline.read_work_document(paths), False)
    reports = {report.stage: report for report in report_steps(paths, MediaKind.AUDIO)}
    lyrics_declined = make_paths(tmp_path / "lyrics", {"is_lyrics_wanted": False})
    assert {report.stage: report for report in report_steps(lyrics_declined, MediaKind.AUDIO)}["lyrics"].is_on_demand
    assert all(not report.is_on_demand for stage, report in reports.items()
               if stage not in ("score", "lyrics", "separate-others", "sing-lyrics"))
    assert reports["sing-lyrics"].is_on_demand


def test_a_separation_by_hand_is_followed_by_what_reads_its_tracks():
    assert pipeline.follow_up_stages("separate-others") == ("analyze-tracks", "transcribe-tracks", "chords",
                                                            "structure")
    assert set(pipeline.follow_up_stages("separate-vocals")) == {"analyze-tracks", "transcribe-tracks", "chords",
                                                                 "structure"}
    assert pipeline.follow_up_stages("beats") == ("chords", "structure")
    assert pipeline.follow_up_stages("structure") == ()


def test_the_fetch_records_other_left_on_demand(tmp_path):
    paths = make_paths(tmp_path / "work")
    fetch.record_import_choices(paths, True, True, is_others_separation_wanted=False)
    document = pipeline.read_work_document(paths)
    assert document["is_others_separation_wanted"] is False and "is_lyrics_wanted" not in document
    assert fetch.parse_arguments(["a.wav", str(tmp_path), "--others-on-demand"]).others_on_demand


def test_singing_the_lyrics_at_import_is_recorded_forwarded_and_queued_after_the_lyrics_and_the_notes(tmp_path):
    assert not pipeline.is_singing_wanted({}) and pipeline.is_singing_wanted({"is_singing_wanted": True})
    paths = make_paths(tmp_path / "work", {"source_url": "https://example.com/v"})
    fetch.record_import_choices(paths, True, True, is_singing_wanted=True)
    document = pipeline.read_work_document(paths)
    assert document["is_singing_wanted"] is True
    assert "--sing-lyrics" in pipeline.stage_arguments("fetch", paths, document, False)
    assert fetch.parse_arguments(["a.wav", str(tmp_path), "--sing-lyrics"]).sing_lyrics
    steps = pipeline.steps_after_separation(paths, wants_singing=True)
    assert steps[-1] == "sing-lyrics" and "sing-lyrics" not in pipeline.steps_after_separation(paths)
    assert "sing-lyrics" not in pipeline.steps_after_separation(paths, wants_lyrics=False, wants_singing=True)
