"""Language catalogue: UI codes, display names and NLLB-200 (FLORES-200) codes."""

from __future__ import annotations

# code -> (English name, NLLB-200 token)
LANGUAGES: dict[str, tuple[str, str]] = {
    "en": ("English", "eng_Latn"),
    "es": ("Spanish", "spa_Latn"),
    "fr": ("French", "fra_Latn"),
    "de": ("German", "deu_Latn"),
    "it": ("Italian", "ita_Latn"),
    "pt": ("Portuguese", "por_Latn"),
    "ru": ("Russian", "rus_Cyrl"),
    "uk": ("Ukrainian", "ukr_Cyrl"),
    "pl": ("Polish", "pol_Latn"),
    "nl": ("Dutch", "nld_Latn"),
    "sv": ("Swedish", "swe_Latn"),
    "da": ("Danish", "dan_Latn"),
    "no": ("Norwegian", "nob_Latn"),
    "fi": ("Finnish", "fin_Latn"),
    "cs": ("Czech", "ces_Latn"),
    "ro": ("Romanian", "ron_Latn"),
    "hu": ("Hungarian", "hun_Latn"),
    "el": ("Greek", "ell_Grek"),
    "tr": ("Turkish", "tur_Latn"),
    "he": ("Hebrew", "heb_Hebr"),
    "ar": ("Arabic", "arb_Arab"),
    "fa": ("Persian", "pes_Arab"),
    "hi": ("Hindi", "hin_Deva"),
    "bn": ("Bengali", "ben_Beng"),
    "ta": ("Tamil", "tam_Taml"),
    "ur": ("Urdu", "urd_Arab"),
    "zh": ("Chinese (Simplified)", "zho_Hans"),
    "ja": ("Japanese", "jpn_Jpan"),
    "ko": ("Korean", "kor_Hang"),
    "vi": ("Vietnamese", "vie_Latn"),
    "th": ("Thai", "tha_Thai"),
    "id": ("Indonesian", "ind_Latn"),
    "ms": ("Malay", "zsm_Latn"),
    "tl": ("Filipino", "tgl_Latn"),
}


def display_name(code: str | None) -> str:
    if not code:
        return "Unknown"
    return LANGUAGES.get(code.lower(), (code.upper(), ""))[0]


def nllb_code(code: str | None) -> str:
    """Map a Whisper/ISO 639-1 code to an NLLB-200 token. Unknown codes pass through."""
    if not code:
        return "eng_Latn"
    key = code.lower().split("-")[0].split("_")[0]
    aliases = {
        "zh": "zh",
        "cmn": "zh",
        "yue": "zh",
        "nb": "no",
        "nn": "no",
        "iw": "he",
        "jp": "ja",
        "pt-br": "pt",
        "fil": "tl",
    }
    key = aliases.get(key, key)
    entry = LANGUAGES.get(key)
    if entry:
        return entry[1]
    # Already a FLORES-200 token, e.g. "spa_Latn".
    if len(code) == 8 and code.endswith(("Latn", "Cyrl", "Arab", "Hebr", "Deva", "Thai", "Jpan", "Hang", "Hans", "Hant", "Grek", "Beng", "Taml")):
        return code
    return "eng_Latn"


def catalogue() -> list[dict[str, str]]:
    return [{"code": code, "name": name} for code, (name, _) in sorted(LANGUAGES.items(), key=lambda kv: kv[1][0])]
