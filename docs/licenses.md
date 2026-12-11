# Licencias de terceros

Qué usa Zapada Studio de otras personas, con qué licencia y dónde se verificó. Es el respaldo de la lista de **Acerca de
Zapada Studio** (`src/zapada/app/dialogs/credits.py`, OSS-10). Verificado el 2026-12-03 (aplicación, motores, modelos y datos) y el 2026-12-08 (evaluación y candidatos) contra la fuente primaria de cada componente:
metadatos del paquete en PyPI, licencia del repositorio en la API de GitHub, model card de Hugging Face, página oficial
del dataset o el texto del propio archivo. Lo que no se pudo verificar figura "sin confirmar", también en la app.

`tests/test_credits.py` falla si un módulo que importa un motor, una dependencia de `engines/*/pyproject.toml`, una
constante de modelo de `engines/` (`*_MODEL`, `MODEL_NAME`, `*_CHECKPOINT_NAME`, `CHECKPOINT`) o una fuente externa de
las fichas de instrumentos no tiene su crédito.

## Licencias problemáticas

Ninguno de estos se sacó: quedan listados como riesgo conocido; los pesos no vienen en el repo, se bajan de su origen.

| Componente | Problema | Fuente | Dónde se usa |
| --- | --- | --- | --- |
| BS-Roformer-SW (jarredou) | Sin licencia declarada (sin licencia rigen todos los derechos reservados: no autoriza redistribuir ni uso comercial). El repositorio original `jarredou/BS-ROFO-SW-Fixed` de Hugging Face ya no responde (401) y la copia `enerjazzer/BS-ROFO-SW-Fixed` dice `license: unknown`. El origen del checkpoint que editó jarredou no está documentado. | https://huggingface.co/api/models/jarredou/BS-ROFO-SW-Fixed, https://huggingface.co/enerjazzer/BS-ROFO-SW-Fixed/raw/main/README.md | `separate-stems`, por defecto en modo Banda |
| BS-RoFormer Karaoke (frazer, becruily) | Sin licencia declarada: el repositorio no tiene README ni campo de licencia. | https://huggingface.co/api/models/becruily/bs-roformer-karaoke | `separate-vocals` (voz principal y coros) |
| MDX23C DrumSep (aufr33, jarredou) | Sin licencia declarada. La cuenta de GitHub `jarredou` ya no existe (404), así que no hay origen oficial. | `gh api users/jarredou` (404) | `separate-drums` (6 piezas de batería) |
| Los 3 de arriba | Hoy la única copia pública de BS-Roformer-SW y de DrumSep es la release `model-configs` de python-audio-separator (depósito de terceros); el karaoke se baja primero de su origen en Hugging Face. La app los baja en el primer uso (OSS-06) con sha256 fijo en `src/zapada/runtime/separation_models.json`; falta pedir permiso a los autores. | https://github.com/nomadkaraoke/python-audio-separator/releases/tag/model-configs | `download-model` |
| MAESTRO v3 (datos de entrenamiento) | CC BY-NC-SA 4.0. Transkun (MIT) y Basic Pitch (Apache-2.0) se entrenaron con él. La licencia de los pesos es libre; si la del dataset alcanza a los pesos es una cuestión legal abierta. | https://magenta.tensorflow.org/datasets/maestro; https://github.com/Yujia-Yan/Transkun (README: entrenado en Maestro V3); model card de `spotify/basic-pitch` | `transcribe-audio`, `transcribe-track` |
| MusicNet, MIR-ST500, ENST-Drums, EGMD, URMP (datos de entrenamiento de YourMT3, junto con Slakh2100, GuitarSet y MAESTRO) | El código y los pesos de YourMT3 son Apache-2.0 (ficha del modelo y del Space de `mimbres`). MAESTRO es CC BY-NC-SA 4.0 y ENST-Drums es de acceso restringido; MIR-ST500 y URMP no declaran una licencia que se haya podido confirmar. Si las licencias de esos datasets alcanzan a los pesos es la misma cuestión legal abierta que MAESTRO. | https://huggingface.co/mimbres/YourMT3; https://github.com/mimbres/YourMT3 (README, tabla de datasets) | `transcribe-track` (violín y viola) |
| pitch-benchmark (datos de entrenamiento de SwiftF0) | CC BY-NC-SA 4.0, "research use". El código y el modelo de SwiftF0 son MIT; si la licencia del dataset alcanza a los pesos es la misma cuestión legal abierta que MAESTRO. | https://huggingface.co/datasets/lars1234/pitch-benchmark; README de lars76/swift-f0-training | `transcribe-track` (voz, bajo, metales, cuerdas frotadas) |
| MedleyDB Pitch, iKala (datos de entrenamiento de Basic Pitch) | MedleyDB Pitch es de acceso restringido en Zenodo, sin licencia en el registro; la página de iKala no responde. Sin confirmar. | https://zenodo.org/records/2620624; http://mac.citi.sinica.edu.tw/ikala/ | `transcribe-track` |

