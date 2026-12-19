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
| The 3 above | The only public copy of BS-Roformer-SW and DrumSep is the `model-configs` release of python-audio-separator (a third-party store); the karaoke model is downloaded first from its origin on Hugging Face. The app downloads them on first use with a fixed sha256 in `src/zapada/runtime/separation_models.json`; asking the authors for permission is still pending. | https://github.com/nomadkaraoke/python-audio-separator/releases/tag/model-configs | `download-model` |
| MAESTRO v3 (training data) | CC BY-NC-SA 4.0. Transkun (MIT) and Basic Pitch (Apache-2.0) were trained on it. The license of the weights is free; whether the dataset's license reaches the weights is an open legal question. | https://magenta.tensorflow.org/datasets/maestro; https://github.com/Yujia-Yan/Transkun (README: trained on Maestro V3); `spotify/basic-pitch` model card | `transcribe-piano-stem`, `transcribe-track` |
| MusicNet, MIR-ST500, ENST-Drums, EGMD, URMP (training data of YourMT3, together with Slakh2100, GuitarSet and MAESTRO) | The code and weights of YourMT3 are Apache-2.0 (model card and `mimbres` Space). MAESTRO is CC BY-NC-SA 4.0 and ENST-Drums has restricted access; MIR-ST500 and URMP declare no license that could be confirmed. Whether the licenses of those datasets reach the weights is the same open legal question as MAESTRO. | https://huggingface.co/mimbres/YourMT3; https://github.com/mimbres/YourMT3 (README, dataset table) | `transcribe-track` (violin and viola) |
| pitch-benchmark (training data of SwiftF0) | CC BY-NC-SA 4.0, "research use". The code and model of SwiftF0 are MIT; whether the dataset's license reaches the weights is the same open legal question as MAESTRO. | https://huggingface.co/datasets/lars1234/pitch-benchmark; README of lars76/swift-f0-training | `transcribe-track` (voice, bass, brass, bowed strings) |
| CHiAKi voicebank 1.8 (Chiaki.C) | Its own terms of use, not an open license (the Chinese version prevails; English version dated 2026-12-07, the same text as `Singers/Chiaki/terms.txt` of the download). Downloading or using the voice accepts them, so the app shows a summary and the link and asks before the first download. Allowed: using what it sings in any work, commercial ones included, crediting "Vocal: CHiAKi (DiffSinger)"; embedding it in an app with that credit, the voicebank version and the terms or their link. Not allowed: selling or sharing the voicebank by itself (link to the official page instead), changing its `.onnx` files or embeds, extracting its weights; models derived from it only for non-commercial use. Charging users for a product that uses it (a paid app or service) needs writing to voice@chiaki.ch first. The voice is not in the installer: the app downloads it from the official release when the user asks. | https://chiaki.ch/en/character/chiaki#terms | `sing-lyrics` (on demand) |
| MedleyDB Pitch, iKala (training data of Basic Pitch) | MedleyDB Pitch has restricted access on Zenodo, with no license in the record; the iKala page does not answer. Unconfirmed. | https://zenodo.org/records/2620624; http://mac.citi.sinica.edu.tw/ikala/ | `transcribe-track` |

Compatible with distributing Zapada Studio under GPL-3.0-or-later and with commercial use: everything else in the table below.
Audiveris (AGPL-3.0) and MuseScore Studio (GPL-3.0-only) run as separate programs.

The installers (AppImage, deb, rpm, MSI and dmg) redistribute LGPL binaries (libmpv, FFmpeg, libplacebo, FluidSynth, libsndfile, LAME, Qt): each release publishes next to them the exact sources that were built (`packaging/sources.json`, `release` job of `.github/workflows/release.yml`). Audiveris and MuseScore do not come in the installer: the app downloads them from their official release when the user asks (1-click add-on). The same goes for OpenUtau-Chiaki with the CHiAKi voice, after its terms are accepted (`install-addon openutau --accept-terms`).

## Check per component

### Application

| Component | License | Source consulted |
| --- | --- | --- |
| Qt / PySide6, shiboken6 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | PyPI `pyside6` 6.12.1, `license_expression` |
| mpv (libmpv) 0.42.0 | LGPL-2.1-or-later as shipped: GPL-2.0-or-later by default, LGPL-2.1-or-later with `-Dgpl=false`, which the build uses on Linux (`packaging/linux/build-native.sh`) and macOS (`scripts/build-macos.sh`) and which mpv's official `libmpv-...-lgpl.zip` for Windows uses too. `-Dgpl=false` refuses X11, CD, DVD (dvdnav, dvda) and DVB input, JACK, OSS, libcaca and Direct3D, none of which the app uses (it draws through the render API). The GPL time-stretch library is off in every build. | `Copyright` and `meson.build` of mpv-player/mpv; the `-Dgpl=false` entry of the Configuration string inside `libmpv-2.dll` |
| python-mpv | GPL-2.0-or-later OR LGPL-2.1-or-later | PyPI `mpv` 1.0.8 |
| Signalsmith Stretch 1.4.0 (vendored in `native/stretch`, built into our `zapada-stretch` library) | MIT | `LICENSE.txt` of Signalsmith-Audio/signalsmith-stretch, tag 1.4.0 |
| Signalsmith Linear 0.6.6 (vendored with it) | MIT | `LICENSE.txt` of Signalsmith-Audio/linear, tag 0.6.6 |
| platformdirs | MIT | `METADATA` of `platformdirs` 4.14.9 (`License-Expression`) |
| filelock | Unlicense | PyPI `filelock` 4.3.3 |
| psutil | BSD-3-Clause | PyPI `psutil` 7.2.2 |
| FFmpeg 9.1 (libraries and the `ffmpeg` and `ffprobe` programs) | LGPL as shipped, never GPL: Linux and Windows use the `lgpl-shared` build of FFmpeg-Builds (`--enable-version3`, so LGPL-3.0-or-later; no `--enable-gpl`, `--enable-nonfree`, x264, x265, libpostproc or a GPL time-stretch library), macOS builds FFmpeg 9.1 from source in `scripts/build-macos.sh` with no `--enable-gpl` or `--enable-version3` (LGPL-2.1-or-later). The software encoders are therefore OpenH264 for H.264 and SVT-AV1 for AV1, never libx264; the graphics card encoders (NVENC, Quick Sync, AMF, VideoToolbox) come first when a test encode works (`zapada.runtime.video_encoders`). The libmpv of Windows carries its own FFmpeg inside, also the LGPL build. Each build script fails if `ffmpeg -buildconf` shows `--enable-gpl` or a library needs a GPL time-stretch library, x264 or x265. | `LICENSE.md` of FFmpeg; `ffmpeg -buildconf` of each build |
| OpenH264 (inside the FFmpeg builds) | BSD-2-Clause | `LICENSE` of cisco/openh264; `--enable-libopenh264` in `ffmpeg -buildconf` |
| yt-dlp | Unlicense | PyPI and GitHub API |
| NumPy | BSD-3-Clause (with 0BSD, MIT, Zlib, CC0-1.0 parts) | PyPI `numpy` 2.5.5 |
| OpenCV | Apache-2.0 | PyPI `opencv-python-headless`, GitHub API of opencv/opencv |
| librosa | ISC | PyPI and GitHub API |
| Mido | MIT | PyPI and GitHub API |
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
| MusicXML 4.0 schema and standard sounds (`musicxml.xsd`, `xml.xsd`, `xlink.xsd`, `sounds.xml`; test data in `tests/data/musicxml`, not shipped with the app: the tests validate the exported scores against it) | W3C Community Final Specification Agreement (FSA), which grants a copyright license to copy and modify the specification | Header of `musicxml.xsd` 4.0 (w3c/musicxml); https://www.w3.org/community/about/agreements/fsa/ |
| python-zstandard 0.26.0 (unpacks the Audiveris `.deb` in the 1-click add-on) | BSD-3-Clause | PyPI `zstandard` 0.26.0 |
| Python 3.12.16 from python-build-standalone 20261210 (the one the installers bring) | PSF-2.0 | `LICENSE` of astral-sh/python-build-standalone and of CPython |
| Microsoft Visual C++ runtime (`msvcp140*.dll`, `vcruntime140*.dll`, `concrt140.dll`, `vcomp140.dll`), copied next to `python.exe` in the MSI because PyTorch needs it and a fresh Windows lacks it | Microsoft Visual Studio redistributable code (app-local deployment allowed); a system library under the GPL exception | learn.microsoft.com, "Redistributing Visual C++ files" |
| uv 0.13.14 (installs the AI engine on the first start) | MIT OR Apache-2.0 | `LICENSE-MIT` and `LICENSE-APACHE` of astral-sh/uv |
| Deno 2.9.9 (the JavaScript runtime yt-dlp needs for YouTube, in the 3 installers) | MIT | `LICENSE.md` of denoland/deno and its GitHub API |
| libplacebo 7.387.0 (used by libmpv in the AppImage) | LGPL-2.1-or-later | `LICENSE` of haasn/libplacebo |
| LuaJIT 2.1 (used by libmpv in the AppImage) | MIT | `COPYRIGHT` of LuaJIT; Ubuntu 22.04 package `libluajit-5.1-2` |

