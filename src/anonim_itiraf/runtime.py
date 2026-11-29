from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from anonim_itiraf.config import ROOT
from anonim_itiraf.security import scrub

_TOKEN_RE = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")


class RedactFormatter(logging.Formatter):
    def __init__(self, secrets: list[str], *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.secrets = [item for item in secrets if item]

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        text = _TOKEN_RE.sub("***", text)
        for secret in self.secrets:
            text = text.replace(secret, "***")
        return text


def setup_logging(secrets: list[str], role: str, level: str = "INFO") -> None:
    logs = ROOT / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (ROOT / "run").mkdir(parents=True, exist_ok=True)
    (ROOT / "data").mkdir(parents=True, exist_ok=True)
    (ROOT / "backups").mkdir(parents=True, exist_ok=True)
    formatter = RedactFormatter(
        secrets,
        "%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    file_handler = RotatingFileHandler(
        logs / f"{role}.log",
        maxBytes=1_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root.addHandler(stream)
    root.addHandler(file_handler)
    logging.getLogger("aiogram").setLevel(logging.WARNING)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


_TUNNEL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def _pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def tunnel_url() -> str:
    pid_path = ROOT / "run" / "tunnel.pid"
    log_path = ROOT / "logs" / "tunnel.log"
    if not pid_path.exists() or not log_path.exists():
        return ""
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip() or "0")
    except ValueError:
        return ""
    if not _pid_running(pid):
        return ""
    found = _TUNNEL_RE.findall(log_path.read_text(encoding="utf-8", errors="ignore"))
    return found[-1] if found else ""


def mini_app_url(settings) -> str:
    if settings.mini_app_url.startswith("https://"):
        return settings.mini_app_url
    if settings.tunnel_mode == "quick":
        return tunnel_url()
    return ""


def write_heartbeat(role: str) -> None:
    path = ROOT / "run" / f"{role}.heartbeat"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"role": role, "pid": os.getpid(), "time": datetime.now(timezone.utc).isoformat()}
    path.write_text(json.dumps(payload), encoding="utf-8")


def read_heartbeat(role: str) -> dict | None:
    path = ROOT / "run" / f"{role}.heartbeat"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def assert_inside(path: Path, parent: Path) -> Path:
    resolved = path.resolve()
    base = parent.resolve()
    if resolved != base and base not in resolved.parents:
        raise ValueError("Yol proje klasörünün dışında.")
    return resolved


def scrub_log_line(text: str, secrets: list[str]) -> str:
    return scrub(text, secrets)