Compatibles con distribuir Zapada Studio bajo GPL-3.0-or-later y con uso comercial: todo lo demás de la tabla de abajo.
Audiveris (AGPL-3.0) y MuseScore Studio (GPL-3.0-only) corren como programas aparte; Rubber Band (GPL-2.0-or-later) se
usa bajo la GPL, que permite el uso comercial.

Los instaladores (AppImage, MSI y dmg) redistribuyen binarios GPL (FFmpeg, libmpv, Rubber Band) y LGPL (libplacebo, FluidSynth, libsndfile, Qt): cada versión publica junto a ellos las fuentes exactas que se compilaron (`packaging/sources.json`, job `release` de `.github/workflows/release.yml`). Audiveris y MuseScore no vienen en el instalador: la app los baja de su release oficial cuando el usuario lo pide (complemento de 1 clic).

## Verificación por componente

### Aplicación

| Componente | Licencia | Fuente consultada |
| --- | --- | --- |
| Qt / PySide6, shiboken6 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | PyPI `pyside6` 6.12.1, `license_expression` |
| mpv (libmpv) | GPL-2.0-or-later (LGPL-2.1-or-later si se compila sin las partes GPL) | archivo `Copyright` de mpv-player/mpv |
| python-mpv | GPL-2.0-or-later OR LGPL-2.1-or-later | PyPI `mpv` 1.0.8 |
| Rubber Band Library | GPL-2.0-or-later (o licencia comercial) | README de breakfastquay/rubberband |
| noisereduce | MIT | PyPI `noisereduce` 3.0.3 y API de GitHub de timsainb/noisereduce |
| platformdirs | MIT | `METADATA` de `platformdirs` 4.14.9 (`License-Expression`) |
| filelock | Unlicense | PyPI `filelock` 4.3.3 |
| psutil | BSD-3-Clause | PyPI `psutil` 7.2.2 |
| FFmpeg | LGPL-2.1-or-later, GPL-2.0-or-later con las partes GPL | `LICENSE.md` de FFmpeg |
| yt-dlp | Unlicense | PyPI y API de GitHub |
| NumPy | BSD-3-Clause (con partes 0BSD, MIT, Zlib, CC0-1.0) | PyPI `numpy` 2.5.5 |
| OpenCV | Apache-2.0 | PyPI `opencv-python-headless`, API de GitHub de opencv/opencv |
| librosa | ISC | PyPI y API de GitHub |
| Mido | MIT | PyPI y API de GitHub |
| python-rtmidi | MIT | PyPI (clasificador) |
| python-sounddevice | MIT | PyPI y API de GitHub |
| PortAudio | MIT | `LICENSE.txt` de PortAudio/portaudio |
| python-soundfile | BSD-3-Clause | PyPI y API de GitHub |
| libsndfile | LGPL-2.1 | API de GitHub de libsndfile/libsndfile |
| Verovio | LGPL-3.0-only | PyPI y API de GitHub |
| QtAwesome | MIT | PyPI y README de spyder-ide/qtawesome |
| FluidSynth | LGPL-2.1-or-later | API de GitHub; `copyright` del paquete `libfluidsynth3` |
| sfizz | BSD-2-Clause | API de GitHub de sfztools/sfizz |
| MuseScore Studio 4 | GPL-3.0-only | `LICENSE.txt` de musescore/MuseScore |
| python-zstandard 0.26.0 (desarma el `.deb` de Audiveris en el complemento de 1 clic) | BSD-3-Clause | PyPI `zstandard` 0.26.0 |
| Python 3.12.16 de python-build-standalone 20261210 (el que traen los instaladores) | PSF-2.0 | `LICENSE` de astral-sh/python-build-standalone y de CPython |
| uv 0.13.14 (instala el motor de IA en el primer arranque) | MIT OR Apache-2.0 | `LICENSE-MIT` y `LICENSE-APACHE` de astral-sh/uv |
| libplacebo 7.387.0 (lo usa libmpv en el AppImage) | LGPL-2.1-or-later | `LICENSE` de haasn/libplacebo |
| LuaJIT 2.1 (lo usa libmpv en el AppImage) | MIT | `COPYRIGHT` de LuaJIT; paquete `libluajit-5.1-2` de Ubuntu 22.04 |

