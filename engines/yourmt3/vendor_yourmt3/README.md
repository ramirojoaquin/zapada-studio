# Código de inferencia de YourMT3 (vendorizado)

Copia del código de `amt/src` (config, model, utils) del Space de Hugging Face `mimbres/YourMT3`,
commit `5e66c1ea173a8186e0d20432b841d3180cc015b5` (última modificación 2025-01-31). Autores: The YourMT3 Authors
(Sungkyun Chang y colaboradores). Licencia Apache-2.0 (ver LICENSE), declarada en la ficha del Space y del modelo;
el repositorio de GitHub `mimbres/YourMT3` es GPL-3.0. Ambas son compatibles con Zapada Studio (GPL-3.0-or-later).

Solo se copió lo que carga `model_helper.load_model_checkpoint` al inferir. Cambios respecto al original, todos
para quitar entrenamiento, evaluación y descargas que Zapada Studio no usa (así el entorno no necesita wandb, mir_eval,
scipy, scikit-learn, torchmetrics, requests ni tqdm):

- No se copiaron `utils/metrics.py` ni `utils/metrics_helper.py`.
- `model/ymt3.py`: se quitaron `import wandb`, los imports de métricas, la tabla de logging, `setup`,
  `configure_optimizers`, `training_step`, `validation_step`, `test_step`, sus cierres de época y las funciones de prueba.
  Quedan `forward`, `inference` e `inference_file`.
- `utils/utils.py`: se quitaron `get_checksum`, `download_and_extract` y `note_event2token2note_event_sanity_check`
  (y sus imports de requests, tarfile, tqdm y métricas).
- `model/init_train.py`: solo queda `update_config`; se quitó `initialize_trainer` (Trainer, WandbLogger y callbacks).
- `model/RoPE/RoPE.py` y `model/positional_encoding.py`: se quitaron las funciones de prueba que usaban matplotlib.

Los pesos (`last.ckpt`) no están aquí: se bajan en el primer uso (ver `src/zapada/runtime/separation_models.json`).
