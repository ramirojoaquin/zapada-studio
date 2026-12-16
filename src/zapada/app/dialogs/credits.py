"""About credits: each component, engine, model, dataset and data source with its license and link.

Each license was verified on 2026-12-03 against the primary source (PyPI metadata, the repository license in the
GitHub API, the Hugging Face model card, the dataset's official page or the text of the file itself); the detail
of each lookup is in docs/licenses.md. Whatever could not be verified carries is_verified=False and the app marks
it "unconfirmed". `identifiers` are the names under which the component appears in engines/ (package, imported
module, weights file or model id): tests/test_credits.py fails if an engine or model in engines/ is not here.

Qt-free: translatable texts are marked with QT_TRANSLATE_NOOP (context "Credits") and translated when shown.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QT_TRANSLATE_NOOP

from zapada.lyrics.align_models import ALIGN_MODELS, AlignModel
from zapada.project import REPOSITORY_URL

SECTION_APPLICATION = QT_TRANSLATE_NOOP("Credits", "Application")
SECTION_NATIVE_LIBRARIES = QT_TRANSLATE_NOOP("Credits", "Libraries inside FFmpeg, mpv and the audio libraries")
SECTION_ENGINES = QT_TRANSLATE_NOOP("Credits", "Engines")
SECTION_MODELS = QT_TRANSLATE_NOOP("Credits", "Models")
SECTION_ALIGNMENT = QT_TRANSLATE_NOOP("Credits", "Lyrics alignment models (one per language)")
SECTION_DATASETS = QT_TRANSLATE_NOOP("Credits", "Training data of the models")
SECTION_SOUNDS = QT_TRANSLATE_NOOP("Credits", "Sounds, fonts and icons")
SECTION_INSTRUMENT_DATA = QT_TRANSLATE_NOOP("Credits", "Instrument data")
SECTION_SERVICES = QT_TRANSLATE_NOOP("Credits", "Online services (only when you ask)")
SECTIONS = (SECTION_APPLICATION, SECTION_NATIVE_LIBRARIES, SECTION_ENGINES, SECTION_MODELS,
            SECTION_ALIGNMENT, SECTION_DATASETS, SECTION_SOUNDS, SECTION_INSTRUMENT_DATA, SECTION_SERVICES)

# Licenses that are not an SPDX identifier: they are translated when shown.
NO_LICENSE = QT_TRANSLATE_NOOP("Credits", "No license declared")
RESTRICTED_ACCESS = QT_TRANSLATE_NOOP("Credits", "Restricted access")
FACTS_ONLY = QT_TRANSLATE_NOOP("Credits", "Facts only, nothing copied")
VOICE_TERMS = QT_TRANSLATE_NOOP("Credits", "Its own terms of use")
# License of each ALIGN_MODELS model (lowercase, as in the table) with the name the other credits use.
ALIGNMENT_LICENSE_NAMES = {"apache-2.0": "Apache-2.0", "mit": "MIT", "cc-by-4.0": "CC-BY-4.0", "cc0-1.0": "CC0-1.0"}


@dataclass(frozen=True)
class Credit:
    name: str
    url: str
    license: str
    section: str
    is_verified: bool = True
    note: str = ""
    identifiers: tuple[str, ...] = ()


def _app(name: str, url: str, license_name: str, *identifiers: str, note: str = "") -> Credit:
    return Credit(name, url, license_name, SECTION_APPLICATION, note=note, identifiers=identifiers)


def _native(name: str, url: str, license_name: str, note: str = "") -> Credit:
    return Credit(name, url, license_name, SECTION_NATIVE_LIBRARIES, note=note)


def _engine(name: str, url: str, license_name: str, *identifiers: str, note: str = "") -> Credit:
    return Credit(name, url, license_name, SECTION_ENGINES, note=note, identifiers=identifiers)


def _alignment(repo: str, card_url: str, license_name: str, languages: str) -> Credit:
    """Credit for an alignment model repository: the name is the repository without the owner."""
    return Credit(repo.split("/", 1)[1], card_url, license_name, SECTION_ALIGNMENT, note=languages,
                  identifiers=(repo,))


def _alignment_credits() -> tuple[Credit, ...]:
    """One credit per ALIGN_MODELS repository; languages that share a repository go in the same credit."""
    models_by_repository: dict[str, list[AlignModel]] = {}
    for model in ALIGN_MODELS:
        models_by_repository.setdefault(model.repository, []).append(model)
    return tuple(
        _alignment(repository, models[0].card_url, ALIGNMENT_LICENSE_NAMES[models[0].license],
                   ", ".join(model.language for model in models))
        for repository, models in models_by_repository.items())


CREDITS: tuple[Credit, ...] = (
    # Application
    _app("Qt / PySide6", "https://www.qt.io/qt-for-python", "LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only",
         "pyside6", "shiboken6"),
    _app("mpv (libmpv)", "https://mpv.io", "LGPL-2.1-or-later", "libmpv"),
    _app("python-mpv", "https://github.com/jaseg/python-mpv", "GPL-2.0-or-later OR LGPL-2.1-or-later", "mpv"),
    _app("Signalsmith Stretch", "https://github.com/Signalsmith-Audio/signalsmith-stretch", "MIT",
         "signalsmith-stretch", "zapada-stretch"),
    _app("Signalsmith Linear", "https://github.com/Signalsmith-Audio/linear", "MIT", "signalsmith-linear"),
    _app("FFmpeg", "https://ffmpeg.org", "LGPL-2.1-or-later / LGPL-3.0-or-later", "ffmpeg"),
    _app("OpenH264", "https://www.openh264.org", "BSD-2-Clause", "openh264"),
    _app("yt-dlp", "https://github.com/yt-dlp/yt-dlp", "Unlicense", "yt-dlp"),
    _app("NumPy", "https://numpy.org", "BSD-3-Clause", "numpy"),
    _app("OpenCV", "https://opencv.org", "Apache-2.0", "opencv-python-headless", "cv2"),
    _app("librosa", "https://librosa.org", "ISC", "librosa"),
    _app("Mido", "https://github.com/mido/mido", "MIT", "mido"),
    _app("platformdirs", "https://github.com/tox-dev/platformdirs", "MIT", "platformdirs"),
    _app("filelock", "https://github.com/tox-dev/filelock", "Unlicense", "filelock"),
    _app("psutil", "https://github.com/giampaolo/psutil", "BSD-3-Clause", "psutil"),
    _app("python-sounddevice", "https://github.com/spatialaudio/python-sounddevice", "MIT", "sounddevice"),
    _app("PortAudio", "https://www.portaudio.com", "MIT", "portaudio"),
    _app("python-soundfile", "https://github.com/bastibe/python-soundfile", "BSD-3-Clause", "soundfile"),
    _app("libsndfile", "https://github.com/libsndfile/libsndfile", "LGPL-2.1", "libsndfile"),
    _app("Verovio", "https://www.verovio.org", "LGPL-3.0-only", "verovio"),
    _app("pypdfium2 (PDFium)", "https://github.com/pypdfium2-team/pypdfium2", "Apache-2.0 OR BSD-3-Clause",
         "pypdfium2"),
    _app("QtAwesome", "https://github.com/spyder-ide/qtawesome", "MIT", "qtawesome"),
    _app("FluidSynth", "https://www.fluidsynth.org", "LGPL-2.1-or-later", "fluidsynth"),
    _app("sfizz", "https://sfz.tools/sfizz", "BSD-2-Clause", "sfizz"),
    _app("MuseScore Studio 4", "https://musescore.org", "GPL-3.0-only", "musescore"),
    _app("python-zstandard", "https://github.com/indygreg/python-zstandard", "BSD-3-Clause", "zstandard"),
    _app("Python (python-build-standalone)", "https://github.com/astral-sh/python-build-standalone", "PSF-2.0",
         "python-build-standalone", note=QT_TRANSLATE_NOOP("Credits", "The Python the installers bring")),
    _app("Microsoft Visual C++ runtime (Windows)",
         "https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files",
         "Microsoft Visual Studio redistributable", "vc-runtime"),
    _app("uv", "https://github.com/astral-sh/uv", "MIT OR Apache-2.0", "uv",
         note=QT_TRANSLATE_NOOP("Credits", "Installs the AI engine on the first start")),
    _app("Deno (JavaScript runtime for yt-dlp)", "https://deno.com", "MIT", "deno"),
    _app("libplacebo", "https://code.videolan.org/videolan/libplacebo", "LGPL-2.1-or-later", "libplacebo"),
    _app("LuaJIT", "https://luajit.org", "MIT", "luajit"),
    # Libraries inside FFmpeg, mpv, FluidSynth and the audio libraries of the installers
    _native("LAME (libmp3lame)", "https://lame.sourceforge.io", "LGPL-2.0-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("libaom", "https://aomedia.googlesource.com/aom", "BSD-2-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("dav1d", "https://code.videolan.org/videolan/dav1d", "BSD-2-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("SVT-AV1", "https://gitlab.com/AOMediaCodec/SVT-AV1",
            "BSD-3-Clause-Clear + AOMedia Patent License 1.0", note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("rav1e", "https://github.com/xiph/rav1e", "BSD-2-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("libvpx", "https://www.webmproject.org/code/", "BSD-3-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("libwebp", "https://developers.google.com/speed/webp", "BSD-3-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("Opus", "https://opus-codec.org", "BSD-3-Clause", note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("libvorbis", "https://xiph.org/vorbis/", "BSD-3-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("libogg", "https://xiph.org/ogg/", "BSD-3-Clause", note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("libtheora", "https://xiph.org/theora/", "BSD-3-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("FLAC", "https://xiph.org/flac/", "BSD-3-Clause", note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("mpg123", "https://www.mpg123.de", "LGPL-2.1-only",
            note=QT_TRANSLATE_NOOP("Credits", "Windows and macOS installers")),
    _native("OpenJPEG", "https://www.openjpeg.org", "BSD-2-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("libjxl", "https://github.com/libjxl/libjxl", "BSD-3-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("Kvazaar", "https://github.com/ultravideo/kvazaar", "BSD-3-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("VVenC", "https://github.com/fraunhoferhhi/vvenc", "BSD-3-Clause-Clear",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("LCEVCdec", "https://github.com/v-novaltd/LCEVCdec", "BSD-3-Clause-Clear",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("OpenAPV", "https://github.com/openapv/openapv", "BSD-3-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("uavs3d", "https://github.com/uavs3/uavs3d", "BSD-3-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("libvmaf", "https://github.com/Netflix/vmaf", "BSD-2-Clause-Patent",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("OpenCORE AMR", "https://opencore-amr.sourceforge.io", "Apache-2.0",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("TwoLAME", "https://www.twolame.org", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("libaribb24", "https://github.com/nkoriyama/aribb24", "LGPL-3.0-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("libaribcaption", "https://github.com/xqq/libaribcaption", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("libzvbi", "https://github.com/zapping-vbi/zvbi", "LGPL-2.0-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Windows installer")),
    _native("libass", "https://github.com/libass/libass", "ISC", note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("libunibreak", "https://github.com/adah1972/libunibreak", "Zlib",
            note=QT_TRANSLATE_NOOP("Credits", "macOS installer")),
    _native("FriBidi", "https://github.com/fribidi/fribidi", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("HarfBuzz", "https://github.com/harfbuzz/harfbuzz", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("FreeType", "https://freetype.org", "FTL OR GPL-2.0-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("Fontconfig", "https://www.freedesktop.org/wiki/Software/fontconfig/", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("Little CMS", "https://www.littlecms.com", "MIT", note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("libbluray", "https://www.videolan.org/developers/libbluray.html", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("Game Music Emu (libgme)", "https://github.com/libgme/game-music-emu", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("libopenmpt", "https://lib.openmpt.org", "BSD-3-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("librsvg", "https://gitlab.gnome.org/GNOME/librsvg", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("libxml2", "https://gitlab.gnome.org/GNOME/libxml2", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("zimg", "https://github.com/sekrit-twc/zimg", "WTFPL",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("SoX Resampler (libsoxr)", "https://sourceforge.net/projects/soxr/", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    _native("Snappy", "https://github.com/google/snappy", "BSD-3-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("libssh", "https://www.libssh.org", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("curl", "https://curl.se", "curl", note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("OpenSSL", "https://www.openssl.org", "Apache-2.0", note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("Secure Reliable Transport (SRT)", "https://github.com/Haivision/srt", "MPL-2.0",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("librist", "https://code.videolan.org/rist/librist", "BSD-2-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("ZeroMQ", "https://zeromq.org", "MPL-2.0",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("GMP", "https://gmplib.org", "LGPL-3.0-or-later OR GPL-2.0-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("Chromaprint", "https://acoustid.org/chromaprint", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("XZ Utils (liblzma)", "https://tukaani.org/xz/", "0BSD",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("zlib", "https://zlib.net", "Zlib", note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("GNU libiconv", "https://www.gnu.org/software/libiconv/", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Windows installer")),
    _native("OpenAL Soft", "https://openal-soft.org", "LGPL-2.0-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("SDL 2", "https://libsdl.org", "Zlib", note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("LV2", "https://lv2plug.in", "ISC", note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("VapourSynth", "https://www.vapoursynth.com", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("Intel oneVPL", "https://github.com/intel/libvpl", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("AMD AMF", "https://github.com/GPUOpen-LibrariesAndSDKs/AMF", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("nv-codec-headers", "https://github.com/FFmpeg/nv-codec-headers", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and Windows installers")),
    _native("libva", "https://github.com/intel/libva", "MIT", note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("libdrm", "https://gitlab.freedesktop.org/mesa/drm", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("libxcb", "https://xcb.freedesktop.org", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and macOS installers")),
    _native("PulseAudio client library (libpulse)", "https://www.freedesktop.org/wiki/Software/PulseAudio/",
            "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("libasyncns", "https://0pointer.de/lennart/projects/libasyncns/", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("libarchive", "https://www.libarchive.org", "BSD-2-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Windows installer")),
    _native("uchardet", "https://www.freedesktop.org/wiki/Software/uchardet/",
            "MPL-1.1 OR GPL-2.0-or-later OR LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Windows installer")),
    _native("libsixel", "https://github.com/saitoha/libsixel", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Windows installer")),
    _native("MuJS", "https://mujs.com", "ISC", note=QT_TRANSLATE_NOOP("Credits", "Windows installer")),
    _native("shaderc", "https://github.com/google/shaderc", "Apache-2.0",
            note=QT_TRANSLATE_NOOP("Credits", "Windows and macOS installers")),
    _native("SPIRV-Cross", "https://github.com/KhronosGroup/SPIRV-Cross", "Apache-2.0",
            note=QT_TRANSLATE_NOOP("Credits", "Windows installer")),
    _native("Vulkan Loader", "https://github.com/KhronosGroup/Vulkan-Loader", "Apache-2.0",
            note=QT_TRANSLATE_NOOP("Credits", "Windows and macOS installers")),
    _native("GLib", "https://gitlab.gnome.org/GNOME/glib", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "macOS installer")),
    _native("PCRE2", "https://github.com/PCRE2Project/pcre2", "BSD-3-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "macOS installer")),
    _native("GNU gettext (libintl)", "https://www.gnu.org/software/gettext/", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "macOS installer")),
    _native("libgcrypt", "https://gnupg.org/software/libgcrypt/", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("libbsd", "https://libbsd.freedesktop.org", "BSD-3-Clause AND ISC AND MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("libmd", "https://www.hadrons.org/software/libmd/", "BSD-3-Clause AND ISC AND Beerware",
            note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("libcap", "https://sites.google.com/site/fullycapable/", "BSD-3-Clause OR GPL-2.0-only",
            note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("libapparmor", "https://gitlab.com/apparmor/apparmor", "LGPL-2.1-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("LZ4", "https://lz4.org", "BSD-2-Clause",
            note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("Zstandard (libzstd)", "https://facebook.github.io/zstd/", "BSD-3-Clause OR GPL-2.0-only",
            note=QT_TRANSLATE_NOOP("Credits", "Linux installer")),
    _native("Brotli", "https://github.com/google/brotli", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and macOS installers")),
    _native("libpng", "https://www.libpng.org", "libpng-2.0",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and macOS installers")),
    _native("Graphite2", "https://graphite.sil.org", "LGPL-2.1-or-later OR MPL-2.0 OR GPL-2.0-or-later",
            note=QT_TRANSLATE_NOOP("Credits", "Linux and macOS installers")),
    _native("libjpeg-turbo", "https://libjpeg-turbo.org", "IJG AND BSD-3-Clause AND Zlib",
            note=QT_TRANSLATE_NOOP("Credits", "macOS installer")),
    _native("libX11", "https://gitlab.freedesktop.org/xorg/lib/libx11", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "macOS installer")),
    _native("libXau", "https://gitlab.freedesktop.org/xorg/lib/libxau", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "macOS installer")),
    _native("libXdmcp", "https://gitlab.freedesktop.org/xorg/lib/libxdmcp", "MIT",
            note=QT_TRANSLATE_NOOP("Credits", "macOS installer")),
    _native("SDL 3", "https://libsdl.org", "Zlib",
            note=QT_TRANSLATE_NOOP("Credits", "Windows installer")),
    _native("Abseil (inside sfizz)", "https://abseil.io", "Apache-2.0",
            note=QT_TRANSLATE_NOOP("Credits", "All installers")),
    # Motores
    _engine("Transkun", "https://github.com/Yujia-Yan/Transkun", "MIT", "transkun",
            note=QT_TRANSLATE_NOOP("Credits", "Piano and guitar transcription, code and the included 2.0 weights")),
    _engine("NNLS Chroma (Matthias Mauch)", "https://github.com/c4dm/nnls-chroma", "GPL-2.0-or-later",
            "nnls-chroma",
            note=QT_TRANSLATE_NOOP("Credits", "Chords of the audio, algorithm ported to NumPy")),
    _engine("YourMT3 (Sungkyun Chang y colaboradores)", "https://github.com/mimbres/YourMT3", "Apache-2.0", "yourmt3",
            note=QT_TRANSLATE_NOOP("Credits", "Notes of violin and viola, code included in the engine")),
    _engine("PyTorch Lightning", "https://github.com/Lightning-AI/pytorch-lightning", "Apache-2.0",
            "pytorch-lightning", "pytorch_lightning"),
    _engine("moduleconf", "https://pypi.org/project/moduleconf/", "MIT", "moduleconf"),
    _engine("PyTorch", "https://pytorch.org", "BSD-3-Clause", "torch"),
    _engine("torchaudio", "https://github.com/pytorch/audio", "BSD-2-Clause", "torchaudio"),
    _engine("torchvision", "https://github.com/pytorch/vision", "BSD-3-Clause", "torchvision"),
    _engine("Triton", "https://github.com/triton-lang/triton", "MIT", "triton", "triton-rocm", "triton-xpu",
            note=QT_TRANSLATE_NOOP("Credits", "GPU kernel compiler PyTorch pulls in (AMD and Intel variants of the "
                                              "engine have their own builds)")),
    Credit("ROCm SDK (AMD)", "https://github.com/ROCm/TheRock", "MIT / Apache-2.0 with LLVM exceptions / NCSA",
           SECTION_ENGINES, is_verified=False,
           note=QT_TRANSLATE_NOOP("Credits", "AMD GPU runtime wheels the ROCm variant downloads from repo.amd.com; "
                                             "the license of each component is in its own files, the libraries "
                                             "wheel declares none"),
           identifiers=("rocm", "rocm-sdk-core", "rocm-sdk-libraries", "rocm-sdk-device", "rocm-bootstrap",
                        "amd-torch-device", "amd-torchvision-device")),
    _engine("python-soxr", "https://github.com/dofuuz/python-soxr", "LGPL-2.1-or-later", "soxr"),
    _engine("Basic Pitch", "https://github.com/spotify/basic-pitch", "Apache-2.0", "basic-pitch",
            note=QT_TRANSLATE_NOOP("Credits", "Notes of a separated track, code and the included ONNX model")),
    _engine("SwiftF0", "https://github.com/lars76/swift-f0", "MIT", "swift-f0", "swift_f0",
            note=QT_TRANSLATE_NOOP("Credits",
                                   "Notes of voices, bass, brass, cello and double bass, code and ONNX model")),
    _engine("ONNX Runtime", "https://onnxruntime.ai", "MIT", "onnxruntime"),
    _engine("resampy", "https://github.com/bmcfee/resampy", "ISC", "resampy"),
    _engine("setuptools", "https://github.com/pypa/setuptools", "MIT", "setuptools"),
    _engine("audio-separator", "https://github.com/nomadkaraoke/python-audio-separator", "MIT", "audio-separator"),
    _engine("audioread", "https://github.com/beetbox/audioread", "MIT", "audioread"),
    _engine("NLTK", "https://www.nltk.org", "Apache-2.0", "nltk"),
    _engine("Music Source Separation Training (ZFTurbo)", "https://github.com/ZFTurbo/Music-Source-Separation-Training",
            "MIT", "music-source-separation-training",
            note=QT_TRANSLATE_NOOP("Credits", "BS-RoFormer code included in the separation engine")),
    _engine("EfficientAT (Florian Schmid)", "https://github.com/fschmid56/EfficientAT", "MIT", "efficientat",
            note=QT_TRANSLATE_NOOP("Credits", "Audio tagging code included in the separation engine (drum kit or "
                                              "percussion)")),
    _engine("BS-RoFormer (Phil Wang)", "https://github.com/lucidrains/BS-RoFormer", "MIT", "bs-roformer"),
    _engine("rotary-embedding-torch", "https://github.com/lucidrains/rotary-embedding-torch", "MIT",
            "rotary-embedding-torch"),
    _engine("PoPE-pytorch", "https://github.com/lucidrains/PoPE-pytorch", "MIT", "pope-pytorch"),
    _engine("einops", "https://github.com/arogozhnikov/einops", "MIT", "einops"),
    _engine("beartype", "https://github.com/beartype/beartype", "MIT", "beartype"),
    _engine("PyYAML", "https://pyyaml.org", "MIT", "pyyaml", "yaml"),
    _engine("packaging", "https://github.com/pypa/packaging", "Apache-2.0 OR BSD-2-Clause", "packaging"),
    _engine("Transformers (Hugging Face)", "https://github.com/huggingface/transformers", "Apache-2.0", "transformers"),
    _engine("WhisperX", "https://github.com/m-bain/whisperX", "BSD-2-Clause", "whisperx"),
    _engine("faster-whisper", "https://github.com/SYSTRAN/faster-whisper", "MIT", "faster-whisper"),
    _engine("CTranslate2", "https://github.com/OpenNMT/CTranslate2", "MIT", "ctranslate2"),
    _engine("pyannote.audio", "https://github.com/pyannote/pyannote-audio", "MIT", "pyannote.audio"),
    _engine("Audiveris", "https://github.com/Audiveris/audiveris", "AGPL-3.0", "audiveris"),
    _engine("OpenJDK (runtime included with Audiveris)", "https://openjdk.org/legal/gplv2+ce.html",
            "GPL-2.0-only WITH Classpath-exception-2.0", "openjdk"),
    _engine("OpenUtau-Chiaki (Chiaki.C, from OpenUtau by StAkira)", "https://github.com/chiakich/OpenUtau-chiaki",
            "MIT", "openutau", note=QT_TRANSLATE_NOOP("Credits", "Sings the lyrics with the CHiAKi voice, downloaded "
                                                                 "when you ask")),
    _engine(".NET runtime (included with OpenUtau-Chiaki)", "https://github.com/dotnet/runtime", "MIT"),
    _engine("DiffSinger (Team OpenVPI)", "https://github.com/openvpi/DiffSinger", "Apache-2.0",
            note=QT_TRANSLATE_NOOP("Credits", "The singing voice synthesis the CHiAKi voice is made with")),
    _engine("Tesseract OCR", "https://github.com/tesseract-ocr/tesseract", "Apache-2.0", "tesseract"),
    _engine("music21", "https://github.com/cuthbertLab/music21", "BSD-3-Clause", "music21"),
    _engine("Beat This!", "https://github.com/CPJKU/beat_this", "MIT", "beat-this",
            note=QT_TRANSLATE_NOOP("Credits", "Beat tracking, code and published weights")),
    # Modelos
    Credit("BS-Roformer-SW (jarredou)",
           "https://github.com/nomadkaraoke/python-audio-separator/releases/tag/model-configs", NO_LICENSE,
           SECTION_MODELS, is_verified=False, identifiers=("BS-Roformer-SW.ckpt",),
           note=QT_TRANSLATE_NOOP("Credits", "6 stem separation; the original repository is no longer online")),
    Credit("BS-RoFormer Karaoke (frazer, becruily)", "https://huggingface.co/becruily/bs-roformer-karaoke", NO_LICENSE,
           SECTION_MODELS, identifiers=("bs_roformer_karaoke_frazer_becruily.ckpt",),
           note=QT_TRANSLATE_NOOP("Credits", "Lead and backing vocals")),
    Credit("MDX23C DrumSep (aufr33, jarredou)",
           "https://github.com/nomadkaraoke/python-audio-separator/releases/tag/model-configs", NO_LICENSE,
           SECTION_MODELS, is_verified=False, identifiers=("MDX23C-DrumSep-aufr33-jarredou.ckpt",),
           note=QT_TRANSLATE_NOOP("Credits", "6 drum pieces; the original repository is no longer online")),
    Credit("MVSep Mega 53 stems (ZFTurbo)",
           "https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/tag/v1.0.21", "MIT", SECTION_MODELS,
           identifiers=("mvsep_mega_model_bs_roformer_53_stems_v1.ckpt",),
           note=QT_TRANSLATE_NOOP("Credits", "Instruments inside the background mix")),
    Credit("EfficientAT mn10_as (Florian Schmid)", "https://github.com/fschmid56/EfficientAT/releases/tag/v0.0.1",
           "MIT", SECTION_MODELS, identifiers=("mn10_as_mAP_471.pt",),
           note=QT_TRANSLATE_NOOP("Credits", "Tells a drum kit from percussion, and its style, on the CPU")),
    Credit("Zapada Studio percussion sound classifier", "https://github.com/ramirojoaquin/zapada-studio",
           "GPL-3.0-or-later", SECTION_MODELS, identifiers=("zapada-percussion-classifier-1.npz",),
           note=QT_TRANSLATE_NOOP("Credits", "Names each percussion sound (conga, cowbell, shaker...)")),
    Credit("Zapada Studio track instrument classifier", "https://github.com/ramirojoaquin/zapada-studio",
           "GPL-3.0-or-later", SECTION_MODELS, identifiers=("zapada-track-classifier-1.npz",),
           note=QT_TRANSLATE_NOOP("Credits", "Suggests what instrument each separated track is")),
    Credit("Whisper large-v3 (OpenAI)", "https://github.com/openai/whisper", "MIT", SECTION_MODELS,
           identifiers=("large-v3",), note=QT_TRANSLATE_NOOP("Credits", "Lyrics")),
    Credit("faster-whisper-large-v3 (Systran)", "https://huggingface.co/Systran/faster-whisper-large-v3", "MIT",
           SECTION_MODELS, identifiers=("Systran/faster-whisper-large-v3",)),
    Credit("pyannote segmentation", "https://huggingface.co/pyannote/segmentation", "MIT", SECTION_MODELS,
           identifiers=("pyannote/segmentation",), note=QT_TRANSLATE_NOOP("Credits", "Voice activity in WhisperX")),
    Credit("YourMT3 YPTF.MoE+Multi (noPS)", "https://huggingface.co/mimbres/YourMT3", "Apache-2.0", SECTION_MODELS,
           identifiers=("yourmt3-moe-multi", "yourmt3-moe-multi-nops.ckpt"),
           note=QT_TRANSLATE_NOOP("Credits", "Notes of bowed strings")),
    Credit("Beat This! final0", "https://github.com/CPJKU/beat_this", "MIT", SECTION_MODELS,
           identifiers=("final0.ckpt",)),
    Credit("CHiAKi voicebank 1.8 (Chiaki.C)", "https://chiaki.ch/en/character/chiaki#terms", VOICE_TERMS,
           SECTION_MODELS, note=QT_TRANSLATE_NOOP("Credits", "The synthetic voice that sings the lyrics. What it sings "
                                                             "is credited as \"Vocal: CHiAKi (DiffSinger)\"")),
    Credit("chiaki_vocoder (Chiaki.C, NSF-HiFiGAN)", "https://chiaki.ch/en/character/chiaki", "Apache-2.0",
           SECTION_MODELS, note=QT_TRANSLATE_NOOP("Credits", "Turns the CHiAKi voice into sound")),
    Credit("Tesseract eng.traineddata", "https://github.com/tesseract-ocr/tessdata", "Apache-2.0", SECTION_MODELS,
           identifiers=("eng.traineddata",)),
    # Lyrics alignment models: one per ALIGN_MODELS repository, generated below.
    *_alignment_credits(),
    # Training data declared by the sources of the models above
    Credit("MAESTRO v3 (Google Magenta)", "https://magenta.tensorflow.org/datasets/maestro", "CC-BY-NC-SA-4.0",
           SECTION_DATASETS, note="Transkun, Basic Pitch, YourMT3"),
    Credit("VocalSet (Wilkins, Seetharaman, Wahl, Pardo)", "https://zenodo.org/records/1442513", "CC-BY-4.0",
           SECTION_DATASETS, note="chiaki_vocoder"),
    Credit("NIT SONG070 F001 (Nagoya Institute of Technology)", "http://hts.sp.nitech.ac.jp/", "CC-BY-3.0",
           SECTION_DATASETS, note="CHiAKi, chiaki_vocoder"),
    Credit("GuitarSet", "https://zenodo.org/records/3371780", "CC-BY-4.0", SECTION_DATASETS,
           note="Basic Pitch, YourMT3, Zapada Studio track instrument classifier"),
    Credit("TinySOL (Cella et al., IRCAM Studio On Line)", "https://zenodo.org/records/3685367", "CC-BY-4.0",
           SECTION_DATASETS, note="Zapada Studio track instrument classifier"),
    Credit("Guitar-TECHS (Pedroza Villalobos et al.)", "https://zenodo.org/records/14963133", "CC-BY-4.0",
           SECTION_DATASETS, note="Zapada Studio track instrument classifier"),
    Credit("vocadito (Bittner et al.)", "https://zenodo.org/records/5578807", "CC-BY-4.0", SECTION_DATASETS,
           note="Zapada Studio track instrument classifier"),
    Credit("Good-sounds (Romani Picas et al., MTG, UPF)", "https://zenodo.org/records/4588740", "CC-BY-4.0",
           SECTION_DATASETS, note="Zapada Studio track instrument classifier"),
    Credit("Expressive Solo Violin (Muneratti Ortega)", "https://zenodo.org/records/5765676", "CC-BY-4.0",
           SECTION_DATASETS, note="Zapada Studio track instrument classifier"),
    Credit("AudioSet (Google)", "https://research.google.com/audioset/", "CC-BY-4.0", SECTION_DATASETS,
           is_verified=False, note="EfficientAT"),
    Credit("MedleyDB Pitch", "https://zenodo.org/records/2620624", RESTRICTED_ACCESS, SECTION_DATASETS,
           is_verified=False, note="Basic Pitch"),
    Credit("Slakh2100", "https://zenodo.org/records/4599666", "CC-BY-4.0", SECTION_DATASETS,
           note="Basic Pitch, YourMT3"),
    Credit("MusicNet", "https://zenodo.org/records/5120004", "CC-BY-4.0", SECTION_DATASETS, is_verified=False,
           note="YourMT3"),
    Credit("MIR-ST500", "https://github.com/York-Ji/MIR-ST500", NO_LICENSE, SECTION_DATASETS, is_verified=False,
           note="YourMT3"),
    Credit("ENST-Drums", "https://zenodo.org/records/7432188", RESTRICTED_ACCESS, SECTION_DATASETS, is_verified=False,
           note="YourMT3"),
    Credit("Expanded Groove MIDI Dataset (Google Magenta)", "https://magenta.tensorflow.org/datasets/e-gmd",
           "CC-BY-4.0", SECTION_DATASETS, is_verified=False, note="YourMT3"),
    Credit("Groove MIDI Dataset (Google Magenta)", "https://magenta.tensorflow.org/datasets/groove", "CC-BY-4.0",
           SECTION_DATASETS, note="Zapada Studio percussion sound classifier"),
    Credit("Hydrogen drum kits (Artemiy Pavlov, Marcos Guglielmetti, Audiophob)",
           "https://packages.debian.org/hydrogen-drumkits", "GPL-2.0-or-later, CC0-1.0", SECTION_DATASETS,
           note="Zapada Studio percussion sound classifier"),
    Credit("DrumGizmo kits DRSKit, CrocellKit, MuldjordKit and The Aasimonster (DrumGizmo.org)",
           "https://drumgizmo.org/wiki/doku.php?id=kits", "CC-BY-4.0", SECTION_DATASETS,
           note="Zapada Studio percussion sound classifier"),
    Credit("BRID, Brazilian Rhythmic Instruments Dataset (Maia et al.)", "https://zenodo.org/records/14051323",
           "CC-BY-4.0", SECTION_DATASETS, note="Zapada Studio percussion sound classifier"),
    Credit("FreePats World Percussion, Timpani, Tubular Bells and Synthesizer Percussion", "https://freepats.zenvoid.org/",
           "CC0-1.0", SECTION_DATASETS, note="Zapada Studio percussion sound classifier"),
    Credit("URMP", "https://labsites.rochester.edu/air/projects/URMP.html", NO_LICENSE, SECTION_DATASETS,
           is_verified=False, note="YourMT3"),
    Credit("iKala", "http://mac.citi.sinica.edu.tw/ikala/", NO_LICENSE, SECTION_DATASETS, is_verified=False,
           note="Basic Pitch"),
    Credit("pitch-benchmark (lars76)", "https://huggingface.co/datasets/lars1234/pitch-benchmark", "CC-BY-NC-SA-4.0",
           SECTION_DATASETS, note="SwiftF0"),
    Credit("LibriSpeech", "https://www.openslr.org/12/", "CC-BY-4.0", SECTION_DATASETS, note="wav2vec 2.0 (en)"),
    Credit("Common Voice (Mozilla)", "https://commonvoice.mozilla.org/datasets", "CC0-1.0", SECTION_DATASETS,
           is_verified=False, note="wav2vec2 xlsr"),
    # Sounds, typefaces and icons
    Credit("Salamander Grand Piano V3 (Alexander Holm)", "https://archive.org/details/SalamanderGrandPianoV3",
           "CC-BY-3.0", SECTION_SOUNDS, identifiers=("salamander",)),
    Credit("GeneralUser GS (S. Christian Collins)", "https://www.schristiancollins.com", "GeneralUser GS License",
           SECTION_SOUNDS,
           note=QT_TRANSLATE_NOOP("Credits", "General MIDI soundfont for the instruments without samples")),
    Credit("MuseScore_General (S. Christian Collins, from FluidR3Mono and FluidR3)",
           "https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/", "MIT", SECTION_SOUNDS,
           note=QT_TRANSLATE_NOOP("Credits", "General MIDI soundfont included with the installers; training of the "
                                             "percussion sound classifier")),
    Credit("FluidR3_GM (Frank Wen)", "https://packages.debian.org/fluid-soundfont-gm", "MIT", SECTION_SOUNDS,
           note=QT_TRANSLATE_NOOP("Credits", "System soundfont, used if GeneralUser GS is not installed; training "
                                             "of the percussion sound classifier")),
    Credit("VSCO 2 Community Edition (Versilian Studios)", "https://github.com/sgossner/VSCO-2-CE", "CC0-1.0",
           SECTION_SOUNDS, note=QT_TRANSLATE_NOOP("Credits", "Orchestral instruments; training of the percussion sound "
                                                             "classifier")),
    Credit("Versilian Community Sample Library", "https://github.com/sgossner/VCSL", "CC0-1.0", SECTION_SOUNDS,
           note=QT_TRANSLATE_NOOP("Credits", "Harp, harpsichord, recorder, xylophone and vibraphone; Latin, hand "
                                             "and orchestral percussion; training of the percussion sound classifier")),
    Credit("Naked Drums (Wilkinson Audio)", "https://github.com/sfzinstruments/WilkinsonAudio.NakedDrums", "CC-BY-4.0",
           SECTION_SOUNDS, note=QT_TRANSLATE_NOOP("Credits", "Drums and percussion; training of the percussion sound "
                                                             "classifier")),
    Credit("MTG SoloSax (Music Technology Group, UPF)", "https://github.com/sfzinstruments/MTG.SoloSax", "CC-BY-4.0",
           SECTION_SOUNDS, note=QT_TRANSLATE_NOOP("Credits", "Saxophones")),
    Credit("Black and Blue Basses (Karoryfer Samples)",
           "https://github.com/sfzinstruments/karoryfer.black-and-blue-basses", "CC0-1.0", SECTION_SOUNDS,
           note=QT_TRANSLATE_NOOP("Credits", "Electric basses")),
    Credit("Shinyguitar (Karoryfer Samples)", "https://github.com/sfzinstruments/karoryfer.shinyguitar", "CC0-1.0",
           SECTION_SOUNDS, note=QT_TRANSLATE_NOOP("Credits", "Guitars, mandolin and bouzouki")),
    Credit("Caveman Cosmonaut (Karoryfer Samples)", "https://github.com/sfzinstruments/karoryfer.caveman-cosmonaut",
           "CC0-1.0", SECTION_SOUNDS, note=QT_TRANSLATE_NOOP("Credits", "Synthesizer")),
    Credit("Double bass (dsmolken)", "https://github.com/sfzinstruments/dsmolken.double-bass", "CC0-1.0",
           SECTION_SOUNDS, note=QT_TRANSLATE_NOOP("Credits", "Double bass")),
    Credit("Karoryfer x bigcat cello (Karoryfer Samples)", "https://github.com/sfzinstruments/karoryfer-bigcat.cello",
           "CC0-1.0", SECTION_SOUNDS, note="Zapada Studio track instrument classifier"),
    Credit("Inter (Rasmus Andersson)", "https://rsms.me/inter/", "OFL-1.1", SECTION_SOUNDS),
    Credit("Caveat Brush (Pablo Impallari)", "https://fonts.google.com/specimen/Caveat+Brush", "OFL-1.1",
           SECTION_SOUNDS),
    Credit("Phosphor Icons", "https://phosphoricons.com", "MIT", SECTION_SOUNDS),
    Credit("Zapada Studio instrument icons", REPOSITORY_URL, "GPL-3.0-or-later", SECTION_SOUNDS,
           note=QT_TRANSLATE_NOOP("Credits", "Drawn for Zapada Studio")),
    # Instrument sheet data
    Credit("Omar Caccia, 142 voice bandoneon layout",
           "https://omarcaccia.com/wp-content/uploads/2024/08/142-bisonoric-bandoneon-keyboard-layout.pdf",
           "CC-BY-4.0", SECTION_INSTRUMENT_DATA),
    Credit("Krapovickas (2012), Heveling", "", FACTS_ONLY, SECTION_INSTRUMENT_DATA,
           note=QT_TRANSLATE_NOOP("Credits", "Consulted to check the bandoneon layout")),
    Credit("General MIDI Level 1 (MIDI Association)", "https://midi.org/general-midi", FACTS_ONLY,
           SECTION_INSTRUMENT_DATA, note=QT_TRANSLATE_NOOP("Credits", "Drum note numbers")),
    Credit("Zapada Studio instrument catalog and fingering tables", REPOSITORY_URL,
           "GPL-3.0-or-later", SECTION_INSTRUMENT_DATA,
           note=QT_TRANSLATE_NOOP("Credits", "Written for Zapada Studio, to be reviewed by a musician")),
    # Services queried only on request
    Credit("LRCLIB", "https://lrclib.net", "MIT", SECTION_SERVICES,
           note=QT_TRANSLATE_NOOP("Credits", "Server code. Lyrics search only when you press Search lyrics on LRCLIB; "
                                             "the lyrics have no declared license and stay their authors'")),
)


def credits_in(section: str) -> tuple[Credit, ...]:
    return tuple(credit for credit in CREDITS if credit.section == section)
