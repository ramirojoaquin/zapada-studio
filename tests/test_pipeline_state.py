"""Estado de cada paso del pipeline leído del disco, lo que falta correr y la copia antes de rehacer."""
import json
import os
from datetime import datetime

from zapada.works import pipeline
from zapada.works.pipeline import StageStatus
from zapada.works.work import WorkPaths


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
    estados = pipeline.derive_stage_states(paths)
    assert estados["fetch"].status == StageStatus.DONE
    assert estados["transcribe-audio"].status == StageStatus.DONE
    assert estados["transcribe-audio"].produced_at == datetime.fromtimestamp(2000)
    assert estados["analyze"].status == StageStatus.OUTDATED
    assert estados["analyze"].newer_input == paths.audio_file
    assert estados["score"].status == StageStatus.MISSING
    assert estados["score"].note_source == "audio"


def test_obra_sin_nada_solo_tiene_fetch_por_hacer(tmp_path):
    estados = pipeline.derive_stage_states(WorkPaths(tmp_path))
    sin_modo = {"separate-stems", "separate-vocals", "separate-drums", "transcribe-tracks", "transcribe-piano-stem",
               "lyrics", "separate-others"}
    assert all(state.status == StageStatus.MISSING for stage, state in estados.items() if stage not in sin_modo)
    assert all(estados[stage].status == StageStatus.NOT_APPLICABLE for stage in sin_modo)
    plan = pipeline.plan_remaining(estados, set())
    assert plan.steps == []
    assert plan.blocked["transcribe-audio"] == ["fetch"]


def test_lo_que_falta_respeta_las_dependencias(tmp_path):
    paths = obra_importada(tmp_path)
    estados = pipeline.derive_stage_states(paths)
    plan = pipeline.plan_remaining(estados, set())
    assert plan.steps == ["transcribe-audio", "analyze", "score", "chords", "structure"]
    en_cola = pipeline.plan_remaining(estados, {"transcribe-audio"})
    assert en_cola.steps == ["analyze", "score", "chords", "structure"]


def test_los_acordes_y_las_secciones_entran_en_lo_que_falta_y_no_se_repiten(tmp_path):
    paths = obra_importada(tmp_path)
    paths.chords_file.parent.mkdir(parents=True, exist_ok=True)
    escribir(paths.chords_file, "{}", 3000)
    plan = pipeline.plan_remaining(pipeline.derive_stage_states(paths), set())
    assert "chords" not in plan.steps and "structure" in plan.steps


def test_falta_lo_que_necesita_un_paso(tmp_path):
    paths = obra_importada(tmp_path)
    estados = pipeline.derive_stage_states(paths)
    assert pipeline.missing_requirements("score", estados, set()) == ["transcribe-audio"]
    assert pipeline.missing_requirements("score", estados, {"transcribe-audio"}) == []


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
    estados = pipeline.derive_stage_states(paths)
    assert estados["fetch"].status != StageStatus.DONE
    assert pipeline.fetch_audio_is_ready(estados)
    assert pipeline.missing_requirements("transcribe-audio", estados, set()) == []
    assert pipeline.missing_requirements("analyze", estados, set()) == []
    assert pipeline.missing_requirements("import-score", estados, set()) == ["fetch"]
    plan = pipeline.plan_remaining(estados, set())
    assert plan.steps[:2] == ["transcribe-audio", "analyze"]


def test_sin_audio_no_hay_hito_y_todo_espera_al_fetch(tmp_path):
    estados = pipeline.derive_stage_states(WorkPaths(tmp_path))
    assert not pipeline.fetch_audio_is_ready(estados)
    assert pipeline.missing_requirements("analyze", estados, set()) == ["fetch"]


def obra_con_letra(root, idioma: str, origen: str) -> WorkPaths:
    """Obra con la voz principal y una letra hecha en `idioma` (fijado o detectado), más nueva que la voz."""
    paths = obra_importada(root)
    escribir(paths.stem_file("lead_vocals"), "voz", 1500)
    escribir(paths.lyrics_file, json.dumps({"language": idioma, "language_source": origen,
                                            "language_confidence": 0.8 if origen == "detected" else None}), 2000)
    return paths


def test_cambiar_el_idioma_de_la_letra_la_deja_desactualizada(tmp_path):
    paths = obra_con_letra(tmp_path, "es", "detected")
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


def test_pedir_deteccion_para_una_letra_fijada_la_deja_desactualizada(tmp_path):
    paths = obra_con_letra(tmp_path, "hr", "fixed")
    pipeline.record_lyrics_language(paths, "hr")
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE
    pipeline.record_lyrics_language(paths, None)
    assert pipeline.derive_stage_state(paths, "lyrics").outdated_reason == pipeline.OUTDATED_LYRICS_LANGUAGE


def test_un_idioma_invalido_en_obra_json_no_rompe_el_estado(tmp_path, caplog):
    paths = obra_con_letra(tmp_path, "es", "detected")
    documento = json.loads(paths.work_file.read_text())
    escribir(paths.work_file, json.dumps({**documento, "lyrics_language": 3}), 1000)
    assert pipeline.derive_stage_state(paths, "lyrics").status == StageStatus.DONE
    assert "Idioma de la letra inválido" in caplog.text
