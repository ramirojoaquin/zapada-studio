#!/usr/bin/env bash
# Arma el entorno de Transkun con PyTorch solo para CPU (sin las ruedas de NVIDIA CUDA): para computadoras sin GPU NVIDIA.
# Uso: scripts/build-transkun-cpu.sh [carpeta-del-entorno]   (por omision engines/transkun/.venv)
# Instala lo mismo que engines/transkun/pyproject.toml, pero con el indice CPU de PyTorch (uv pip --torch-backend cpu;
# `uv sync` todavia no lo admite). No toca pyproject.toml ni uv.lock. Se niega a pisar un entorno que ya existe.
set -euo pipefail
TOOL_DIR="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
ENGINE_DIR="$TOOL_DIR/engines/transkun"
VENV_DIR="${1:-$ENGINE_DIR/.venv}"

command -v uv >/dev/null || { echo "Falta uv: https://docs.astral.sh/uv/" >&2; exit 1; }
[ ! -e "$VENV_DIR" ] || { echo "Ya existe $VENV_DIR: borralo a mano o elegi otra carpeta" >&2; exit 1; }

uv venv --python "$(cat "$ENGINE_DIR/.python-version")" "$VENV_DIR"
uv pip install --python "$VENV_DIR/bin/python" --torch-backend cpu -r "$ENGINE_DIR/pyproject.toml"
"$VENV_DIR/bin/python" -c "import torch; print('PyTorch', torch.__version__, '| CUDA disponible:', torch.cuda.is_available())"
du -sh "$VENV_DIR"
