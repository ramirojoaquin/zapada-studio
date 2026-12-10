# Zapada Studio

App de escritorio (PySide6 y Qt 6, con mpv incrustado por libmpv) para sacar temas de oído: abre un video, un audio, un
MIDI, una canción de Spotify o una partitura (PDF, imagen, MusicXML, MuseScore, MEI, ABC, Humdrum), muestra las notas,
separa los instrumentos, saca la letra y deja practicar a la velocidad y en el tono que se quiera. Software libre
(GPL-3.0-or-later); repositorio: https://github.com/ramirojoaquin/zapada-studio.

Este archivo es la guía para quien trabaja en el código, persona o agente (`CLAUDE.md` es un enlace a él). Para usar la
app: [README.md](README.md). Para contribuir: [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentación

| Archivo | Qué tiene |
|---|---|
| [docs/app.md](docs/app.md) | Guía de la app: pantallas, visores, mezclador, atajos y decisiones de interfaz |
| [docs/formats.md](docs/formats.md) | Contrato de archivos: carpeta de obra, JSON de cada etapa, protocolo de progreso y errores, ubicaciones |
| [docs/instruments.md](docs/instruments.md) | Fichas de instrumentos y digitaciones |
| [docs/omr.md](docs/omr.md) | Partituras: lectura óptica (Audiveris) y partitura borrador |
| [docs/licencias.md](docs/licencias.md) | Licencia de cada componente, motor, modelo y dataset, con su fuente |
| [assets/brand/README.md](assets/brand/README.md) | Logo, tokens de diseño y manual de marca |

## Entorno y comandos

Un solo entorno de Python 3.12 (`.venv`, con [uv](https://docs.astral.sh/uv/)) para la app y todos los motores; cada
motor corre en su propio subproceso con ese mismo Python.

```bash
uv sync --extra engines --extra cuda        # o --extra cpu sin GPU NVIDIA; en macOS solo --extra engines
zapada-studio app                           # la app (también: python -m zapada app)
zapada-studio                               # lista todos los comandos (fetch, transcribe-audio, separate-stems, ...)
zapada-studio update-translations           # extrae los textos de la interfaz al .ts y compila el .qm
```

## Pruebas y lint

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q                          # suite completa, sin ventana, en paralelo (8 workers)
QT_QPA_PLATFORM=offscreen uv run pytest -q -n 0                     # en serie, para depurar una prueba
QT_QPA_PLATFORM=offscreen uv run pytest -q -m "not needs_media" -n auto  # sin GPU, mpv ni modelos (CI)
uv run ruff check .                                                 # 0 avisos
```

Las pruebas con medios reales leen sus rutas de un `.env` en la raíz (ver `.env.example`); sin ellas se omiten. Las
pruebas `tests/test_*_e2e.py` manejan la interfaz con clics reales (QtTest).

## Estructura del código

```
src/zapada/
  cli.py, __main__.py   punto de entrada único (`zapada-studio`, `python -m zapada`)
  errors.py, progress.py errores con código estable y protocolo de progreso de los procesos de fondo
  project.py            datos públicos del proyecto (repositorio, contacto, receptor de reportes, versión)
  problem_report.py     Reportar un problema sin Qt: diagnóstico anónimo, desafío ALTCHA y envío
  runtime/              motores e instaladores, procesador (GPU o CPU), ubicaciones, descarga de modelos, recursos,
                        procesos hijos que terminan con la app
  works/                carpeta de obra, biblioteca, importación (fetch y sus descargas y conversiones), modos,
                        pasos del pipeline, partes, multipista sin interfaz, el audio de las exportaciones, exportación
                        de audio, MIDI y DAWproject, paquete .zapada, anotaciones, marcadores, ajustes de vista
                        (view.json) y práctica
  transcription/        notes.json y MIDI, notas por pista, motores de altura y de batería, manos, líneas de sección
  score/                partitura: partes, confiabilidad, informe de importación, tempo, armonía, sincronía con el audio
  chords/               acordes del audio (Chordino portado a NumPy), documento y hoja de acordes
  structure/            secciones de la canción (autosimilitud, etiquetas y ediciones)
  separation/           pistas separadas y su curado
  audio/                mezclador y su proceso con su salida, reloj de reproducción, proxy de Optimizar, Rubber Band,
                        piano en vivo, sfizz, MIDI, CQT
  instruments/          fichas de instrumentos y digitaciones, tablatura y notas en las cuerdas, geometría del teclado
  lyrics/               letra: alineación, idioma, versos y sílabas, y las líneas listas para los visores
  app/                  la app de escritorio
    main_window.py      ventana principal; settings.py, shortcuts.py e i18n.py (con i18n/) son de toda la app
    ui/                 tema, íconos, controles, piezas de los paneles, avisos, textos que siguen al idioma, dibujo por
                        GPU (QRhi), hilos
    player/             mpv y su controlador (transporte, mezcla de pistas, Optimizar), altura y tempo, puertos MIDI
                        y micrófono
    work/               vista de obra (partida en mixins por responsabilidad), escenario, barra lateral, modo de espera
    viewers/            motor y catálogo de visores, índice y lectura de notas; piano/ (con el editor de manos),
                        score/, strings/, winds/, drums/, voice/
    mixer/              mezclador, panel Pistas, Yo toco y vista multipista
    library/            biblioteca (con la miniatura de las partituras) e importación
    tasks/              cola de trabajos, panel de trabajos, pasos y errores de los procesos
    export/             exportación de video (orquesta los visores fuera de pantalla)
    dialogs/            Acerca de, créditos, atajos, exportar video y audio, limpiar audio, hoja de acordes, afinador, calibración,
                        paleta de comandos, Reportar un problema
engines/                scripts de cada motor de IA y de partituras (corren como subproceso)
tests/                  pruebas (pytest y pytest-qt)
scripts/                mediciones y bancos de prueba
```

Los pasos que la app encola corren como subprocesos del CLI (`python -m zapada <paso>`); `cli.py` dice qué módulo o
motor corre cada comando y `runtime/engines.py`, con qué intérprete y qué script.

## Reglas del proyecto

- Idioma: código en inglés (identificadores, archivos, variables de entorno); comentarios, documentación, commits y
  textos de la interfaz en español. Todo texto visible pasa por `tr()` o `translate()` y se traduce en
  `src/zapada/app/i18n/zapada_es.ts` (0 sin terminar tras `zapada-studio update-translations`).
- Nombres: `snake_case` en Python y `PascalCase` en clases; funciones con un verbo, booleanos con `is_` o `has_`; sin
  abreviaturas inventadas ni nombres vacíos (`data`, `info`, `item`, `manager`, `helper`, `utils`).
- Calidad: causas raíz y no parches; sin `print` de depuración, código muerto ni comentado; sin `except` vacíos (cada
  error se maneja, se registra con contexto o se propaga). Los errores de los procesos de fondo salen con un código
  estable (`zapada.errors`) y su texto vive en `app/tasks/error_messages.py`.
- Pruebas: la lógica nueva lleva pruebas unitarias y cada componente interactivo nuevo, una prueba de punta a punta
  con clics reales; la suite completa pasa antes de dar algo por terminado.
- Commits atómicos con Conventional Commits, en español.
- Capas: fuera de `app/` ningún módulo carga PySide6 ni `zapada.app` al importarse, y `app/viewers` no importa
  `app/work` (lo verifica `tests/test_architecture.py`). La lógica sin interfaz va en su capa y la app la importa de ahí.
- Formatos de archivo: cualquier cambio en lo que se escribe en una carpeta de obra se documenta en `docs/formats.md`.
- Dependencias nuevas: solo si hacen falta, con licencia compatible con GPL-3.0-or-later, acreditadas en
  `src/zapada/app/dialogs/credits.py` y `docs/licencias.md`.
- Las rutas de la máquina, los modelos y las obras se configuran con `config.toml` o las variables `ZAPADA_*`
  (`zapada.runtime.locations`); nunca rutas fijas en el código.

## Límites conocidos

- Partitura desde transcripción: borrador poco confiable con rubato fuerte (el pulso detectado no coincide con los
  compases reales).
- OMR: Audiveris lee mal parte de las partituras escaneadas; la reparación (`musicxml_repair.py`) infiere el compás
  desde las voces pero puede cortar o descartar notas (ver las secciones de calidad de docs/omr.md).
