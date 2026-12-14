# YourMT3 inference code (vendored)

Copy of the `amt/src` code (config, model, utils) from the Hugging Face Space `mimbres/YourMT3`,
commit `5e66c1ea173a8186e0d20432b841d3180cc015b5` (last modified 2025-01-31). Authors: The YourMT3 Authors
(Sungkyun Chang and collaborators). Apache-2.0 license (see LICENSE), declared on the Space and model cards;
the GitHub repository `mimbres/YourMT3` is GPL-3.0. Both are compatible with Zapada Studio (GPL-3.0-or-later).

Only what `model_helper.load_model_checkpoint` loads at inference time was copied. Differences from the original, all
removing training, evaluation and downloads that Zapada Studio does not use (so the environment needs no wandb, mir_eval,
scipy, scikit-learn, torchmetrics, requests or tqdm):

- `utils/metrics.py` and `utils/metrics_helper.py` are not copied.
- `model/ymt3.py`: `import wandb`, the metrics imports, the logging table, `setup`, `configure_optimizers`,
  `training_step`, `validation_step`, `test_step`, their epoch-end hooks and the test functions are removed.
  `forward`, `inference` and `inference_file` remain.
- `utils/utils.py`: `get_checksum`, `download_and_extract` and `note_event2token2note_event_sanity_check` are removed
  (with their requests, tarfile, tqdm and metrics imports).
- `model/init_train.py`: only `update_config` remains; `initialize_trainer` (Trainer, WandbLogger and callbacks) is removed.
- `model/RoPE/RoPE.py` and `model/positional_encoding.py`: the test functions that used matplotlib are removed.

The weights (`last.ckpt`) are not here: they are downloaded on first use (see `src/zapada/runtime/separation_models.json`).
