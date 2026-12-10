"""Loads and runs YourMT3+ (YPTF.MoE+Multi noPS, the model of the mimbres/YourMT3 Space) over a track.

The model code lives in vendor_yourmt3 (Apache-2.0, see its README). The options are those of the Space for this
checkpoint (`-p 2024 -tk mc13_full_plus_256 -dec multi-t5 -enc perceiver-tf ...`); `update_config` pours them into the
configurations just like `model_helper.load_model_checkpoint` of the Space, which also builds a Lightning Trainer and
a wandb logger that are not needed here. Inference is fp32 (as measured in the phase), in batches of BATCH_SEGMENTS
segments of about 2 s (32767 samples at 16 kHz).
"""
from __future__ import annotations

import sys
from argparse import Namespace
from collections.abc import Callable
from pathlib import Path

import numpy as np
import soundfile
import torch
import torchaudio

VENDOR_DIR = Path(__file__).resolve().parent / "vendor_yourmt3"
sys.path.insert(0, str(VENDOR_DIR))

from config.config import shared_cfg
from model.init_train import update_config
from model.ymt3 import YourMT3
from utils.audio import slice_padded_array
from utils.event2note import merge_zipped_note_events_and_ties_to_notes
from utils.note2event import mix_notes
from utils.task_manager import TaskManager

BATCH_SEGMENTS = 8
TASK_NAME = "mc13_full_plus_256"
# Every field update_config reads, with the value of this model; None keeps the one of config.py.
MODEL_OPTIONS = Namespace(
    audio_codec="spec", hop_length=300, n_mels=None, input_frames=None, sca_use_query_residual=True,
    encoder_type="perceiver-tf", decoder_type="multi-t5", pre_encoder_type="default", pre_decoder_type="default",
    conv_out_channels=None, task_cond_encoder=True, task_cond_decoder=True, d_feat=None, pretrained=False,
    base_name="google/t5-v1_1-small", encoder_position_encoding_type="rope", decoder_position_encoding_type="default",
    tie_word_embedding=None, event_length=None, d_latent=None, num_latents=26, perceiver_tf_d_model=None,
    num_perceiver_tf_blocks=None, num_perceiver_tf_local_transformers_per_block=None,
    num_perceiver_tf_temporal_transformers_per_block=None, attention_to_channel=True, layer_norm_type=None,
    ff_layer_type="moe", ff_widening_factor=4, moe_num_experts=8, moe_topk=2, hidden_act="silu", rotary_type=None,
    rope_apply_to_keys=None, rope_partial_pe=True, decoder_ff_layer_type=None, decoder_ff_widening_factor=None,
    eval_subtask_key="default", debug_mode=False, test_pitch_shift=None)


def load_model(checkpoint: Path, device: str) -> YourMT3:
    """The model with the weights of `checkpoint` (already verified) on `device`, in inference mode."""
    torch.set_float32_matmul_precision("high")
    shared_config, audio_config, model_config = update_config(MODEL_OPTIONS, shared_cfg, stage="test")
    task_manager = TaskManager(task_name=TASK_NAME, max_shift_steps=int(shared_config["TOKENIZER"]["max_shift_steps"]),
                               debug_mode=MODEL_OPTIONS.debug_mode)
    model = YourMT3(audio_cfg=audio_config, model_cfg=model_config, shared_cfg=shared_config, optimizer=None,
                    task_manager=task_manager, eval_subtask_key=MODEL_OPTIONS.eval_subtask_key,
                    write_output_dir=None)
    # The checkpoint embeds pickled objects (a TaskManager), so weights_only=True fails; it is trusted because its
    # sha256 is pinned in separation_models.json and verified on download.
    state = torch.load(checkpoint, map_location="cpu", weights_only=False)["state_dict"]
    # This checkpoint does not use the pitch-shift layer (noPS): its keys, if present, are dropped as in the Space.
    model.load_state_dict({key: value for key, value in state.items() if "pitchshift" not in key}, strict=False)
    return model.to(device).eval()


def read_audio(model: YourMT3, audio_path: Path) -> np.ndarray:
    """The track in mono at the model sample rate: shape (1, samples)."""
    samples, sample_rate = soundfile.read(str(audio_path), dtype="float32", always_2d=True)
    mono = torch.from_numpy(samples.mean(axis=1, keepdims=True).T.copy())
    return torchaudio.functional.resample(mono, sample_rate, model.audio_cfg["sample_rate"]).numpy()


def slice_segments(model: YourMT3, audio: np.ndarray) -> torch.Tensor:
    """The segments the model transcribes one by one: shape (segments, 1, samples per segment)."""
    frames = model.audio_cfg["input_frames"]
    return torch.from_numpy(slice_padded_array(audio, frames, frames).astype("float32")).unsqueeze(1)


def transcribe_segments(model: YourMT3, segments: torch.Tensor, device: str,
                        on_batch: Callable[[int, int], None]) -> list:
    """The notes of all segments. `on_batch(done, total)` reports each finished batch."""
    frames, sample_rate = model.audio_cfg["input_frames"], model.audio_cfg["sample_rate"]
    total = segments.shape[0]
    tokens = []
    with torch.no_grad():
        for first in range(0, total, BATCH_SEGMENTS):
            batch = segments[first:first + BATCH_SEGMENTS].to(device)
            batch_tokens, _ = model.inference_file(bsz=BATCH_SEGMENTS, audio_segments=batch)
            tokens.extend(batch_tokens)
            on_batch(min(first + BATCH_SEGMENTS, total), total)
    starts = [frames * index / sample_rate for index in range(total)]
    channel_notes = []
    for channel in range(model.task_manager.num_decoding_channels):
        arrays = [array[:, channel, :] for array in tokens]
        zipped, _, _ = model.task_manager.detokenize_list_batches(arrays, starts, return_events=True)
        notes, _ = merge_zipped_note_events_and_ties_to_notes(zipped)
        channel_notes.append(notes)
    return mix_notes(channel_notes)
