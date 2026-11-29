from __future__ import annotations

import asyncio
import time

from fastapi.testclient import TestClient

from anonim_itiraf.api import create_app
from anonim_itiraf.security import sign_init_data
from tests.conftest import build_platform, make_settings, seed_group


def _client_app(tmp_path, **overrides):
    settings = make_settings(tmp_path / "app.db")
    for key, value in overrides.items():
        setattr(settings, key, value)
    return create_app(settings)


def _token(client: TestClient, telegram_id: int) -> str:
    init_data = sign_init_data(
        {
            "auth_date": str(int(time.time())),
            "query_id": "AAE",
            "user": '{"id": %d, "first_name": "Ada", "username": "ada"}' % telegram_id,
        },
        "123456:TESTTOKENVALUE",
    )
    response = client.post("/api/session", json={"init_data": init_data})
    assert response.status_code == 200, response.text
    return response.json()["token"]


def test_health_and_stranger_cannot_open_admin(tmp_path):
    app = _client_app(tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/health").json()["ok"] is True
        token = _token(client, 7)
        dashboard = client.get("/api/dashboard", headers={"Authorization": f"Bearer {token}"})
        assert dashboard.status_code == 200
        assert dashboard.json()["mode"] == "user"
        assert client.get("/api/groups", headers={"Authorization": f"Bearer {token}"}).status_code == 423
        assert client.get("/api/me").status_code == 401


def test_bad_signature_is_rejected(tmp_path):
    app = _client_app(tmp_path)
    with TestClient(app) as client:
        response = client.post("/api/session", json={"init_data": "auth_date=1&user=%7B%22id%22%3A1%7D&hash=" + "ab" * 32})
        assert response.status_code == 401


def test_owner_adds_admin_and_scope_is_enforced(tmp_path):
    async def seed():
        platform = await build_platform(tmp_path)
        await platform.bootstrap()
        first = await seed_group(platform, chat_id=-1001, title="Birinci", members=[9])
        actor = await platform.load_actor(1)
        second = await platform.register_group_from_telegram(-1002, "İkinci", None, True, 1)
        platform.outbound.member_status[(-1002, 9)] = "member"
        link = await platform.create_group_link(actor, second["id"])
        await platform.redeem_link(9, link["start_payload"][2:], "baska", "Baska")
        created = await platform.submit_confession(
            author_id=9,
            group_id=second["id"],
            body="Gizli ikinci grup",
            identity_mode="anonymous",
            username="baska",
        )
        await platform.add_admin(actor, 42, "group_admin", [first])
        confession_id = created["confession"]["id"]
        await platform.db.close()
        return confession_id

    confession_id = asyncio.run(seed())
    app = _client_app(tmp_path)
    with TestClient(app) as client:
        admin = _token(client, 42)
        listing = client.get("/api/confessions", headers={"Authorization": f"Bearer {admin}"})
        assert listing.status_code == 200
        assert "Gizli ikinci grup" not in listing.text
        detail = client.get(f"/api/confessions/{confession_id}", headers={"Authorization": f"Bearer {admin}"})
        assert detail.status_code == 404
        assert "Gizli ikinci grup" not in detail.text
        owner = _token(client, 1)
        assert client.get("/api/groups", headers={"Authorization": f"Bearer {owner}"}).status_code == 200
        created = client.post(
            "/api/admins",
            json={"telegram_id": 77, "role": "stats_viewer", "group_ids": [1]},
            headers={"Authorization": f"Bearer {owner}"},
        )
        assert created.status_code == 200, created.text
        forbidden = client.post(
            "/api/admins",
            json={"telegram_id": 78, "role": "group_admin", "group_ids": [1]},
            headers={"Authorization": f"Bearer {admin}"},
        )
        assert forbidden.status_code == 403


def test_owner_only_panel_rejects_everyone_else(tmp_path):
    async def seed():
        platform = await build_platform(tmp_path)
        await platform.bootstrap()
        await seed_group(platform, members=[9])
        await platform.add_admin(await platform.load_actor(1), 42, "group_admin", [1])
        await platform.db.close()

    asyncio.run(seed())
    app = _client_app(tmp_path, mini_app_owner_only=True)
    with TestClient(app) as client:
        for stranger in (9, 42, 777):
            init_data = sign_init_data(
                {"auth_date": str(int(time.time())), "user": '{"id": %d, "first_name": "X"}' % stranger},
                "123456:TESTTOKENVALUE",
            )
            response = client.post("/api/session", json={"init_data": init_data})
            assert response.status_code == 403
            assert "token" not in response.json()
        owner = _token(client, 1)
        assert client.get("/api/system", headers={"Authorization": f"Bearer {owner}"}).status_code == 200


def test_owner_only_panel_is_locked_without_owner(tmp_path):
    app = _client_app(tmp_path, mini_app_owner_only=True)
    with TestClient(app) as client:
        init_data = sign_init_data(
            {"auth_date": str(int(time.time())), "user": '{"id": 5, "first_name": "X"}'},
            "123456:TESTTOKENVALUE",
        )
        assert client.post("/api/session", json={"init_data": init_data}).status_code == 423


def test_preview_route_stays_closed(tmp_path):
    app = _client_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post("/api/dev/session", json={}).status_code == 404
    opened = _client_app(tmp_path / "preview", allow_local_preview=True)
    with TestClient(opened, base_url="http://evil.example") as client:
        assert client.post("/api/dev/session", json={}).status_code == 404
    with TestClient(opened, base_url="http://127.0.0.1") as client:
        response = client.post("/api/dev/session", json={"telegram_id": 10001})
        assert response.status_code == 200
        assert response.json()["preview"] is True
