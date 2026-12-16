"""The sing-lyrics step on a tiny synthetic work, with a fake OpenUtau: the score it sends, the track it writes (at the
tracks' rate, aligned with the work and as long as the lead vocals), its description, the languages it skips, its
errors, and the record that makes it outdated when the lyrics or the notes change. The real engine runs only with
`needs_media` (OpenUtau-Chiaki installed)."""
from __future__ import annotations

import io
import json
import math
from pathlib import Path

import numpy
import pytest
import soundfile

from zapada import formats
from zapada.errors import CodedError
from zapada.progress import PREFIX, ProgressReporter
from zapada.runtime import addons
from zapada.separation.stems import StemEntry, StemsManifest, write_manifest
from zapada.singing import openutau, sing_lyrics
from zapada.singing.availability import SingingBlock, singing_block
from zapada.singing.openutau import LEAD_SECONDS, TICKS_PER_SECOND, OpenUtauProgram
from zapada.singing.sung_score import Syllable, build_sung_score
from zapada.works import input_fingerprints, pipeline, step_versions
from zapada.works.media import MediaKind
from zapada.works.pipeline import StageStatus, derive_stage_state
from zapada.works.stages import SING_LYRICS_STAGE
from zapada.works.work import WorkPaths

TRACK_RATE = 48000
RENDER_RATE = 44100
TRACK_SECONDS = 4.0


def write_work(root: Path, language: str = "es") -> WorkPaths:
    """A work with 3 sung syllables, the lead vocals notes under them and a lead vocals track of 4 s."""
    paths = WorkPaths(root)
    paths.lyrics_file.parent.mkdir(parents=True)
    paths.lyrics_file.write_text(json.dumps({"version": formats.LYRICS_FORMAT_VERSION, "language": language, "verses": [
        {"start": 1.0, "end": 2.2, "words": [
            {"text": "Hola", "start": 1.0, "end": 1.6, "syllables": [
                {"text": "Ho", "start": 1.0, "end": 1.3}, {"text": "la", "start": 1.3, "end": 1.6}]},
            {"text": "sol", "start": 1.8, "end": 2.2, "syllables": [{"text": "sol", "start": 1.8, "end": 2.2}]}]}]}),
        encoding="utf-8")
    notes_file = paths.notes_file(pipeline.SUNG_NOTES_SOURCE)
    notes_file.parent.mkdir(parents=True)
    notes = [(64, 1.0, 1.3), (62, 1.3, 1.6), (60, 1.8, 2.0), (67, 2.0, 2.2), (72, 3.5, 3.9)]
    notes_file.write_text(json.dumps({"version": formats.NOTES_VERSION, "notes": [
        {"pitch": pitch, "start": start, "end": end, "velocity": 80} for pitch, start, end in notes]}),
        encoding="utf-8")
    paths.stems_dir.mkdir(parents=True)
    time = numpy.arange(round(TRACK_SECONDS * TRACK_RATE)) / TRACK_RATE
    tone = (0.2 * numpy.sin(2 * math.pi * 220 * time)).astype(numpy.float32)
    soundfile.write(paths.stem_file("lead_vocals"), numpy.stack([tone, tone], axis=1), TRACK_RATE, subtype="PCM_16")
    entry = StemEntry("lead_vocals", "lead_vocals.flac", "test", -14.0)
    write_manifest(paths.stems_manifest_file, StemsManifest(TRACK_RATE, [entry]))
    return paths


class FakeRunner:
    """Answers like OpenUtau's command line: a project from the score, its phonemes (`unread` lyrics fail) and a WAV
    with a tone where each note sounds, after the 2 s lead OpenUtau puts before the first note."""

    def __init__(self, scratch: Path, unread: tuple[str, ...] = ()) -> None:
        self.program = OpenUtauProgram(scratch / "OpenUtau.Cli", scratch / "Singers" / "Chiaki")
        self.unread = unread
        self.score: dict | None = None
        self.calls: list[str] = []

    def write_project(self, score: dict, project: Path) -> None:
        self.calls.append("ustx")
        self.score = score
        project.write_text("ustx", encoding="utf-8")

    def phonemize(self, project: Path, phonemizer: str) -> dict:
        self.calls.append(f"phonemize {phonemizer}")
        lyrics = [item[0] for item in self.score["notes"] if isinstance(item, list)]
        return {"ok": True, "parts": [{"phrases": [{}, {}]}],
                "errors": [{"lyric": lyric} for lyric in lyrics if lyric in self.unread]}

    def render(self, project: Path, phonemizer: str, output: Path, on_phrase) -> dict:
        self.calls.append("render")
        samples = numpy.zeros(round((LEAD_SECONDS + TRACK_SECONDS + 1.0) * RENDER_RATE), dtype=numpy.float32)
        tick = 0
        for item in self.score["notes"]:
            length = item["rest"] if isinstance(item, dict) else item[2]
            if isinstance(item, list):
                start = round((LEAD_SECONDS + tick / TICKS_PER_SECOND) * RENDER_RATE)
                end = round((LEAD_SECONDS + (tick + length) / TICKS_PER_SECOND) * RENDER_RATE)
                samples[start:end] = 0.5
            tick += length
        soundfile.write(output, samples, RENDER_RATE, subtype="PCM_16")
        on_phrase(1)
        on_phrase(2)
        return {"ok": True}


