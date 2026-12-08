"""Arranque real de la app por su punto de entrada (`python -m zapada app`), sin ventana: todos los paquetes se importan,
la ventana principal se arma, el bucle de eventos corre y el piano en vivo termina de cargar (o avisa que no está), sin
ningún error en el camino."""
import os
import subprocess
import sys
import time
from pathlib import Path

from zapada.app.player.mix_output import AUDIO_DEVICE_ENV, NULL_AUDIO_DEVICE

STARTUP_LIMIT_SECONDS = 60
POLL_SECONDS = 0.2
# El piano en vivo empieza a cargar recién después de mostrar la ventana; cualquiera de sus 2 avisos dice que la app
# llegó al bucle de eventos.
READY_MARKERS = ("Piano en vivo listo", "Piano en vivo no disponible")
ERROR_MARKERS = ("Traceback", " ERROR ", " CRITICAL ")


def test_la_app_arranca_por_su_punto_de_entrada_sin_errores(tmp_path: Path):
    environment = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        # QSettings (preferencias de la app) y las ubicaciones de Zapada Studio, en carpetas de la prueba.
        "XDG_CONFIG_HOME": str(tmp_path / "xdg-config"),
        "ZAPADA_CONFIG_DIR": str(tmp_path / "config"),
        "ZAPADA_CACHE_DIR": str(tmp_path / "cache"),
        "ZAPADA_LIBRARY_DIR": str(tmp_path / "library"),
        AUDIO_DEVICE_ENV: NULL_AUDIO_DEVICE,
    }
    log_path = tmp_path / "stderr.log"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, "-m", "zapada", "app"], cwd=tmp_path, env=environment,
                                   stdout=subprocess.DEVNULL, stderr=log)
        try:
            deadline = time.monotonic() + STARTUP_LIMIT_SECONDS
            output = ""
            while time.monotonic() < deadline and process.poll() is None:
                output = log_path.read_text(encoding="utf-8", errors="replace")
                if any(marker in output for marker in READY_MARKERS):
                    break
                time.sleep(POLL_SECONDS)
            is_running = process.poll() is None
        finally:
            process.terminate()
            process.wait(timeout=30)
    output = log_path.read_text(encoding="utf-8", errors="replace")
    assert is_running, f"la app terminó sola al arrancar:\n{output}"
    assert any(marker in output for marker in READY_MARKERS), f"la app no llegó a mostrar la ventana:\n{output}"
    # Sin el piano instalado, su aviso sale como error y es esperable: no cuenta.
    errors = [line for line in output.splitlines()
              if any(marker in line for marker in ERROR_MARKERS) and not any(ready in line for ready in READY_MARKERS)]
    assert not errors, output
