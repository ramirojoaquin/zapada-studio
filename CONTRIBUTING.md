# Cómo contribuir a Zapada Studio

Gracias por querer sumar. Los issues y los pull requests son bienvenidos; se atienden cuando se puede (ver la sección
"Licencia" del [README](README.md)). Para reportar un error o proponer algo, abrí un issue en
https://github.com/ramirojoaquin/zapada-studio/issues.

## Requisitos para desarrollar

- **Linux.** Se desarrolla y se prueba en Ubuntu 26.04 con Python 3.12. Los instaladores de Windows y macOS salen de GitHub Actions (ver "Instaladores"), y el código no depende de Linux: un solo comando (`zapada-studio`), candados con `filelock`, `psutil` en vez de /proc y `os.nice`, y las bibliotecas nativas se buscan por plataforma (o con `ZAPADA_LIBRUBBERBAND` y `ZAPADA_LIBSFIZZ`). Diferencias conocidas en Windows: no existe el tope `RLIMIT_RTTIME` del audio en vivo, cancelar un trabajo termina el proceso del CLI sin reenviar la señal, `install-desktop` no aplica y `install-piano-sound` baja el piano pero deja la compilación de sfizz como paso manual (lo imprime).
- **GPU (opcional).** Separar instrumentos, sacar la letra y transcribir aprovechan una GPU NVIDIA (CUDA), AMD
  Radeon RX 7000 o 9000 en Linux (ROCm), Intel Arc (XPU) o Apple Silicon (MPS); se probaron con una GPU NVIDIA de 8 GB de
  memoria (AMD e Intel, sin probar en hardware real todavía). Sin GPU todo funciona en CPU, más lento: la transcripción de
  piano y el seguimiento de pulsos, unas 2 veces más rápido que el tiempo real con 8 hilos. Ver la tabla "Tu equipo".
- **Espacio en disco.** El entorno completo pesa unos 8,8 GB con CUDA y unos 3,8 GB solo con CPU; los pesos de los modelos
  de separación, unos 2,6 GB más.
