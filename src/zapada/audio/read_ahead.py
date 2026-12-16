"""Read-ahead of the mixer's tracks: a background thread decodes every track ahead of what the audio callback reads, so
the callback only copies frames that are already decoded and never waits for the disk. Without Qt.

Why: decoding a 16384-frame FLAC block inside the callback took 15 to 110 ms on a machine under memory pressure (the
page cache of the tracks is evicted, so each read goes to the disk and waits for the kernel to free memory), while a
512-frame block lasts 10.7 ms: the buffer ran dry and playback stuttered.

Each track has a ring of decoded frames that follows the playback cursor (the frame the callback asked for last) and
two heads decoded before a jump reaches the callback: the A of the A-B loop (every lap goes back there) and the target
of a jump the app asked for (decoded in the order thread, before the jump is applied). The buffers are allocated and
touched once, and locked in memory where the system allows it, so a lap or a jump does not fault on swapped pages. A
read that finds its frames nowhere (the reader fell behind) decodes them in place, as before."""
from __future__ import annotations

import logging
import threading
from collections.abc import Iterable
from typing import Protocol

import numpy as np

from zapada.audio.audio_output import NORMAL_SCHEDULING, make_thread_realtime
from zapada.audio.memory_lock import lock_array, unlock_array

logger = logging.getLogger(__name__)

AHEAD_SECONDS = 2.0
HEAD_SECONDS = 0.75
CHUNK_FRAMES = 8192
# A read the reader did not cover decodes at least this much in place, so the next blocks find it already decoded.
MISS_FRAMES = 4096
IDLE_WAIT_SECONDS = 0.02
# Pause after a busy round: the reader runs in real time, and a real-time thread that never sleeps for 200 ms is killed
# by RLIMIT_RTTIME (zapada.audio.audio_output.limit_realtime_cpu).
BUSY_PAUSE_SECONDS = 0.001
# Real-time priority of the reader: below the audio callback (70), above every normal thread, so the reader is not
# preempted by other programs while it holds the GIL the callback is waiting for.
READER_PRIORITY = 60
LOOP_HEAD = "loop"
JUMP_HEAD = "jump"
HEAD_KEYS = (LOOP_HEAD, JUMP_HEAD)
OUTPUT_CHANNELS = 2


class DecodableTrack(Protocol):
    name: str
    channels: int
    frames: int

    def decode_into(self, start_frame: int, out: np.ndarray) -> int: ...


def stereo_block(frames: np.ndarray, channels: int) -> np.ndarray:
    """(2, n) float32 copy of (n, channels) decoded frames: mono is duplicated, extra channels are dropped."""
    if channels == 1:
        return np.vstack([frames[:, 0], frames[:, 0]])
    return np.ascontiguousarray(frames[:, :OUTPUT_CHANNELS].T)


class Span:
    """Decoded frames [start, end) of a track in a preallocated array (a head)."""

    def __init__(self, capacity: int, channels: int) -> None:
        self.data = np.empty((capacity, channels), dtype=np.float32)
        self.data.fill(0.0)
        self.start = 0
        self.end = 0

    def holds(self, start: int, end: int) -> bool:
        return self.start <= start and end <= self.end and self.end > self.start


