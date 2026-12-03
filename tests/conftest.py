"""Configuración común de las pruebas."""
import pytest

from zapada.app.main_thread_gc import collect_due_generation, install_main_thread_collector
from zapada.app.mix_output import AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE


@pytest.fixture(autouse=True)
def silence_audio_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ninguna prueba manda audio a la placa: la salida del mezclador va al dispositivo nulo (también en los procesos
    hijos, que heredan el entorno)."""
    monkeypatch.setenv(AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE)


@pytest.fixture(scope="session", autouse=True)
def main_thread_collector(qapp):
    """La misma política de recolección que la app (main_window.run): la basura cíclica, con objetos Qt adentro, se
    recolecta solo en el hilo principal."""
    return install_main_thread_collector(qapp)


@pytest.fixture(autouse=True)
def collect_between_tests(main_thread_collector):
    """El reloj del recolector solo corre cuando una prueba espera eventos; al terminar cada una se revisan los
    umbrales como en cada vuelta del reloj (recolecta solo la generación que corresponde, no todo)."""
    yield
    collect_due_generation()