### Motores

| Componente | Licencia | Fuente consultada |
| --- | --- | --- |
| Transkun 2.0.1 (código y pesos 2.0 incluidos en el paquete) | MIT | PyPI y API de GitHub de Yujia-Yan/Transkun |
| NNLS Chroma y Chordino (Matthias Mauch; algoritmo portado a NumPy en `zapada.chords`, sin código ni datos del original) | GPL-2.0-or-later | `COPYING` y cabeceras de `NNLSChroma.cpp` y `Chordino.cpp` en c4dm/nnls-chroma |
| moduleconf | MIT | PyPI |
| PyTorch | BSD-3-Clause (con partes Apache-2.0, MIT y otras) | PyPI `torch`, `license_expression` |
| torchaudio | BSD-2-Clause | API de GitHub de pytorch/audio |
| torchvision (bloques de capas del código de EfficientAT) | BSD-3-Clause | `LICENSE` de pytorch/vision |
| python-soxr | LGPL-2.1-or-later | PyPI |
| Basic Pitch 0.4.0 (código y modelo ONNX incluido) | Apache-2.0 | README y API de GitHub de spotify/basic-pitch; model card `spotify/basic-pitch` |
| SwiftF0 0.3.0 (código y modelo ONNX incluido) | MIT | PyPI `swift-f0` (`license_expression`) y LICENSE de GitHub lars76/swift-f0 |
| YourMT3 (código incluido en `engines/yourmt3/vendor_yourmt3`) y pesos YPTF.MoE+Multi (noPS) | Apache-2.0 (Space y ficha del modelo; el repositorio de GitHub mimbres/YourMT3 declara GPL-3.0, discrepancia sin aclarar; con cualquiera de las dos Zapada Studio, GPL-3.0-or-later, puede distribuirlo) | LICENSE y encabezados del código vendido; ficha del modelo y del Space `mimbres/YourMT3`; API de GitHub |
| PyTorch Lightning | Apache-2.0 | PyPI `pytorch-lightning` |
| ONNX Runtime | MIT | PyPI |
| resampy | ISC | PyPI |
| setuptools | MIT | PyPI |
| audio-separator 0.49.1 | MIT | PyPI y API de GitHub |
| audioread (lo importa audio-separator) | MIT | PyPI |
| NLTK (lo usa whisperx para segmentar la letra; fijado en menos de 3.10) | Apache-2.0 | PyPI `nltk` |
| Music Source Separation Training (ZFTurbo), código de BS-RoFormer en `engines/separation/vendor_msst` | MIT | API de GitHub; `vendor_msst/LICENSE` |
| EfficientAT (Florian Schmid), código mínimo del clasificador en `engines/separation/vendor_efficientat` (batería o percusión en `curate-stems`) | MIT | API de GitHub de fschmid56/EfficientAT; `vendor_efficientat/LICENSE` |
| BS-RoFormer (Phil Wang) | MIT | API de GitHub de lucidrains/BS-RoFormer |
| rotary-embedding-torch, PoPE-pytorch, einops, beartype, PyYAML | MIT | PyPI |
| packaging | Apache-2.0 OR BSD-2-Clause | PyPI |
| Transformers | Apache-2.0 | API de GitHub de huggingface/transformers |
| WhisperX 3.8.6 | BSD-2-Clause | PyPI y API de GitHub de m-bain/whisperX |
| faster-whisper, CTranslate2 | MIT | PyPI |
| pyannote.audio | MIT | PyPI y API de GitHub |
| Audiveris 5.11 | AGPL-3.0 | API de GitHub de Audiveris/audiveris |
| OpenJDK 25 (el JRE que trae Audiveris) | GPL-2.0-only WITH Classpath-exception-2.0 | `LICENSE` de openjdk/jdk |
| Tesseract OCR | Apache-2.0 | API de GitHub |
| music21 | BSD-3-Clause | PyPI y API de GitHub |
| Beat This! (código y pesos publicados) | MIT | README de CPJKU/beat_this ("The code and the published model weights are released under the MIT license") |

