"""Estado de cada paso del pipeline leído del disco, lo que falta correr y la copia antes de rehacer."""
import json
import os
from datetime import datetime

from zapada.works import pipeline
from zapada.works.pipeline import StageStatus
from zapada.works.work import WorkPaths


def write_file(path, texto="x", mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(texto)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def imported_work(root) -> WorkPaths:
    paths = WorkPaths(root)
    write_file(paths.work_file, json.dumps({"title": "Obra", "source_url": "https://example.com/v"}), 1000)
    write_file(paths.video_dir / "original.mkv", "video", 1000)
    write_file(paths.audio_file, "wav", 1000)
    return paths


def test_states_done_missing_outdated_and_not_applicable(tmp_path):
    paths = imported_work(tmp_path)
    write_file(paths.notes_file("audio"), "{}", 2000)
    write_file(paths.midi_file("audio"), "MThd", 2000)
    write_file(paths.analysis_dir / "cqt.json", "{}", 500)
    estados = pipeline.derive_stage_states(paths)
    assert estados["fetch"].status == StageStatus.DONE
    assert estados["transcribe-audio"].status == StageStatus.DONE
    assert estados["transcribe-audio"].produced_at == datetime.fromtimestamp(2000)
    assert estados["analyze"].status == StageStatus.OUTDATED
    assert estados["analyze"].newer_input == paths.audio_file
    assert estados["score"].status == StageStatus.MISSING
    assert estados["score"].note_source == "audio"


def test_an_empty_work_only_has_fetch_to_do(tmp_path):
    estados = pipeline.derive_stage_states(WorkPaths(tmp_path))
    sin_modo = {"separate-stems", "curate-stems", "separate-vocals", "separate-drums", "transcribe-tracks",
                "transcribe-piano-stem",
               "lyrics", "separate-others"}
    assert all(state.status == StageStatus.MISSING for stage, state in estados.items() if stage not in sin_modo)
    assert all(estados[stage].status == StageStatus.NOT_APPLICABLE for stage in sin_modo)
    plan = pipeline.plan_remaining(estados, set())
    assert plan.steps == []
    assert plan.blocked["transcribe-audio"] == ["fetch"]


def test_the_remaining_steps_respect_their_dependencies(tmp_path):
    paths = imported_work(tmp_path)
    estados = pipeline.derive_stage_states(paths)
    plan = pipeline.plan_remaining(estados, set())
    assert plan.steps == ["transcribe-audio", "analyze", "score", "chords", "structure"]
    en_cola = pipeline.plan_remaining(estados, {"transcribe-audio"})
    assert en_cola.steps == ["analyze", "score", "chords", "structure"]


def test_chords_and_sections_join_the_remaining_steps_once(tmp_path):
    paths = imported_work(tmp_path)
    paths.chords_file.parent.mkdir(parents=True, exist_ok=True)
    write_file(paths.chords_file, "{}", 3000)
    plan = pipeline.plan_remaining(pipeline.derive_stage_states(paths), set())
    assert "chords" not in plan.steps and "structure" in plan.steps


def test_what_a_step_needs_is_listed_as_missing(tmp_path):
    paths = imported_work(tmp_path)
    estados = pipeline.derive_stage_states(paths)
    assert pipeline.missing_requirements("score", estados, set()) == ["transcribe-audio"]
    assert pipeline.missing_requirements("score", estados, {"transcribe-audio"}) == []


def test_redo_says_what_is_backed_up_and_what_is_not(tmp_path):
    paths = imported_work(tmp_path)
    impacto = pipeline.redo_impact(paths, "fetch")
    assert impacto.backed_up == (paths.work_file,)
    assert set(impacto.replaced_without_backup) == {paths.video_dir / "original.mkv", paths.audio_file}
    write_file(paths.notes_file("audio"), "{}")
    assert pipeline.redo_impact(paths, "transcribe-audio").backed_up == (paths.notes_file("audio"),)


def test_the_backup_keeps_the_relative_paths(tmp_path):
    paths = imported_work(tmp_path)
    write_file(paths.notes_file("audio"), "notas viejas")
    write_file(paths.midi_file("audio"), "MThd viejo")
    destino = pipeline.backup_outputs(paths, "transcribe-audio", datetime(2026, 11, 27, 14, 32, 5))
    assert destino == paths.transcription_dir / "backups" / "20261127-143205-transcribe-audio"
    copia = destino / paths.notes_file("audio").relative_to(paths.root)
    assert copia.read_text() == "notas viejas"
    assert (destino / paths.midi_file("audio").relative_to(paths.root)).read_text() == "MThd viejo"
    assert pipeline.backup_outputs(paths, "score") is None


def test_arguments_of_each_step(tmp_path):
    paths = imported_work(tmp_path)
    documento = pipeline.read_work_document(paths)
    assert pipeline.stage_arguments("analyze", paths, documento, False) == ["analyze", str(paths.root)]
    rehacer = pipeline.stage_arguments("fetch", paths, documento, True)
    assert rehacer == ["fetch", "https://example.com/v", str(paths.root), "--title", "Obra", "--force"]
    local = {"title": "L", "source_url": (tmp_path / "mi video.mp4").as_uri()}
    assert pipeline.stage_arguments("fetch", paths, local, False)[1] == str(tmp_path / "mi video.mp4")


def test_the_score_step_carries_the_draft_texts_it_is_given(tmp_path):
    paths = imported_work(tmp_path)
    document = pipeline.read_work_document(paths)
    labels = pipeline.ScoreDraftLabels("Borrador automático", "{part}, mano derecha", "{part}, mano izquierda")
    assert pipeline.stage_arguments("score", paths, document, False, labels) == [
        "score", str(paths.root), "--composer", "Borrador automático", "--right-hand", "{part}, mano derecha",
        "--left-hand", "{part}, mano izquierda"]
    assert pipeline.stage_arguments("score", paths, document, False) == ["score", str(paths.root)]


def test_during_the_video_phase_the_audio_enables_the_steps_that_only_use_it(tmp_path):
    paths = WorkPaths(tmp_path)
    write_file(paths.audio_file, "wav", 1000)
    estados = pipeline.derive_stage_states(paths)
    assert estados["fetch"].status != StageStatus.DONE
    assert pipeline.fetch_audio_is_ready(estados)
    assert pipeline.missing_requirements("transcribe-audio", estados, set()) == []
    assert pipeline.missing_requirements("analyze", estados, set()) == []
    assert pipeline.missing_requirements("import-score", estados, set()) == ["fetch"]
    plan = pipeline.plan_remaining(estados, set())
    assert plan.steps[:2] == ["transcribe-audio", "analyze"]


def test_without_audio_there_is_no_milestone_and_everything_waits_for_fetch(tmp_path):
    estados = pipeline.derive_stage_states(WorkPaths(tmp_path))
    assert not pipeline.fetch_audio_is_ready(estados)
    assert pipeline.missing_requirements("analyze", estados, set()) == ["fetch"]


def work_with_lyrics(root, idioma: str, origen: str) -> WorkPaths:
    """Obra con la voz principal y una letra hecha en `idioma` (fijado o detectado), más nueva que la voz."""
    paths = imported_work(root)
    write_file(paths.stem_file("lead_vocals"), "voz", 1500)
    write_file(paths.lyrics_file, json.dumps({"language": idioma, "language_source": origen,
                                            "language_confidence": 0.8 if origen == "detected" else None}), 2000)
    return paths


def test_changing_the_lyrics_language_outdates_the_lyrics(tmp_path):
    paths = work_with_lyrics(tmp_path, "es", "detected")
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE
    pipeline.record_lyrics_language(paths, "en")
    assert json.loads(paths.work_file.read_text())["lyrics_language"] == "en"
    estado = pipeline.derive_stage_state(paths, "lyrics")
    assert estado.status == StageStatus.OUTDATED
    assert estado.outdated_reason == pipeline.OUTDATED_LYRICS_LANGUAGE
    assert estado.newer_input == paths.work_file
    # El mismo idioma que se detectó no obliga a rehacer; el resto de obra.json queda igual.
    pipeline.record_lyrics_language(paths, "es")
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE
    assert json.loads(paths.work_file.read_text())["title"] == "Obra"
    pipeline.record_lyrics_language(paths, None)
    assert "lyrics_language" not in json.loads(paths.work_file.read_text())
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE


def test_asking_detection_for_fixed_lyrics_outdates_them(tmp_path):
    paths = work_with_lyrics(tmp_path, "hr", "fixed")
    pipeline.record_lyrics_language(paths, "hr")
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE
    pipeline.record_lyrics_language(paths, None)
    assert pipeline.derive_stage_state(paths, "lyrics").outdated_reason == pipeline.OUTDATED_LYRICS_LANGUAGE


def test_an_invalid_language_in_obra_json_does_not_break_the_state(tmp_path, caplog):
    paths = work_with_lyrics(tmp_path, "es", "detected")
    documento = json.loads(paths.work_file.read_text())
    write_file(paths.work_file, json.dumps({**documento, "lyrics_language": 3}), 1000)
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE
    assert "Invalid lyrics language" in caplog.text
