# Third-party licenses

What Zapada Studio uses from other people, under which license and where it was checked. It backs the list in **About
Zapada Studio** (`src/zapada/app/dialogs/credits.py`). Checked on 2026-12-03 (application, engines, models and data) and on 2026-12-08 (evaluation and candidates) against the primary source of each component:
package metadata on PyPI, repository license in the GitHub API, Hugging Face model card, official page of the dataset
or the text of the file itself. What could not be verified is marked "unconfirmed", in the app too.

`tests/test_credits.py` fails if a module that imports an engine, a dependency of `engines/*/pyproject.toml`, a model
constant in `engines/` (`*_MODEL`, `MODEL_NAME`, `*_CHECKPOINT_NAME`, `CHECKPOINT`) or an external source of the
instrument data files has no credit.

## Problematic licenses

None of these was removed: they stay listed as a known risk; the weights are not in the repository, they are downloaded from their origin.

| Component | Problem | Source | Where it is used |
| --- | --- | --- | --- |
| BS-Roformer-SW (jarredou) | No declared license (without a license all rights are reserved: it does not allow redistribution or commercial use). The original Hugging Face repository `jarredou/BS-ROFO-SW-Fixed` no longer answers (401) and the copy `enerjazzer/BS-ROFO-SW-Fixed` says `license: unknown`. The origin of the checkpoint jarredou edited is not documented. | https://huggingface.co/api/models/jarredou/BS-ROFO-SW-Fixed, https://huggingface.co/enerjazzer/BS-ROFO-SW-Fixed/raw/main/README.md | `separate-stems`, every work |
| BS-RoFormer Karaoke (frazer, becruily) | No declared license: the repository has no README or license field. | https://huggingface.co/api/models/becruily/bs-roformer-karaoke | `separate-vocals` (lead and backing vocals) |
| MDX23C DrumSep (aufr33, jarredou) | No declared license. The GitHub account `jarredou` no longer exists (404), so there is no official origin. | `gh api users/jarredou` (404) | `separate-drums` (6 drum pieces) |
| The 3 above | Today the only public copy of BS-Roformer-SW and DrumSep is the `model-configs` release of python-audio-separator (a third-party store); the karaoke model is downloaded first from its origin on Hugging Face. The app downloads them on first use with a fixed sha256 in `src/zapada/runtime/separation_models.json`; asking the authors for permission is still pending. | https://github.com/nomadkaraoke/python-audio-separator/releases/tag/model-configs | `download-model` |
| MAESTRO v3 (training data) | CC BY-NC-SA 4.0. Transkun (MIT) and Basic Pitch (Apache-2.0) were trained on it. The license of the weights is free; whether the dataset's license reaches the weights is an open legal question. | https://magenta.tensorflow.org/datasets/maestro; https://github.com/Yujia-Yan/Transkun (README: trained on Maestro V3); `spotify/basic-pitch` model card | `transcribe-audio`, `transcribe-track` |
| MusicNet, MIR-ST500, ENST-Drums, EGMD, URMP (training data of YourMT3, together with Slakh2100, GuitarSet and MAESTRO) | The code and weights of YourMT3 are Apache-2.0 (model card and `mimbres` Space). MAESTRO is CC BY-NC-SA 4.0 and ENST-Drums has restricted access; MIR-ST500 and URMP declare no license that could be confirmed. Whether the licenses of those datasets reach the weights is the same open legal question as MAESTRO. | https://huggingface.co/mimbres/YourMT3; https://github.com/mimbres/YourMT3 (README, dataset table) | `transcribe-track` (violin and viola) |
| pitch-benchmark (training data of SwiftF0) | CC BY-NC-SA 4.0, "research use". The code and model of SwiftF0 are MIT; whether the dataset's license reaches the weights is the same open legal question as MAESTRO. | https://huggingface.co/datasets/lars1234/pitch-benchmark; README of lars76/swift-f0-training | `transcribe-track` (voice, bass, brass, bowed strings) |
| MedleyDB Pitch, iKala (training data of Basic Pitch) | MedleyDB Pitch has restricted access on Zenodo, with no license in the record; the iKala page does not answer. Unconfirmed. | https://zenodo.org/records/2620624; http://mac.citi.sinica.edu.tw/ikala/ | `transcribe-track` |

