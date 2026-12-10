"""Trabajos en paralelo: la cola en modo automático (máquina simulada) y el control de Settings con eventos reales."""
from PySide6.QtCore import QPoint, QProcess, QRect, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionSpinBox

from zapada.app.dialogs.settings_dialog import SettingsDialog
from zapada.app.settings import AppSettings
from zapada.app.shortcuts import SHORTCUTS_BY_ID
from zapada.app.tasks.jobs import JobQueue, JobStatus
from zapada.runtime import resource_budget as budget


def make_queue(monkeypatch, machine: budget.Machine, setting: budget.ParallelSetting) -> JobQueue:
    queue = JobQueue(parallel_setting=lambda: setting, read_machine=lambda: machine)
    monkeypatch.setattr(queue, "_start", lambda job: setattr(job, "status", JobStatus.RUNNING))
    return queue


def enqueue(queue: JobQueue, root, stage: str):
    return queue.enqueue(stage, [stage, str(root)], root, stage)


def test_automatico_arranca_un_segundo_paso_de_ia_si_la_vram_libre_alcanza(qapp, monkeypatch, tmp_path):
    queue = make_queue(monkeypatch, budget.Machine(16000, 32000, 12), budget.ParallelSetting(budget.AUTOMATIC))
    first = enqueue(queue, tmp_path / "a", "transcribe-audio")
    second = enqueue(queue, tmp_path / "b", "separate-others")
    assert [first.status, second.status] == [JobStatus.RUNNING, JobStatus.RUNNING]


def test_automatico_espera_si_la_vram_libre_no_alcanza_y_arranca_al_liberarse(qapp, monkeypatch, tmp_path):
    state = {"machine": budget.Machine(2000, 32000, 12)}
    queue = JobQueue(parallel_setting=lambda: budget.ParallelSetting(budget.AUTOMATIC),
                     read_machine=lambda: state["machine"])
    monkeypatch.setattr(queue, "_start", lambda job: setattr(job, "status", JobStatus.RUNNING))
    first = enqueue(queue, tmp_path / "a", "transcribe-audio")
    second = enqueue(queue, tmp_path / "b", "separate-others")
    assert [first.status, second.status] == [JobStatus.RUNNING, JobStatus.QUEUED]
    state["machine"] = budget.Machine(16000, 32000, 12)
    queue.reschedule()
    assert second.status == JobStatus.RUNNING


def test_automatico_respeta_las_dependencias_aunque_sobre_memoria(qapp, monkeypatch, tmp_path):
    queue = make_queue(monkeypatch, budget.Machine(16000, 32000, 12), budget.ParallelSetting(budget.AUTOMATIC))
    separation = enqueue(queue, tmp_path / "a", "separate-stems")
    refinement = enqueue(queue, tmp_path / "a", "separate-vocals")
    assert [separation.status, refinement.status] == [JobStatus.RUNNING, JobStatus.QUEUED]


def test_manual_ignora_la_memoria_libre(qapp, monkeypatch, tmp_path):
    queue = make_queue(monkeypatch, budget.Machine(16000, 32000, 12), budget.ParallelSetting(budget.MANUAL))
    first = enqueue(queue, tmp_path / "a", "transcribe-audio")
    second = enqueue(queue, tmp_path / "b", "separate-others")
    assert [first.status, second.status] == [JobStatus.RUNNING, JobStatus.QUEUED]


def right_click(widget) -> None:
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def up_arrow_center(spin) -> QPoint:
    option = QStyleOptionSpinBox()
    spin.initStyleOption(option)
    rect: QRect = spin.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option,
                                              QStyle.SubControl.SC_SpinBoxUp, spin)
    return rect.center()


