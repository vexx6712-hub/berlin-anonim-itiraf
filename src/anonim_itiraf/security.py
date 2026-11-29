from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode

_TOKEN_RE = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
_CONTROL = dict.fromkeys(
    map(
        ord,
        "\u200b\u200c\u200d\u2060\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069",
    ),
    None,
)


class AuthError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def scrub(text: str, extra: list[str] | None = None) -> str:
    cleaned = _TOKEN_RE.sub("***", text or "")
    for secret in extra or []:
        if secret:
            cleaned = cleaned.replace(secret, "***")
    return cleaned[:500]


def escape_html(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def clean_text(value: str) -> str:
    text = (value or "").replace("\x00", "").translate(_CONTROL)
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def check_setup_code(given: str, expected: str) -> bool:
    if not expected or not given:
        return False
    given_hash = hashlib.sha256(given.encode("utf-8")).digest()
    expected_hash = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(given_hash, expected_hash)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token(nbytes: int = 18) -> str:
    return secrets.token_urlsafe(nbytes)


def issue_session(telegram_id: int, secret: str, ttl: int, *, now: float | None = None) -> str:
    if not secret:
        raise AuthError("Oturum sırrı tanımlı değil.")
    current = int(now if now is not None else time.time())
    payload = f"{int(telegram_id)}.{current + int(ttl)}.{secrets.token_hex(8)}"
    signature = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    raw = f"{payload}.{signature}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def read_session(token: str, secret: str, *, now: float | None = None) -> int:
    if not token or len(token) > 500 or not secret:
        raise AuthError("Oturum geçersiz.")
    padded = token + ("=" * (-len(token) % 4))
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        payload, signature = raw.rsplit(".", 1)
        telegram_id_s, exp_s, _nonce = payload.split(".")
    except Exception as exc:
        raise AuthError("Oturum geçersiz.") from exc
    expected = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise AuthError("Oturum geçersiz.")
    if int(exp_s) < int(now if now is not None else time.time()):
        raise AuthError("Oturum süresi doldu. Paneli yeniden aç.")
    return int(telegram_id_s)


def sign_init_data(fields: dict[str, str], bot_token: str) -> str:
    pairs = [(key, value) for key, value in fields.items() if key != "hash"]
    data_check = "\n".join(f"{key}={value}" for key, value in sorted(pairs))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    digest = hmac.new(secret, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
    encoded = list(pairs)
    encoded.append(("hash", digest))
    return urlencode(encoded)


def validate_init_data(
    init_data: str,
    bot_token: str,
    *,
    max_age: int = 900,
    now: float | None = None,
) -> dict:
    if not init_data or len(init_data) > 4096:
        raise AuthError("Kimlik verisi geçersiz.")
    if not bot_token:
        raise AuthError("Bot tokenı tanımlı değil.")
    parsed = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=False))
    received = parsed.pop("hash", "")
    if len(received) != 64:
        raise AuthError("Kimlik verisi geçersiz.")
    data_check = "\n".join(f"{key}={value}" for key, value in sorted(parsed.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calculated = hmac.new(secret, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calculated, received):
        raise AuthError("Kimlik verisi doğrulanamadı.")
    try:
        auth_date = int(parsed.get("auth_date", "0"))
    except ValueError as exc:
        raise AuthError("Kimlik verisi geçersiz.") from exc
    current = now if now is not None else time.time()
    if auth_date <= 0 or current - auth_date > max_age or auth_date > current + 60:
        raise AuthError("Kimlik verisinin süresi dolmuş. Mini App'i kapatıp yeniden aç.")
    try:
        user = json.loads(parsed.get("user") or "")
    except json.JSONDecodeError as exc:
        raise AuthError("Kimlik verisi geçersiz.") from exc
    if not isinstance(user, dict) or "id" not in user:
        raise AuthError("Kimlik verisi geçersiz.")
    user["id"] = int(user["id"])
    return user


def detect_media(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "photo"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "photo"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "photo"
    if data.startswith(b"OggS"):
        return "voice"
    if len(data) > 12 and data[4:8] == b"ftyp":
        return "video"
    return None


def safe_upload_path(root: Path, relpath: str) -> Path:
    base = (root / "data" / "uploads").resolve()
    target = (base / relpath).resolve()
    if target != base and base not in target.parents:
        raise AuthError("Dosya yolu geçersiz.")
    return target
