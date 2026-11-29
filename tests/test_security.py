from __future__ import annotations

import hashlib
import hmac
import logging
import time
from urllib.parse import parse_qsl

import pytest

from anonim_itiraf.config import ROOT
from anonim_itiraf.runtime import setup_logging
from anonim_itiraf.security import AuthError, issue_session, read_session, sign_init_data, validate_init_data
from anonim_itiraf.services import ServiceError
from tests.conftest import build_platform


def test_init_data_matches_documented_hmac_and_expires():
    token = "123456:TESTTOKENVALUE"
    fields = {"auth_date": "1700000000", "user": '{"id": 5, "first_name": "Ada"}'}
    data_check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    signed = sign_init_data(fields, token)
    assert dict(parse_qsl(signed))["hash"] == expected
    user = validate_init_data(signed, token, now=1700000010)
    assert user["id"] == 5
    with pytest.raises(AuthError):
        validate_init_data(signed, token, now=1700000000 + 5000)
    tampered = signed.replace(expected, "0" * 64)
    with pytest.raises(AuthError):
        validate_init_data(tampered, token, now=1700000010)


def test_session_expires():
    token = issue_session(9, "s" * 40, 30, now=1_000)
    assert read_session(token, "s" * 40, now=1_010) == 9
    with pytest.raises(AuthError):
        read_session(token, "s" * 40, now=2_000)
    with pytest.raises(AuthError):
        read_session(token[:-4] + "abcd", "s" * 40, now=1_010)


def test_logs_do_not_keep_token(tmp_path):
    token = "123456:TESTTOKENVALUE"
    setup_logging([token], "unit", "INFO")
    logging.getLogger("anonim.unit").error("giden %s", token)
    text = (ROOT / "logs" / "unit.log").read_text(encoding="utf-8")
    assert token not in text
    assert "***" in text


def test_source_tree_does_not_contain_live_token_or_broad_kills():
    env_path = ROOT / ".env"
    if not env_path.exists():
        pytest.skip(".env yok")
    token = ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("BOT_TOKEN="):
            token = line.split("=", 1)[1].strip()
    assert token
    skip = {".venv", "node_modules", ".git", "logs", "data", "backups", "__pycache__", ".pytest_cache"}
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in skip for part in path.parts) or path.name == ".env":
            continue
        if path.suffix.lower() not in {".py", ".md", ".txt", ".json", ".ts", ".tsx", ".css", ".html", ".ini", ".ps1", ".sh", ".yml"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert token not in text
        if "scripts" in path.parts or ("src" in path.parts and path.suffix == ".py"):
            lowered = text.lower()
            assert "pkill" not in lowered
            assert "killall" not in lowered


async def test_setup_code_does_not_replace_owner_and_upload_is_checked(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    await platform.setup_owner(1, "KOD-TEST", "ada", "Ada")
    with pytest.raises(ServiceError):
        await platform.setup_owner(2, "KOD-TEST", "bad", "Bad")
    assert await platform.db.get_owner() == 1
    with pytest.raises(ServiceError):
        await platform.save_upload(1, b"MZthisisnotmedia")
    saved = await platform.save_upload(1, b"\xff\xd8\xff" + b"jpeg")
    assert saved["kind"] == "photo"
    old = str(int(time.time()) - 1000)
    await platform.db.record_setup_attempt(3, False)
    await platform.db.close()
    assert old
