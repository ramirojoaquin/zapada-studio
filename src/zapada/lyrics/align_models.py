"""Per-word lyrics alignment models: one per language, all with a license that allows commercial use and
redistribution, downloaded from their official Hugging Face repository at a pinned revision and verified
by sha256.

WhisperX picks torchaudio's VoxPopuli ASR by default for Spanish, French, German and Italian (CC BY-NC 4.0,
non-commercial), a model without a declared license for Hebrew, Hindi and Croatian, one with the Danish
Parliament's conditions for Danish and one CC BY-NC 4.0 for Vietnamese. This table replaces them and is the only
list of models the stage uses: a language that is not here goes by verses, with Whisper's timings (docs/app.md,
docs/formats.md).

Each license was verified on 2026-12-03 in the repository's model card (the `license` metadata of the Hugging Face
API; for Galician the card header is malformed and the `license: apache-2.0` line is in the README body). The pinned
revision makes the small files (configuration and vocabulary) immutable; the weights are also verified with the
sha256 Hugging Face publishes for the LFS file. It only uses the standard library.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from zapada.errors import CodedError
from zapada.runtime.model_downloads import ModelFile, download_model_file, file_sha256

# Licenses that allow commercial use and redistribution; any other (NC, no license, "other") does not qualify.
ALLOWED_LICENSES = frozenset({"apache-2.0", "mit", "cc-by-4.0", "cc0-1.0"})
HUB_URL = "https://huggingface.co"
# Files that Wav2Vec2Processor and Wav2Vec2ForCTC need besides the weights; the optional ones are not in every model.
REQUIRED_FILES = ("config.json", "preprocessor_config.json", "vocab.json")
OPTIONAL_FILES = ("tokenizer_config.json", "special_tokens_map.json", "added_tokens.json")
DOWNLOAD_BLOCK_BYTES = 1 << 22
DOWNLOAD_TIMEOUT_SECONDS = 60
HTTP_NOT_FOUND = 404


@dataclass(frozen=True)
class AlignModel:
    """Character-level wav2vec2 CTC model of a language: repository and revision on Hugging Face, license from its model
    card and the weights file with its sha256 and size."""

    language: str
    repository: str
    revision: str
    license: str
    weights_file: str
    weights_sha256: str
    weights_bytes: int

    @property
    def card_url(self) -> str:
        return f"{HUB_URL}/{self.repository}"

    @property
    def directory_name(self) -> str:
        """The model's own folder and its revision inside the alignment models folder."""
        return f"{self.repository.replace('/', '--')}--{self.revision[:12]}"

    def file_url(self, name: str) -> str:
        return f"{HUB_URL}/{self.repository}/resolve/{self.revision}/{name}"


