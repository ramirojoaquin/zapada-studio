import numpy as np

from zapada.audio.track_peaks import TrackPeaks, level_at


def make_peaks():
    return TrackPeaks(peaks=np.array([0.0, 0.5, 1.0, 0.25], dtype=np.float32), peaks_per_second=4, peak_level=0.8)


def test_level_at_takes_the_loudest_chunk_of_the_window_scaled_by_the_track_peak():
    peaks = make_peaks()
    assert level_at(peaks, 0.25, 0.01) == np.float32(0.5) * 0.8
    assert abs(level_at(peaks, 0.0, 1.0) - 0.8) < 1e-6


def test_level_at_is_zero_outside_the_track():
    peaks = make_peaks()
    assert level_at(peaks, 5.0, 0.033) == 0.0
    assert level_at(peaks, -1.0, 0.033) == 0.0
