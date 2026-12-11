"""Languages the interface is translated into: the single list `zapada-studio update-translations` works from.

Each code (Qt and BCP 47 style, the name of its zapada_<code>.ts) maps to the target language lupdate writes in that
file, which also sets its plural rules. Every language here gets its catalog; the app offers only the finished ones,
because update-translations compiles a .qm only for a catalog with no unfinished text and the app discovers languages
from the .qm files."""
from __future__ import annotations

TRANSLATION_TARGETS = {
    "es": "es_ES",
    "pt_BR": "pt_BR",
    "pt_PT": "pt_PT",
    "fr": "fr_FR",
    "de": "de_DE",
    "it": "it_IT",
    "nl": "nl_NL",
    "pl": "pl_PL",
    "ru": "ru_RU",
    "uk": "uk_UA",
    "tr": "tr_TR",
    "cs": "cs_CZ",
    "sv": "sv_SE",
    "da": "da_DK",
    "nb": "nb_NO",
    "fi": "fi_FI",
    "el": "el_GR",
    "hu": "hu_HU",
    "ro": "ro_RO",
    "ca": "ca_ES",
    "ja": "ja_JP",
    "zh_CN": "zh_CN",
    "zh_TW": "zh_TW",
    "ko": "ko_KR",
    "vi": "vi_VN",
    "id": "id_ID",
    "th": "th_TH",
    "hi": "hi_IN",
    "ar": "ar",
    "he": "he_IL",
    "fa": "fa_IR",
}

# English is the source language, so its catalog holds only the plural texts: the source says "%n works" and the
# English catalog gives a count of 1 its singular ("1 work"). It is always compiled and never offered as a translation.
ENGLISH_CODE = "en"
CATALOG_TARGETS = {ENGLISH_CODE: "en_US", **TRANSLATION_TARGETS}
