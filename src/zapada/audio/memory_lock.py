"""Keeping the audio process's memory in RAM: a page the audio callback touches that was swapped out costs a disk read
inside the callback. Without root this only works within the user's RLIMIT_MEMLOCK, so every call degrades to doing
nothing (and says so in the log) where the system does not allow it. Without Qt.

`lock_process_memory` locks the whole process (mlockall, each page as it is first touched) only when the limit is
unlimited, because a locked process whose limit runs out can no longer map memory. Otherwise `lock_array` locks the
buffers the callback reads (the read-ahead of the tracks), as far as the limit goes."""
from __future__ import annotations

import ctypes
import ctypes.util
import functools
import logging
import sys

import numpy as np

logger = logging.getLogger(__name__)

MCL_CURRENT = 1
MCL_FUTURE = 2
# Linux 4.4+: lock each page when it is first touched, instead of populating every mapping (thread stacks) at once.
MCL_ONFAULT = 4

_state = {"is_process_locked": False, "is_limit_logged": False}


@functools.cache
def _libc() -> ctypes.CDLL | None:
    if not sys.platform.startswith("linux"):
        return None
    name = ctypes.util.find_library("c")
    if name is None:
        return None
    return ctypes.CDLL(name, use_errno=True)


def is_memlock_unlimited() -> bool:
    """Whether RLIMIT_MEMLOCK lets this process lock any amount (raising its soft limit to the hard one if needed)."""
    try:
        import resource
    except ImportError:
        return False
    soft, hard = resource.getrlimit(resource.RLIMIT_MEMLOCK)
    if soft == resource.RLIM_INFINITY:
        return True
    if hard != resource.RLIM_INFINITY:
        return False
    try:
        resource.setrlimit(resource.RLIMIT_MEMLOCK, (hard, hard))
    except (ValueError, OSError) as error:
        logger.warning("Could not raise the locked memory limit: %s", error)
        return False
    return True


def lock_process_memory() -> bool:
    """Locks the pages of the process, present and future, as they are touched (Linux with an unlimited
    RLIMIT_MEMLOCK); returns whether it did."""
    libc = _libc()
    if libc is None:
        logger.info("No process memory lock on %s: only the read-ahead buffers are locked where possible",
                    sys.platform)
        return False
    if not is_memlock_unlimited():
        logger.info("The locked memory limit is finite: only the read-ahead buffers are locked, as far as it goes")
        return False
    if libc.mlockall(MCL_CURRENT | MCL_FUTURE | MCL_ONFAULT) != 0:
        error = ctypes.get_errno()
        logger.warning("Could not lock the audio process in memory: errno %d", error)
        return False
    _state["is_process_locked"] = True
    return True


def lock_array(array: np.ndarray) -> int:
    """Locks the pages of an array in RAM; returns the bytes locked (0 where the system does not allow it). With the
    whole process locked it is already done."""
    if _state["is_process_locked"]:
        return array.nbytes
    libc = _libc()
    if libc is None or array.nbytes == 0:
        return 0
    address = ctypes.c_void_p(array.ctypes.data)
    if libc.mlock(address, ctypes.c_size_t(array.nbytes)) != 0:
        if not _state["is_limit_logged"]:
            _state["is_limit_logged"] = True
            logger.info("The locked memory limit is reached (errno %d): further read-ahead buffers are not locked",
                        ctypes.get_errno())
        return 0
    return array.nbytes


def unlock_array(array: np.ndarray) -> None:
    """Gives back the lock of an array before it is freed, so the memory the allocator keeps does not stay locked."""
    if _state["is_process_locked"]:
        return
    libc = _libc()
    if libc is not None and array.nbytes:
        libc.munlock(ctypes.c_void_p(array.ctypes.data), ctypes.c_size_t(array.nbytes))