### Modelos

| Modelo | Licencia | Fuente consultada |
| --- | --- | --- |
| BS-Roformer-SW | Sin licencia declarada (sin confirmar) | ver arriba |
| BS-RoFormer Karaoke (frazer, becruily) | Sin licencia declarada | ver arriba |
| MDX23C DrumSep | Sin licencia declarada (sin confirmar) | ver arriba |
| MVSep Mega 53 stems | MIT (licencia del repositorio; la release v1.0.21 no declara otra) | API de GitHub de ZFTurbo/Music-Source-Separation-Training |
| EfficientAT `mn10_as_mAP_471.pt` (release v0.0.1, AudioSet) | MIT (licencia del repositorio; la release no declara otra) | API de GitHub de fschmid56/EfficientAT; `vendor_efficientat/LICENSE` |
| YourMT3 YPTF.MoE+Multi (noPS) | Apache-2.0 (ficha del modelo y del Space; el repositorio de GitHub declara GPL-3.0) | ver "Motores" |
| CLAP `laion/larger_clap_general` | Apache-2.0 | model card |
| Whisper large-v3 | MIT ("Whisper's code and model weights are released under the MIT License") | README de openai/whisper |
| `Systran/faster-whisper-large-v3` (la conversión que carga WhisperX) | MIT | model card |
| pyannote segmentation (detección de voz de WhisperX) | MIT | model card de `pyannote/segmentation` |
| Beat This! `final0` | MIT | README de CPJKU/beat_this |
| Tesseract `eng.traineddata` | Apache-2.0 | API de GitHub de tesseract-ocr/tessdata |

### Modelos de alineación de la letra (uno por idioma)

| Modelo | Idiomas | Licencia |
| --- | --- | --- |
| `facebook/wav2vec2-base-960h` | en | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-spanish` | es | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-french` | fr | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-german` | de | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-italian` | it | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-portuguese` | pt | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-dutch` | nl | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-japanese` | ja | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-chinese-zh-cn` | zh | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-arabic` | ar | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-russian` | ru | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-polish` | pl | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-hungarian` | hu | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-finnish` | fi | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-persian` | fa | Apache-2.0 |
| `jonatasgrosman/wav2vec2-large-xlsr-53-greek` | el | Apache-2.0 |
| `Yehor/w2v-xls-r-uk` | uk | Apache-2.0 |
| `comodoro/wav2vec2-xls-r-300m-cs-250` | cs | Apache-2.0 |
| `mpoyraz/wav2vec2-xls-r-300m-cv7-turkish` | tr | CC-BY-4.0 |
| `saattrupdan/wav2vec2-xls-r-300m-cv8-da` | da | Apache-2.0 |
| `imvladikon/wav2vec2-large-xlsr-53-hebrew` | he | Apache-2.0 |
| `anuragshas/wav2vec2-large-xlsr-53-vietnamese` | vi | Apache-2.0 |
| `kresnik/wav2vec2-large-xlsr-korean` | ko | Apache-2.0 |
| `kingabzpro/wav2vec2-large-xls-r-300m-Urdu` | ur | Apache-2.0 |
| `anuragshas/wav2vec2-large-xlsr-53-telugu` | te | Apache-2.0 |
| `infinitejoy/wav2vec2-large-xls-r-300m-hindi` | hi | Apache-2.0 |
| `softcatala/wav2vec2-large-xlsr-catala` | ca | Apache-2.0 |
| `gvs/wav2vec2-large-xlsr-malayalam` | ml | Apache-2.0 |
| `NbAiLab/nb-wav2vec2-1b-bokmaal-v2` | no | Apache-2.0 |
| `NbAiLab/nb-wav2vec2-1b-nynorsk` | nn | Apache-2.0 |
| `comodoro/wav2vec2-xls-r-300m-sk-cv8` | sk | Apache-2.0 |
| `anton-l/wav2vec2-large-xlsr-53-slovenian` | sl | Apache-2.0 |
| `gigant/romanian-wav2vec2` | ro | Apache-2.0 |
| `stefan-it/wav2vec2-large-xlsr-53-basque` | eu | Apache-2.0 |
| `ifrz/wav2vec2-large-xlsr-galician` | gl | Apache-2.0 |
| `xsway/wav2vec2-large-xlsr-georgian` | ka | Apache-2.0 |
| `jimregan/wav2vec2-large-xlsr-latvian-cv` | lv | Apache-2.0 |
| `Khalsuu/filipino-wav2vec2-l-xls-r-300m-official` | tl | Apache-2.0 |
| `KBLab/wav2vec2-large-voxrex-swedish` | sv | CC0-1.0 |
| `cahya/wav2vec2-large-xlsr-indonesian` | id | Apache-2.0 |

