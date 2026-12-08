"""Configuración común de las pruebas."""
import os
import tempfile
from pathlib import Path

import pytest


def load_environment_file(path: Path) -> None:
    """Carga las variables KEY=VALUE de un `.env` sin pisar las que el entorno ya trae; las vacías se ignoran.
    Ahí van las rutas de las obras, los sonidos y los modelos reales de la máquina (ver `.env.example`)."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        value = value.strip().strip("\"'")
        if value:
            os.environ.setdefault(name.strip(), value)


load_environment_file(Path(__file__).resolve().parent.parent / ".env")
# La recolección evalúa los skipif (¿hay piano?, ¿hay motores?) antes de cualquier fixture: sin esto leería el
# config.toml real de la máquina y decidiría distinto que la prueba, que corre aislada.
os.environ.setdefault("ZAPADA_CONFIG_DIR", tempfile.mkdtemp(prefix="zapada-tests-config-"))

from zapada.app.ui.main_thread_gc import install_main_thread_collector
from zapada.runtime.observed_costs import OBSERVED_COSTS_ENV
from zapada.app.player.mix_output import AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE


@pytest.fixture(autouse=True)
def silence_audio_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ninguna prueba manda audio a la placa: la salida del mezclador va al dispositivo nulo (también en los procesos
    hijos, que heredan el entorno)."""
    monkeypatch.setenv(AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE)


@pytest.fixture(autouse=True)
def isolate_locations(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Ninguna prueba lee ni escribe el config.toml ni las carpetas reales de la máquina: la configuración y la
    caché van a carpetas temporales, y una prueba que necesita otras ubicaciones las fija con su variable ZAPADA_*.
    Los datos (modelos y sonidos) se leen de donde estén: así las pruebas con medios reales los encuentran."""
    isolated = tmp_path_factory.mktemp("locations")
    monkeypatch.setenv("ZAPADA_CONFIG_DIR", str(isolated / "config"))
    monkeypatch.setenv("ZAPADA_CACHE_DIR", str(isolated / "cache"))


@pytest.fixture(autouse=True)
def isolate_observed_costs(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Ninguna prueba lee ni escribe los costos observados reales de la máquina (caché de la app)."""
    monkeypatch.setenv(OBSERVED_COSTS_ENV, str(tmp_path_factory.mktemp("observed") / "observed-costs.json"))


@pytest.fixture(scope="session", autouse=True)
def main_thread_collector(qapp):
    """La misma política de recolección que la app (main_window.run): la basura cíclica, con objetos Qt adentro, se
    recolecta solo en el hilo principal, cuando una prueba espera eventos."""
    return install_main_thread_collector(qapp)


# Módulos que corren contra lo que no hay en un servidor de CI: motores instalados, obras reales, GPU, mpv, sfizz o
# Audiveris. Se marcan acá, en un solo lugar, y `pytest -m "not needs_media"` los omite.
MEDIA_MODULES = frozenset({
    "test_app_player", "test_band_work_e2e", "test_basic_pitch_real_works", "test_cello_real_work",
    "test_curation_folds", "test_doubt_questions_e2e", "test_guitar_real_work", "test_installed_sounds",
    "test_live_piano_e2e", "test_live_piano_host", "test_note_choices_e2e", "test_pitch_tracking",
    "test_playback_open_e2e", "test_score_tempo_e2e", "test_score_works", "test_v1_tour_e2e", "test_video_export",
    "test_viewers_sweep_e2e", "test_wind_violin_real_works",
})


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if item.module.__name__.rpartition(".")[2] in MEDIA_MODULES:
            item.add_marker(pytest.mark.needs_media)

