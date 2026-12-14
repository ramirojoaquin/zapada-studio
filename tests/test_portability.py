"""What depends on the operating system, with the platform simulated: native libraries, proxies folder, audio
realtime and file locks. Each test runs on any system (monkeypatch of sys.platform)."""
from __future__ import annotations

import builtins
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from filelock import FileLock, Timeout

from zapada.audio import audio_output, sfizz_library, stretch
from zapada.runtime import observed_costs
from zapada.runtime.model_downloads import ModelFile, download_model_file


def test_libsfizz_is_searched_with_the_name_of_each_platform(tmp_path):
    programs, libraries = tmp_path / "bin", tmp_path / "lib"
    linux = sfizz_library.libsfizz_candidates("linux", programs, libraries)
    assert linux == (libraries / "libsfizz.so.1", libraries / "libsfizz.so")
    mac = sfizz_library.libsfizz_candidates("darwin", programs, libraries)
    assert [path.name for path in mac] == ["libsfizz.1.dylib", "libsfizz.dylib"]
    windows = sfizz_library.libsfizz_candidates("win32", programs, libraries)
    assert {path.parent.name for path in windows} == {"bin", "lib"}
    assert [path.name for path in windows[:2]] == ["sfizz.dll", "libsfizz.dll"]


def test_libsfizz_prefers_the_variable_and_if_it_points_to_nothing_it_does_not_look_for_another(tmp_path, monkeypatch):
    library = tmp_path / "my-sfizz.so"
    library.write_bytes(b"")
    assert sfizz_library.find_libsfizz({sfizz_library.LIBSFIZZ_ENV: str(library)}) == library
    monkeypatch.setattr(sfizz_library.ctypes.util, "find_library", lambda name: pytest.fail("must not search"))
    assert sfizz_library.find_libsfizz({sfizz_library.LIBSFIZZ_ENV: str(tmp_path / "missing.so")}) is None


def test_libsfizz_falls_back_to_the_system_search(tmp_path, monkeypatch):
    monkeypatch.setattr(sfizz_library, "libsfizz_candidates", lambda *arguments: (tmp_path / "no.so",))
    monkeypatch.setattr(sfizz_library.ctypes.util, "find_library",
                        lambda name: "libsfizz.so.1" if name == "sfizz" else None)
    assert sfizz_library.find_libsfizz({}) == Path("libsfizz.so.1")
    monkeypatch.setattr(sfizz_library.ctypes.util, "find_library", lambda name: None)
    assert sfizz_library.find_libsfizz({}) is None


@pytest.mark.parametrize(("platform", "name"),
                         [("linux", "libzapada-stretch.so"), ("darwin", "libzapada-stretch.dylib"),
                          ("win32", "zapada-stretch.dll")])
def test_stretch_tries_the_variable_the_libraries_folder_the_checkout_and_the_system(platform, name, monkeypatch,
                                                                                      tmp_path):
    monkeypatch.setattr(stretch.ctypes.util, "find_library", lambda stem: "from-system")
    candidates = stretch.library_candidates({stretch.LIBRARY_ENV: "/my/lib"}, platform, tmp_path)
    assert candidates == ["/my/lib", str(tmp_path / name), str(stretch.CHECKOUT_BUILD_DIR / name), "from-system"]
    monkeypatch.setattr(stretch.ctypes.util, "find_library", lambda stem: None)
    assert stretch.library_candidates({}, platform, tmp_path) == [str(tmp_path / name),
                                                                   str(stretch.CHECKOUT_BUILD_DIR / name)]


def test_proxies_go_to_the_system_cache_and_are_changed_by_variable(tmp_path):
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


def test_the_realtime_cap_is_only_applied_where_resource_exists(monkeypatch):
    real_import = builtins.__import__

    def without_resource(name, *arguments, **keywords):
        if name == "resource":
            raise ImportError("no resource module (Windows)")
        return real_import(name, *arguments, **keywords)

    monkeypatch.setattr(builtins, "__import__", without_resource)
    assert audio_output.limit_realtime_cpu() is False


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_RTTIME is Linux only")
def test_the_realtime_cap_is_set_on_linux():
    """In a separate process: lowering the hard limit cannot be undone."""
    code = ("import resource; from zapada.audio import audio_output; "
            "print(audio_output.limit_realtime_cpu(500000), resource.getrlimit(resource.RLIMIT_RTTIME))")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")})
    assert result.stdout.strip() == "True (500000, 500000)"


def test_without_sched_fifo_the_thread_keeps_normal_priority(monkeypatch):
    monkeypatch.delattr(audio_output.os, "sched_setscheduler", raising=False)
    assert audio_output.make_thread_realtime(1) == audio_output.NORMAL_SCHEDULING


def test_the_file_locks_exclude_each_other_between_threads_and_processes(tmp_path):
    path = tmp_path / "gpu.lock"
    held = FileLock(path)
    held.acquire()
    other = FileLock(path)
    with pytest.raises(Timeout):
        other.acquire(blocking=False)
    held.release()
    other.acquire(blocking=False)
    other.release()


# A process that holds flock(2) on the file for 2 seconds, as `flock file command` (util-linux) does; macOS lacks the
# command but not the call.
FLOCK_HOLDER = "import fcntl, sys, time; f = open(sys.argv[1], 'a'); fcntl.flock(f, fcntl.LOCK_EX); time.sleep(2)"


@pytest.mark.skipif(sys.platform == "win32", reason="flock(2) is POSIX only")
def test_the_gpu_lock_coexists_with_the_external_flock(tmp_path):
    """The queue and the manual runs (`flock file command`) have to exclude each other."""
    path = tmp_path / "gpu.lock"
    holder = subprocess.Popen([sys.executable, "-c", FLOCK_HOLDER, str(path)])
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


def test_several_sessions_record_costs_at_once_without_losing_any(tmp_path):
    path = tmp_path / "costs.json"
    threads = [threading.Thread(target=observed_costs.record_observed_peak,
                                args=(f"step-{number}", number, number, 1.0, path))
               for number in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(observed_costs.read_observed_peaks(path)) == sorted(f"step-{number}" for number in range(12))


def test_a_download_writes_in_chunks_without_pwrite(tmp_path, monkeypatch):
    """os.pwrite does not exist on Windows: the parallel download has to work without it."""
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
        url = f"http://127.0.0.1:{server.server_address[1]}/model.bin"
        model_file = ModelFile("model.bin", hashlib.sha256(content).hexdigest(), len(content), (url,))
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
