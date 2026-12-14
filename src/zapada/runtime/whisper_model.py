"""The Whisper large-v3 model of the lyrics engine, as WhisperX (faster-whisper) loads it: a CTranslate2 folder.

It is the `Systran/faster-whisper-large-v3` repository at a pinned revision, downloaded with the models downloader
(ranges over several connections, sha256 before a file is kept) into a plain folder of the Hugging Face location
(`<HF_HOME>/faster-whisper-large-v3--<revision>`). The lyrics engine hands that folder to WhisperX instead of the model
name: faster-whisper uses a folder as it is, so the engine never reaches the network or the Hugging Face cache, and
the first start can leave the model ready. Standard library and filelock only: the engine imports this module.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from zapada.runtime import locations
from zapada.runtime.model_downloads import ModelFile, ProgressCallback, ensure_model_files, missing_model_files

REPOSITORY = "Systran/faster-whisper-large-v3"
REVISION = "edaa852ec7e145841d8ffdb056a99866b5f0a478"
ORIGIN = f"https://huggingface.co/{REPOSITORY}"


def _hub_file(name: str, sha256: str, size: int) -> ModelFile:
    return ModelFile(name, sha256, size, (f"{ORIGIN}/resolve/{REVISION}/{name}",))


# The sha256 of the weights is the one Hugging Face publishes for the LFS file; the small files were hashed at the
# pinned revision.
FILES = (
    _hub_file("config.json", "a9306624f5ec14270a014b647e5c316b6e03a662c369758d1b90697a7b0655b9", 2394),
    _hub_file("preprocessor_config.json", "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711", 340),
    _hub_file("tokenizer.json", "6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca", 2480617),
    _hub_file("vocabulary.json", "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1", 1068114),
    _hub_file("model.bin", "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1", 3087284237),
)


def whisper_directory(environ: Mapping[str, str] | None = None) -> Path:
    return locations.resolve(locations.HF_HOME, environ) / f"faster-whisper-large-v3--{REVISION[:12]}"


def pending_files(environ: Mapping[str, str] | None = None) -> list[ModelFile]:
    return missing_model_files(whisper_directory(environ), list(FILES))


def ensure_whisper_model(on_bytes: ProgressCallback | None = None, environ: Mapping[str, str] | None = None) -> Path:
    """The model's folder; downloads what is missing (nothing on a prepared machine). A file only takes its name after
    its sha256 matched, so a folder that has them all is not hashed again on every run (the weights are 3 GB)."""
    directory = whisper_directory(environ)
    if pending_files(environ):
        ensure_model_files(list(FILES), directory, on_bytes)
    return directory
