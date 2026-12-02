"""Configuración común de las pruebas."""
import pytest

from zapada.app.mix_output import AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE


@pytest.fixture(autouse=True)
def silence_audio_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ninguna prueba manda audio a la placa: la salida del mezclador va al dispositivo nulo (también en los procesos
    hijos, que heredan el entorno)."""
    monkeypatch.setenv(AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE)