ALIGN_MODELS: tuple[AlignModel, ...] = (
    AlignModel("en", "facebook/wav2vec2-base-960h", "22aad52d435eb6dbaf354bdad9b0da84ce7d6156", "apache-2.0",
               "model.safetensors", "8aa76ab2243c81747a1f832954586bc566090c83a0ac167df6f31f0fa917d74a", 377607901),
    AlignModel("es", "jonatasgrosman/wav2vec2-large-xlsr-53-spanish", "96d7e9b4e4a78af515a3c6d3cee7c0826045d276",
               "apache-2.0", "pytorch_model.bin", "41c110e55d2eac8c79486ad87dbe8f9527ed034fe087a6adf03c891eeba914c1",
               1262101911),
    AlignModel("fr", "jonatasgrosman/wav2vec2-large-xlsr-53-french", "7c79e105a6525d38e1e69f640b974b4a679723cc",
               "apache-2.0", "pytorch_model.bin", "2fc4760bab7bf7d0d6c06e9b7f829a27a3e66eefee3733f53c88dbedf6607f2e",
               1262175703),
    AlignModel("de", "jonatasgrosman/wav2vec2-large-xlsr-53-german", "4b8a02957378d0f2da2ef74091156b032c485a89",
               "apache-2.0", "pytorch_model.bin", "bff6d75ab89d8ca9cd103df9beb9c10f547501cf5a34aeabea1c8d736c1b81cb",
               1262089623),
    AlignModel("it", "jonatasgrosman/wav2vec2-large-xlsr-53-italian", "dab04a3e00d8326052f3fb22a6ff276b822f6131",
               "apache-2.0", "pytorch_model.bin", "14040a54d1e0caecd8b2271fdd2d96653be45702c7bc8765354140d864fb445a",
               1262114199),
    AlignModel("pt", "jonatasgrosman/wav2vec2-large-xlsr-53-portuguese", "634ac655299bcdc46c83bc01da9bab52d2987e4f",
               "apache-2.0", "pytorch_model.bin", "c244caf8395a0c333bdc877e7b62ce5efea12ad8cfec0851c0fe6efb844b834e",
               1262122456),
    AlignModel("nl", "jonatasgrosman/wav2vec2-large-xlsr-53-dutch", "46f221381d200f7bef268309b3f02023ccf11fcc",
               "apache-2.0", "pytorch_model.bin", "f307fd2a7a323dbc4dc6fda728e97d51c0be50fed198cb4d1a14d275acb255cd",
               1262093720),
    AlignModel("ja", "jonatasgrosman/wav2vec2-large-xlsr-53-japanese", "cf031e020336460d15a417eba710bbc5bb43be9a",
               "apache-2.0", "pytorch_model.bin", "4f6821dcd79770fcd4c11487c4ee5c040b3a7e1863425224014ba5ea8fbc1b67",
               1271531927),
    AlignModel("zh", "jonatasgrosman/wav2vec2-large-xlsr-53-chinese-zh-cn", "99ccb2737be22b8bb50dcfcc39ad4d567fb90cfd",
               "apache-2.0", "pytorch_model.bin", "de031fd4b29e0c0667e5346450fadfe1326c89936b888b59c4ede608db763ee4",
               1276296151),
    AlignModel("ar", "jonatasgrosman/wav2vec2-large-xlsr-53-arabic", "af46c2d8531b8dcbb5e23b952f739b372c2e5d2d",
               "apache-2.0", "pytorch_model.bin", "a0b26f6d9d3edfde1784aef863c192a8cc1e438a23b45910ab648531ebe1857b",
               1262142936),
    AlignModel("ru", "jonatasgrosman/wav2vec2-large-xlsr-53-russian", "2329100508896c6d9b157019803ab5601e6f3406",
               "apache-2.0", "pytorch_model.bin", "d1cdb1a7921de7d363f967a9b0101a713602e109dba62b6f3f9ae2e0b2df0c1c",
               1262093719),
    AlignModel("pl", "jonatasgrosman/wav2vec2-large-xlsr-53-polish", "6b1cea36bd8bc5f65ec8081667cd9c0207d51970",
               "apache-2.0", "pytorch_model.bin", "1bd2a29f3b6093cc7a0f9ad39d56b5b11ae00f588878035e117e379dd3c204a6",
               1262097815),
    AlignModel("hu", "jonatasgrosman/wav2vec2-large-xlsr-53-hungarian", "2bd0786e71cad097c4e6ce9b3e45b40c74ad8f37",
               "apache-2.0", "pytorch_model.bin", "9ab6510ff7c1c59ff751c63047eba527956df889284321f87a73cbf322012932",
               1262101911),
    AlignModel("fi", "jonatasgrosman/wav2vec2-large-xlsr-53-finnish", "a497f86c265cffe9f5d6f0162bc7862dc3e11c00",
               "apache-2.0", "pytorch_model.bin", "b3293144121790976a21ddd565d25aef7024c94309d9638e12c4e77106eb5ac2",
               1262073239),
    AlignModel("fa", "jonatasgrosman/wav2vec2-large-xlsr-53-persian", "234714078a1398a9db88194c5a40fefe6f376dc1",
               "apache-2.0", "pytorch_model.bin", "3b859c7f562a2cc3c6002c2eb5178b66777406c4fccf53f196ead46a4f6c4796",
               1262208535),
    AlignModel("el", "jonatasgrosman/wav2vec2-large-xlsr-53-greek", "489b34fb35fc5876af6193d419772cb9d6d1d531",
               "apache-2.0", "pytorch_model.bin", "65f2b38c59498e261b55da3d81f1156c22531b798055174e62a4343bbc22951f",
               1262101912),
    AlignModel("uk", "Yehor/w2v-xls-r-uk", "e3ced4def0d70be3aab0f2db598a59961fe9ab3b", "apache-2.0",
               "model.safetensors", "e8d3ea3825853c6016539d474878fc281cf0bbb2fa9209f34f403b91e2eb0fe9", 1261971432),
    AlignModel("cs", "comodoro/wav2vec2-xls-r-300m-cs-250", "73e2b9004f35d3ca79316a624e7edc3cdaa45d40", "apache-2.0",
               "model.safetensors", "99376277738caade67bf57b7dfab362b3172323b4724c0db4c51a56254340099", 1261996032),
    AlignModel("tr", "mpoyraz/wav2vec2-xls-r-300m-cv7-turkish", "708639f50559d7970f462e13ec64d3f059ca89f6", "cc-by-4.0",
               "pytorch_model.bin", "008d69c82bf45c82ec5485e550abc86ddabefe75080f22e1ebfdc1699889d82e", 1262079473),
    AlignModel("da", "saattrupdan/wav2vec2-xls-r-300m-cv8-da", "ff877ee9d4e4c9730360f351300a2d5f061f1997", "apache-2.0",
               "model.safetensors", "5044a24421b824af9a5b158b3ea28e6899d412fd313660546a6025e739b0605f", 1261950932),
    AlignModel("he", "imvladikon/wav2vec2-large-xlsr-53-hebrew", "3dd308dda70b20507a6920b459052635973ae3cd",
               "apache-2.0", "model.safetensors", "ccb343830f577a24d1c7aa866a459ac93fbc00bd205abb1b90728cf1f767e0da",
               1261934532),
    AlignModel("vi", "anuragshas/wav2vec2-large-xlsr-53-vietnamese", "ae41602462f0789331ad20dc825805df42e79852",
               "apache-2.0", "pytorch_model.bin", "b099a14c73f1a3195997d3b989c85c6fc8e37da0bdd551d5c4e0f373eb5b5e99",
               1262306903),
    AlignModel("ko", "kresnik/wav2vec2-large-xlsr-korean", "629c9a3501c10ba128bf3fa1eebb12af3be03f61", "apache-2.0",
               "model.safetensors", "29be111b9247cfc2c72f125c1b1f50021ecfded8f0d947bbfb7e31dc7f0ddd07", 1266747952),
    AlignModel("ur", "kingabzpro/wav2vec2-large-xls-r-300m-Urdu", "18a6595fc0cc4d9c63fc8d0407b5596f09c49edb",
               "apache-2.0", "model.safetensors", "9281f8afcaaff6f9774595749c225cf30ab5a7377644eed35079e46c6d770cfd",
               1262041132),
    AlignModel("te", "anuragshas/wav2vec2-large-xlsr-53-telugu", "102b87629072c9e8562f43a1864fb3ede8df11fa",
               "apache-2.0", "pytorch_model.bin", "78dfdcf81d5d1cbb1430b0a283bacebe721b5f1b50b6fdfe58e635f31b4c2526",
               1262204439),
    AlignModel("hi", "infinitejoy/wav2vec2-large-xls-r-300m-hindi", "67d68e320645ef250a94d97eea9c620ecc9cdf9e",
               "apache-2.0", "pytorch_model.bin", "6bf29bc159ef722e47d4996996a42c693e2b1f9850c4aa467e4010c5ab1d3954",
               1262210673),
    AlignModel("ca", "softcatala/wav2vec2-large-xlsr-catala", "4e8ceed125344298e04a2a5d9ce1645f7fc3d4b9", "apache-2.0",
               "pytorch_model.bin", "fa55a8433c1933d7f6f4a4aa2ef62a943a2dd39523f47d40d956301b28894b4d", 1262106007),
    AlignModel("ml", "gvs/wav2vec2-large-xlsr-malayalam", "b073beb93616a83d26933e1aa98d9299a5f4af23", "apache-2.0",
               "pytorch_model.bin", "b5c39014b08099f35aa8eab263323ff24c61f959eddd9d50dc9716ab0df8afee", 1262245399),
    AlignModel("no", "NbAiLab/nb-wav2vec2-1b-bokmaal-v2", "58a6eb5d7927c378f5d2785bc865756c9ae273ae", "apache-2.0",
               "model.safetensors", "6ab493ecc739df905d0decdc09ce1d9ee4453987bb1bdbcf2e8b06642b3c47b6", 3850301028),
    AlignModel("nn", "NbAiLab/nb-wav2vec2-1b-nynorsk", "37107327f6af742c008042d8cfdba4276de18f82", "apache-2.0",
               "model.safetensors", "55b79d680168317058eaa54710838e49501cba54bfc9403b6c9b83fa8c6c67cd", 3850265160),
    AlignModel("sk", "comodoro/wav2vec2-xls-r-300m-sk-cv8", "caba6c9c8800778823ce75d96bed9ee2eb56ea3a", "apache-2.0",
               "pytorch_model.bin", "721ace680bba9be71df42335fd08f2b631aa72bdd168b1804d9eb98fd9e25c90", 1262124593),
    AlignModel("sl", "anton-l/wav2vec2-large-xlsr-53-slovenian", "9801c0c603f87bd0f2ad0504ba16966f2984571e",
               "apache-2.0", "pytorch_model.bin", "671d8dfa6418930dd2d75e3a7c5281d682d9fa46fb9c060b3a2e0a282464341e",
               1262060951),
    AlignModel("ro", "gigant/romanian-wav2vec2", "79cf603aac59501d02bfeb37f615efc3ac4ce1b3", "apache-2.0",
               "model.safetensors", "a42ddf6318dfb62d1375887f03cf8d725d7c91e257f8b86487384d4e8d98a800", 1261955032),
    AlignModel("eu", "stefan-it/wav2vec2-large-xlsr-53-basque", "ac4e27d2d376a5ed919b381ec99d7a86b37c0a6b",
               "apache-2.0", "model.safetensors", "65ee5653ca6f5643963a96ef02e6079d875f6031626d78aea52a0baa1c69423e",
               1261934532),
    AlignModel("gl", "ifrz/wav2vec2-large-xlsr-galician", "70b3bfad73c9cec3b2c638c655bc6dc7ceef2c9e", "apache-2.0",
               "pytorch_model.bin", "4c5ce268747b19fc3a1a7955756d9ae7e874ca487fc98d49c7d16ccbd8df2169", 1262071281),
    AlignModel("ka", "xsway/wav2vec2-large-xlsr-georgian", "b29b81945f5fa2e35fbb05da5256815d8cc71e20", "apache-2.0",
               "pytorch_model.bin", "d0c8aa29ae2f27184e9ee0d569dac804e64e7d069f1bdcb646bef24f10fd5e7c", 1262089623),
    AlignModel("lv", "jimregan/wav2vec2-large-xlsr-latvian-cv", "ca99957784deb8ffadf4b782db3e96dde797d164",
               "apache-2.0", "model.safetensors", "0bf9cdd31d8fbabc4486b88a64369b837f4ddba965cda45d3903acab78755e1c",
               1261963232),
    AlignModel("tl", "Khalsuu/filipino-wav2vec2-l-xls-r-300m-official", "06e33a5630c543cffb68a011fef6eea64dcc09d8",
               "apache-2.0", "pytorch_model.bin", "20d9bde03634fa29feec409abc66ba0df3e3b4450f5bbba202c49c65cabe030c",
               1262050737),
    AlignModel("sv", "KBLab/wav2vec2-large-voxrex-swedish", "ca70e31c06a2617bf7fe3b4fb5d387d2b19b2983", "cc0-1.0",
               "model.safetensors", "d09f24c48fdb07865246e3cf06fc47c881ce911f02a6983bce70595ba417e02b", 1261996032),
    AlignModel("id", "cahya/wav2vec2-large-xlsr-indonesian", "fe66c9f1114e958d0c08de5dcc7e82bb8001d4a1", "apache-2.0",
               "pytorch_model.bin", "c5040535ffd0d67f26d24fbebbc3b9c887450085e7014c9294e25494d7b3954b", 1262048599),
)
ALIGN_MODELS_BY_LANGUAGE = {model.language: model for model in ALIGN_MODELS}