La lista es `ALIGN_MODELS` en `src/zapada/lyrics/align_models.py`: es la misma que usa la etapa de alineación y de la que salen los créditos de Acerca de. Desde el 2026-12-03 la letra usa solo modelos con licencia libre (ver [app.md](app.md)): el croata no tiene ninguno y sale por versos, con los tiempos de Whisper.

### Datos de entrenamiento

| Dataset | Licencia | Fuente consultada | Modelo |
| --- | --- | --- | --- |
| MAESTRO v3 | CC-BY-NC-SA-4.0 | https://magenta.tensorflow.org/datasets/maestro | Transkun, Basic Pitch, YourMT3 |
| GuitarSet | CC-BY-4.0 | Zenodo, registro 3371780 | Basic Pitch, YourMT3 |
| AudioSet | CC-BY-4.0 las etiquetas; el audio son videos de YouTube de terceros, no se distribuye (sin confirmar) | https://research.google.com/audioset/ | EfficientAT `mn10_as` |
| MedleyDB Pitch | Acceso restringido (sin confirmar) | Zenodo, registro 2620624 | Basic Pitch |
| Slakh2100 | CC-BY-4.0 | Zenodo, registro 4599666 | Basic Pitch, YourMT3 |
| MusicNet | CC-BY-4.0 (sin confirmar) | Zenodo, registro 5120004 | YourMT3 |
| MIR-ST500 | Sin confirmar | https://github.com/York-Ji/MIR-ST500 | YourMT3 |
| ENST-Drums | Acceso restringido (sin confirmar) | Zenodo, registro 7432188 | YourMT3 |
| Expanded Groove MIDI Dataset | CC-BY-4.0 (sin confirmar) | https://magenta.tensorflow.org/datasets/e-gmd | YourMT3 |
| URMP | Sin confirmar | https://labsites.rochester.edu/air/projects/URMP.html | YourMT3 |
| iKala | Sin confirmar (la página no responde) | http://mac.citi.sinica.edu.tw/ikala/ | Basic Pitch |
| pitch-benchmark (corpus de altura reunidos por lars76) | CC-BY-NC-SA-4.0 | https://huggingface.co/datasets/lars1234/pitch-benchmark | SwiftF0 |
| LibriSpeech | CC-BY-4.0 | https://www.openslr.org/12/ | wav2vec 2.0 (en) |
| Common Voice | CC0-1.0 (sin confirmar: la página de datasets no lo muestra sin JavaScript) | https://commonvoice.mozilla.org/datasets | wav2vec2 xlsr |

Los datos de entrenamiento de BS-Roformer-SW, el karaoke, DrumSep, el Mega 53, Whisper y CLAP no están publicados por
sus autores.

### Datasets de evaluación (no se distribuyen)

| Dataset | Licencia | Fuente consultada | Uso |
| --- | --- | --- | --- |
| GuitarSet (Xi et al., ISMIR 2018) | CC-BY-4.0 | API de Zenodo, registro 3371780 (`license: cc-by-4.0`, 2026-12-08) | `scripts/evaluate-chords-guitarset.py`: acordes del audio contra los de las notas (COMP-11). Se baja a una carpeta de trabajo fuera del repositorio; atribución: Q. Xi, R. Bittner, J. Pauwels, X. Ye y J. P. Bello, "GuitarSet: A Dataset for Guitar Transcription", ISMIR 2018. |

### Sonidos, tipografías, íconos y datos de las fichas

