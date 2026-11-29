from __future__ import annotations

import asyncio
import os
import signal
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from anonim_itiraf.config import ROOT, load_settings
from anonim_itiraf.runtime import assert_inside


def read_cmdline(pid: int) -> str:
    if pid <= 0:
        return ""
    if os.name == "nt":
        try:
            output = subprocess.check_output(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine",
                ],
                text=True,
                timeout=20,
                stderr=subprocess.DEVNULL,
            )
        except (subprocess.SubprocessError, OSError):
            return ""
        return output.strip()
    path = Path(f"/proc/{int(pid)}/cmdline")
    if not path.exists():
        return ""
    return path.read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")


def pid_alive(pid: int) -> bool:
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


def pid_belongs(pid: int, marker: str, reader=read_cmdline) -> bool:
    command = reader(pid).replace("\\", "/").lower()
    root = str(ROOT).replace("\\", "/").lower()
    return marker.lower() in command and root in command


def _pidfile(role: str) -> Path:
    path = ROOT / "run" / f"{role}.pid"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _read_pid(role: str) -> int:
    path = _pidfile(role)
    if not path.exists():
        return 0
    try:
        return int(path.read_text(encoding="utf-8").strip() or "0")
    except ValueError:
        return 0


def stop_one(role: str, marker: str) -> str:
    path = _pidfile(role)
    pid = _read_pid(role)
    if pid <= 0:
        return "kayıt yok"
    if not pid_alive(pid):
        path.unlink(missing_ok=True)
        return "zaten durmuş"
    if not pid_belongs(pid, marker):
        return "süreç bu projeye ait değil, dokunulmadı"
    os.kill(pid, signal.SIGTERM)
    for _ in range(20):
        if not pid_alive(pid):
            path.unlink(missing_ok=True)
            return "durduruldu"
        time.sleep(0.25)
    return "kapanmadı; süreç bu projeye ait ama hâlâ çalışıyor"


TUNNEL_MARKER = "cloudflared"


def cloudflared_path() -> str:
    local = ROOT / "tools" / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
    if local.is_file():
        return str(local)
    import shutil

    return shutil.which("cloudflared") or ""


