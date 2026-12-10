"""Configuración común de las pruebas."""
import os
import shutil
import sys
import tempfile
import types
from pathlib import Path

import pytest
from filelock import FileLock


def load_environment_file(path: Path) -> None:
    """Carga las variables KEY=VALUE de un `.env` sin pisar las que el entorno ya trae; las vacías se ignoran.
    Ahí van las rutas de los sonidos y los modelos reales de la máquina (ver `.env.example`)."""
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


def install_mpv_stub_without_libmpv() -> None:
    """python-mpv loads libmpv when imported, so a module that imports the player aborts the whole pytest collection
    when the library is missing. Without it, the `mpv` module becomes a replacement whose objects fail when used:
    tests that play nothing are collected and run, and those that need the real mpv are marked `needs_media`."""
    try:
        import mpv  # noqa: F401
    except OSError:
        pass
    else:
        return

    class ShutdownError(Exception):
        pass

    def unavailable(name: str) -> type:
        if name.startswith("__"):
            raise AttributeError(name)

        def refuse(self, *args, **kwargs):
            raise OSError(f"libmpv is not installed: mpv.{name} is unavailable")

        return type(name, (), {"__init__": refuse})

    stub = types.ModuleType("mpv")
    stub.ShutdownError = ShutdownError
    stub.__getattr__ = unavailable
    sys.modules["mpv"] = stub


install_mpv_stub_without_libmpv()

# The collection evaluates the skipif conditions (is there a piano? are there engines?) before any fixture: without
# this it would read the machine's real config.toml and decide differently from the test, which runs isolated. Each
# xdist worker inherits the variable from the controller, so only the process that creates the folder removes it.
tests_config_dir: str | None = None
if "ZAPADA_CONFIG_DIR" not in os.environ:
    tests_config_dir = tempfile.mkdtemp(prefix="zapada-tests-config-")
    os.environ["ZAPADA_CONFIG_DIR"] = tests_config_dir


def pytest_unconfigure(config: pytest.Config) -> None:
    if tests_config_dir is not None:
        shutil.rmtree(tests_config_dir, ignore_errors=True)

from zapada.app.ui.main_thread_gc import install_main_thread_collector
from zapada.audio.mix_output import AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE
from zapada.runtime.observed_costs import OBSERVED_COSTS_ENV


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


# Módulos que corren contra lo que no hay en un servidor de CI: motores instalados, GPU, mpv, sfizz o
# Audiveris. Se marcan acá, en un solo lugar, y `pytest -m "not needs_media"` los omite.
MEDIA_MODULES = frozenset({
    "test_app_player", "test_installed_sounds", "test_live_piano_e2e", "test_live_piano_host", "test_pitch_tracking",
    "test_playback_open_e2e", "test_score_tempo_e2e", "test_score_works", "test_video_export", "test_viewers_sweep_e2e",
})


GPU_LOCK_TIMEOUT_SECONDS = 3600


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        module_name = item.module.__name__.rpartition(".")[2]
        if module_name in MEDIA_MODULES:
            item.add_marker(pytest.mark.needs_media)


@pytest.fixture(scope="session")
def gpu_lock_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """El candado de la GPU: el de ZAPADA_GPU_LOCK si está (lo comparten otras corridas y el comando `flock`), y si
    no uno en la carpeta base de pytest que comparten todos los workers de xdist."""
    configured = os.environ.get("ZAPADA_GPU_LOCK")
    if configured:
        return Path(configured)
    return tmp_path_factory.getbasetemp().parent / "gpu.lock"


@pytest.fixture(autouse=True)
def exclusive_gpu(request: pytest.FixtureRequest):
    """Las pruebas marcadas `gpu` toman el candado de la placa mientras corren: con xdist, 2 workers no cargan
    modelos a la vez. Las demás ni lo miran."""
    if request.node.get_closest_marker("gpu") is None:
        yield
        return
    lock_path = request.getfixturevalue("gpu_lock_path")
    with FileLock(lock_path, timeout=GPU_LOCK_TIMEOUT_SECONDS):
        yield