| Componente | Licencia | Fuente consultada |
| --- | --- | --- |
| Salamander Grand Piano V3 (Alexander Holm) | CC-BY-3.0 | metadatos del ítem en archive.org (`licenseurl`) |
| GeneralUser GS 2.0.3 (S. Christian Collins), soundfont GM de reserva | licencia propia: gratis para música propia y proyectos de software | `documentation/LICENSE.txt` del repo mrbumpy409/GeneralUser-GS. Aviso del autor: la procedencia de las muestras no es 100% segura. No se enlaza la descarga directa, solo su sitio: https://www.schristiancollins.com |
| FluidR3_GM (Frank Wen), soundfont del sistema si falta GeneralUser GS | MIT | `copyright` del paquete `fluid-soundfont-gm` |
| MuseScore_General 0.2 (S. Christian Collins, derivado de FluidR3Mono y FluidR3), soundfont GM que traen los instaladores | MIT | `MuseScore_General_License.md` en ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General (se copia junto al `.sf3` en `share/soundfonts`) |
| VSCO 2 Community Edition (Versilian Studios) | CC0-1.0 | `LICENSE` de sgossner/VSCO-2-CE |
| Versilian Community Sample Library (VCSL) | CC0-1.0 | `LICENSE` de sgossner/VCSL |
| Naked Drums (Wilkinson Audio) | CC-BY-4.0 | `LICENSE` de sfzinstruments/WilkinsonAudio.NakedDrums |
| MTG SoloSax (Music Technology Group, UPF) | CC-BY-4.0 | `LICENSE` de sfzinstruments/MTG.SoloSax |
| Black and Blue Basses, Shinyguitar, Caveman Cosmonaut (Karoryfer Samples) | CC0-1.0 | `LICENSE` de cada repo de sfzinstruments/karoryfer.* |
| Double bass (dsmolken) | CC0-1.0 | `LICENSE` de sfzinstruments/dsmolken.double-bass |
| Inter (Rasmus Andersson) | OFL-1.1 | API de GitHub de rsms/inter (fuente del sistema, no viene en el repo) |
| Caveat Brush (Pablo Impallari) | OFL-1.1 | `OFL.txt` de google/fonts (`ofl/caveatbrush`), copiado junto a la fuente en `assets/brand/source/fonts/`. Sus contornos forman la palabra "Zapada" y las 2 notas naranjas del logo |
| Phosphor Icons (vía QtAwesome) | MIT | README de QtAwesome; API de GitHub de phosphor-icons/core |
| Íconos de instrumentos de Zapada Studio | GPL-3.0-or-later | dibujados para Zapada Studio (`assets/instruments/README.md`) |
| Omar Caccia, disposición del bandoneón de 142 voces | CC-BY-4.0 | el PDF: "Bandoneon 142 Keyboards Layout © by Omar Caccia is licensed under CC BY 4.0" |
| Krapovickas (2012), Heveling | Solo hechos, nada copiado | consultados para comprobar la disposición del bandoneón |
| General MIDI Level 1 | Solo hechos, nada copiado | números de nota de la batería |
| Catálogo de instrumentos y tablas de digitación | GPL-3.0-or-later | elaboración propia, ver [instruments.md](instruments.md) |

### Desarrollo y pruebas (no entran en la app)

Solo se usan para correr o validar las pruebas.

| Componente | Licencia y fuente |
| --- | --- |
| Project.xsd y MetaData.xsd de DAWproject (Bitwig) | MIT, no aplica, `tests/fixtures/dawproject/`, solo para validar la exportación en las pruebas, COMP-20 |
| lxml | BSD-3-Clause, no aplica, PyPI (solo desarrollo: valida el DAWproject contra el esquema en las pruebas), COMP-20 |
| pytest-xdist (y execnet) | MIT, no aplica, PyPI `pytest-xdist` 3.8.0 (solo desarrollo: corre la suite en paralelo, sin entrar en la app), Apto |
| pytest, pytest-qt | MIT, `METADATA` de `pytest-qt` 4.5.0 |
| Ruff | MIT, `METADATA` de `ruff` 0.17.6 |
| mir-eval | MIT, `METADATA` de `mir-eval` 0.8.2 (solo bancos de prueba) |

## Candidatos de la competencia (2026-12-08)


Verificado para los ítems COMP de `docs/spec/requirements.md` antes de implementarlos. Los que ya entraron al código (Chordino, noisereduce, LRCLIB, DAWproject) figuran en sus tablas de arriba y en `credits.py`; lo de desarrollo, en "Desarrollo y pruebas". Aquí queda el registro de lo evaluado.