Compatible with distributing Zapada Studio under GPL-3.0-or-later and with commercial use: everything else in the table below.
Audiveris (AGPL-3.0) and MuseScore Studio (GPL-3.0-only) run as separate programs; Rubber Band (GPL-2.0-or-later) is
used under the GPL, which allows commercial use.

The installers (AppImage, MSI and dmg) redistribute GPL binaries (FFmpeg, libmpv, Rubber Band) and LGPL ones (libplacebo, FluidSynth, libsndfile, Qt): each release publishes next to them the exact sources that were built (`packaging/sources.json`, `release` job of `.github/workflows/release.yml`). Audiveris and MuseScore do not come in the installer: the app downloads them from their official release when the user asks (1-click add-on).

## Check per component

### Application

| Component | License | Source consulted |
| --- | --- | --- |
| Qt / PySide6, shiboken6 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | PyPI `pyside6` 6.12.1, `license_expression` |
| mpv (libmpv) | GPL-2.0-or-later (LGPL-2.1-or-later if built without the GPL parts) | `Copyright` file of mpv-player/mpv |
| python-mpv | GPL-2.0-or-later OR LGPL-2.1-or-later | PyPI `mpv` 1.0.8 |
| Rubber Band Library | GPL-2.0-or-later (or a commercial license) | README of breakfastquay/rubberband |
| noisereduce | MIT | PyPI `noisereduce` 3.0.3 and GitHub API of timsainb/noisereduce |
| platformdirs | MIT | `METADATA` of `platformdirs` 4.14.9 (`License-Expression`) |
| filelock | Unlicense | PyPI `filelock` 4.3.3 |
| psutil | BSD-3-Clause | PyPI `psutil` 7.2.2 |
| FFmpeg | LGPL-2.1-or-later, GPL-2.0-or-later with the GPL parts | `LICENSE.md` of FFmpeg |
| yt-dlp | Unlicense | PyPI and GitHub API |
| NumPy | BSD-3-Clause (with 0BSD, MIT, Zlib, CC0-1.0 parts) | PyPI `numpy` 2.5.5 |
| OpenCV | Apache-2.0 | PyPI `opencv-python-headless`, GitHub API of opencv/opencv |
| librosa | ISC | PyPI and GitHub API |
| Mido | MIT | PyPI and GitHub API |
| python-rtmidi | MIT | PyPI (classifier) |
| python-sounddevice | MIT | PyPI and GitHub API |
| PortAudio | MIT | `LICENSE.txt` of PortAudio/portaudio |
| python-soundfile | BSD-3-Clause | PyPI and GitHub API |
| libsndfile | LGPL-2.1 | GitHub API of libsndfile/libsndfile |
| Verovio | LGPL-3.0-only | PyPI and GitHub API |
| pypdfium2 5.15.2, with PDFium inside the wheel (first page of a PDF score for its thumbnail) | Apache-2.0 OR BSD-3-Clause (PDFium: BSD-3-Clause) | PyPI `pypdfium2` 5.15.2 (`License-Expression`) and `LICENSE` of pdfium |
| QtAwesome | MIT | PyPI and README of spyder-ide/qtawesome |
| FluidSynth | LGPL-2.1-or-later | GitHub API; `copyright` of the `libfluidsynth3` package |
| sfizz | BSD-2-Clause | GitHub API of sfztools/sfizz |
| MuseScore Studio 4 | GPL-3.0-only | `LICENSE.txt` of musescore/MuseScore |
| python-zstandard 0.26.0 (unpacks the Audiveris `.deb` in the 1-click add-on) | BSD-3-Clause | PyPI `zstandard` 0.26.0 |
| Python 3.12.16 from python-build-standalone 20261210 (the one the installers bring) | PSF-2.0 | `LICENSE` of astral-sh/python-build-standalone and of CPython |
| Microsoft Visual C++ runtime (`msvcp140*.dll`, `vcruntime140*.dll`, `concrt140.dll`, `vcomp140.dll`), copied next to `python.exe` in the MSI because PyTorch needs it and a fresh Windows lacks it | Microsoft Visual Studio redistributable code (app-local deployment allowed); a system library under the GPL exception | learn.microsoft.com, "Redistributing Visual C++ files" |
| uv 0.13.14 (installs the AI engine on the first start) | MIT OR Apache-2.0 | `LICENSE-MIT` and `LICENSE-APACHE` of astral-sh/uv |
| libplacebo 7.387.0 (used by libmpv in the AppImage) | LGPL-2.1-or-later | `LICENSE` of haasn/libplacebo |
| LuaJIT 2.1 (used by libmpv in the AppImage) | MIT | `COPYRIGHT` of LuaJIT; Ubuntu 22.04 package `libluajit-5.1-2` |