class TrackBuffer:
    """The decoded frames of one track. The callback reads with the state lock only (a copy); the reader thread and
    the head loads decode with the file lock, outside the state lock, into frames the callback is not reading."""

    def __init__(self, track: DecodableTrack, sample_rate: int, owner: ReadAhead) -> None:
        self.track = track
        self._owner = owner
        self._channels = max(1, track.channels)
        self._ahead = int(AHEAD_SECONDS * sample_rate)
        self._capacity = self._ahead + 2 * CHUNK_FRAMES + MISS_FRAMES
        self._ring = np.empty((self._capacity, self._channels), dtype=np.float32)
        self._ring.fill(0.0)
        self._ring_start = 0
        self._ring_end = 0
        head_frames = int(HEAD_SECONDS * sample_rate)
        # Two arrays per head: a new head is decoded into the idle one and swapped in, so the callback never reads a
        # half-written head.
        self._heads = {key: [Span(head_frames, self._channels), Span(head_frames, self._channels)]
                       for key in HEAD_KEYS}
        self._active = dict.fromkeys(HEAD_KEYS, 0)
        self._state_lock = threading.Lock()
        self._file_lock = threading.Lock()
        self.has_failed = False
        self.locked_bytes = sum(lock_array(array) for array in self._arrays())
        self.misses = 0

    def _arrays(self) -> Iterable[np.ndarray]:
        yield self._ring
        for spans in self._heads.values():
            for span in spans:
                yield span.data

    def release(self) -> None:
        if self.locked_bytes:
            for array in self._arrays():
                unlock_array(array)
            self.locked_bytes = 0

    def _head(self, key: str) -> Span:
        return self._heads[key][self._active[key]]

    def read(self, start_frame: int, frame_count: int) -> np.ndarray:
        """(2, n) float32 block from start_frame, silence past the end; from the decoded frames when they are there."""
        out = np.zeros((OUTPUT_CHANNELS, frame_count), dtype=np.float32)
        frames = self.track.frames
        if start_frame < 0 or start_frame >= frames or frame_count <= 0:
            return out
        end_frame = min(start_frame + frame_count, frames)
        self._owner.cursor = start_frame
        if self._copy_decoded(start_frame, end_frame, out):
            return out
        self.misses += 1
        self._owner.wake()
        with self._file_lock:
            self._decode_ring_from(start_frame, max(end_frame - start_frame, MISS_FRAMES))
        if not self._copy_decoded(start_frame, end_frame, out):
            raise RuntimeError(f"Frames {start_frame}-{end_frame} of {self.track.name} were not decoded")
        return out

    def _copy_decoded(self, start: int, end: int, out: np.ndarray) -> bool:
        """Copies [start, end) into `out` from the heads and the ring, in as many pieces as they hold (a lap reads the
        end of the loop head and the beginning of the ring in the same block); False if some frame is in neither."""
        with self._state_lock:
            position = start
            while position < end:
                done = self._copy_piece(position, end, out[:, position - start:])
                if done == 0:
                    return False
                position += done
        return True

    def _copy_piece(self, start: int, end: int, out: np.ndarray) -> int:
        """With the state lock held: copies from `start` what one source holds, up to `end`; returns how many."""
        if self._ring_start <= start < self._ring_end:
            count = min(end, self._ring_end) - start
            first = start % self._capacity
            count = min(count, self._capacity - first)
            out[:, :count] = stereo_block(self._ring[first:first + count], self._channels)
            return count
        for key in HEAD_KEYS:
            head = self._head(key)
            if head.start <= start < head.end:
                count = min(end, head.end) - start
                offset = start - head.start
                out[:, :count] = stereo_block(head.data[offset:offset + count], self._channels)
                return count
        return 0

    def _decode_ring_from(self, start: int, count: int) -> None:
        """With the file lock held: the ring starts again at `start` with `count` frames decoded."""
        with self._state_lock:
            self._ring_start = self._ring_end = start
        self._append_to_ring(min(count, self._capacity - CHUNK_FRAMES, self.track.frames - start))

    def _append_to_ring(self, count: int) -> None:
        """With the file lock held: decodes `count` frames after the ring's end, first dropping the oldest frames
        that would be overwritten (they are behind the cursor)."""
        if count <= 0:
            return
        with self._state_lock:
            end = self._ring_end
            self._ring_start = max(self._ring_start, end + count - self._capacity)
        first = end % self._capacity
        head_count = min(count, self._capacity - first)
        done = self.track.decode_into(end, self._ring[first:first + head_count])
        if done == head_count and head_count < count:
            done += self.track.decode_into(end + head_count, self._ring[:count - head_count])
        with self._state_lock:
            self._ring_end = end + done

    def fill_step(self, cursor: int) -> bool:
        """Reader thread: decodes one more chunk if the ring is less than AHEAD_SECONDS ahead of the cursor; returns
        whether it decoded anything."""
        if self.has_failed:
            return False
        with self._file_lock:
            with self._state_lock:
                ring_start, ring_end = self._ring_start, self._ring_end
                heads = [self._head(key) for key in HEAD_KEYS]
            if not ring_start <= cursor <= ring_end:
                # A jump: the ring starts again at the cursor or, if the callback is reading a head, where it ends.
                head = next((head for head in heads if head.start <= cursor < head.end), None)
                restart = head.end if head is not None else cursor
                if ring_start != restart:
                    with self._state_lock:
                        self._ring_start = self._ring_end = ring_start = ring_end = restart
            wanted_end = min(max(cursor, ring_start) + self._ahead, self.track.frames)
            if ring_end >= wanted_end:
                return False
            try:
                self._append_to_ring(min(CHUNK_FRAMES, wanted_end - ring_end))
            except (OSError, RuntimeError) as error:
                logger.error("Reading ahead %s failed, it is read in the audio callback from now on: %s",
                             self.track.name, error)
                self.has_failed = True
                return False
        return True

    def load_head(self, key: str, start_frame: int | None) -> None:
        """Decodes the head `key` from start_frame (None empties it), into the idle array, and swaps it in."""
        with self._file_lock:
            if start_frame is None or not 0 <= start_frame < self.track.frames:
                with self._state_lock:
                    self._head(key).start = self._head(key).end = 0
                return
            with self._state_lock:
                if self._head(key).start == start_frame and self._head(key).end > start_frame:
                    return
            idle = self._heads[key][1 - self._active[key]]
            count = min(len(idle.data), self.track.frames - start_frame)
            done = self.track.decode_into(start_frame, idle.data[:count])
            idle.start, idle.end = start_frame, start_frame + done
            with self._state_lock:
                self._active[key] = 1 - self._active[key]