### Libraries inside the native builds

The FFmpeg, libmpv, FluidSynth and sfizz binaries carry these libraries (static inside the FFmpeg and libmpv builds on Linux and Windows, as shared libraries bundled by dylibbundler on macOS). The list comes from `ffmpeg -buildconf` of the BtbN `lgpl-shared` build (`--enable-version3`), the Configuration string of the official `libmpv-2.dll` (`-Dgpl=false`), the `otool -L` closure of the dmg, the libraries `packaging/linux/build-native.sh` collects and the imports of the DLLs that `scripts/build-windows.ps1` copies, all read from the real binaries of the installers. Every license is LGPL or more permissive, so each one is compatible with GPL-3.0-or-later. No GPL-only library is shipped in the native part: GNU readline (GPL-3.0), which Homebrew's FluidSynth links, is avoided by building FluidSynth 2.6.3 from source with `-Denable-readline=OFF`, and each build script fails when any file it bundles needs or contains readline, x264, x265, Xvid, fdk-aac, Postproc, Rubber Band or another GPL or nonfree library, or when FFmpeg's `-buildconf` has `--enable-gpl` or `--enable-nonfree`, or libmpv lacks `-Dgpl=false`. The sources of the LGPL parts of the Linux installer (mpv, FFmpeg, libplacebo, FluidSynth, sfizz, PortAudio, LAME; the FFmpeg that the macOS build compiles too) are published with each release (`packaging/sources.json`, `native-sources` step of `.github/workflows/release.yml`); the other libraries are fetched from the upstream address in the About dialog and from the FFmpeg-Builds recipes at the pinned tag.