### Engines

| Component | License | Source consulted |
| --- | --- | --- |
| Transkun 2.0.1 (code and 2.0 weights included in the package) | MIT | PyPI and GitHub API of Yujia-Yan/Transkun |
| NNLS Chroma and Chordino (Matthias Mauch; algorithm ported to NumPy in `zapada.chords`, with no code or data from the original) | GPL-2.0-or-later | `COPYING` and headers of `NNLSChroma.cpp` and `Chordino.cpp` in c4dm/nnls-chroma |
| moduleconf | MIT | PyPI |
| PyTorch | BSD-3-Clause (with Apache-2.0, MIT and other parts) | PyPI `torch`, `license_expression` |
| torchaudio | BSD-2-Clause | GitHub API of pytorch/audio |
| torchvision (layer blocks of the EfficientAT code) | BSD-3-Clause | `LICENSE` of pytorch/vision |
| python-soxr | LGPL-2.1-or-later | PyPI |
| Basic Pitch 0.4.0 (code and included ONNX model) | Apache-2.0 | README and GitHub API of spotify/basic-pitch; `spotify/basic-pitch` model card |
| SwiftF0 0.3.0 (code and included ONNX model) | MIT | PyPI `swift-f0` (`license_expression`) and LICENSE of GitHub lars76/swift-f0 |
| YourMT3 (code included in `engines/yourmt3/vendor_yourmt3`) and YPTF.MoE+Multi (noPS) weights | Apache-2.0 (Space and model card; the GitHub repository mimbres/YourMT3 declares GPL-3.0, an unexplained discrepancy; with either one Zapada Studio, GPL-3.0-or-later, can distribute it) | LICENSE and headers of the vendored code; model card and Space `mimbres/YourMT3`; GitHub API |
| PyTorch Lightning | Apache-2.0 | PyPI `pytorch-lightning` |
| ONNX Runtime | MIT | PyPI |
| resampy | ISC | PyPI |
| setuptools | MIT | PyPI |
| audio-separator 0.49.1 | MIT | PyPI and GitHub API |
| audioread (imported by audio-separator) | MIT | PyPI |
| NLTK (whisperx uses it to segment the lyrics; pinned below 3.10) | Apache-2.0 | PyPI `nltk` |
| Music Source Separation Training (ZFTurbo), BS-RoFormer code in `engines/separation/vendor_msst` | MIT | GitHub API; `vendor_msst/LICENSE` |
| EfficientAT (Florian Schmid), minimal classifier code in `engines/separation/vendor_efficientat` (drums or percussion in `curate-stems`) | MIT | GitHub API of fschmid56/EfficientAT; `vendor_efficientat/LICENSE` |
| BS-RoFormer (Phil Wang) | MIT | GitHub API of lucidrains/BS-RoFormer |
| rotary-embedding-torch, PoPE-pytorch, einops, beartype, PyYAML | MIT | PyPI |
| packaging | Apache-2.0 OR BSD-2-Clause | PyPI |
| Transformers | Apache-2.0 | GitHub API of huggingface/transformers |
| WhisperX 3.8.6 | BSD-2-Clause | PyPI and GitHub API of m-bain/whisperX |
| faster-whisper, CTranslate2 | MIT | PyPI |
| pyannote.audio | MIT | PyPI and GitHub API |
| Audiveris 5.11 | AGPL-3.0 | GitHub API of Audiveris/audiveris |
| OpenJDK 25 (the JRE Audiveris brings) | GPL-2.0-only WITH Classpath-exception-2.0 | `LICENSE` of openjdk/jdk |
| Tesseract OCR | Apache-2.0 | GitHub API |
| music21 | BSD-3-Clause | PyPI and GitHub API |
| Beat This! (code and published weights) | MIT | README of CPJKU/beat_this ("The code and the published model weights are released under the MIT license") |

### Models