class ReadAhead:
    """The read-ahead thread of a set of tracks (those of one pipeline). `start` begins it, `close` ends it. With
    `is_realtime` (a real device) the thread asks for real-time priority, below the callback's."""

    def __init__(self, tracks: Iterable[DecodableTrack], sample_rate: int, is_realtime: bool = False) -> None:
        self.cursor = 0
        self._is_realtime = is_realtime
        self.buffers = {track.name: TrackBuffer(track, sample_rate, self) for track in tracks}
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self.scheduling = NORMAL_SCHEDULING

    @property
    def locked_bytes(self) -> int:
        return sum(buffer.locked_bytes for buffer in self.buffers.values())

    @property
    def misses(self) -> int:
        return sum(buffer.misses for buffer in self.buffers.values())

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="mix-read-ahead", daemon=True)
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def load_head(self, key: str, start_frame: int | None) -> None:
        """Decodes the head `key` of every track (in the calling thread, never the audio callback)."""
        for buffer in self.buffers.values():
            buffer.load_head(key, start_frame)
        self.wake()

    def fill(self) -> bool:
        """One round of the reader: a chunk more of each track that needs it; returns whether it decoded anything."""
        cursor = self.cursor
        is_busy = False
        for buffer in self.buffers.values():
            is_busy = buffer.fill_step(cursor) or is_busy
        return is_busy

    def _run(self) -> None:
        if self._is_realtime:
            self.scheduling = make_thread_realtime(threading.get_native_id(), READER_PRIORITY)
        while not self._stop.is_set():
            is_busy = self.fill()
            self._wake.wait(BUSY_PAUSE_SECONDS if is_busy else IDLE_WAIT_SECONDS)
            self._wake.clear()

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        for buffer in self.buffers.values():
            buffer.release()