def align_model_for(language: str) -> AlignModel | None:
    """The language's alignment model; None if there is none with a free license (the lyrics go by verses)."""
    return ALIGN_MODELS_BY_LANGUAGE.get(language)


# Interface languages whose code is not the one Whisper (and so ALIGN_MODELS) uses: Norwegian Bokmal is "nb" in the app.
ALIGN_LANGUAGE_OF_INTERFACE = {"nb": "no"}
ENGLISH = "en"


def align_language_of(interface_language: str) -> str:
    """The alignment language of an interface or system language code: "pt_BR" and "pt-PT" are "pt", "zh_CN" is "zh"."""
    base = interface_language.replace("-", "_").split("_")[0].lower()
    return ALIGN_LANGUAGE_OF_INTERFACE.get(base, base)


def models_for_interface(interface_languages: Iterable[str]) -> list[AlignModel]:
    """The models to have ready: the ones of the interface languages (when they have one) and English, each once, in
    that order. Every other language downloads on its first use."""
    languages = dict.fromkeys([*(align_language_of(code) for code in interface_languages if code), ENGLISH])
    return [model for language in languages if (model := align_model_for(language)) is not None]


def is_downloaded(model: AlignModel, directory: Path) -> bool:
    """The required files and the weights are there (downloaded last: their presence closes the download)."""
    folder = directory / model.directory_name
    return all((folder / name).is_file() for name in (*REQUIRED_FILES, model.weights_file))