| Model | License | Source consulted |
| --- | --- | --- |
| BS-Roformer-SW | No declared license (unconfirmed) | see above |
| BS-RoFormer Karaoke (frazer, becruily) | No declared license | see above |
| MDX23C DrumSep | No declared license (unconfirmed) | see above |
| MVSep Mega 53 stems | MIT (license of the repository; release v1.0.21 declares no other) | GitHub API of ZFTurbo/Music-Source-Separation-Training |
| EfficientAT `mn10_as_mAP_471.pt` (release v0.0.1, AudioSet) | MIT (license of the repository; the release declares no other) | GitHub API of fschmid56/EfficientAT; `vendor_efficientat/LICENSE` |
| YourMT3 YPTF.MoE+Multi (noPS) | Apache-2.0 (model card and Space; the GitHub repository declares GPL-3.0) | see "Engines" |
| Whisper large-v3 | MIT ("Whisper's code and model weights are released under the MIT License") | README of openai/whisper |
| `Systran/faster-whisper-large-v3` (the conversion WhisperX loads) | MIT | model card |
| pyannote segmentation (WhisperX voice activity detection) | MIT | model card of `pyannote/segmentation` |
| Beat This! `final0` | MIT | README of CPJKU/beat_this |
| Tesseract `eng.traineddata` | Apache-2.0 | GitHub API of tesseract-ocr/tessdata |

### Lyrics alignment models (one per language)

| Model | Languages | License |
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

The list is `ALIGN_MODELS` in `src/zapada/lyrics/align_models.py`: it is the same one the alignment stage uses and the one the About credits come from. Since 2026-12-03 the lyrics use only models with a free license (see [app.md](app.md)): Croatian has none and is aligned by verses, with the Whisper timings.

### Training data

| Dataset | License | Source consulted | Model |
| --- | --- | --- | --- |
| MAESTRO v3 | CC-BY-NC-SA-4.0 | https://magenta.tensorflow.org/datasets/maestro | Transkun, Basic Pitch, YourMT3 |
| GuitarSet | CC-BY-4.0 | Zenodo, record 3371780 | Basic Pitch, YourMT3 |
| AudioSet | CC-BY-4.0 for the labels; the audio is third-party YouTube videos and is not distributed (unconfirmed) | https://research.google.com/audioset/ | EfficientAT `mn10_as` |
| MedleyDB Pitch | Restricted access (unconfirmed) | Zenodo, record 2620624 | Basic Pitch |
| Slakh2100 | CC-BY-4.0 | Zenodo, record 4599666 | Basic Pitch, YourMT3 |
| MusicNet | CC-BY-4.0 (unconfirmed) | Zenodo, record 5120004 | YourMT3 |
| MIR-ST500 | Unconfirmed | https://github.com/York-Ji/MIR-ST500 | YourMT3 |
| ENST-Drums | Restricted access (unconfirmed) | Zenodo, record 7432188 | YourMT3 |
| Expanded Groove MIDI Dataset | CC-BY-4.0 (unconfirmed) | https://magenta.tensorflow.org/datasets/e-gmd | YourMT3 |
| URMP | Unconfirmed | https://labsites.rochester.edu/air/projects/URMP.html | YourMT3 |
| iKala | Unconfirmed (the page does not answer) | http://mac.citi.sinica.edu.tw/ikala/ | Basic Pitch |
| pitch-benchmark (pitch corpora gathered by lars76) | CC-BY-NC-SA-4.0 | https://huggingface.co/datasets/lars1234/pitch-benchmark | SwiftF0 |
| LibriSpeech | CC-BY-4.0 | https://www.openslr.org/12/ | wav2vec 2.0 (en) |
| Common Voice | CC0-1.0 (unconfirmed: the datasets page does not show it without JavaScript) | https://commonvoice.mozilla.org/datasets | wav2vec2 xlsr |

The training data of BS-Roformer-SW, the karaoke model, DrumSep, the Mega 53 and Whisper are not published by
their authors.

### Evaluation datasets (not distributed)

| Dataset | License | Source consulted | Use |
| --- | --- | --- | --- |
| GuitarSet (Xi et al., ISMIR 2018) | CC-BY-4.0 | Zenodo API, record 3371780 (`license: cc-by-4.0`, 2026-12-08) | `scripts/evaluate-chords-guitarset.py`: chords from the audio against those from the notes. It is downloaded to a working folder outside the repository; attribution: Q. Xi, R. Bittner, J. Pauwels, X. Ye and J. P. Bello, "GuitarSet: A Dataset for Guitar Transcription", ISMIR 2018. |

