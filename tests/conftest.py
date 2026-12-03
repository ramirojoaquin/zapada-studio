"""Configuración común de las pruebas."""
import gc

import pytest

from zapada.app.mix_output import AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE


@pytest.fixture(autouse=True)
def silence_audio_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ninguna prueba manda audio a la placa: la salida del mezclador va al dispositivo nulo (también en los procesos
    hijos, que heredan el entorno)."""
    monkeypatch.setenv(AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE)


@pytest.fixture(autouse=True)
def collect_closed_windows_in_main_thread():
    """Los objetos Qt de las ventanas que cierra cada prueba se recolectan en el hilo principal al terminarla. Si un
    ciclo de referencias los mantiene vivos, la recolección automática puede caer en otro hilo (el de eventos de mpv
    de la ventana siguiente) y PySide difiere el borrado al hilo principal sobre objetos que Qt ya destruyó: segfault
    en Shiboken::BindingManager::runDeletionInMainThread."""
    yield
    gc.collect()
