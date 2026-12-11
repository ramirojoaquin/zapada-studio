"""Clic derecho en un control con valor: vuelve a su valor por omisión y avisa como un cambio del usuario."""
import pytest
from PySide6.QtCore import QObject, QPoint, QSettings, Signal
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QWidget

from zapada.app.player.controller import DEFAULT_MIX_BALANCE
from zapada.app.player.listening import DEFAULT_LISTENING_MODE, ListeningMode
from zapada.app.player.practice import DEFAULT_REPETITIONS, DEFAULT_START_PERCENT, DEFAULT_STEP_PERCENT
from zapada.app.ui.reset_default import reset_hint
from zapada.audio.playback_clock import PlaybackClock
from zapada.audio.playback_limits import DEFAULT_SPEED_PERCENT, DEFAULT_VOLUME_PERCENT
from zapada.works.view_state import DEFAULT_LOOKAHEAD_SECONDS, DEFAULT_SPECTROGRAM_OPACITY_PERCENT


@pytest.fixture(autouse=True)
def ajustes_aislados(tmp_path):
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "config"))


def clic_derecho(widget: QWidget) -> None:
    QApplication.sendEvent(widget, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(2, 2), QPoint(2, 2)))


def assert_pista(*widgets: QWidget) -> None:
    for widget in widgets:
        assert reset_hint().split(":")[0] in widget.toolTip()


@pytest.fixture
def transporte(qtbot):
    from zapada.app.player.transport import TransportBar
    barra = TransportBar(PlaybackClock())
    qtbot.addWidget(barra)
    return barra


def test_velocidad_vuelve_a_100_desde_el_deslizador_y_los_botones(transporte, qtbot):
    control = transporte.speed_control
    control.set_speed(70)
    for hijo in (control, control.slider, control.minus_button, control.value_button):
        with qtbot.waitSignal(transporte.speed_requested) as senal:
            clic_derecho(hijo)
        assert senal.args == [DEFAULT_SPEED_PERCENT]
    assert "Back to 100%" in control.value_button.toolTip()
    assert_pista(control, control.slider, control.minus_button, control.value_button)


def test_transposicion_pide_el_reinicio_desde_cualquier_parte_del_stepper(transporte, qtbot):
    for hijo in (transporte.transpose_stepper, transporte.transpose_stepper.plus_button,
                 transporte.transpose_stepper.value_label):
        with qtbot.waitSignal(transporte.transpose_reset_requested):
            clic_derecho(hijo)
    assert "Ctrl+0" in transporte.transpose_stepper.toolTip()
    assert_pista(transporte.transpose_stepper)


def test_volumen_vuelve_al_valor_por_omision(transporte, qtbot):
    transporte.volume.slider.setValue(20)
    for hijo in (transporte.volume, transporte.volume.slider):
        transporte.volume.slider.setValue(20)
        with qtbot.waitSignal(transporte.volume.volume_changed) as senal:
            clic_derecho(hijo)
        assert senal.args == [DEFAULT_VOLUME_PERCENT]
    assert_pista(transporte.volume, transporte.volume.mute_button)


def test_que_se_escucha_vuelve_a_original(transporte, qtbot):
    transporte.set_listening(ListeningMode.BOTH)
    for hijo in (transporte.listening, transporte.listening.button(ListeningMode.BOTH.value)):
        transporte.set_listening(ListeningMode.BOTH)
        with qtbot.waitSignal(transporte.listening_requested) as senal:
            clic_derecho(hijo)
        assert senal.args == [DEFAULT_LISTENING_MODE]
        assert transporte.listening.current() == DEFAULT_LISTENING_MODE.value
    assert_pista(transporte.listening, transporte.listening.button(ListeningMode.BOTH.value))