def make_dialog(qtbot, tmp_path) -> tuple[AppSettings, SettingsDialog]:
    settings = AppSettings(QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    dialog = SettingsDialog(settings)
    qtbot.addWidget(dialog)
    dialog.show()
    return settings, dialog


def test_settings_arranca_en_automatico_con_los_cupos_apagados(qtbot, tmp_path):
    settings, dialog = make_dialog(qtbot, tmp_path)
    assert settings.parallel_mode == budget.AUTOMATIC
    assert dialog.parallel_combo.currentData() == budget.AUTOMATIC
    assert not dialog.manual_gpu_spin.isEnabled() and not dialog.manual_cpu_spin.isEnabled()


def test_settings_pasa_a_manual_con_el_teclado_edita_con_clics_y_guarda(qtbot, tmp_path):
    settings, dialog = make_dialog(qtbot, tmp_path)
    dialog.parallel_combo.setFocus()
    qtbot.keyClick(dialog.parallel_combo, Qt.Key.Key_Down)
    assert dialog.parallel_combo.currentData() == budget.MANUAL
    assert dialog.manual_cpu_spin.isEnabled()
    qtbot.mouseClick(dialog.manual_cpu_spin, Qt.MouseButton.LeftButton, pos=up_arrow_center(dialog.manual_cpu_spin))
    assert dialog.manual_cpu_spin.value() == budget.DEFAULT_MANUAL_CPU_JOBS + 1
    dialog.save()
    assert settings.parallel_setting == budget.ParallelSetting(
        budget.MANUAL, budget.DEFAULT_MANUAL_GPU_JOBS, budget.DEFAULT_MANUAL_CPU_JOBS + 1)


def test_clic_derecho_devuelve_el_modo_y_los_cupos_a_su_valor_por_omision(qtbot, tmp_path):
    _, dialog = make_dialog(qtbot, tmp_path)
    dialog.parallel_combo.setCurrentIndex(dialog.parallel_combo.findData(budget.MANUAL))
    dialog.manual_gpu_spin.setValue(4)
    dialog.manual_cpu_spin.setValue(9)
    right_click(dialog.manual_gpu_spin.lineEdit())
    right_click(dialog.manual_cpu_spin.lineEdit())
    assert dialog.manual_gpu_spin.value() == budget.DEFAULT_MANUAL_GPU_JOBS
    assert dialog.manual_cpu_spin.value() == budget.DEFAULT_MANUAL_CPU_JOBS
    right_click(dialog.parallel_combo)
    assert dialog.parallel_combo.currentData() == budget.AUTOMATIC
    assert not dialog.manual_gpu_spin.isEnabled()


def test_la_paleta_tiene_la_accion_de_trabajos_en_paralelo():
    assert "toggle_automatic_parallelism" in SHORTCUTS_BY_ID


def started_environment(monkeypatch, queue: JobQueue, root, stage: str) -> dict[str, str]:
    """El entorno con el que la cola lanzaría el paso (un QProcess que no arranca nada)."""
    captured: dict[str, str] = {}

    class RecordingProcess(QProcess):
        def setProcessEnvironment(self, environment):
            captured.update({key: environment.value(key) for key in environment.keys()})  # noqa: SIM118 (QProcessEnvironment no es un dict)

        def start(self, *_arguments):
            ...

    monkeypatch.setattr("zapada.app.tasks.jobs.QProcess", RecordingProcess)
    job = enqueue(queue, root, stage)
    assert job.status == JobStatus.RUNNING
    return captured


def test_la_cola_pasa_las_partes_de_cpu_calculadas_a_transcribe_tracks(qapp, monkeypatch, tmp_path):
    queue = JobQueue(parallel_setting=lambda: budget.ParallelSetting(budget.AUTOMATIC),
                     read_machine=lambda: budget.Machine(8000, 32000, 24))
    environment = started_environment(monkeypatch, queue, tmp_path / "a", "transcribe-tracks")
    assert environment[budget.TRACK_PARTS_ENV] == str(budget.MAX_TRACK_PARTS)


def test_en_manual_la_cola_fija_las_partes_de_cpu_y_las_cabezas_del_mega(qapp, monkeypatch, tmp_path):
    queue = JobQueue(parallel_setting=lambda: budget.ParallelSetting(budget.MANUAL),
                     read_machine=lambda: budget.Machine(8000, 32000, 24))
    environment = started_environment(monkeypatch, queue, tmp_path / "a", "transcribe-tracks")
    assert environment[budget.TRACK_PARTS_ENV] == str(budget.MANUAL_TRACK_PARTS)
    assert environment[budget.MEGA_PASS_SIZE_ENV] == str(budget.MANUAL_MEGA_PASS_SIZE)
