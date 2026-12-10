"""Lo que depende del sistema operativo, con la plataforma simulada: bibliotecas nativas, carpeta de proxies, tiempo
real del audio y candados de archivo. Cada prueba corre en cualquier sistema (monkeypatch de sys.platform)."""
from __future__ import annotations

import builtins
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from filelock import FileLock, Timeout

from zapada.audio import audio_output, rubberband, sfizz_library
from zapada.runtime import observed_costs
from zapada.runtime.model_downloads import ModelFile, download_model_file


def test_libsfizz_se_busca_con_el_nombre_de_cada_plataforma(tmp_path):
    programs, libraries = tmp_path / "bin", tmp_path / "lib"
    linux = sfizz_library.libsfizz_candidates("linux", programs, libraries)
    assert linux == (libraries / "libsfizz.so.1", libraries / "libsfizz.so")
    mac = sfizz_library.libsfizz_candidates("darwin", programs, libraries)
    assert [path.name for path in mac] == ["libsfizz.1.dylib", "libsfizz.dylib"]
    windows = sfizz_library.libsfizz_candidates("win32", programs, libraries)
    assert {path.parent.name for path in windows} == {"bin", "lib"}
    assert [path.name for path in windows[:2]] == ["sfizz.dll", "libsfizz.dll"]


def test_libsfizz_prefiere_la_variable_y_si_apunta_a_nada_no_busca_otra(tmp_path, monkeypatch):
    library = tmp_path / "mi-sfizz.so"
    library.write_bytes(b"")
    assert sfizz_library.find_libsfizz({sfizz_library.LIBSFIZZ_ENV: str(library)}) == library
    monkeypatch.setattr(sfizz_library.ctypes.util, "find_library", lambda name: pytest.fail("no debía buscar"))
    assert sfizz_library.find_libsfizz({sfizz_library.LIBSFIZZ_ENV: str(tmp_path / "falta.so")}) is None


def test_libsfizz_cae_en_la_busqueda_del_sistema(tmp_path, monkeypatch):
    monkeypatch.setattr(sfizz_library, "libsfizz_candidates", lambda *arguments: (tmp_path / "no.so",))
    monkeypatch.setattr(sfizz_library.ctypes.util, "find_library",
                        lambda name: "libsfizz.so.1" if name == "sfizz" else None)
    assert sfizz_library.find_libsfizz({}) == Path("libsfizz.so.1")
    monkeypatch.setattr(sfizz_library.ctypes.util, "find_library", lambda name: None)
    assert sfizz_library.find_libsfizz({}) is None


@pytest.mark.parametrize(("platform", "first_name"),
                         [("linux", "librubberband.so.3"), ("darwin", "librubberband.3.dylib"),
                                                      ("win32", "rubberband.dll")])
def test_rubberband_prueba_la_variable_el_sistema_y_los_nombres_de_la_plataforma(platform, first_name, monkeypatch):
    monkeypatch.setattr(rubberband.ctypes.util, "find_library", lambda name: "del-sistema")
    candidates = rubberband.library_candidates({rubberband.LIBRARY_ENV: "/mi/lib"}, platform)
    assert candidates[:3] == ["/mi/lib", "del-sistema", first_name]
    monkeypatch.setattr(rubberband.ctypes.util, "find_library", lambda name: None)
    assert rubberband.library_candidates({}, platform)[0] == first_name


def test_proxies_van_a_la_cache_del_sistema_y_se_cambian_por_variable(tmp_path):
    code = "from zapada.runtime import locations; print(locations.proxies_dir())"
    environment = {key: value for key, value in os.environ.items() if key != "ZAPADA_PROXY_ROOT"}
    environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    environment["ZAPADA_CACHE_DIR"] = str(tmp_path / "cache")
    custom = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                            env={**environment, "ZAPADA_PROXY_ROOT": str(tmp_path)}).stdout.strip()
    assert custom == str(tmp_path)
    default = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                             env=environment).stdout.strip()
    assert Path(default) == tmp_path / "cache" / "proxies"