@pytest.fixture
def cache(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "cache"
    monkeypatch.setenv("ZAPADA_CACHE_DIR", str(folder))
    return folder


def run_step(paths: WorkPaths, runner_holder: list, unread: tuple[str, ...] = ()) -> tuple[Path | None, list[dict]]:
    stream = io.StringIO()

    def create(scratch: Path) -> FakeRunner:
        runner_holder.append(FakeRunner(scratch, unread))
        return runner_holder[-1]

    output = sing_lyrics.sing_work(paths.root, ProgressReporter(stream), create)
    events = [json.loads(line.removeprefix(PREFIX)) for line in stream.getvalue().splitlines()
              if line.startswith(PREFIX)]
    return output, events


def test_the_lyrics_are_sung_over_the_lead_vocals_notes_into_a_track_of_the_work(tmp_path, cache):
    paths = write_work(tmp_path / "work")
    runners: list[FakeRunner] = []
    output, events = run_step(paths, runners)
    runner = runners[0]
    assert runner.calls == ["ustx", f"phonemize {sing_lyrics.phonemizer_for('es')}", "render"]
    assert runner.score["notes"] == [{"rest": 960}, ["ho", 64, 288], ["la", 62, 480], ["sol", 60, 192],
                                     ["+", 67, 192]]
    assert output == paths.sung_track_file("lead_vocals")
    samples, rate = soundfile.read(output, always_2d=True)
    assert rate == TRACK_RATE and samples.shape == (round(TRACK_SECONDS * TRACK_RATE), 2)
    sounding = numpy.flatnonzero(numpy.abs(samples[:, 0]) > 0.01)
    assert sounding[0] / TRACK_RATE == pytest.approx(1.0, abs=0.01)
    assert sounding[-1] / TRACK_RATE == pytest.approx(2.2, abs=0.01)
    info = json.loads(paths.sung_info_file("lead_vocals").read_text(encoding="utf-8"))
    assert info["version"] == formats.SUNG_LYRICS_VERSION and info["language"] == "es"
    assert (info["syllables"], info["notes"], info["melisma_notes"], info["dropped_notes"]) == (3, 4, 1, 1)
    assert info["credit"] == "Vocal: CHiAKi (DiffSinger)"
    progress = [event for event in events if event["event"] == "progress" and event["step"] == SING_LYRICS_STAGE]
    assert progress[-1]["done"] == progress[-1]["total"] == 2 and progress[-1]["unit"] == "segments"
    assert not list(cache.glob("zapada-sing-*"))


def test_a_language_the_voice_does_not_sing_skips_the_step_with_its_reason(tmp_path, cache):
    paths = write_work(tmp_path / "work", language="pl")
    runners: list[FakeRunner] = []
    output, events = run_step(paths, runners)
    assert output is None and runners == []
    skipped = [event for event in events if event["event"] == "skip"]
    assert {event["step"] for event in skipped} == set(sing_lyrics.STEPS)
    assert skipped[0]["error"]["code"] == "singing-language-unsupported"
    assert skipped[0]["error"]["params"] == {"language": "pl"}
    assert pipeline.not_applicable_reason(paths, SING_LYRICS_STAGE, MediaKind.VIDEO) == pipeline.REASON_SINGING_LANGUAGE
    assert pipeline.not_applicable_reason(write_work(tmp_path / "sung"), SING_LYRICS_STAGE, MediaKind.VIDEO) == ""


def test_lyrics_the_phonemizer_cannot_read_at_all_fail_with_their_code(tmp_path, cache):
    paths = write_work(tmp_path / "work")
    with pytest.raises(CodedError) as error:
        run_step(paths, [], unread=("ho", "la", "sol"))
    assert error.value.info.code == "singing-phonemes-failed"
    assert not paths.sung_track_file("lead_vocals").exists()


def test_some_unread_lyrics_are_sung_without_them_and_listed(tmp_path, cache):
    paths = write_work(tmp_path / "work")
    run_step(paths, [], unread=("la",))
    info = json.loads(paths.sung_info_file("lead_vocals").read_text(encoding="utf-8"))
    assert info["phoneme_errors"] == 1 and info["unread_lyrics"] == ["la"]


def test_without_lyrics_or_notes_the_step_says_which_one_is_missing(tmp_path, cache):
    paths = write_work(tmp_path / "work")
    paths.notes_file(pipeline.SUNG_NOTES_SOURCE).unlink()
    with pytest.raises(CodedError) as error:
        run_step(paths, [])
    assert error.value.info.code == "singing-notes-missing"
    paths.lyrics_file.unlink()
    with pytest.raises(CodedError) as error:
        run_step(paths, [])
    assert error.value.info.code == "singing-lyrics-missing"


def test_without_the_installed_voice_the_step_fails_with_its_code(tmp_path, cache, monkeypatch):
    monkeypatch.setenv("ZAPADA_VENDOR_DIR", str(tmp_path / "vendor"))
    monkeypatch.setenv(addons.OPENUTAU_DIR_VARIABLE, str(tmp_path / "no-openutau"))
    paths = write_work(tmp_path / "work")
    with pytest.raises(CodedError) as error:
        sing_lyrics.sing_work(paths.root, ProgressReporter(io.StringIO()))
    assert error.value.info.code == "singing-voice-missing"


def test_a_change_in_the_lyrics_or_the_notes_makes_the_sung_track_outdated(tmp_path, cache):
    paths = write_work(tmp_path / "work")
    assert derive_stage_state(paths, SING_LYRICS_STAGE).status == StageStatus.MISSING
    started = 0.0
    run_step(paths, [])
    assert step_versions.record_step_run(paths.root, SING_LYRICS_STAGE, started)
    assert not input_fingerprints.has_changed_inputs(paths, SING_LYRICS_STAGE)
    assert derive_stage_state(paths, SING_LYRICS_STAGE).status == StageStatus.DONE
    notes_file = paths.notes_file(pipeline.SUNG_NOTES_SOURCE)
    document = json.loads(notes_file.read_text(encoding="utf-8"))
    document["notes"][0]["pitch"] = 65
    notes_file.write_text(json.dumps(document), encoding="utf-8")
    assert input_fingerprints.has_changed_inputs(paths, SING_LYRICS_STAGE)


def test_the_score_document_places_each_note_on_the_work_timeline_with_its_silences():
    notes = build_sung_score([Syllable("la", 0.5, 1.0), Syllable("lo", 2.0, 2.5)],
                             [{"pitch": 60, "start": 0.5, "end": 1.0}, {"pitch": 62, "start": 2.0, "end": 2.5}]).notes
    document = openutau.score_document(notes, Path("/voice"), "Phonemizer")
    assert document == {"bpm": 120, "singer": str(Path("/voice")), "phonemizer": "Phonemizer",
                        "notes": [{"rest": 480}, ["la", 60, 480], {"rest": 960}, ["lo", 62, 480]]}


def test_a_failed_command_reports_the_message_of_openutau():
    stderr = 'log line\n{"ok":false,"error":{"code":"invalid_score","message":"bad duration"}}\n'
    with pytest.raises(CodedError) as error:
        openutau.read_reply("", stderr, 1, "ustx")
    assert error.value.info.code == "singing-render-failed" and error.value.info.detail == "bad duration"
    assert openutau.read_reply('{"ok":true,"command":"render"}\n', "", 0, "render")["command"] == "render"


@pytest.mark.needs_media
def test_the_installed_voice_sings_a_tiny_work(tmp_path, cache):
    if addons.find_openutau() is None:
        pytest.skip("OpenUtau-Chiaki is not installed (install-addon openutau --accept-terms)")
    paths = write_work(tmp_path / "work")
    output = sing_lyrics.sing_work(paths.root, ProgressReporter(io.StringIO()))
    samples, rate = soundfile.read(output, always_2d=True)
    assert rate == TRACK_RATE
    sung = numpy.abs(samples[round(1.0 * rate):round(2.2 * rate), 0])
    before = numpy.abs(samples[:round(0.8 * rate), 0])
    assert sung.max() > 0.05 and before.max() < 0.01


def test_singing_block_says_what_keeps_the_lyrics_from_being_sung(tmp_path):
    assert singing_block(WorkPaths(tmp_path / "empty")) == SingingBlock.NO_LYRICS
    assert singing_block(write_work(tmp_path / "es")) == SingingBlock.NONE
    assert singing_block(write_work(tmp_path / "pl", language="pl")) == SingingBlock.LANGUAGE
    paths = write_work(tmp_path / "no-notes")
    paths.notes_file(pipeline.SUNG_NOTES_SOURCE).unlink()
    assert singing_block(paths) == SingingBlock.NO_NOTES
