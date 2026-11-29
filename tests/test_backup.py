from __future__ import annotations

import sqlite3

from anonim_itiraf.config import ROOT
from anonim_itiraf.ctl import pid_belongs
from anonim_itiraf.db import Database
from tests.conftest import build_platform, seed_group


async def test_backup_and_restore_roundtrip(tmp_path):
    platform = await build_platform(tmp_path)
    await platform.bootstrap()
    group_id = await seed_group(platform, members=[5])
    created = await platform.submit_confession(
        author_id=5,
        group_id=group_id,
        body="Yedekte kalan itiraf",
        identity_mode="anonymous",
    )
    backup_path = tmp_path / "one.db"
    await platform.db.backup_to(backup_path)
    await platform.db.close()

    restored_path = tmp_path / "restored.db"
    source = sqlite3.connect(backup_path)
    target = sqlite3.connect(restored_path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    restored = Database(restored_path)
    await restored.connect()
    row = await restored.get_confession(created["confession"]["id"])
    assert row["body"] == "Yedekte kalan itiraf"
    await restored.close()


def test_stop_refuses_foreign_process():
    root = str(ROOT).replace("\\", "/")
    own = f"{root}/.venv/Scripts/python.exe -m anonim_itiraf.bot"
    foreign = "C:/other/python.exe -m anonim_itiraf.bot"
    unrelated = f"{root}/.venv/Scripts/python.exe -m baska.bot"
    assert pid_belongs(5, "anonim_itiraf.bot", reader=lambda _pid: own)
    assert not pid_belongs(5, "anonim_itiraf.bot", reader=lambda _pid: foreign)
    assert not pid_belongs(5, "anonim_itiraf.bot", reader=lambda _pid: unrelated)