### Sounds, fonts, icons and instrument data

| Component | License | Source consulted |
| --- | --- | --- |
| Salamander Grand Piano V3 (Alexander Holm) | CC-BY-3.0 | item metadata on archive.org (`licenseurl`) |
| GeneralUser GS 2.0.3 (S. Christian Collins), fallback GM soundfont | its own license: free for your own music and software projects | `documentation/LICENSE.txt` of the mrbumpy409/GeneralUser-GS repository. The author warns that the provenance of the samples is not 100% certain. The direct download is not linked, only its site: https://www.schristiancollins.com |
| FluidR3_GM (Frank Wen), the system soundfont if GeneralUser GS is missing | MIT | `copyright` of the `fluid-soundfont-gm` package |
| MuseScore_General 0.2 (S. Christian Collins, derived from FluidR3Mono and FluidR3), the GM soundfont the installers bring | MIT | `MuseScore_General_License.md` at ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General (copied next to the `.sf3` in `share/soundfonts`) |
| VSCO 2 Community Edition (Versilian Studios) | CC0-1.0 | `LICENSE` of sgossner/VSCO-2-CE |
| Versilian Community Sample Library (VCSL) | CC0-1.0 | `LICENSE` of sgossner/VCSL |
| Naked Drums (Wilkinson Audio) | CC-BY-4.0 | `LICENSE` of sfzinstruments/WilkinsonAudio.NakedDrums |
| MTG SoloSax (Music Technology Group, UPF) | CC-BY-4.0 | `LICENSE` of sfzinstruments/MTG.SoloSax |
| Black and Blue Basses, Shinyguitar, Caveman Cosmonaut (Karoryfer Samples) | CC0-1.0 | `LICENSE` of each sfzinstruments/karoryfer.* repository |
| Double bass (dsmolken) | CC0-1.0 | `LICENSE` of sfzinstruments/dsmolken.double-bass |
| Inter 4.1 (Rasmus Andersson), the interface typeface, shipped with the app (Regular, Medium, SemiBold and Bold, and Inter Display Medium, SemiBold and Bold) | OFL-1.1 | `LICENSE.txt` of the `Inter-4.1.zip` release of rsms/inter (sha256 `9883fdd4a49d4fb66bd8177ba6625ef9a64aa45899767dde3d36aa425756b11e`, the same as the Homebrew `font-inter` cask), copied as `OFL.txt` next to the fonts in `src/zapada/app/ui/fonts/` |
| Caveat Brush (Pablo Impallari) | OFL-1.1 | `OFL.txt` of google/fonts (`ofl/caveatbrush`), copied next to the font in `assets/brand/source/fonts/`. Its outlines form the word "Zapada" and the 2 orange notes of the logo |
| Phosphor Icons (through QtAwesome) | MIT | README of QtAwesome; GitHub API of phosphor-icons/core |
| Zapada Studio instrument icons | GPL-3.0-or-later | drawn for Zapada Studio (`assets/instruments/README.md`) |
| Omar Caccia, layout of the 142-voice bandoneon | CC-BY-4.0 | the PDF: "Bandoneon 142 Keyboards Layout © by Omar Caccia is licensed under CC BY 4.0" |
| Krapovickas (2012), Heveling | Facts only, nothing copied | consulted to check the bandoneon layout |
| General MIDI Level 1 | Facts only, nothing copied | drum note numbers |
| Instrument catalog and fingering tables | GPL-3.0-or-later | own work, see [instruments.md](instruments.md) |

### Development and tests (not part of the app)

Used only to run or validate the tests.

| Component | License and source |
| --- | --- |
| Project.xsd and MetaData.xsd of DAWproject (Bitwig) | MIT, not applicable, `tests/fixtures/dawproject/`, only to validate the export in the tests |
| lxml | BSD-3-Clause, not applicable, PyPI (development only: validates the DAWproject against the schema in the tests) |
| pytest-xdist (and execnet) | MIT, not applicable, PyPI `pytest-xdist` 3.8.0 (development only: runs the suite in parallel, without entering the app), Suitable |
| pytest, pytest-qt | MIT, `METADATA` of `pytest-qt` 4.5.0 |
| Ruff | MIT, `METADATA` of `ruff` 0.17.6 |
| mir-eval | MIT, `METADATA` of `mir-eval` 0.8.2 (benchmarks only) |