| Component | License | Installers |
| --- | --- | --- |
| [LAME (libmp3lame)](https://lame.sourceforge.io) | LGPL-2.0-or-later | All installers |
| [libaom](https://aomedia.googlesource.com/aom) | BSD-2-Clause | Linux and Windows installers |
| [dav1d](https://code.videolan.org/videolan/dav1d) | BSD-2-Clause | All installers |
| [SVT-AV1](https://gitlab.com/AOMediaCodec/SVT-AV1) | BSD-3-Clause-Clear, with the Alliance for Open Media Patent License 1.0 (`PATENTS.md`) | Linux, Windows and macOS installers (inside FFmpeg; the software AV1 encoder of the video export) |
| [rav1e](https://github.com/xiph/rav1e) | BSD-2-Clause | Linux and Windows installers |
| [libvpx](https://www.webmproject.org/code/) | BSD-3-Clause | All installers |
| [libwebp](https://developers.google.com/speed/webp) | BSD-3-Clause | Linux and Windows installers |
| [Opus](https://opus-codec.org) | BSD-3-Clause | All installers |
| [libvorbis](https://xiph.org/vorbis/) | BSD-3-Clause | All installers |
| [libogg](https://xiph.org/ogg/) | BSD-3-Clause | All installers |
| [libtheora](https://xiph.org/theora/) | BSD-3-Clause | Linux and Windows installers |
| [FLAC](https://xiph.org/flac/) | BSD-3-Clause | All installers |
| [mpg123](https://www.mpg123.de) | LGPL-2.1-only | Windows and macOS installers |
| [OpenJPEG](https://www.openjpeg.org) | BSD-2-Clause | Linux and Windows installers |
| [libjxl](https://github.com/libjxl/libjxl) | BSD-3-Clause | Linux and Windows installers |
| [Kvazaar](https://github.com/ultravideo/kvazaar) | BSD-3-Clause | Linux and Windows installers |
| [VVenC](https://github.com/fraunhoferhhi/vvenc) | BSD-3-Clause-Clear | Linux and Windows installers |
| [LCEVCdec](https://github.com/v-novaltd/LCEVCdec) | BSD-3-Clause-Clear | Linux and Windows installers |
| [OpenAPV](https://github.com/openapv/openapv) | BSD-3-Clause | Linux and Windows installers |
| [uavs3d](https://github.com/uavs3/uavs3d) | BSD-3-Clause | Linux and Windows installers |
| [libvmaf](https://github.com/Netflix/vmaf) | BSD-2-Clause-Patent | Linux and Windows installers |
| [OpenCORE AMR](https://opencore-amr.sourceforge.io) | Apache-2.0 | Linux and Windows installers |
| [TwoLAME](https://www.twolame.org) | LGPL-2.1-or-later | Linux and Windows installers |
| [libaribb24](https://github.com/nkoriyama/aribb24) | LGPL-3.0-or-later | Linux and Windows installers |
| [libaribcaption](https://github.com/xqq/libaribcaption) | MIT | Linux and Windows installers |
| [libzvbi](https://github.com/zapping-vbi/zvbi) | LGPL-2.0-or-later | Windows installer |
| [libass](https://github.com/libass/libass) | ISC | All installers |
| [libunibreak](https://github.com/adah1972/libunibreak) | Zlib | macOS installer |
| [FriBidi](https://github.com/fribidi/fribidi) | LGPL-2.1-or-later | All installers |
| [HarfBuzz](https://github.com/harfbuzz/harfbuzz) | MIT | All installers |
| [FreeType](https://freetype.org) | FTL OR GPL-2.0-or-later | All installers |
| [Fontconfig](https://www.freedesktop.org/wiki/Software/fontconfig/) | MIT | Linux and Windows installers |
| [Little CMS](https://www.littlecms.com) | MIT | All installers |
| [libbluray](https://www.videolan.org/developers/libbluray.html) | LGPL-2.1-or-later | Linux and Windows installers |
| [Game Music Emu (libgme)](https://github.com/libgme/game-music-emu) | LGPL-2.1-or-later | Linux and Windows installers |
| [libopenmpt](https://lib.openmpt.org) | BSD-3-Clause | Linux and Windows installers |
| [librsvg](https://gitlab.gnome.org/GNOME/librsvg) | LGPL-2.1-or-later | Linux and Windows installers |
| [libxml2](https://gitlab.gnome.org/GNOME/libxml2) | MIT | Linux and Windows installers |
| [zimg](https://github.com/sekrit-twc/zimg) | WTFPL | Linux and Windows installers |
| [SoX Resampler (libsoxr)](https://sourceforge.net/projects/soxr/) | LGPL-2.1-or-later | All installers |
| [Snappy](https://github.com/google/snappy) | BSD-3-Clause | Linux and Windows installers |
| [libssh](https://www.libssh.org) | LGPL-2.1-or-later | Linux and Windows installers |
| [curl](https://curl.se) | curl | Linux and Windows installers |
| [OpenSSL](https://www.openssl.org) | Apache-2.0 | Linux installer |
| [Secure Reliable Transport (SRT)](https://github.com/Haivision/srt) | MPL-2.0 | Linux and Windows installers |
| [librist](https://code.videolan.org/rist/librist) | BSD-2-Clause | Linux and Windows installers |
| [ZeroMQ](https://zeromq.org) | MPL-2.0 | Linux and Windows installers |
| [GMP](https://gmplib.org) | LGPL-3.0-or-later OR GPL-2.0-or-later | Linux and Windows installers |
| [Chromaprint](https://acoustid.org/chromaprint) | MIT | Linux and Windows installers |
| [XZ Utils (liblzma)](https://tukaani.org/xz/) | 0BSD | Linux and Windows installers |
| [zlib](https://zlib.net) | Zlib | Linux and Windows installers |
| [GNU libiconv](https://www.gnu.org/software/libiconv/) | LGPL-2.1-or-later | Windows installer |
| [OpenAL Soft](https://openal-soft.org) | LGPL-2.0-or-later | Linux and Windows installers |
| [SDL 2](https://libsdl.org) | Zlib | Linux and Windows installers |
| [LV2](https://lv2plug.in) | ISC | Linux and Windows installers |
| [VapourSynth](https://www.vapoursynth.com) | LGPL-2.1-or-later | Linux and Windows installers |
| [Intel oneVPL](https://github.com/intel/libvpl) | MIT | Linux and Windows installers |
| [AMD AMF](https://github.com/GPUOpen-LibrariesAndSDKs/AMF) | MIT | Linux and Windows installers |
| [nv-codec-headers](https://github.com/FFmpeg/nv-codec-headers) | MIT | Linux and Windows installers |
| [libva](https://github.com/intel/libva) | MIT | Linux installer |
| [libdrm](https://gitlab.freedesktop.org/mesa/drm) | MIT | Linux installer |
| [libxcb](https://xcb.freedesktop.org) | MIT | Linux and macOS installers |
| [PulseAudio client library (libpulse)](https://www.freedesktop.org/wiki/Software/PulseAudio/) | LGPL-2.1-or-later | Linux installer |
| [libasyncns](https://0pointer.de/lennart/projects/libasyncns/) | LGPL-2.1-or-later | Linux installer |
| [libarchive](https://www.libarchive.org) | BSD-2-Clause | Windows installer |
| [uchardet](https://www.freedesktop.org/wiki/Software/uchardet/) | MPL-1.1 OR GPL-2.0-or-later OR LGPL-2.1-or-later | Windows installer |
| [libsixel](https://github.com/saitoha/libsixel) | MIT | Windows installer |
| [MuJS](https://mujs.com) | ISC | Windows installer |
| [shaderc](https://github.com/google/shaderc) | Apache-2.0 | Windows and macOS installers |
| [SPIRV-Cross](https://github.com/KhronosGroup/SPIRV-Cross) | Apache-2.0 | Windows installer |
| [Vulkan Loader](https://github.com/KhronosGroup/Vulkan-Loader) | Apache-2.0 | Windows and macOS installers |
| [GLib](https://gitlab.gnome.org/GNOME/glib) | LGPL-2.1-or-later | macOS installer |
| [PCRE2](https://github.com/PCRE2Project/pcre2) | BSD-3-Clause | macOS installer |
| [GNU gettext (libintl)](https://www.gnu.org/software/gettext/) | LGPL-2.1-or-later | macOS installer |
| [libgcrypt](https://gnupg.org/software/libgcrypt/) | LGPL-2.1-or-later | Linux installer |
| [libbsd](https://libbsd.freedesktop.org) | BSD-3-Clause AND ISC AND MIT | Linux installer |
| [libmd](https://www.hadrons.org/software/libmd/) | BSD-3-Clause AND ISC AND Beerware | Linux installer |
| [libcap](https://sites.google.com/site/fullycapable/) | BSD-3-Clause OR GPL-2.0-only | Linux installer |
| [libapparmor](https://gitlab.com/apparmor/apparmor) | LGPL-2.1-or-later | Linux installer |
| [LZ4](https://lz4.org) | BSD-2-Clause | Linux installer |
| [Zstandard (libzstd)](https://facebook.github.io/zstd/) | BSD-3-Clause OR GPL-2.0-only | Linux installer |
| [Brotli](https://github.com/google/brotli) | MIT | Linux and macOS installers |
| [libpng](https://www.libpng.org) | libpng-2.0 | Linux and macOS installers |
| [Graphite2](https://graphite.sil.org) | LGPL-2.1-or-later OR MPL-2.0 OR GPL-2.0-or-later | Linux and macOS installers |
| [libjpeg-turbo](https://libjpeg-turbo.org) | IJG AND BSD-3-Clause AND Zlib | macOS installer |
| [libX11](https://gitlab.freedesktop.org/xorg/lib/libx11) | MIT | macOS installer |
| [libXau](https://gitlab.freedesktop.org/xorg/lib/libxau) | MIT | macOS installer |
| [libXdmcp](https://gitlab.freedesktop.org/xorg/lib/libxdmcp) | MIT | macOS installer |
| [SDL 3](https://libsdl.org) | Zlib | Windows installer |
| [Abseil (inside sfizz)](https://abseil.io) | Apache-2.0 | All installers |

LAME is the MP3 encoder of FFmpeg in the 3 installers (`--enable-libmp3lame`; the macOS build takes LAME 4.1 from Homebrew, the Linux and Windows builds the revision pinned by FFmpeg-Builds). It is LGPL-2.0-or-later and it is published as `lame-4.1.tar.gz` with the other sources.

The macOS mpv is configured with `-Dgpl=false -Drubberband=disabled -Dlibmpv=true -Dcplayer=false -Dlua=luajit -Djavascript=disabled -Dvulkan=enabled -Dlibarchive=disabled -Dcdda=disabled -Ddvdnav=disabled -Dlibbluray=disabled -Duchardet=disabled -Dzimg=disabled`. Vulkan is enabled only because the Swift Cocoa view of mpv 0.42 needs it to build: the Vulkan loader (Apache-2.0) is bundled, but not MoltenVK, and the app never starts the Vulkan backend (it draws through the OpenGL render API).

### Engines

| Component | License | Source consulted |
| --- | --- | --- |
| Transkun 2.0.1 (code and 2.0 weights included in the package) | MIT | PyPI and GitHub API of Yujia-Yan/Transkun |
| NNLS Chroma (Matthias Mauch; algorithm ported to NumPy in `zapada.chords`, with no code or data from the original; runs only in the `chords` engine process, which the app does not import; the chords are decoded by our own hybrid model, Chordino's decoder is no longer used) | GPL-2.0-or-later | `COPYING` and headers of `NNLSChroma.cpp` in c4dm/nnls-chroma |
| moduleconf | MIT | PyPI |
| PyTorch | BSD-3-Clause (with Apache-2.0, MIT and other parts) | PyPI `torch`, `license_expression` |
| AMD's PyTorch for ROCm 10.2 on Windows (`torch` 2.14.0+rocm10.2.0, `torchaudio` 2.11.0.3, `torchvision` 0.29.0 and one `amd-torch-device-gfx*` and `amd-torchvision-device-gfx*` per AMD GPU family or group of families; only in the `rocm` variant on Windows, downloaded from stable.repo.amd.com by the user's machine, not bundled) | `torch`: Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND MIT; `torchaudio`: BSD (its `LICENSE`); `torchvision`: BSD. The `amd-*-device-gfx*` wheels carry no license file and their metadata declares none: unconfirmed (they hold the GPU code of the same torch and torchvision builds) | `METADATA` (`License-Expression`, `License`) of `torch-2.14.0+rocm10.2.0-cp312-cp312-win_amd64.whl`, `torchvision-0.29.0+rocm10.2.0` and `torchaudio-2.11.0.3+rocm10.2.0` and of the `gfx1100` device wheels (https://stable.repo.amd.com/rocm/whl-next/) |
| torchaudio | BSD-2-Clause | GitHub API of pytorch/audio |
| torchvision (layer blocks of the EfficientAT code) | BSD-3-Clause | `LICENSE` of pytorch/vision |
| Triton (`triton` with the CUDA variants, `triton-rocm` and `triton-xpu` in the `rocm` and `xpu` variants of the engine) | MIT | PyPI `triton` (`license`: MIT) and PyPI classifiers of `triton-rocm` and `triton-xpu` |
| ROCm SDK wheels 7.14.1 on Linux and 10.2.0 on Windows (`rocm`, `rocm-sdk-core`, `rocm-sdk-libraries` and one `rocm-sdk-device-gfx*` per AMD GPU family, plus `rocm-bootstrap` 0.3.0 on Windows, MIT in its metadata; only in the `rocm` variant; downloaded from repo.amd.com (Linux) or stable.repo.amd.com (Windows) by the user's machine, not bundled) | Mixed, per component. The `rocm-sdk-core` wheel carries the license file of each component: MIT (AMD SMI, hipcc, hsa-amd-aqlprofile, rocprofiler-register, roctracer), Apache-2.0 with LLVM exceptions (amd_comgr) and the University of Illinois/NCSA license (rocminfo, ROCR-Runtime). The `rocm-sdk-libraries` and `rocm-sdk-device-gfx*` wheels carry no license file and their metadata declares none: unconfirmed (the AMD ROCm libraries are MIT in their repositories, which was not checked per library). The PyPI projects `rocm` and `rocm-sdk-*` are placeholders (0.1.0) with no license | Files `share/doc/*/LICENSE*` inside `rocm_sdk_core-7.14.1-py3-none-linux_x86_64.whl` and the `METADATA` of the libraries and `gfx1100` wheels (https://repo.amd.com/rocm/whl-multi-arch/; the 10.2.0 Windows wheels at https://stable.repo.amd.com/rocm/whl-next/ have the same layout: `rocm_sdk_core` carries `share/doc/*/LICENSE*` and the libraries and device wheels declare none); `SPDX-License-Identifier: MIT` in the sources of the `rocm` 10.2.0 sdist; `LICENSE` (MIT) of https://github.com/ROCm/TheRock |
| NVIDIA CUDA runtime libraries (`nvidia-cublas-cu12`, `nvidia-cuda-runtime-cu12`, `nvidia-cudnn-cu12`, `nvidia-nccl-cu12`, `nvidia-nvjitlink-cu12` and the rest of the `nvidia-*` wheels of `uv.lock`, in the `cuda` and `cuda13` variants; downloaded by the user's machine, not bundled by us) | NVIDIA proprietary: the PyPI metadata of `nvidia-cublas-cu12`, `nvidia-cuda-runtime-cu12`, `nvidia-cuda-nvrtc-cu12` and `nvidia-cufft-cu12` declares `LicenseRef-NVIDIA-Proprietary` (not open source; governed by the NVIDIA CUDA Toolkit End User License Agreement, which is what NVIDIA links for the CUDA components). Unconfirmed for the other `nvidia-*` wheels (for example `nvidia-cudnn-cu12`, whose PyPI `license` field is empty; the `-cu13` wheels were not read): no wheel was opened to read its own license file | PyPI JSON of each package (https://pypi.org/pypi/nvidia-cublas-cu12/json); https://docs.nvidia.com/cuda/eula/index.html |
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
| OpenUtau-Chiaki 1.2.1 (fork of OpenUtau, command line `OpenUtau.Cli`) | MIT ("Copyright (c) 2014 StAkira") | GitHub API of chiakich/OpenUtau-chiaki and of stakira/OpenUtau; `LICENSE.txt` of the release |
| .NET runtime (inside the OpenUtau-Chiaki release) | MIT | GitHub API of dotnet/runtime |
| DiffSinger (Team OpenVPI), the synthesis the CHiAKi voice is made with | Apache-2.0 | GitHub API of openvpi/DiffSinger |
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
| CHiAKi voicebank 1.8 (Chiaki.C; inside the OpenUtau-Chiaki 1.2.1 release, `Singers/Chiaki`) | Its own terms (see "Problematic licenses") | https://chiaki.ch/en/character/chiaki#terms; `Singers/Chiaki/terms.txt` and `credits.txt` |
| chiaki_vocoder 2026.12.1 (NSF-HiFiGAN by Chiaki.C, trained from scratch) | Apache-2.0 | `Singers/Chiaki/dsvocoder/LICENSE` and `credits.txt` of the release |
| Zapada Studio percussion sound classifier (`zapada-percussion-classifier-1.npz`, a release asset of this repository downloaded on first use), trained by `scripts/train-percussion-classifier.py` | GPL-3.0-or-later (ours); trained only on CC0, CC-BY-4.0, MIT and GPL-2.0-or-later sounds (below, "Percussion sound classifier") | this repository |
| Zapada Studio track instrument classifier (`zapada-track-classifier-1.npz`, a release asset of this repository downloaded by the first separation of the other instruments), trained by `scripts/train-track-classifier.py` | GPL-3.0-or-later (ours); trained only on CC0, CC-BY-4.0, MIT and GPL-2.0-or-later sounds and our own synthesis (below, "Track instrument classifier") | this repository |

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

The list is `ALIGN_MODELS` in `src/zapada/lyrics/align_models.py`: it is the same one the alignment stage uses and the one the About credits come from. The lyrics use only models with a free license (see [app.md](app.md)): Croatian has none and is aligned by verses, with the Whisper timings.

### Training data

| Dataset | License | Source consulted | Model |
| --- | --- | --- | --- |
| MAESTRO v3 | CC-BY-NC-SA-4.0 | https://magenta.tensorflow.org/datasets/maestro | Transkun, Basic Pitch, YourMT3 |
| GuitarSet | CC-BY-4.0 | Zenodo, record 3371780 | Basic Pitch, YourMT3 |
| AudioSet | CC-BY-4.0 for the labels; the audio is third-party YouTube videos and is not distributed (unconfirmed) | https://research.google.com/audioset/ | EfficientAT `mn10_as` |
| MedleyDB Pitch | Restricted access (unconfirmed) | Zenodo, record 2620624 | Basic Pitch |
| Slakh2100 | CC-BY-4.0 | Zenodo, record 4599666 | Basic Pitch, YourMT3 |
| VocalSet (Wilkins, Seetharaman, Wahl, Pardo) | CC-BY-4.0 | Zenodo, record 1442513; `Singers/Chiaki/credits.txt` | chiaki_vocoder |
| NIT SONG070 F001 (Nagoya Institute of Technology) | CC-BY-3.0 (as `credits.txt` of the voicebank declares; http://hts.sp.nitech.ac.jp/ did not answer, unconfirmed online) | `Singers/Chiaki/credits.txt` | CHiAKi voicebank, chiaki_vocoder |
| MusicNet | CC-BY-4.0 (unconfirmed) | Zenodo, record 5120004 | YourMT3 |
| MIR-ST500 | Unconfirmed | https://github.com/York-Ji/MIR-ST500 | YourMT3 |
| ENST-Drums | Restricted access (unconfirmed) | Zenodo, record 7432188 | YourMT3 |
| Expanded Groove MIDI Dataset | CC-BY-4.0 (unconfirmed) | https://magenta.tensorflow.org/datasets/e-gmd | YourMT3 |
| URMP | Unconfirmed | https://labsites.rochester.edu/air/projects/URMP.html | YourMT3 |
| iKala | Unconfirmed (the page does not answer) | http://mac.citi.sinica.edu.tw/ikala/ | Basic Pitch |
| pitch-benchmark (pitch corpora gathered by lars76) | CC-BY-NC-SA-4.0 | https://huggingface.co/datasets/lars1234/pitch-benchmark | SwiftF0 |
| Percussion one-shots of VCSL and VSCO 2 CE; drum kits, percussion, mallets and pitched instruments of FluidR3_GM and MuseScore_General rendered with FluidSynth; Naked Drums rendered with sfizz; Hydrogen kits ElectricEmpireKit, HardElectro1 and VariBreaks (Artemiy Pavlov), ColomboAcousticDrumkit (Marcos Guglielmetti) and Audiophob | CC0-1.0 (VCSL, VSCO 2 CE, Audiophob), MIT (both soundfonts), CC-BY-4.0 (Naked Drums), GPL-2.0-or-later (the Pavlov kits, Colombo with its composition exception) | "Sounds, fonts, icons and instrument data"; Debian `copyright` of `hydrogen-drumkits` | Zapada Studio percussion sound classifier |
| Groove MIDI Dataset v1.0.0 (Google Magenta; Gillick et al., ICML 2019): the audio and MIDI of its train split | CC-BY-4.0 (`LICENSE` in the zip) | https://magenta.tensorflow.org/datasets/groove | Zapada Studio percussion sound classifier |
| DrumGizmo kits DRSKit 2.1, CrocellKit 1.1, MuldjordKit 3 and The Aasimonster 2.1 (DrumGizmo.org; recorded for Lars Muldjord, the bands Crocell and DIE), 16 velocity layers of each instrument with every microphone summed | CC-BY-4.0 (each kit's page) | https://drumgizmo.org/wiki/doku.php?id=kits | Zapada Studio percussion sound classifier |
| BRID, Brazilian Rhythmic Instruments Dataset (Maia et al., ISMIR 2018): the solo tracks of instrumentalists 1 and 2, each onset labeled with the instrument of the track | CC-BY-4.0 | Zenodo API, record 14051323 | Zapada Studio percussion sound classifier |
| FreePats World Percussion (bongos, cajon, castanets, claves, congas, darbuka, egg shaker, hand clap, maracas, tambourine), Timpani, Tubular Bells and Synthesizer Percussion: every sample of their `samples` folders | CC0-1.0 (`LICENSE.txt` of each repository) | https://github.com/freepats | Zapada Studio percussion sound classifier |
| Phrases of 24 instruments and of string and brass sections rendered with FluidSynth from FluidR3_GM and MuseScore_General; with sfizz from VSCO 2 CE, VCSL, MTG SoloSax, Karoryfer's Black and Blue Basses, Shinyguitar, Big Cat cello and Caveman Cosmonaut, and dsmolken's double bass; subtractive synthesizer phrases of our own; the percussion classifier's training clips as drums | CC0-1.0 (VSCO 2 CE, VCSL, the Karoryfer libraries, dsmolken), MIT (both soundfonts), CC-BY-4.0 (MTG SoloSax), GPL-3.0-or-later (ours); the drum clips keep the licenses of the percussion classifier's sources (above) | "Sounds, fonts, icons and instrument data"; the `LICENSE` of each sfzinstruments repository | Zapada Studio track instrument classifier |
| TinySOL (Cella et al., IRCAM Studio On Line): the notes of 14 orchestral instruments and the accordion, folds 1 to 4 to train, fold 0 for the thresholds | CC-BY-4.0 | Zenodo API, record 3685367 | Zapada Studio track instrument classifier |
| GuitarSet (Xi et al., ISMIR 2018): the mono microphone recordings, players 00 to 04 to train, player 05 for the thresholds | CC-BY-4.0 | Zenodo API, record 3371780 | Zapada Studio track instrument classifier |
| Guitar-TECHS (Pedroza Villalobos et al.): the electric guitar techniques, chords and scales of players P1 and P2 | CC-BY-4.0 | Zenodo API, record 14963133 | Zapada Studio track instrument classifier |
| Good-sounds (Romaní Picas, Parra Rodriguez, Dabiri and Serra, MTG, UPF; AES 2015): notes and scales of flute, piccolo, clarinet, oboe, trumpet, violin, cello and 4 saxophones played by professionals, the Neumann or AKG microphone of each sound (not its `bass` packs) | CC-BY-4.0 | Zenodo API, record 4588740 | Zapada Studio track instrument classifier |
| Expressive Solo Violin (Muneratti Ortega): 9 excerpts of solo violin played 3 ways, the close microphone | CC-BY-4.0 | Zenodo API, record 5765676 | Zapada Studio track instrument classifier |
| vocadito (Bittner et al.): solo voices, as sounds the classifier must not name | CC-BY-4.0 | Zenodo API, record 5578807 | Zapada Studio track instrument classifier |
| LibriSpeech | CC-BY-4.0 | https://www.openslr.org/12/ | wav2vec 2.0 (en) |
| Common Voice | CC0-1.0 (unconfirmed: the datasets page does not show it without JavaScript) | https://commonvoice.mozilla.org/datasets | wav2vec2 xlsr |

The training data of BS-Roformer-SW, the karaoke model, DrumSep, the Mega 53 and Whisper are not published by
their authors.

### Percussion sound classifier

Model card of `zapada-percussion-classifier-1.npz` (our own work, GPL-3.0-or-later; method in docs/formats.md, "Percussion"; measurements in docs/app.md, "Percussion transcription").

- **What it does**: for the patch of each onset of a drums or percussion track (64 frames of a 96-band mel spectrum, 2 channels: level and rise), the probability of each of the 33 classes of `percussion_sounds.toml`, whether any percussion starts there, and a 128-number embedding. Convolutions of 24, 48, 96 and 128 channels, the maximum over time, a hidden layer of 128 and 34 outputs: 364,282 weights, 1.46 MB (its size and sha256 in `separation_models.json`), run in NumPy (`percussion_classifier.py`).
- **Training** (`scripts/train-percussion-classifier.py`, 50,000 steps of 256 patches, 61 min on one RTX 3070): an endless stream of labeled clips (`scripts/percussion_patterns.py`) made from the one-shots of the training sources (`scripts/percussion_sources.py`, the table above, FreePats included) on random grooves of Latin, orchestral, hand, kit and electronic instruments, and from pieces of the Groove MIDI Dataset performances and of BRID's solo tracks (instrumentalists 1 and 2) with up to 3 instruments played over them; pitch shifts of up to 2 semitones, equalization, filters, compression, synthetic reverb, separation artifacts, pitched leakage and noise. 15 % of each source's one-shots and the Groove validation split are kept out to set each class's threshold (93 % precision).
- **Only sounds whose license allows GPL-3.0-or-later weights train it**: CC0-1.0, CC-BY-4.0, MIT and GPL-2.0-or-later. CC-BY-SA, GPL-2.0-only and sounds with an unclear license only measure it (below).
- **Attribution** (CC-BY-4.0; FreePats is CC0-1.0 and needs none): Naked Drums by Wilkinson Audio; Groove MIDI Dataset by Google Magenta (Gillick et al., ICML 2019); drum samples provided by DrumGizmo.org (DRSKit, CrocellKit, MuldjordKit, The Aasimonster); BRID by Maia et al. (ISMIR 2018).
- **Limits**: trained on samples, an electronic kit's performances and solo Brazilian percussion, never on separated tracks of songs. On sound sources it never heard, with the lane rules, 69 % of the hits fall in a named lane and 77 % of the names are right (93 % on its own validation sounds); similar instruments of another maker (cowbell and agogo, claves and wood block, bongos and hand drums, kick and low toms, cabasa and tambourine) are its usual mistakes, which the lane rules turn into a family name, and the ride cymbal of real kits is never named. Rejected for training: Virtual Playing Orchestra (its derived samples are for personal use or free distribution only) and freesound packs (they need an account). Sounds outside the 33 classes (cuica, repique, tamborim, berimbau, effects) stay "Percussion N".

### Track instrument classifier

Model card of `zapada-track-classifier-1.npz` (our own work, GPL-3.0-or-later; how the app uses it in docs/app.md, "Naming the tracks"; what it writes in docs/formats.md, `naming`).

- **What it does**: for each window of 2.97 s of a separated track (128 frames of a 96-band mel spectrum at 22,050 Hz, 2 channels: level and rise), the probability of each of 30 classes (24 instruments and the families Keyboards, Guitars, Bowed strings, Woodwinds, Brass and Winds; an instrument is also each family above it) and whether an instrument it names sounds there (presence). The same network as the percussion classifier (`zapada.audio.sound_network`): convolutions of 32, 64, 128 and 192 channels, the maximum over time, a hidden layer of 192 and 31 outputs, 762,879 weights, 3.06 MB (its size and sha256 in `separation_models.json`), run in NumPy.
- **Training** (`scripts/train-track-classifier.py`, 8,000 steps of 128 windows, 45 min with the RTX 3070 alone): an endless stream of windows (`scripts/track_examples.py`) from phrases of the training sources (`scripts/track_sources.py`, the table "Training data"): rendered phrases, recorded notes assembled into phrases and pieces of recordings, each with 0 to 3 other instruments, voices or drums leaking 8 to 35 dB lower, usually through a simulated separation mask, then equalization, filters, compression, reverb and noise; and 30 % of the time pieces of real outputs of the app's own separation of 40 band mixes of the training phrases (`scripts/evaluate-track-classifier.py`, `mixes`, `separate`, `tracks` and `harvest`). Each class's threshold is the lowest that keeps 93 % of its names right on validation phrases kept out of training, raised to a floor of 0.60 so that 93 % of the names stay right on 24 separated validation mixes (`calibrate`).
- **Only sounds whose license allows GPL-3.0-or-later weights train it**: CC0-1.0, CC-BY-4.0, MIT, GPL-2.0-or-later (the Hydrogen kits among the drum clips) and our own synthesis. GeneralUser GS, TimGM6mb (GPL-2.0-only), Salamander (CC-BY-3.0), Guitar-TECHS's music excerpts, the held-out drum kits and URMP only measure it (below).
- **Attribution** (CC-BY-4.0): TinySOL by Cella, Ghisi, Lostanlen, Lévy, Fineberg and Maresz (IRCAM); GuitarSet by Xi, Bittner, Pauwels, Ye and Bello (ISMIR 2018); Guitar-TECHS by Pedroza Villalobos, Taheri, Abreu and Corey; vocadito by Bittner, Pasalo, Bosch and Meseguer Brocal; Good-sounds by Romaní Picas, Parra Rodriguez, Dabiri and Serra (MTG, UPF); Expressive Solo Violin by Muneratti Ortega; MTG SoloSax by the Music Technology Group (UPF); and, through the drum clips, the percussion classifier's CC-BY-4.0 sources (above).
- **Limits**: on real chamber music separated by the app (URMP) it names 74 % of the tracks with 90 % of the names right, and on band mixes of sound sources it never heard, 66 % with 91 %; tubas, violas and the strings and harps of soundfonts are its weak cases (see docs/app.md). Rejected for training: the `bass` packs of Good-sounds (their description does not say which bass) and IDMT-SMT-Bass (license unclear).

### Evaluation datasets (not distributed)

| Dataset | License | Source consulted | Use |
| --- | --- | --- | --- |
| MDB Drums (Southall et al., ISMIR 2017 late-breaking demo), 23 drum tracks of MedleyDB with every hit annotated | CC-BY-NC-SA-4.0 | `LICENSE` of github.com/CarlSouthall/MDBDrums | `scripts/evaluate-percussion.py --mdb`: F-measure of each named kit lane on real recordings. Used only to measure. |
| BRID, Brazilian Rhythmic Instruments Dataset (Maia et al., ISMIR 2018), the solo tracks of instrumentalist 3 (never trained on) | CC-BY-4.0 | Zenodo API, record 14051323 | `scripts/evaluate-percussion.py --brid`: how many hits of each real Brazilian instrument get a name and how many of those names suit it. |
| Held-out sound sources: GeneralUser GS (GeneralUser GS License v2.0), TimGM6mb (GPL-2.0), the AVL drum kit soundfonts (CC-BY-SA-3.0, Glen MacArthur), Hydrogen kits Gimme A Hand, The Black Pearl and Millo MultiLayered 3 (GPL-2.0), circAfrique v4 (CC-BY-SA-3.0) and rumpf kit z01 (CC-BY-3.0 or GPL, unclear) | as listed | Debian `copyright` of `timgm6mb-soundfont`, `avldrums.lv2-soundfont` and `hydrogen-drumkits` | `scripts/evaluate-percussion.py`: clips of sounds the classifier never heard. |
| Held-out instrument sources of the track instrument classifier: GeneralUser GS (GeneralUser GS License v2.0) and TimGM6mb (GPL-2.0) rendered with FluidSynth, Salamander Grand Piano (CC-BY-3.0), the music excerpts of Guitar-TECHS's player P3 (CC-BY-4.0, never trained on) and the percussion classifier's held-out drum kits | as listed | Debian `copyright` of `timgm6mb-soundfont`; Zenodo API, record 14963133 | `scripts/evaluate-track-classifier.py`: 40 band mixes separated by the app, tracks of sounds the classifier never heard. |
| URMP (Li et al., University of Rochester), 44 chamber pieces with each instrument recorded apart | Unconfirmed | https://labsites.rochester.edu/air/projects/URMP.html | `scripts/evaluate-track-classifier.py urmp`: its mixes separated by the app, the same tracks as the zero-shot measurement. `scripts/calibrate-held-notes.py`: its annotated notes give the re-attacks and held notes the held-notes join is calibrated on (docs/app.md, "Held notes cut in pieces"). `scripts/calibrate-engine-choice.py`: its tracks clean, with the rest of their piece 15 dB below and separated by the app, against their annotated notes, to calibrate the 5 weights and the tie margin of the automatic engine choice (`engine_choice.WEIGHTS`, `TIE_MARGIN`). Used only to measure and calibrate; no audio or annotation is distributed. |
| vocadito (Bittner et al.), 40 solo voices with annotated notes | CC-BY-4.0 | Zenodo API, record 5578807 | `scripts/calibrate-engine-choice.py`: the clean voices against their notes, in the same calibration. |
| AAM, Artificial Audio Multitracks Dataset (Fabian Ostermann and Igor Vatolkin, 2022): 3000 songs made from real instrument samples with the MIDI of each instrument and a chord per beat | CC-BY-4.0 | Zenodo API, record 5794629 | `scripts/evaluate-beats.py`: the beats and bars of the beats step against the annotated beats and bars of 40 mixes. `scripts/evaluate-chords-hybrid.py prepare-aam`: the hybrid chords against the annotated ones, on mixes separated and transcribed by the app and with the exact MIDI notes as a ceiling. Only the annotations, the MIDI and the mixes of the songs used are downloaded; nothing is distributed. |
| GuitarSet (Xi et al., ISMIR 2018) | CC-BY-4.0 | Zenodo API, record 3371780 (`license: cc-by-4.0`, 2026-12-08) | `scripts/evaluate-beats.py`: the beats and bars of the beats step against the `beat_position` annotations of the mono microphone takes. `scripts/evaluate-chords-guitarset.py`: chords from the audio against those from the notes. It is downloaded when the script runs; attribution: Q. Xi, R. Bittner, J. Pauwels, X. Ye and J. P. Bello, "GuitarSet: A Dataset for Guitar Transcription", ISMIR 2018. |

### Sounds, fonts, icons and instrument data

| Component | License | Source consulted |
| --- | --- | --- |
| Salamander Grand Piano V3 (Alexander Holm) | CC-BY-3.0 | item metadata on archive.org (`licenseurl`) |
| GeneralUser GS 2.0.3 (S. Christian Collins), fallback GM soundfont | its own license: free for your own music and software projects | `documentation/LICENSE.txt` of the mrbumpy409/GeneralUser-GS repository. The author warns that the provenance of the samples is not 100% certain. The direct download is not linked, only its site: https://www.schristiancollins.com |
| FluidR3_GM (Frank Wen), the system soundfont if GeneralUser GS is missing | MIT | `copyright` of the `fluid-soundfont-gm` package |
| MuseScore_General 0.2 (S. Christian Collins, derived from FluidR3Mono and FluidR3), the GM soundfont the installers bring | MIT | `MuseScore_General_License.md` at ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General (copied next to the `.sf3` in `share/soundfonts`) |
| VSCO 2 Community Edition (Versilian Studios) | CC0-1.0 | `LICENSE` of sgossner/VSCO-2-CE |
| Versilian Community Sample Library (VCSL): harp, harpsichord, recorders, xylophone and vibraphone, and the Latin, hand and orchestral percussion strokes of the percussion kits | CC0-1.0 | `LICENSE` of sgossner/VCSL |
| Naked Drums (Wilkinson Audio) | CC-BY-4.0 | `LICENSE` of sfzinstruments/WilkinsonAudio.NakedDrums |
| MTG SoloSax (Music Technology Group, UPF) | CC-BY-4.0 | `LICENSE` of sfzinstruments/MTG.SoloSax |
| Black and Blue Basses, Shinyguitar, Caveman Cosmonaut (Karoryfer Samples) | CC0-1.0 | `LICENSE` of each sfzinstruments/karoryfer.* repository |
| Double bass (dsmolken) | CC0-1.0 | `LICENSE` of sfzinstruments/dsmolken.double-bass |
| Karoryfer x bigcat cello (Karoryfer Samples and bigcat), only to train the track instrument classifier (the app does not download it) | CC0-1.0 | `LICENSE` of sfzinstruments/karoryfer-bigcat.cello (commit `6fd75fbf`) |
| Inter 4.1 (Rasmus Andersson), the interface typeface, shipped with the app (Regular, Medium, SemiBold and Bold, and Inter Display Medium, SemiBold and Bold) | OFL-1.1 | `LICENSE.txt` of the `Inter-4.1.zip` release of rsms/inter (sha256 `9883fdd4a49d4fb66bd8177ba6625ef9a64aa45899767dde3d36aa425756b11e`, the same as the Homebrew `font-inter` cask), copied as `OFL.txt` next to the fonts in `src/zapada/app/ui/fonts/` |
| Caveat Brush (Pablo Impallari) | OFL-1.1 | `OFL.txt` of google/fonts (`ofl/caveatbrush`), copied next to the font in `assets/brand/source/fonts/`. Its outlines form the word "Zapada" and the 2 orange notes of the logo |
| Phosphor Icons (through QtAwesome) | MIT | README of QtAwesome; GitHub API of phosphor-icons/core |
| Zapada Studio instrument icons | GPL-3.0-or-later | drawn for Zapada Studio (`assets/instruments/README.md`) |
| Omar Caccia, layout of the 142-voice bandoneon | CC-BY-4.0 | the PDF: "Bandoneon 142 Keyboards Layout © by Omar Caccia is licensed under CC BY 4.0" |
| Krapovickas (2012), Heveling | Facts only, nothing copied | consulted to check the bandoneon layout |
| General MIDI Level 1 | Facts only, nothing copied | drum note numbers |
| Instrument catalog and fingering tables | GPL-3.0-or-later | own work, see [instruments.md](instruments.md) |

Every library the instruments map is downloaded by the app from `sound_libraries.json` at pinned commits, with the sha256 and size of each file and the library's license file (`scripts/build_sound_manifest.py`). Repository licenses checked with the GitHub API on 2026-12-14 (SPDX `CC0-1.0`, except Naked Drums and MTG SoloSax, `CC-BY-4.0`, whose attribution is in the credits dialog). Commits: VSCO 2 CE `6dd651d5`, VCSL `dfcf4a49`, MTG SoloSax `b494d256`, Naked Drums `407732a5` (sfzinstruments/WilkinsonAudio.NakedDrums), Shinyguitar `57243cca` (sfzinstruments/karoryfer.shinyguitar), Black and Blue Basses `6e7d674c` (sfzinstruments/karoryfer.black-and-blue-basses), Caveman Cosmonaut `9de9bcfc` (sfzinstruments/karoryfer.caveman-cosmonaut), dsmolken double bass `c2985eb6` (sfzinstruments/dsmolken.double-bass). Packs: woodwinds 391 MB (984 files, on the first start), brass 174 MB, strings 208 MB, harpsichord, harp and mallets 231 MB, drums 341 MB, guitar 438 MB, bass 236 MB, double bass 136 MB, synthesizer 101 MB. The download is the same verified one as the models.

### Development and tests (not part of the app)

Used only to run or validate the tests.

| Component | License and source |
| --- | --- |
| pytest-xdist (and execnet) | MIT, not applicable, PyPI `pytest-xdist` 3.8.0 (development only: runs the suite in parallel, without entering the app), Suitable |
| pytest-randomly | MIT, PyPI `pytest-randomly` 5.1.0 (development only: runs the tests in random order with the seed printed, without entering the app), Suitable |
| pytest, pytest-qt | MIT, `METADATA` of `pytest-qt` 4.5.0 |
| lxml | BSD-3-Clause, PyPI `lxml` 6.2.1 (development only: validates the exported MusicXML against the MusicXML 4.0 schema in the tests), Suitable |
| Ruff | MIT, `METADATA` of `ruff` 0.17.6 |
| mir-eval | MIT, `METADATA` of `mir-eval` 0.8.2 (benchmarks only) |

## Competitor candidates


Checked before implementing each of these features. Those already in the code (NNLS Chroma, LRCLIB) appear in their tables above and in `credits.py`; the development ones, in "Development and tests". This is the record of what was evaluated.

| Component | Code | Weights and data | Source consulted | Decision |
| --- | --- | --- | --- | --- |
| NNLS Chroma and Chordino (Matthias Mauch) | GPL-2.0-or-later ("or (at your option) any later version" in the headers) | no weights or data | `COPYING`, headers of `NNLSChroma.cpp` and `Chordino.cpp` in c4dm/nnls-chroma | Suitable: ported to NumPy for the chord sheet; since the hybrid chords only NNLS Chroma is kept |
| vamp (Python host) | MIT | not applicable | PyPI `vamp` 1.1.0 | Not needed if ported |
| madmom (CPJKU): `DBNDownBeatTrackingProcessor`, the DBN Beat This offers with `dbn=True` | BSD-2-Clause (source code) | its models are CC-BY-NC-SA-4.0, and the DBN needs none | `LICENSE` of CPJKU/madmom; PyPI `madmom` 0.16.1 (2026-12-16) | Not used: the bar pointer model it implements (Krebs, Böck and Widmer, ISMIR 2015; Böck, Krebs and Widmer, ISMIR 2016) is written in NumPy in `zapada.score.beat_decoding`, with no code from madmom |
| BTC (jayg996/BTC-ISMIR19) | MIT | weights without a declared license; Isophonics and UsPop annotations without a visible license | GitHub API and README | Not suitable |
| Sonatina Symphonic Orchestra (Mattias Westlund) | samples under Creative Commons Sampling Plus 1.0 | the same | README of peastman/sso (2026-12-13) | Not suitable: Sampling Plus restricts advertising use and is not a free license compatible with GPL-3.0-or-later redistribution |
| Virtual Playing Orchestra 3 (Paul Battersby), mirror open-soundfonts/Virtual_Playing_Orchestra_3 | GPL-3.0 (`LICENSE`) | samples that include Philharmonia Orchestra recordings under CC-BY-SA-3.0 (`Documentation/license.htm`, image `cc_by_sa_3_Philharmonia_Orchestra.png`) | GitHub API, 2026-12-13 | Not used: mixed licenses and no instrument that VSCO 2 CE, VCSL and MTG SoloSax do not already cover |
| Essentia models (MTG) | AGPL-3.0 | CC-BY-NC-SA-4.0 | https://essentia.upf.edu/models.html | Not suitable |
| crema (bmcfee) | BSD-2-Clause in `LICENSE.md`, ISC on PyPI (a contradiction) | `model.h5` weights without their own license; data unconfirmed | GitHub bmcfee/crema; PyPI `crema` 0.2.0 | Not suitable until the weights and data are confirmed |
| All-In-One (allin1) | MIT | weights without a declared license; madmom brings CC-BY-NC-SA-4.0 models | LICENSE and README of mir-aidj/all-in-one; README of CPJKU/madmom | Not suitable |
| SongFormer | CC-BY-4.0 | its weights CC BY 4.0 (badge, no field in the model card); it loads MuQ, whose weights are CC-BY-NC-4.0 | LICENSE of ASLP-lab/SongFormer; model card `OpenMuQ/MuQ-large-msd-iter` | Not suitable |
| MSAF | MIT | no weights | GitHub API and PyPI `msaf` 0.1.84 | Only as a reference: it does not declare Python 3.12 and depends on old packages |
| LRCLIB | MIT server (`LICENSE` of github.com/tranxuanthang/lrclib) | data without a declared license or published terms (https://lrclib.net/terms has no text); the documentation asks to identify the client with a User-Agent (name, version and link) and to respect Retry-After; Zapada Studio does both. Sending one request at a time is the app's own rule, not LRCLIB's. Registering an app (Lrclib-App-Id) is optional and only raises the limit | https://lrclib.net/docs; github.com/tranxuanthang/lrclib | Only on the user's request; credit verified, with the note that the lyrics belong to their authors |
| pianoplayer | MIT | uses no data; the PIG dataset has no confirmed license | GitHub API of marcomusy/pianoplayer | Only as a reference: the piano fingering uses our own Viterbi |

### Services queried on request

| Service | License | Source consulted |
| --- | --- | --- |
| LRCLIB (`https://lrclib.net`), lyrics search | MIT server (`LICENSE` of github.com/tranxuanthang/lrclib); the data (lyrics) have no declared license and belong to their authors (https://lrclib.net/docs, https://lrclib.net/terms without text) | queried only when the user presses "Search lyrics on LRCLIB" (title and artist, nothing else); it goes with the User-Agent `Zapada Studio/<version>` and respects Retry-After (requirements of https://lrclib.net/docs, which the app meets); one request at a time is the app's own rule; no lyrics are copied or redistributed: they stay in the user's work folder |
