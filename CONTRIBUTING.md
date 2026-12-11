# Cómo contribuir a Zapada Studio

Gracias por querer sumar. Los issues y los pull requests son bienvenidos; se atienden cuando se puede (ver la sección
"Licencia" del [README](README.md)). Para reportar un error o proponer algo, abrí un issue en
https://github.com/ramirojoaquin/zapada-studio/issues.

## Entorno

Un solo entorno de Python 3.12 con [uv](https://docs.astral.sh/uv/) para la app y todos los motores:

```bash
uv sync --extra engines --extra cuda   # con GPU NVIDIA
uv sync --extra engines --extra cpu    # sin GPU NVIDIA
uv sync --extra engines                # macOS (Apple Silicon)
```

Los paquetes del sistema y los extras de cada motor están en el [README](README.md). La estructura del código y las
reglas del proyecto están en [AGENTS.md](AGENTS.md).

## Pruebas

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q                          # suite completa, en paralelo (8 workers)
QT_QPA_PLATFORM=offscreen uv run pytest -q -n 0                     # en serie, para depurar una prueba
QT_QPA_PLATFORM=offscreen uv run pytest -q -m "not needs_media"  # sin GPU ni modelos (lo que corre GitHub Actions en cada push y pull request)
```

La suite usa pytest-xdist (`-n auto --maxprocesses=8` está en `pyproject.toml`; `-n N` lo cambia). Cada
prueba trabaja en su `tmp_path` y no usa puertos fijos, así que corren en cualquier orden y a la vez. Las que cargan
modelos en la GPU llevan la marca `gpu` y toman un candado de archivo (`ZAPADA_GPU_LOCK`, o
uno en la carpeta base de pytest), así 2 nunca llenan la placa juntas. Una prueba nueva no escribe fuera de `tmp_path`
ni abre puertos fijos (los servidores de prueba piden el puerto 0).

Las pruebas corren sin ventana (`QT_QPA_PLATFORM=offscreen`). La lógica nueva lleva pruebas unitarias y cada componente
interactivo nuevo, una prueba de punta a punta con clics reales (QtTest); los archivos `tests/test_*_e2e.py` muestran
el estilo. La suite completa tiene que pasar antes de abrir el pull request.

## Estilo

- Lint con [Ruff](https://docs.astral.sh/ruff/) (configuración en `pyproject.toml`): `uv run ruff check .` sin avisos.
- Idioma: código en inglés (identificadores, archivos, variables de entorno); comentarios, documentación, mensajes de
  commit y textos de la interfaz en español. Los textos visibles pasan por `tr()` y su traducción va en
  `src/zapada/app/i18n/zapada_es.ts`; `zapada-studio update-translations` extrae los textos nuevos y compila el `.qm`.
- Nombres: funciones con un verbo, booleanos con `is_` o `has_`, sin abreviaturas inventadas.
- Pruebas: el nombre de cada prueba y de cada fixture va en inglés, como el resto del código
  (`test_the_hidden_steps_view_reads_the_disk_only_when_it_shows_again`). Las que todavía tienen el nombre en español
  se renombran cuando se cambia su archivo, no en masa.
- Errores explícitos: nada de `except` vacíos; cada error se maneja, se registra con contexto o se propaga.

## Commits

[Conventional Commits](https://www.conventionalcommits.org/es/) con el mensaje en español, un cambio por commit:

```
fix(mezclador): el paneo vuelve al centro con doble clic
feat(visores): visor de armónica con la digitación de cada nota
```

## Licencia

Al contribuir aceptás que tu aporte se publique bajo la misma licencia del proyecto, GPL-3.0-or-later.
