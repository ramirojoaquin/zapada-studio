"""Un torch simulado por backend, para probar la detección y el presupuesto sin tener la GPU."""
import types


class FakeAccelerator:
    """El módulo de torch de una GPU (`torch.cuda`, `torch.xpu`): disponibilidad, memoria y caché."""

    def __init__(self, is_available: bool, free_bytes: int = 0, total_bytes: int = 0) -> None:
        self._is_available = is_available
        self.free_bytes = free_bytes
        self.total_bytes = total_bytes
        self.is_cache_emptied = False

    def is_available(self) -> bool:
        return self._is_available

    def mem_get_info(self) -> tuple[int, int]:
        return self.free_bytes, self.total_bytes

    def max_memory_allocated(self) -> int:
        return 3 * (1 << 20)

    def empty_cache(self) -> None:
        self.is_cache_emptied = True


class FakeTorch:
    """Un torch simulado por backend: `cuda` (NVIDIA), `rocm` (cuda con torch.version.hip), `xpu`, `mps` o `cpu`."""

    def __init__(self, backend: str = "cpu") -> None:
        is_cuda_api = backend in ("cuda", "rocm")
        self.cuda = FakeAccelerator(is_cuda_api, 6 << 30, 8 << 30)
        self.xpu = FakeAccelerator(backend == "xpu", 10 << 30, 16 << 30)
        self.version = types.SimpleNamespace(hip="7.14" if backend == "rocm" else None)
        self.backends = types.SimpleNamespace(mps=FakeAccelerator(backend == "mps"))
        # torch.mps no tiene mem_get_info ni max_memory_allocated: Apple comparte la memoria con el sistema.
        self.mps = types.SimpleNamespace(empty_cache=lambda: None)
        self.threads = 0

    def set_num_threads(self, count: int) -> None:
        self.threads = count
