"""Estado de cada paso del pipeline leído del disco, lo que falta correr y la copia antes de rehacer."""
import json
import os
from datetime import datetime

from piano_lab import pipeline
from piano_lab.pipeline import StageStatus
from piano_lab.work import WorkPaths


def escribir(path, texto="x", mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(texto)
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def obra_importada(root) -> WorkPaths:
    paths = WorkPaths(root)
    escribir(paths.work_file, json.dumps({"title": "Obra", "source_url": "https://example.com/v"}), 1000)
    escribir(paths.video_dir / "original.mkv", "video", 1000)
    escribir(paths.audio_file, "wav", 1000)
    return paths


def test_estados_hecho_falta_desactualizado_y_no_corresponde(tmp_path):
    paths = obra_importada(tmp_path)
    escribir(paths.notes_file("audio"), "{}", 2000)
    escribir(paths.midi_file("audio"), "MThd", 2000)
    escribir(paths.analysis_dir / "cqt.json", "{}", 500)
    estados = pipeline.derive_stage_states(paths, includes_video=False)
    assert estados["fetch"].status == StageStatus.DONE
    assert estados["transcribe-audio"].status == StageStatus.DONE
    assert estados["transcribe-audio"].produced_at == datetime.fromtimestamp(2000)
    assert estados["analyze"].status == StageStatus.OUTDATED
    assert estados["analyze"].newer_input == paths.audio_file
    assert estados["transcribe-video"].status == StageStatus.NOT_APPLICABLE
    assert estados["fuse"].status == StageStatus.NOT_APPLICABLE
    assert estados["score"].status == StageStatus.MISSING
    assert estados["score"].note_source == "audio"
    con_video = pipeline.derive_stage_states(paths, includes_video=True)
    assert con_video["transcribe-video"].status == StageStatus.MISSING


def test_obra_sin_nada_solo_tiene_fetch_por_hacer(tmp_path):
    estados = pipeline.derive_stage_states(WorkPaths(tmp_path), includes_video=True)
    assert all(state.status == StageStatus.MISSING for state in estados.values())
    plan = pipeline.plan_remaining(estados, set())
    assert plan.steps == []
    assert plan.blocked["transcribe-audio"] == ["fetch"]


def test_lo_que_falta_respeta_las_dependencias(tmp_path):
    paths = obra_importada(tmp_path)
    estados = pipeline.derive_stage_states(paths, includes_video=True)
    plan = pipeline.plan_remaining(estados, set())
    assert plan.steps == ["transcribe-audio", "analyze", "transcribe-video", "fuse", "score"]
    sin_video = pipeline.plan_remaining(pipeline.derive_stage_states(paths, includes_video=False), set())
    assert sin_video.steps == ["transcribe-audio", "analyze", "score"]
    en_cola = pipeline.plan_remaining(estados, {"transcribe-audio"})
    assert en_cola.steps == ["analyze", "transcribe-video", "fuse", "score"]


def test_falta_lo_que_necesita_un_paso(tmp_path):
    paths = obra_importada(tmp_path)
    estados = pipeline.derive_stage_states(paths, includes_video=True)
    assert pipeline.missing_requirements("fuse", estados, set()) == ["transcribe-audio", "transcribe-video"]
    assert pipeline.missing_requirements("fuse", estados, {"transcribe-audio", "transcribe-video"}) == []
    assert pipeline.missing_requirements("score", estados, set()) != []
    assert pipeline.missing_requirements("score", estados, {"transcribe-video"}) == []


def test_rehacer_dice_que_se_copia_y_que_no(tmp_path):
    paths = obra_importada(tmp_path)
    impacto = pipeline.redo_impact(paths, "fetch")
    assert impacto.backed_up == (paths.work_file,)
    assert set(impacto.replaced_without_backup) == {paths.video_dir / "original.mkv", paths.audio_file}
    escribir(paths.notes_file("audio"), "{}")
    assert pipeline.redo_impact(paths, "transcribe-audio").backed_up == (paths.notes_file("audio"),)


def test_copia_previa_conserva_las_rutas(tmp_path):
    paths = obra_importada(tmp_path)
    escribir(paths.notes_file("audio"), "notas viejas")
    escribir(paths.midi_file("audio"), "MThd viejo")
    destino = pipeline.backup_outputs(paths, "transcribe-audio", datetime(2026, 11, 27, 14, 32, 5))
    assert destino == paths.transcription_dir / "backups" / "20261127-143205-transcribe-audio"
    copia = destino / paths.notes_file("audio").relative_to(paths.root)
    assert copia.read_text() == "notas viejas"
    assert (destino / paths.midi_file("audio").relative_to(paths.root)).read_text() == "MThd viejo"
    assert pipeline.backup_outputs(paths, "score") is None


def test_argumentos_de_cada_paso(tmp_path):
    paths = obra_importada(tmp_path)
    documento = pipeline.read_work_document(paths)
    assert pipeline.stage_arguments("analyze", paths, documento, False) == ["analyze", str(paths.root)]
    rehacer = pipeline.stage_arguments("fetch", paths, documento, True)
    assert rehacer == ["fetch", "https://example.com/v", str(paths.root), "--title", "Obra", "--force"]
    local = {"title": "L", "source_url": (tmp_path / "mi video.mp4").as_uri()}
    assert pipeline.stage_arguments("fetch", paths, local, False)[1] == str(tmp_path / "mi video.mp4")


def test_durante_la_fase_de_video_el_audio_ya_habilita_los_pasos_que_solo_lo_usan(tmp_path):
    paths = WorkPaths(tmp_path)
    escribir(paths.audio_file, "wav", 1000)
    estados = pipeline.derive_stage_states(paths, includes_video=True)
    assert estados["fetch"].status != StageStatus.DONE
    assert pipeline.fetch_audio_is_ready(estados)
    assert pipeline.missing_requirements("transcribe-audio", estados, set()) == []
    assert pipeline.missing_requirements("analyze", estados, set()) == []
    assert pipeline.missing_requirements("transcribe-video", estados, set()) == ["fetch"]
    plan = pipeline.plan_remaining(estados, set())
    assert plan.steps[:2] == ["transcribe-audio", "analyze"] and "transcribe-video" not in plan.steps
    assert plan.blocked["transcribe-video"] == ["fetch"]


def test_sin_audio_no_hay_hito_y_todo_espera_al_fetch(tmp_path):
    estados = pipeline.derive_stage_states(WorkPaths(tmp_path), includes_video=False)
    assert not pipeline.fetch_audio_is_ready(estados)
    assert pipeline.missing_requirements("analyze", estados, set()) == ["fetch"]
