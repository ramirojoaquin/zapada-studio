"""Configuración común de las pruebas."""
import pytest

from zapada.app.main_thread_gc import install_main_thread_collector
from zapada.app.mix_output import AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE


@pytest.fixture(autouse=True)
def silence_audio_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ninguna prueba manda audio a la placa: la salida del mezclador va al dispositivo nulo (también en los procesos
    hijos, que heredan el entorno)."""
    monkeypatch.setenv(AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE)


@pytest.fixture(scope="session", autouse=True)
def main_thread_collector(qapp):
    """La misma política de recolección que la app (main_window.run): la basura cíclica, con objetos Qt adentro, se
    recolecta solo en el hilo principal, cuando una prueba espera eventos."""
    return install_main_thread_collector(qapp)

