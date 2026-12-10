"""Constants of the 53-head Mega over "others" (MEGA-02, MEGA-03, MEGA-12, PERF-04, OSS-06).

No heavy dependencies: the model (torch) lives in mega_model.py and is only imported when separating. The stage and the
tests of the app environment use this part.
"""
from __future__ import annotations

import numpy as np

from zapada.runtime import resource_budget
from zapada.runtime.model_downloads import load_models

# The Mega weights (origin, sha256, size and license) are in zapada/runtime/separation_models.json; downloading and
# verifying them is zapada.runtime.model_downloads (OSS-06). They are never downloaded from third-party mirrors and the
# per-head Hugging Face checkpoints (unlicensed) are not used.
MEGA_MODEL_ID = "mvsep-mega-53"
MEGA_CHECKPOINT = load_models()[MEGA_MODEL_ID].weights
MEGA_CHECKPOINT_NAME = MEGA_CHECKPOINT.name
MEGA_CHECKPOINT_SHA256 = MEGA_CHECKPOINT.sha256
MEGA_CONFIG_NAME = next(model_file.name for model_file in load_models()[MEGA_MODEL_ID].files
                        if model_file is not MEGA_CHECKPOINT)
PASS_SIZE = resource_budget.MEGA_BASE_PASS_SIZE


# Guitar heads: requested only as a hidden reference to detect leakage (MEGA-12).
GUITAR_HEADS = ("guitar", "electric-guitar", "acoustic-guitar")
HEAD_LEVEL_FLOOR_DB = -30.0
FADE_RATIO = 10


def windowing_array(window_size: int, fade_size: int) -> np.ndarray:
    """Window with a linear rise at the start and fall at the end (the one MSST uses for generic inference)."""
    window = np.ones(window_size, dtype=np.float32)
    window[:fade_size] = np.linspace(0, 1, fade_size, dtype=np.float32)
    window[-fade_size:] = np.linspace(1, 0, fade_size, dtype=np.float32)
    return window