def test_el_tope_de_tiempo_real_solo_se_aplica_donde_existe_resource(monkeypatch):
    real_import = builtins.__import__

    def without_resource(name, *arguments, **keywords):
        if name == "resource":
            raise ImportError("sin resource (Windows)")
        return real_import(name, *arguments, **keywords)

    monkeypatch.setattr(builtins, "__import__", without_resource)
    assert audio_output.limit_realtime_cpu() is False


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_RTTIME es de Linux")
def test_el_tope_de_tiempo_real_se_fija_en_linux():
    """En un proceso aparte: bajar el límite duro no se puede deshacer."""
    code = ("import resource; from zapada.audio import audio_output; "
            "print(audio_output.limit_realtime_cpu(500000), resource.getrlimit(resource.RLIMIT_RTTIME))")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")})
    assert result.stdout.strip() == "True (500000, 500000)"


def test_sin_sched_fifo_el_hilo_sigue_con_prioridad_normal(monkeypatch):
    monkeypatch.delattr(audio_output.os, "sched_setscheduler", raising=False)
    assert audio_output.make_thread_realtime(1) == audio_output.NORMAL_SCHEDULING


def test_los_candados_de_archivo_se_excluyen_entre_hilos_y_procesos(tmp_path):
    path = tmp_path / "gpu.lock"
    held = FileLock(path)
    held.acquire()
    other = FileLock(path)
    with pytest.raises(Timeout):
        other.acquire(blocking=False)
    held.release()
    other.acquire(blocking=False)
    other.release()


@pytest.mark.skipif(sys.platform == "win32", reason="flock(1) es de POSIX")
def test_el_candado_de_la_gpu_convive_con_el_flock_externo(tmp_path):
    """La cola y las corridas manuales (`flock archivo orden`) tienen que excluirse entre sí."""
    path = tmp_path / "gpu.lock"
    holder = subprocess.Popen(["flock", str(path), "sleep", "2"])
    try:
        for _ in range(50):
            if path.exists():
                break
            threading.Event().wait(0.05)
        threading.Event().wait(0.3)
        with pytest.raises(Timeout):
            FileLock(path).acquire(blocking=False)
    finally:
        holder.wait()
    lock = FileLock(path)
    lock.acquire(blocking=False)
    lock.release()


def test_varias_sesiones_registran_costos_a_la_vez_sin_perder_ninguno(tmp_path):
    path = tmp_path / "costs.json"
    threads = [threading.Thread(target=observed_costs.record_observed_peak,
                                args=(f"paso-{number}", number, number, 1.0, path))
               for number in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(observed_costs.read_observed_peaks(path)) == sorted(f"paso-{number}" for number in range(12))


def test_una_descarga_escribe_por_trozos_sin_pwrite(tmp_path, monkeypatch):
    """os.pwrite no existe en Windows: la descarga paralela tiene que andar sin él."""
    import hashlib
    import http.server
    import socketserver

    content = os.urandom(300_000)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            start, end = 0, len(content) - 1
            header = self.headers.get("Range")
            if header:
                start, _, last = header.removeprefix("bytes=").partition("-")
                start, end = int(start), int(last) if last else end
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(content)}")
            else:
                self.send_response(200)
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            self.wfile.write(content[start:end + 1])

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()

        def log_message(self, *arguments):
            return

    monkeypatch.delattr(os, "pwrite", raising=False)
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_address[1]}/modelo.bin"
        model_file = ModelFile("modelo.bin", hashlib.sha256(content).hexdigest(), len(content), (url,))
        target = download_model_file(model_file, tmp_path, lambda done, total: None, 4)
        server.shutdown()
    assert target.read_bytes() == content


def test_the_realtime_cpu_limit_is_clamped_to_the_hard_limit_and_failures_do_not_kill_the_process(monkeypatch):
    calls: list[tuple[int, int]] = []

    class FakeResource:
        RLIMIT_RTTIME = 15
        RLIM_INFINITY = -1
        hard = 100_000

        @classmethod
        def getrlimit(cls, _limit):
            return (0, cls.hard)

        @classmethod
        def setrlimit(cls, _limit, values):
            calls.append(values)

    monkeypatch.setitem(sys.modules, "resource", FakeResource)
    assert audio_output.limit_realtime_cpu(500_000) is True
    assert calls == [(100_000, 100_000)]

    def refuse(_limit, _values):
        raise ValueError("current limit exceeds maximum limit")

    monkeypatch.setattr(FakeResource, "setrlimit", staticmethod(refuse))
    assert audio_output.limit_realtime_cpu() is False