def verify_weights(model: AlignModel, directory: Path) -> Path:
    """Model folder, after checking that its weights are the official ones; fails with a code if not."""
    folder = directory / model.directory_name
    weights = folder / model.weights_file
    if not weights.is_file() or file_sha256(weights) != model.weights_sha256:
        raise CodedError("lyrics-align-model-hash", path=str(weights), origin=model.card_url)
    return folder


def download_file(model: AlignModel, name: str, folder: Path, on_bytes: Callable[[int, int], None]) -> bool:
    """Downloads a small file (configuration, vocabulary) of the pinned revision to a temporary file and renames it:
    the revision is a commit, so its content cannot change. Returns False if the repository does not have that file,
    which is only accepted for the optional ones."""
    target = folder / name
    partial = folder / f"{name}.part"
    url = model.file_url(name)
    try:
        with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response, partial.open("wb") as stream:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            for block in iter(lambda: response.read(DOWNLOAD_BLOCK_BYTES), b""):
                stream.write(block)
                done += len(block)
                on_bytes(done, total)
    except urllib.error.HTTPError as error:
        partial.unlink(missing_ok=True)
        if error.code == HTTP_NOT_FOUND and name in OPTIONAL_FILES:
            return False
        raise CodedError("lyrics-align-model-download", str(error), url=url) from error
    except (urllib.error.URLError, OSError) as error:
        partial.unlink(missing_ok=True)
        raise CodedError("lyrics-align-model-download", str(error), url=url) from error
    partial.replace(target)
    return True