## Competitor candidates (2026-12-08)


Checked before implementing each of these features. Those already in the code (Chordino, noisereduce, LRCLIB, DAWproject) appear in their tables above and in `credits.py`; the development ones, in "Development and tests". This is the record of what was evaluated.

| Component | Code | Weights and data | Source consulted | Decision |
| --- | --- | --- | --- | --- |
| NNLS Chroma and Chordino (Matthias Mauch) | GPL-2.0-or-later ("or (at your option) any later version" in the headers) | no weights or data | `COPYING`, headers of `NNLSChroma.cpp` and `Chordino.cpp` in c4dm/nnls-chroma | Suitable: ported to NumPy for the chord sheet |
| vamp (Python host) | MIT | not applicable | PyPI `vamp` 1.1.0 | Not needed if ported |
| BTC (jayg996/BTC-ISMIR19) | MIT | weights without a declared license; Isophonics and UsPop annotations without a visible license | GitHub API and README | Not suitable |
| Essentia models (MTG) | AGPL-3.0 | CC-BY-NC-SA-4.0 | https://essentia.upf.edu/models.html | Not suitable |
| crema (bmcfee) | BSD-2-Clause in `LICENSE.md`, ISC on PyPI (a contradiction) | `model.h5` weights without their own license; data unconfirmed | GitHub bmcfee/crema; PyPI `crema` 0.2.0 | Not suitable until the weights and data are confirmed |
| All-In-One (allin1) | MIT | weights without a declared license; madmom brings CC-BY-NC-SA-4.0 models | LICENSE and README of mir-aidj/all-in-one; README of CPJKU/madmom | Not suitable |
| SongFormer | CC-BY-4.0 | its weights CC BY 4.0 (badge, no field in the model card); it loads MuQ, whose weights are CC-BY-NC-4.0 | LICENSE of ASLP-lab/SongFormer; model card `OpenMuQ/MuQ-large-msd-iter` | Not suitable |
| MSAF | MIT | no weights | GitHub API and PyPI `msaf` 0.1.84 | Only as a reference: it does not declare Python 3.12 and depends on old packages |
| Apollo (JusperLee) | CC-BY-SA-4.0 | CC-BY-SA-4.0, trained on MUSDB18 (academic use only) | LICENSE, model card `JusperLee/Apollo`, https://sigsep.github.io/datasets/musdb.html | Not suitable |
| DeepFilterNet, resemble-enhance | MIT (and Apache-2.0 in DeepFilterNet) | speech models; data unconfirmed | PyPI; model card `ResembleAI/resemble-enhance` | Not used: they are for speech, not music |
| noisereduce | MIT | no weights | GitHub API and PyPI `noisereduce` 3.0.3 | Suitable for the audio cleanup |
| LRCLIB | MIT server (`LICENSE` of github.com/tranxuanthang/lrclib) | data without a declared license or published terms (https://lrclib.net/terms has no text); the documentation asks to identify the client with a User-Agent (name, version and link) and to respect Retry-After; Zapada Studio does both. Sending one request at a time is the app's own rule, not LRCLIB's. Registering an app (Lrclib-App-Id) is optional and only raises the limit | https://lrclib.net/docs; github.com/tranxuanthang/lrclib | Only on the user's request; credit verified, with the note that the lyrics belong to their authors |
| DAWproject (Bitwig) | MIT | not applicable | GitHub API of bitwig/dawproject | Suitable for the DAWproject export |
| pianoplayer | MIT | uses no data; the PIG dataset has no confirmed license | GitHub API of marcomusy/pianoplayer | Only as a reference: the piano fingering uses our own Viterbi |

### Services queried on request

| Service | License | Source consulted |
| --- | --- | --- |
| LRCLIB (`https://lrclib.net`), lyrics search | MIT server (`LICENSE` of github.com/tranxuanthang/lrclib); the data (lyrics) have no declared license and belong to their authors (https://lrclib.net/docs, https://lrclib.net/terms without text) | queried only when the user presses "Search lyrics on LRCLIB" (title and artist, nothing else); it goes with the User-Agent `Zapada Studio/<version>` and respects Retry-After (requirements of https://lrclib.net/docs, which the app meets); one request at a time is the app's own rule; no lyrics are copied or redistributed: they stay in the user's work folder |