| Componente | Código | Pesos y datos | Fuente consultada | Decisión |
| --- | --- | --- | --- | --- |
| NNLS Chroma y Chordino (Matthias Mauch) | GPL-2.0-or-later ("or (at your option) any later version" en las cabeceras) | sin pesos ni datos | `COPYING`, cabeceras de `NNLSChroma.cpp` y `Chordino.cpp` en c4dm/nnls-chroma | Apto: se porta a NumPy para COMP-11 |
| vamp (host de Python) | MIT | no aplica | PyPI `vamp` 1.1.0 | No hace falta si se porta |
| BTC (jayg996/BTC-ISMIR19) | MIT | pesos sin licencia declarada; anotaciones Isophonics y UsPop sin licencia visible | API de GitHub y README | No apto |
| Modelos de Essentia (MTG) | AGPL-3.0 | CC-BY-NC-SA-4.0 | https://essentia.upf.edu/models.html | No apto |
| crema (bmcfee) | BSD-2-Clause en `LICENSE.md`, ISC en PyPI (contradicción) | pesos `model.h5` sin licencia propia; datos sin confirmar | GitHub bmcfee/crema; PyPI `crema` 0.2.0 | No apto hasta confirmar pesos y datos |
| All-In-One (allin1) | MIT | pesos sin licencia declarada; madmom trae modelos CC-BY-NC-SA-4.0 | LICENSE y README de mir-aidj/all-in-one; README de CPJKU/madmom | No apto |
| SongFormer | CC-BY-4.0 | sus pesos CC BY 4.0 (insignia, sin campo en la ficha); carga MuQ, cuyos pesos son CC-BY-NC-4.0 | LICENSE de ASLP-lab/SongFormer; ficha `OpenMuQ/MuQ-large-msd-iter` | No apto |
| MSAF | MIT | sin pesos | API de GitHub y PyPI `msaf` 0.1.84 | Solo como referencia: no declara Python 3.12 y depende de paquetes viejos |
| Apollo (JusperLee) | CC-BY-SA-4.0 | CC-BY-SA-4.0, entrenado con MUSDB18 (solo uso académico) | LICENSE, ficha `JusperLee/Apollo`, https://sigsep.github.io/datasets/musdb.html | No apto |
| DeepFilterNet, resemble-enhance | MIT (y Apache-2.0 en DeepFilterNet) | modelos de voz; datos sin confirmar | PyPI; ficha `ResembleAI/resemble-enhance` | No se usan: son de voz, no de música |
| noisereduce | MIT | sin pesos | API de GitHub y PyPI `noisereduce` 3.0.3 | Apto para COMP-21 |
| LRCLIB | servidor MIT (`LICENSE` de github.com/tranxuanthang/lrclib) | datos sin licencia declarada ni términos publicados (https://lrclib.net/terms no tiene texto); la documentación pide identificar al cliente con User-Agent (nombre, versión y enlace) y respetar Retry-After; Zapada Studio lo cumple. Que las peticiones vayan de a una es regla propia de la app, no de LRCLIB. Registrar una app (Lrclib-App-Id) es opcional y solo sube el límite | https://lrclib.net/docs; github.com/tranxuanthang/lrclib | Solo a pedido del usuario (COMP-16); crédito verificado, con la nota de que las letras son de sus autores |
| DAWproject (Bitwig) | MIT | no aplica | API de GitHub de bitwig/dawproject | Apto para COMP-20 |
| pianoplayer | MIT | no usa datos; el dataset PIG no tiene licencia confirmada | API de GitHub de marcomusy/pianoplayer | Solo como referencia: COMP-10 usa el Viterbi propio |

### Servicios que se consultan a pedido

| Servicio | Licencia | Fuente consultada |
| --- | --- | --- |
| LRCLIB (`https://lrclib.net`), búsqueda de letras | servidor MIT (`LICENSE` de github.com/tranxuanthang/lrclib); los datos (letras) no tienen licencia declarada y son de sus autores (https://lrclib.net/docs, https://lrclib.net/terms sin texto) | solo se consulta cuando el usuario aprieta "Buscar la letra en LRCLIB" (título y artista, nada más); va con User-Agent `Zapada Studio/<versión>` y respeta Retry-After (requisitos de https://lrclib.net/docs, que la app cumple); las peticiones de a una son regla propia de la app; no se copia ni se redistribuye ninguna letra: queda en la carpeta de la obra del usuario |
