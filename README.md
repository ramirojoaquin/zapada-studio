# Zapada Studio

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/zapada-studio-dark.svg">
    <img src="assets/brand/zapada-studio-light.svg" alt="Zapada Studio" width="360">
  </picture>
</p>

App de escritorio para sacar temas de oído: abrís un video, un audio, un MIDI o una partitura y Zapada Studio te muestra las
notas, separa los instrumentos y te deja practicar con la obra a la velocidad y en el tono que quieras.

![Una obra abierta en Zapada Studio: notas que caen sobre el teclado, con las dos manos en colores distintos](docs/images/obra.png)

## Qué hace

- **Biblioteca de obras.** Cada obra es una carpeta con su video, su audio y todo lo que Zapada Studio saca de ella. Se crea
  desde una URL (yt-dlp), un archivo de video o audio, un MIDI o una partitura (PDF, imagen, MusicXML, MuseScore, MEI,
  ABC, Humdrum).
- **Reproductor de práctica.** Velocidad y altura independientes (Rubber Band R3), loops A y B, marcadores, cuadro a
  cuadro instantáneo, pantalla completa y atajos de teclado para todo (`Ctrl+K` abre la paleta de comandos).
- **Notas en pantalla.** Piano roll que se desplaza o notas que caen sobre el teclado, con mano izquierda y derecha en
  colores distintos, espectrograma por debajo y partitura sincronizada.
- **Transcripción.** Audio de piano a MIDI con Transkun (en GPU o en CPU), notas de cualquier pista separada con el
  motor de su familia (SwiftF0 en la voz, el bajo, los metales y las cuerdas frotadas; Basic Pitch en la guitarra y
  el resto) y golpes de cada pieza de la batería.
- **Separación de instrumentos.** Voz, bajo, batería, guitarra, piano y otros (BS-Roformer-SW), voz principal y coros,
  las 6 piezas de la batería (DrumSep) y hasta 53 instrumentos dentro de "otros" (Mega 53), con un mezclador por pista
  y el modo "Yo toco" para practicar sobre la banda sin tu parte.
- **Letra.** Versos, palabras y sílabas de la voz principal con WhisperX.
- **Partituras.** Lectura óptica de PDF e imágenes con Audiveris y una partitura borrador desde las notas transcriptas
  (music21 y MuseScore).
- **Acordes y estructura.** Acordes leídos del audio (Chordino) y secciones de la canción (intro, estrofa,
  estribillo), editables.
- **Práctica.** Metrónomo con cuenta previa, tomas grabadas encima de la obra, afinador y registro de práctica.
- **Exportar.** Video MP4 con los visores, audio de la mezcla, MIDI, DAWproject y paquete `.zapada` para llevar la
  obra a otra máquina.
- **Teclado MIDI.** Modo de espera: la obra avanza cuando tocás la nota que sigue.
- **Interfaz en español y en inglés**, con el cambio de idioma al instante.

![La biblioteca de obras](docs/images/biblioteca.png)

## Requisitos

- **Linux.** Se desarrolla y se prueba en Ubuntu 26.04 con Python 3.12. No hay versión para Windows ni macOS, pero el código ya no depende de Linux: un solo comando (`zapada-studio`), candados con `filelock`, `psutil` en vez de /proc y `os.nice`, y las bibliotecas nativas se buscan por plataforma (o con `ZAPADA_LIBRUBBERBAND` y `ZAPADA_LIBSFIZZ`). Diferencias conocidas en Windows: no existe el tope `RLIMIT_RTTIME` del audio en vivo, cancelar un trabajo termina el proceso del CLI sin reenviar la señal, `install-desktop` no aplica y `install-piano-sound` baja el piano pero deja la compilación de sfizz como paso manual (lo imprime).
- **GPU (opcional).** Separar instrumentos, sacar la letra y transcribir aprovechan una GPU NVIDIA (CUDA), AMD
  Radeon RX 7000 o 9000 en Linux (ROCm), Intel Arc (XPU) o Apple Silicon (MPS); se probaron con una GPU NVIDIA de 8 GB de
  memoria (AMD e Intel, sin probar en hardware real todavía). Sin GPU todo funciona en CPU, más lento: la transcripción de
  piano y el seguimiento de pulsos, unas 2 veces más rápido que el tiempo real con 8 hilos. Ver la tabla "Tu equipo".
