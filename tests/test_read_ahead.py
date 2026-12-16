"""Read-ahead of the mixer's tracks: the callback copies frames decoded by another thread, the A of the loop and the
target of a jump are decoded before they are needed, and what comes out is the same as reading the file."""
import numpy as np
import soundfile

from zapada.audio.mix_pipeline import MixPipeline
from zapada.audio.read_ahead import CHUNK_FRAMES, JUMP_HEAD, LOOP_HEAD, ReadAhead
from zapada.audio.track_mix import StemSource

RATE = 8000


class ArrayTrack:
    """A track decoded from an array; it counts the decodes."""

    def __init__(self, name: str, frames: int, channels: int = 2) -> None:
        self.name = name
        self.channels = channels
        self.frames = frames
        self.audio = np.random.default_rng(len(name)).standard_normal((frames, channels)).astype(np.float32)
        self.decodes = 0

    def decode_into(self, start_frame: int, out: np.ndarray) -> int:
        self.decodes += 1
        count = min(len(out), self.frames - start_frame)
        out[:count] = self.audio[start_frame:start_frame + count]
        return count

    def expected(self, start: int, count: int) -> np.ndarray:
        block = np.zeros((2, count), dtype=np.float32)
        frames = self.audio[start:start + count]
        block[:, :len(frames)] = frames.T if self.channels == 2 else np.vstack([frames[:, 0], frames[:, 0]])
        return block


def fill_until_idle(read_ahead: ReadAhead) -> None:
    while read_ahead.fill():
        pass


def test_sequential_reads_come_from_the_ring_decoded_ahead():
    track = ArrayTrack("bass", RATE * 10)
    read_ahead = ReadAhead([track], RATE)
    buffer = read_ahead.buffers["bass"]
    fill_until_idle(read_ahead)
    position = 0
    for _ in range(200):
        block = buffer.read(position, 1024)
        assert np.array_equal(block, track.expected(position, 1024))
        position += 1024
        fill_until_idle(read_ahead)
    assert buffer.misses == 0
    assert position > buffer._capacity
    read_ahead.close()


def test_a_read_nobody_decoded_is_decoded_in_place_with_the_same_frames():
    track = ArrayTrack("voice", RATE * 4, channels=1)
    read_ahead = ReadAhead([track], RATE)
    buffer = read_ahead.buffers["voice"]
    assert np.array_equal(buffer.read(RATE, 512), track.expected(RATE, 512))
    assert buffer.misses == 1
    assert np.array_equal(buffer.read(RATE + 512, 512), track.expected(RATE + 512, 512))
    assert buffer.misses == 1
    past_the_end = buffer.read(track.frames - 100, 512)
    assert np.array_equal(past_the_end, track.expected(track.frames - 100, 512))
    read_ahead.close()


def test_the_loop_start_and_a_jump_target_are_decoded_before_the_callback_reads_them():
    track = ArrayTrack("drums", RATE * 20)
    read_ahead = ReadAhead([track], RATE)
    buffer = read_ahead.buffers["drums"]
    fill_until_idle(read_ahead)
    loop_start, jump = 12 * RATE, 7 * RATE
    read_ahead.load_head(LOOP_HEAD, loop_start)
    read_ahead.load_head(JUMP_HEAD, jump)
    decodes = track.decodes
    for start in (loop_start, jump):
        assert np.array_equal(buffer.read(start, 1024), track.expected(start, 1024))
    assert buffer.misses == 0 and track.decodes == decodes
    # The reader goes on from where the head ends, so the lap continues without decoding in the callback.
    position = jump + 1024
    for _ in range(40):
        fill_until_idle(read_ahead)
        assert np.array_equal(buffer.read(position, 1024), track.expected(position, 1024))
        position += 1024
    assert buffer.misses == 0
    read_ahead.close()


def test_the_reader_thread_keeps_the_ring_ahead_on_its_own():
    track = ArrayTrack("piano", RATE * 6)
    read_ahead = ReadAhead([track], RATE)
    read_ahead.start()
    buffer = read_ahead.buffers["piano"]
    deadline = 200
    while buffer._ring_end < CHUNK_FRAMES and deadline:
        read_ahead._wake.wait(0.01)
        deadline -= 1
    assert buffer._ring_end >= CHUNK_FRAMES
    assert np.array_equal(buffer.read(0, 1024), track.expected(0, 1024)) and buffer.misses == 0
    read_ahead.close()
    assert read_ahead._thread is None


def test_the_live_mix_with_read_ahead_sounds_the_same_as_reading_the_files(tmp_path):
    rng = np.random.default_rng(3)
    paths = {}
    for name in ("vocals", "bass"):
        paths[name] = tmp_path / f"{name}.flac"
        soundfile.write(str(paths[name]), 0.2 * rng.standard_normal((RATE * 3, 2)), RATE, subtype="PCM_24")

    def render(is_read_ahead: bool, loop: tuple[int, int] | None) -> np.ndarray:
        sources = {name: StemSource(name, path, RATE) for name, path in paths.items()}
        pipeline = MixPipeline(sources, RATE, RATE * 3, speed=0.8)
        if is_read_ahead:
            pipeline.start_read_ahead()
            pipeline.prefetch_loop(None if loop is None else loop[0])
        if loop is not None:
            pipeline.set_loop(*loop)
        blocks = [pipeline.read(512) for _ in range(80)]
        pipeline.close()
        return np.concatenate(blocks, axis=1)

    for loop in (None, (RATE // 2, RATE)):
        assert np.allclose(render(True, loop), render(False, loop), atol=1e-6)