def test_barra_de_notas_restaura_opacidad_anticipacion_y_vista(qtbot):
    from zapada.app.work.stage_bars import RollToolbar
    barra = RollToolbar()
    qtbot.addWidget(barra)
    barra.spectrogram_slider.setValue(30)
    with qtbot.waitSignal(barra.spectrogram_slider.valueChanged):
        clic_derecho(barra.spectrogram_slider)
    assert barra.spectrogram_slider.value() == DEFAULT_SPECTROGRAM_OPACITY_PERCENT

    barra.lookahead_slider.setValue(20)
    with qtbot.waitSignal(barra.lookahead_requested) as senal:
        clic_derecho(barra.lookahead_slider)
    assert senal.args == [DEFAULT_LOOKAHEAD_SECONDS]
    barra.set_default_lookahead(6.0)
    with qtbot.waitSignal(barra.lookahead_requested) as senal:
        clic_derecho(barra.lookahead_slider)
    assert senal.args == [6.0]

    barra.view_mode.choose("falling")
    with qtbot.waitSignal(barra.view_mode.selected) as senal:
        clic_derecho(barra.view_mode.button("falling"))
    assert senal.args == ["scroll"] and barra.view_mode.current() == "scroll"
    assert_pista(barra.spectrogram_slider, barra.lookahead_slider, barra.view_mode)
    assert "Spectrogram opacity" in barra.spectrogram_slider.toolTip()


def test_practica_restaura_los_tres_campos(qtbot):
    from zapada.app.work.panels import PracticePanel

    class Senales(QObject):
        practice_changed = Signal()
        loop_changed = Signal(object, object)

        practice = None

        def has_loop(self):
            return False

    panel = PracticePanel(Senales())
    qtbot.addWidget(panel)
    for campo, valor in ((panel.start_spin, DEFAULT_START_PERCENT), (panel.step_spin, DEFAULT_STEP_PERCENT),
                         (panel.repetitions_spin, DEFAULT_REPETITIONS)):
        campo.setValue(campo.maximum())
        for hijo in (campo, campo.lineEdit()):
            campo.setValue(campo.maximum())
            with qtbot.waitSignal(campo.valueChanged):
                clic_derecho(hijo)
            assert campo.value() == valor
        assert_pista(campo)


def test_balance_vuelve_al_centro(qtbot):
    from zapada.app.work.panels import AudioPanel
    panel = AudioPanel()
    qtbot.addWidget(panel)
    panel.balance_slider.setValue(5)
    with qtbot.waitSignal(panel.balance_changed) as senal:
        clic_derecho(panel.balance_slider)
    assert senal.args == [DEFAULT_MIX_BALANCE]
    assert_pista(panel.balance_slider)


def test_ajustes_restauran_la_anticipacion(qtbot, tmp_path):
    from zapada.app.dialogs.settings_dialog import SettingsDialog
    from zapada.app.settings import AppSettings
    ajustes = AppSettings(QSettings(str(tmp_path / "ajustes.ini"), QSettings.Format.IniFormat))
    dialogo = SettingsDialog(ajustes)
    qtbot.addWidget(dialogo)
    dialogo.lookahead_spin.setValue(9.0)
    with qtbot.waitSignal(dialogo.lookahead_spin.valueChanged):
        clic_derecho(dialogo.lookahead_spin.lineEdit())
    assert dialogo.lookahead_spin.value() == DEFAULT_LOOKAHEAD_SECONDS
    assert_pista(dialogo.lookahead_spin)


def test_un_clic_derecho_que_no_es_del_raton_no_reinicia(transporte):
    transporte.speed_control.set_speed(70)
    recibido = []
    transporte.speed_requested.connect(recibido.append)
    QApplication.sendEvent(transporte.speed_control.slider,
                           QContextMenuEvent(QContextMenuEvent.Reason.Keyboard, QPoint(2, 2), QPoint(2, 2)))
    assert recibido == []


def test_rewriting_the_tooltip_keeps_the_reset_line(qtbot):
    from zapada.app.ui.reset_default import enable_reset_on_right_click, set_tooltip_keeping_reset_hint

    widget = QWidget()
    qtbot.addWidget(widget)
    widget.setToolTip("Volume: 50 %")
    enable_reset_on_right_click(widget, lambda: None, "100 %")
    hint = widget.toolTip().split("\n")[1:]
    assert hint
    set_tooltip_keeping_reset_hint(widget, "Volume: 80 %")
    assert widget.toolTip().split("\n") == ["Volume: 80 %", *hint]