- **Espacio en disco.** El entorno completo pesa unos 8,8 GB con CUDA y unos 3,8 GB solo con CPU; los pesos de los modelos
  de separación, unos 2,6 GB más.
- [uv](https://docs.astral.sh/uv/) para los entornos de Python.

## Instalación paso a paso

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

## Uso desde la terminal

Todo lo que hace la app también se puede correr a mano con `zapada-studio`:

| Comando | Qué hace |
| --- | --- |
| `zapada-studio app` | Abre la app |
| `zapada-studio fetch <url o archivo> <carpeta-obra>` | Crea una obra: baja el video, arma el proxy y el audio |
| `zapada-studio transcribe-audio <carpeta-obra>` | Audio de piano a MIDI (Transkun) |
| `zapada-studio separate-stems <carpeta-obra>` | Separa los instrumentos |
| `zapada-studio lyrics <carpeta-obra>` | Saca la letra de la voz principal |
| `zapada-studio import-score <archivo> <carpeta>` | Partitura a MusicXML, MIDI y PDF |

`zapada-studio` sin argumentos lista todos. La guía completa de la app y sus atajos está en [docs/app.md](docs/app.md) y el
formato de las carpetas de obra en [docs/formats.md](docs/formats.md).

## Pruebas

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q           # en paralelo (8 workers); `-n 0` la corre en serie
```

Las pruebas corren sin ventana y sin GPU. Para contribuir: [CONTRIBUTING.md](CONTRIBUTING.md); la estructura del código
y las reglas del proyecto están en [AGENTS.md](AGENTS.md).

## Licencia

Zapada Studio es software libre bajo la [GNU General Public License](LICENSE), versión 3 o (a tu elección) cualquier versión
posterior (GPL-3.0-or-later).

**Sin garantía y sin obligación de soporte.** Zapada Studio se ofrece "tal cual", sin ninguna garantía, en la medida en que lo
permita la ley (secciones 15 y 16 de la GPL). Es un proyecto personal: no hay obligación de dar soporte, responder
consultas, arreglar errores ni sacar actualizaciones. Los issues y los pull requests son bienvenidos, pero se atienden
cuando se puede.

## Créditos y licencias de terceros

Zapada Studio se apoya en software, modelos y datos de otras personas. El diálogo **Acerca de Zapada Studio** (botón ⓘ arriba a la
derecha) lista cada componente, motor, modelo, dataset y fuente de datos con su licencia y su enlace, y marca "sin
confirmar" lo que no se pudo verificar. El detalle de cada verificación, con la fuente consultada, está en
[docs/licencias.md](docs/licencias.md).

![El diálogo Acerca de Zapada Studio con la licencia, las donaciones y los créditos](docs/images/acerca-de.png)

Importante si pensás redistribuir Zapada Studio o usarla con fines comerciales: algunos modelos que usa hoy no declaran
licencia (BS-Roformer-SW, el karaoke de frazer y becruily, DrumSep). Desde el 2026-12-03 la letra usa solo modelos de
alineación con licencia libre (el croata sale por versos). Los pesos no vienen en el repositorio: se bajan aparte. Ver
[docs/licencias.md](docs/licencias.md).

## Contacto y soporte

Para reportar un problema, en la app abrí la paleta de comandos (`Ctrl+K`) y elegí "Reportar un problema..." ("Report a problem..." con la interfaz en inglés) (o el botón del
diálogo de atajos, `F1`). También podés abrir un
[issue en GitHub](https://github.com/ramirojoaquin/zapada-studio/issues) o escribir a contacto@zapada.com.ar. Es un
proyecto personal: no hay obligación de dar soporte.

## Donaciones

Si Zapada Studio te sirve y querés apoyar el proyecto, podés hacerlo en
[GitHub Sponsors](https://github.com/sponsors/ramirojoaquin). Las donaciones son voluntarias y no compran soporte:
ayudan a que el proyecto siga.