def ignore_progress(done: int, total: int) -> None:
    """The small files do not report progress: the weights are almost everything that is downloaded."""


def download_align_model(model: AlignModel, directory: Path, on_bytes: Callable[[int, int], None]) -> Path:
    """First use of the language: downloads from its official repository the configuration, the vocabulary and, at the
    end, the weights (verified by sha256) into the model folder. `on_bytes(done, total)` follows the weights
    download."""
    folder = directory / model.directory_name
    folder.mkdir(parents=True, exist_ok=True)
    for name in (*REQUIRED_FILES, *OPTIONAL_FILES):
        download_file(model, name, folder, ignore_progress)
    download_weights(model, folder, on_bytes)
    return folder


def download_weights(model: AlignModel, folder: Path, on_bytes: Callable[[int, int], None]) -> None:
    """The weights (over 1 GB for most languages) through zapada.runtime.model_downloads: several connections, resumed
    after an interruption and verified by sha256 and size before they take their name. Its download and hash errors
    leave with the lyrics codes, which name the model's card."""
    url = model.file_url(model.weights_file)
    weights = ModelFile(model.weights_file, model.weights_sha256, model.weights_bytes, (url,))
    try:
        download_model_file(weights, folder, on_bytes)
    except CodedError as error:
        if error.info.code == "model-hash":
            raise CodedError("lyrics-align-model-hash", error.info.detail, path=str(folder / model.weights_file),
                             origin=model.card_url) from error
        if error.info.code == "model-download":
            raise CodedError("lyrics-align-model-download", error.info.detail, url=url) from error
        raise
