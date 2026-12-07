"""Carga y corre YourMT3+ (YPTF.MoE+Multi noPS, el modelo del Space mimbres/YourMT3) sobre una pista.

El código del modelo está en vendor_yourmt3 (Apache-2.0, ver su README). Las opciones son las del Space para este
punto de control (`-p 2024 -tk mc13_full_plus_256 -dec multi-t5 -enc perceiver-tf ...`); `update_config` las vuelca en
las configuraciones igual que `model_helper.load_model_checkpoint` del Space, que además arma un Trainer de Lightning
y un registro de wandb que acá no hacen falta. La inferencia es fp32 (la medida en la fase), por lotes de
BATCH_SEGMENTS segmentos de unos 2 s (32767 muestras a 16 kHz).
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

from config.config import shared_cfg  # noqa: E402
from model.init_train import update_config  # noqa: E402
from model.ymt3 import YourMT3  # noqa: E402
from utils.audio import slice_padded_array  # noqa: E402
from utils.event2note import merge_zipped_note_events_and_ties_to_notes  # noqa: E402
from utils.note2event import mix_notes  # noqa: E402
from utils.task_manager import TaskManager  # noqa: E402

BATCH_SEGMENTS = 8
TASK_NAME = "mc13_full_plus_256"
# Cada campo que update_config lee, con el valor de este modelo; None deja el de config.py.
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
    """El modelo con los pesos de `checkpoint` (ya verificados) en `device`, en modo de inferencia."""
    torch.set_float32_matmul_precision("high")
    shared_config, audio_config, model_config = update_config(MODEL_OPTIONS, shared_cfg, stage="test")
    task_manager = TaskManager(task_name=TASK_NAME, max_shift_steps=int(shared_config["TOKENIZER"]["max_shift_steps"]),
                               debug_mode=MODEL_OPTIONS.debug_mode)
    model = YourMT3(audio_cfg=audio_config, model_cfg=model_config, shared_cfg=shared_config, optimizer=None,
                    task_manager=task_manager, eval_subtask_key=MODEL_OPTIONS.eval_subtask_key,
                    write_output_dir=None)
    state = torch.load(checkpoint, map_location="cpu", weights_only=False)["state_dict"]
    # Este punto de control no usa la capa de cambio de tono (noPS): sus claves, si están, se descartan como en el Space.
    model.load_state_dict({key: value for key, value in state.items() if "pitchshift" not in key}, strict=False)
    return model.to(device).eval()


def read_audio(model: YourMT3, audio_path: Path) -> np.ndarray:
    """La pista en mono a la frecuencia del modelo: forma (1, muestras)."""
    samples, sample_rate = soundfile.read(str(audio_path), dtype="float32", always_2d=True)
    mono = torch.from_numpy(samples.mean(axis=1, keepdims=True).T.copy())
    return torchaudio.functional.resample(mono, sample_rate, model.audio_cfg["sample_rate"]).numpy()


def slice_segments(model: YourMT3, audio: np.ndarray) -> torch.Tensor:
    """Los segmentos que el modelo transcribe de a uno: forma (segmentos, 1, muestras por segmento)."""
    frames = model.audio_cfg["input_frames"]
    return torch.from_numpy(slice_padded_array(audio, frames, frames).astype("float32")).unsqueeze(1)


def transcribe_segments(model: YourMT3, segments: torch.Tensor, device: str,
                        on_batch: Callable[[int, int], None]) -> list:
    """Las notas de todos los segmentos. `on_batch(hechos, total)` informa cada lote terminado."""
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