- [uv](https://docs.astral.sh/uv/) para los entornos de Python.

## Instalación desde el código

Los comandos son para Ubuntu; en otra distribución los paquetes tienen nombres parecidos.

1. **Paquetes del sistema** (reproductor, estiramiento de audio, audio y MIDI):

   ```bash
   sudo apt install libmpv2 librubberband3 ffmpeg libportaudio2 fluidsynth fluid-soundfont-gm
   ```

2. **El código y la app:**

   ```bash
   git clone https://github.com/ramirojoaquin/zapada-studio.git
   cd zapada-studio
   uv sync
   uv run zapada-studio app
   ```

   Con esto ya se abre la app, se crean obras desde un video, un audio o un MIDI y se practica con ellas.

3. **Sonido del piano** (opcional, recomendado): baja el piano abierto Salamander Grand Piano V3 y compila sfizz.
   Necesita `aria2`, `cmake`, `ninja-build` y `g++`. Sin esto, los MIDI suenan con el soundfont del sistema.

   ```bash
   zapada-studio install-piano-sound
   ```

4. **Motores**: todos viven en el mismo entorno de Python que la app (un solo `uv.lock`), cada uno en su propio
   subproceso. Instalá solo los extras que vayas a usar, más el PyTorch que corresponda a tu equipo:

   | Extra | Para qué |
   | --- | --- |
   | `transkun` | Audio de piano a MIDI |
   | `pitch` | Notas de una pista separada (SwiftF0 y Basic Pitch) |
   | `yourmt3` | Notas del violín y la viola (YourMT3; los pesos se bajan en el primer uso) |
   | `omr` | Partitura borrador y pulsos (music21, Beat This). Para leer partituras escaneadas además: Audiveris 5.11 en `engines/omr/vendor/audiveris` y `zapada-studio install-tessdata` (ver [docs/omr.md](docs/omr.md)); MuseScore 4 para el PDF |
   | `separation` | Separación de instrumentos y detección del modo (audio-separator y CLAP) |
   | `lyrics` | Letra de la voz principal (WhisperX) |
   | `engines` | Todos los anteriores |

   | Tu equipo | Comando | Qué acelera |
   | --- | --- | --- |
   | Linux o Windows con GPU NVIDIA | `uv sync --extra engines --extra cuda` (PyTorch con CUDA 12.6) | Todo (CUDA) |
   | Linux con AMD Radeon RX 7000 o 9000 | `uv sync --extra engines --extra rocm` (PyTorch con ROCm 7.14) | Todo menos la transcripción de la letra, que corre en CPU (Whisper solo usa NVIDIA); la alineación de la letra sí va a la GPU |
   | Windows con AMD | `uv sync --extra engines --extra cpu` | Por ahora solo CPU: PyTorch para ROCm todavía no se publica para Windows |
   | Intel Arc, o Core Ultra con gráficos Arc (Linux o Windows) | `uv sync --extra engines --extra xpu` (PyTorch con XPU) | Todo menos la transcripción de la letra, que corre en CPU |
   | macOS (Apple Silicon) | `uv sync --extra engines` (PyTorch de PyPI, usa MPS) | Todo menos lo que MPS no implementa, que cae a CPU |
   | Sin GPU | `uv sync --extra engines --extra cpu` (PyTorch solo CPU, bastante más chico) | Nada: todo en CPU, más lento |

   Los extras `cpu`, `cuda`, `rocm` y `xpu` son excluyentes: se instala uno solo. Si la GPU no se detecta o el motor no la
   soporta, ese paso cae a CPU sin fallar. `ZAPADA_DEVICE` fuerza el procesador (`auto`, `cpu`, `cuda`, `rocm`, `xpu`
   o `mps`; ver [docs/app.md](docs/app.md)). Las ramas AMD e Intel están probadas con un PyTorch simulado y con el
   `uv.lock`; todavía no se corrieron en una placa AMD o Intel real.

   Con un motor suelto: `uv sync --extra transkun --extra cuda`. Sin Hugging Face: ninguna etapa pide token ni que
   aceptes términos; los pesos se bajan solos de su origen oficial la primera vez y se verifican por sha256.

   | Variable | Qué apunta |
   | --- | --- |
   | `ZAPADA_ENGINE_PYTHON` | Opcional: Python de otro entorno con que correr los motores, en vez del de la app |
   | `ZAPADA_SEPARATOR_MODELS` | Carpeta de los pesos de separación (por omisión `<datos>/models/separation`) |
   | `ZAPADA_LIBRUBBERBAND`, `ZAPADA_LIBSFIZZ` | Ruta de la biblioteca nativa si no está en el sistema |
   | `ZAPADA_MUSESCORE_BIN` | Ejecutable de MuseScore 4 para armar el PDF de la partitura (por omisión, la AppImage en `<datos>/bin/MuseScore4.AppImage`) |
   | `HF_HOME`, `TORCH_HOME` | Cachés de Hugging Face y de PyTorch |

   **Dónde guarda Zapada Studio cada cosa** (valores por defecto que da `platformdirs`; se cambian desde los ajustes,
   con `config.toml` o con las variables `ZAPADA_*`, ver [docs/formats.md](docs/formats.md)). Los programas
   (`sfizz_render`) y las bibliotecas (`libsfizz`) que deja la instalación van a `<datos>/bin` y `<datos>/lib`:

   | Sistema | Carpeta de la aplicación | Datos (`data`) | Configuración (`config.toml`) | Caché (`cache`) | Biblioteca (`library`) |
   |---|---|---|---|---|---|
   | Linux | `zapada-studio` | `~/.local/share/zapada-studio` | `~/.config/zapada-studio` | `~/.cache/zapada-studio` | `~/Documents/Zapada Studio` |
   | Windows | `Zapada Studio` | `%LOCALAPPDATA%\Zapada Studio` | `%LOCALAPPDATA%\Zapada Studio` | `%LOCALAPPDATA%\Zapada Studio\Cache` | `%USERPROFILE%\Documents\Zapada Studio` |
   | macOS | `Zapada Studio` | `~/Library/Application Support/Zapada Studio` | `~/Library/Application Support/Zapada Studio` | `~/Library/Caches/Zapada Studio` | `~/Documents/Zapada Studio` |

5. **Acceso desde el menú de aplicaciones** (opcional): `zapada-studio install-desktop`.

## Instaladores

Los instaladores (AppImage, MSI y dmg) los arma `.github/workflows/release.yml` en cada tag `v*`. Cada uno es la
misma carpeta (`scripts/build-bundle.py`): Python embebido con los paquetes base de `uv.lock`, el código, uv, las
bibliotecas nativas y un soundfont General MIDI libre; el motor de IA se baja en el primer arranque según el manifiesto
de cada sistema y variante (`scripts/build-engine-manifests.py`). Todo lo que se baja para armarlos está fijado por
sha256 en `packaging/sources.json`.

```bash
uv run python scripts/build-engine-manifests.py <manifiestos> --platform linux --allow-missing   # sin ruedas compiladas
PYTHON=.venv/bin/python scripts/build-appimage.sh <carpeta> <manifiestos>                         # necesita docker
QT_QPA_PLATFORM=offscreen <carpeta>/Zapada-Studio-*.AppImage --cli self-test --show-first-start   # prueba de humo
```

El AppImage se compila en un contenedor `ubuntu:22.04` (glibc 2.35). `scripts/build-windows.ps1` y
`scripts/build-macos.sh` corren en los runners de GitHub Actions.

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

## Translations

The interface is written in English and translated through Qt catalogs, one per language:
`src/zapada/app/i18n/zapada_<code>.ts` (for example `zapada_pt_BR.ts`). The list of languages lives in
`src/zapada/runtime/translation_languages.py`. A language shows up in the app only when its catalog has no unfinished
text: `zapada-studio update-translations` extracts the texts from the code into every catalog and compiles a `.qm` only
for the finished ones, so a half-translated language never mixes English into the interface.

The initial translations were made by AI models. They can sound unnatural or get a musical term wrong, and corrections
from people who speak the language are very welcome. There are two ways to send them:

- Weblate: it reads and writes these same `.ts` files. When the project is connected to a Weblate instance, its link is
  in the README and you can correct the texts there without touching Git.
- A pull request that edits the `.ts` file of your language, with Qt Linguist (`uv run pyside6-linguist`) or a text
  editor. Keep every placeholder (`%1`, `%n`, `{name}`), the `&` keyboard accelerator and the HTML tags of the English
  text, and fill in every plural form your language has.

To translate many texts at once, `scripts/translations.py` exports the unfinished texts of a language to a TSV file
and imports them back, rejecting and listing the rows that break a placeholder, an accelerator, a tag or a plural form:

```bash
uv run python scripts/translations.py status
uv run python scripts/translations.py export fr fr.tsv     # fill in the "translation" column
uv run python scripts/translations.py import fr fr.tsv
```

Then run `zapada-studio update-translations` and the translation tests
(`QT_QPA_PLATFORM=offscreen uv run pytest -q tests/test_translations.py`). When a language is translated in full,
remove it from `PENDING_TRANSLATION` in that test file. To add a language, add its code to
`translation_languages.py` and to `PENDING_TRANSLATION`, then run `zapada-studio update-translations`.

## Licencia

Al contribuir aceptás que tu aporte se publique bajo la misma licencia del proyecto, GPL-3.0-or-later.
