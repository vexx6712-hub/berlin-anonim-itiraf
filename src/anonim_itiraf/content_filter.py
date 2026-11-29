from __future__ import annotations

import re

OK = "ok"
REVIEW = "review"
BLOCK = "block"

_LETTERS = str.maketrans(
    {"ı": "i", "ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c", "â": "a", "î": "i", "û": "u"}
)
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
_AGE = re.compile(r"(?<!\d)(?:[1-9]|1[0-7])\s*(?:yas\w*|yo\b)")
_ADULT_MARK = re.compile(r"(?<!\d)18\s*\+|\+\s*18(?!\d)")

# Masum sözcükleri ("sık sık", "sıkıştım", "seksen", "penisilin", "amin") yakalamaması için
# kısa veya belirsiz kökler yalnızca tam sözcük olarak aranır.
SEXUAL_PREFIX = (
    "porno", "porn", "yarrak", "amcik", "orospu", "fahise", "eskort", "escort", "onlyfans",
    "mastur", "sakso", "fetis", "pussy", "blowjob", "hentai", "xvideo", "xhamster", "brazzers",
    "azgin", "vajina", "nudes", "sikerim", "sikeyim", "sikicem", "gotunu", "gotune",
    "memelerin", "boobs", "titties", "creampie", "milf",
)
SEXUAL_EXACT = ("seks", "sex", "penis", "penisi", "penisini", "dick", "cock", "tits", "nude", "nsfw", "sikmek")
SEXUAL_PHRASES = ("oralseks", "analseks", "grupseks", "ciplakfoto", "ciplakresim", "ciplakvideo")

CSAM_PREFIX = ("pedofil", "lolicon", "shotacon", "childporn", "cocukporn", "kidporn", "jailbait")
CSAM_EXACT = ("pedo", "cp", "loli", "shota", "pthc")
CSAM_PHRASES = ("cocukporno", "childporn", "cocuklaseks", "cocuklasevis", "kucukkizlaseks")

MINOR_PREFIX = ("cocuk", "ilkokul", "ortaokul", "underage", "minor")
MINOR_PHRASES = ("kucukkiz", "kucukerkek", "kucukoglan", "resitolmayan")
MINOR_SEX_PREFIX = ("ciplak", "soyun", "sevis")
# Mağdurun kendi anlatımında da geçebildiği için engellenmez, yönetici onayına gider.
ABUSE_PREFIX = ("taciz", "istismar", "tecavuz", "dokun", "sapik")


def _base(text: str) -> str:
    return (text or "").replace("İ", "i").replace("I", "ı").lower().translate(_LETTERS)


def _squash(text: str) -> str:
    return re.sub(r"(.)\1+", r"\1", text)


def norm(text: str) -> str:
    return _squash(_base(text).translate(_LEET))


def _terms(items) -> tuple[str, ...]:
    return tuple(norm(item) for item in items)


_SEXUAL = (_terms(SEXUAL_PREFIX), set(_terms(SEXUAL_EXACT)), _terms(SEXUAL_PHRASES))
_CSAM = (_terms(CSAM_PREFIX), set(_terms(CSAM_EXACT)), _terms(CSAM_PHRASES))
_MINOR = (_terms(MINOR_PREFIX), set(), _terms(MINOR_PHRASES))
_MINOR_SEX = (_terms(MINOR_SEX_PREFIX), set(), ())
_ABUSE = (_terms(ABUSE_PREFIX), set(), ())


def _hits(tokens: list[str], compact: str, terms) -> bool:
    prefixes, exact, phrases = terms
    return (
        any(token in exact for token in tokens)
        or any(token.startswith(prefixes) for token in tokens)
        or any(phrase in compact for phrase in phrases)
    )


def _custom_hit(tokens: list[str], compact: str, banned: list[str]) -> bool:
    for raw in banned:
        parts = re.findall(r"[a-z]+", norm(raw))
        if not parts:
            continue
        if len(parts) == 1:
            if any(token.startswith(parts[0]) for token in tokens):
                return True
        elif _squash("".join(parts)) in compact:
            return True
    return False


def screen(*texts: str | None, banned: list[str] | None = None) -> str:
    joined = "\n".join(text for text in texts if text)
    if not joined.strip():
        return OK
    base = _base(joined)
    tokens = re.findall(r"[a-z]+", norm(joined))
    compact = _squash("".join(tokens))
    if _hits(tokens, compact, _CSAM):
        return BLOCK
    if _hits(tokens, compact, _SEXUAL) or _ADULT_MARK.search(base):
        return BLOCK
    if _custom_hit(tokens, compact, banned or []):
        return BLOCK
    minor = _hits(tokens, compact, _MINOR) or _AGE.search(base)
    if minor and _hits(tokens, compact, _MINOR_SEX):
        return BLOCK
    if minor and _hits(tokens, compact, _ABUSE):
        return REVIEW
    return OK