def _spawn(role: str, module: str, argv: list[str] | None = None, log_mode: str = "a") -> str:
    marker = TUNNEL_MARKER if argv else module
    path = _pidfile(role)
    pid = _read_pid(role)
    if pid and pid_alive(pid) and pid_belongs(pid, marker):
        return f"zaten çalışıyor ({pid})"
    logs = ROOT / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log_handle = (logs / f"{role}.log").open(log_mode, encoding="utf-8", buffering=1)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    kwargs = {
        "cwd": str(ROOT),
        "env": env,
        "stdout": log_handle,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(argv or [sys.executable, "-m", module], **kwargs)
    path.write_text(str(proc.pid), encoding="utf-8")
    return f"başlatıldı ({proc.pid})"


def start_tunnel(port: int) -> str:
    binary = cloudflared_path()
    if not binary:
        return "cloudflared bulunamadı; Mini App için HTTPS yok"
    argv = [
        binary,
        "tunnel",
        "--no-autoupdate",
        "--pidfile",
        str(ROOT / "run" / "cloudflared.pid"),
        "--url",
        f"http://127.0.0.1:{int(port)}",
    ]
    return _spawn("tunnel", "", argv, log_mode="w")


def start() -> None:
    (ROOT / "run").mkdir(parents=True, exist_ok=True)
    (ROOT / "logs").mkdir(parents=True, exist_ok=True)
    (ROOT / "data").mkdir(parents=True, exist_ok=True)
    (ROOT / "backups").mkdir(parents=True, exist_ok=True)
    if not (ROOT / ".env").exists():
        print(".env yok. .env.example dosyasını .env yapıp doldur.")
        raise SystemExit(1)
    settings = load_settings()
    print("api:", _spawn("api", "anonim_itiraf.api"))
    if settings.tunnel_mode == "quick" and not settings.mini_app_url.startswith("https://"):
        print("tünel:", start_tunnel(settings.port))
    print("bot:", _spawn("bot", "anonim_itiraf.bot"))
    print(f"API: http://127.0.0.1:{settings.port}/api/health")
    from anonim_itiraf.runtime import mini_app_url

    url = ""
    for _ in range(30):
        url = mini_app_url(settings)
        if url or settings.tunnel_mode != "quick":
            break
        time.sleep(1)
    if url:
        print("Mini App:", url)
        print("Panel düğmesi yalnızca bot sahibinin sohbetine konur.")
    else:
        print("Mini App için HTTPS adresi yok. Bot komutları çalışır, panel Telegram içinde açılmaz.")
    if not settings.owner_telegram_id:
        print("Sahip kimliği .env içinde yok. Bot sahibi olmak için özel sohbette /setup kullan. Kod .env içindeki SETUP_CODE değeridir.")


def stop() -> None:
    print("bot:", stop_one("bot", "anonim_itiraf.bot"))
    print("tünel:", stop_one("tunnel", TUNNEL_MARKER))
    print("api:", stop_one("api", "anonim_itiraf.api"))


def reload_code() -> None:
    print("bot:", stop_one("bot", "anonim_itiraf.bot"))
    print("api:", stop_one("api", "anonim_itiraf.api"))
    start()


def request_restart() -> None:
    logs = ROOT / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log_handle = (logs / "restart.log").open("a", encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONUNBUFFERED"] = "1"
    kwargs = {
        "cwd": str(ROOT),
        "env": env,
        "stdout": log_handle,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen([sys.executable, "-m", "anonim_itiraf.ctl", "restart-detached"], **kwargs)


def restart_detached() -> None:
    time.sleep(1)
    stop()
    start()


def running(role: str, marker: str) -> bool:
    pid = _read_pid(role)
    return bool(pid and pid_alive(pid) and pid_belongs(pid, marker))


def status() -> None:
    for role, marker in (("bot", "anonim_itiraf.bot"), ("api", "anonim_itiraf.api"), ("tunnel", TUNNEL_MARKER)):
        pid = _read_pid(role)
        if pid and pid_alive(pid) and pid_belongs(pid, marker):
            print(f"{role}: çalışıyor ({pid})")
        elif pid and pid_alive(pid):
            print(f"{role}: pid dosyası var ama süreç bu projeye ait değil")
        else:
            print(f"{role}: durmuş")


def health() -> None:
    import json
    import urllib.request

    settings = load_settings()
    url = f"http://127.0.0.1:{settings.port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=3) as response:
            body = json.loads(response.read().decode("utf-8"))
    except Exception:
        print("API yanıt vermiyor. Ayrıntı logs/api.log dosyasında.")
        raise SystemExit(1) from None
    print("API:", "tamam" if body.get("ok") else "veritabanı yanıt vermiyor")
    if not body.get("ok"):
        raise SystemExit(1)


def backup() -> None:
    from anonim_itiraf.db import Database

    settings = load_settings()
    folder = ROOT / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"anonim-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    dest = assert_inside(folder / name, folder)

    async def run():
        db = Database(settings.database_file)
        await db.connect()
        try:
            await db.backup_to(dest)
            await db.audit(None, "system.backup", "backup", name, {"via": "cli"})
        finally:
            await db.close()

    asyncio.run(run())
    print(name)


def restore(source: str, confirmed: bool) -> None:
    if not confirmed:
        raise SystemExit("Geri yükleme için komutun sonuna --yes ekle.")
    if running("bot", "anonim_itiraf.bot") or running("api", "anonim_itiraf.api"):
        raise SystemExit("Önce bu projeyi durdur.")
    src = assert_inside(Path(source), ROOT / "backups")
    if not src.is_file():
        raise SystemExit("Yedek dosyası bulunamadı.")
    settings = load_settings()
    dest = settings.database_file
    dest.parent.mkdir(parents=True, exist_ok=True)
    safety = ROOT / "backups" / f"before-restore-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    had_previous = dest.exists()
    if had_previous:
        safety_conn_src = sqlite3.connect(dest)
        safety_conn_dst = sqlite3.connect(safety)
        try:
            safety_conn_src.backup(safety_conn_dst)
        finally:
            safety_conn_dst.close()
            safety_conn_src.close()
    temporary = dest.with_suffix(".restore")
    src_conn = sqlite3.connect(src)
    dst_conn = sqlite3.connect(temporary)
    try:
        src_conn.backup(dst_conn)
        check = dst_conn.execute("PRAGMA integrity_check").fetchone()
        if not check or check[0] != "ok":
            raise SystemExit("Yedek bütünlük kontrolünden geçmedi.")
    finally:
        dst_conn.close()
        src_conn.close()
    os.replace(temporary, dest)
    print(f"Geri yüklendi. Önceki kopya: {safety.name if had_previous else 'yok'}")


def reset_owner() -> None:
    if os.environ.get("CONFIRM_RESET_OWNER") != "YES":
        raise SystemExit("Sahip sıfırlamak için CONFIRM_RESET_OWNER=YES gerekir. Bu işlem Telegram komutuyla yapılamaz.")
    from anonim_itiraf.db import Database

    settings = load_settings()

    async def run():
        db = Database(settings.database_file)
        await db.connect()
        try:
            await db.clear_owner()
            await db.audit(None, "owner.reset", "user", "owner", {})
        finally:
            await db.close()

    asyncio.run(run())
    print("Bot sahibi kaydı silindi. Yeni sahip /setup ile belirlenir.")


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "start"
    if command == "start":
        start()
    elif command == "stop":
        stop()
    elif command == "restart":
        stop()
        start()
    elif command == "restart-detached":
        restart_detached()
    elif command == "reload":
        reload_code()
    elif command == "status":
        status()
    elif command == "health":
        health()
    elif command == "backup":
        backup()
    elif command == "restore":
        if len(args) < 2:
            raise SystemExit("Kullanım: restore backups/dosya.db --yes")
        restore(args[1], "--yes" in args)
    elif command == "reset-owner":
        reset_owner()
    elif command == "brand":
        from anonim_itiraf.brand import main as brand_main

        brand_main()
    else:
        print("Komutlar: start, stop, restart, reload, status, health, backup, restore, reset-owner")
        raise SystemExit(2)


if __name__ == "__main__":
    main()
