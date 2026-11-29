from __future__ import annotations

import asyncio
import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from anonim_itiraf import ctl
from anonim_itiraf.config import ROOT, Settings, load_settings
from anonim_itiraf.db import Database
from anonim_itiraf.outbound import Outbound, build_outbound
from anonim_itiraf.permissions import ROLE_LABELS, Actor
from anonim_itiraf.runtime import setup_logging, write_heartbeat
from anonim_itiraf.security import AuthError, issue_session, read_session, validate_init_data
from anonim_itiraf.services import Platform, ServiceError

log = logging.getLogger("anonim.api")
_BUCKETS: dict[str, list[float]] = {}
_BUCKET_LOCK = threading.Lock()


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message


class SessionIn(BaseModel):
    init_data: str = Field(min_length=1, max_length=4096)


class DevIn(BaseModel):
    telegram_id: int | None = None
    first_name: str = "Önizleme"


class ConfessionIn(BaseModel):
    group_id: int
    body: str = Field(min_length=1, max_length=4000)
    identity_mode: str
    display_name: str | None = None
    upload_id: str | None = None
    client_key: str | None = Field(default=None, max_length=80)


class ReplyIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    client_key: str | None = Field(default=None, max_length=80)


class EnabledIn(BaseModel):
    enabled: bool


class ReportIn(BaseModel):
    confession_id: int | None = None
    reason: str = Field(min_length=2, max_length=300)
    kind: str = "confession"


class ReasonIn(BaseModel):
    reason: str = Field(min_length=2, max_length=300)


class ResolveIn(BaseModel):
    status: str
    resolution: str = ""


class BanIn(BaseModel):
    hours: int = Field(ge=1, le=24 * 30)
    reason: str = Field(min_length=2, max_length=200)
    group_id: int | None = None


class UnbanIn(BaseModel):
    group_id: int | None = None


class GroupPatch(BaseModel):
    title: str | None = None
    is_active: bool | None = None
    publish_mode: str | None = None
    allow_anonymous: bool | None = None
    allow_named: bool | None = None
    allow_photo: bool | None = None
    allow_voice: bool | None = None
    allow_video: bool | None = None
    daily_limit: int | None = None
    hourly_limit: int | None = None
    reply_hourly_limit: int | None = None
    max_text_length: int | None = None
    review_batch: int | None = None


class ApproverIn(BaseModel):
    telegram_id: int


class AdminIn(BaseModel):
    telegram_id: int
    role: str
    group_ids: list[int]


class AdminPatch(BaseModel):
    role: str | None = None
    is_active: bool | None = None
    group_ids: list[int] | None = None


def rate_limit(key: str, limit: int, window: float) -> None:
    now = time.time()
    with _BUCKET_LOCK:
        hits = [item for item in _BUCKETS.get(key, []) if now - item < window]
        if len(hits) >= limit:
            raise APIError(429, "rate", "Çok fazla deneme. Biraz sonra tekrar dene.")
        hits.append(now)
        _BUCKETS[key] = hits


def create_app(settings: Settings, outbound: Outbound | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(settings.database_file)
        await db.connect()
        client = outbound or build_outbound(settings.bot_token)
        platform = Platform(db, client, settings)
        await platform.bootstrap()
        app.state.settings = settings
        app.state.platform = platform
        app.state.heartbeat = asyncio.create_task(_heartbeat())
        try:
            yield
        finally:
            app.state.heartbeat.cancel()
            closer = getattr(client, "close", None)
            if closer:
                await closer()
            await db.close()

    app = FastAPI(title="Anonim İtiraf", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response

    @app.exception_handler(APIError)
    async def api_error(_, exc: APIError):
        return JSONResponse({"ok": False, "code": exc.code, "message": exc.message}, status_code=exc.status)

    @app.exception_handler(ServiceError)
    async def service_error(_, exc: ServiceError):
        status = {
            "forbidden": 403,
            "not_found": 404,
            "setup_required": 423,
            "conflict": 409,
            "rate": 429,
        }.get(exc.code, 400)
        return JSONResponse({"ok": False, "code": exc.code, "message": exc.message}, status_code=status)

    @app.exception_handler(RequestValidationError)
    async def invalid_body(_, exc: RequestValidationError):
        return JSONResponse(
            {"ok": False, "code": "invalid", "message": "Gönderilen bilgiler eksik veya hatalı."},
            status_code=400,
        )

    @app.exception_handler(Exception)
    async def unexpected(_, exc: Exception):
        if isinstance(exc, (APIError, ServiceError, HTTPException, RequestValidationError)):
            raise exc
        log.exception("Beklenmeyen API hatası")
        return JSONResponse(
            {"ok": False, "code": "error", "message": "İşlem tamamlanamadı."},
            status_code=500,
        )

    def platform_of(request: Request) -> Platform:
        return request.app.state.platform

    async def current_actor(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> Actor:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise APIError(401, "auth", "Oturum gerekli.")
        token = authorization.split(" ", 1)[1].strip()
        try:
            telegram_id = read_session(token, request.app.state.settings.session_secret)
        except AuthError as exc:
            raise APIError(401, "auth", exc.message) from None
        await require_panel_access(request, telegram_id)
        return await platform_of(request).load_actor(telegram_id)

    async def require_panel_access(request: Request, telegram_id: int) -> None:
        if not request.app.state.settings.mini_app_owner_only:
            return
        owner = await platform_of(request).db.get_owner()
        if owner is None:
            raise APIError(423, "setup_required", "Bot sahibi tanımlanmadan panel açılmaz.")
        if telegram_id != owner:
            raise APIError(403, "owner_only", "Bu panel yalnızca bot sahibine açık.")

    async def profile(platform: Platform, actor: Actor) -> dict:
        user = await platform.db.get_user(actor.telegram_id)
        return {
            "ok": True,
            "user": {
                "telegram_id": actor.telegram_id,
                "first_name": None if user is None else user["first_name"],
                "username": None if user is None else user["username"],
            },
            "role": actor.role,
            "role_label": ROLE_LABELS.get(actor.role, actor.role),
            "permissions": actor.permission_list(),
            "group_ids": sorted(actor.group_ids),
            "all_groups": actor.all_groups,
            "owner_configured": await platform.db.get_owner() is not None,
            "setup_required": await platform.db.get_owner() is None,
            "linked_groups": await platform.my_groups(actor.telegram_id),
            "notifications_enabled": True if user is None else bool(user["notify_replies"]),
        }

    @app.get("/api/health")
    async def health(request: Request):
        ok = await platform_of(request).db.ping()
        return {"ok": ok, "service": "anonim-itiraf"}

    @app.post("/api/session")
    async def session(body: SessionIn, request: Request):
        rate_limit("session", 120, 600)
        settings_now: Settings = request.app.state.settings
        platform = platform_of(request)
        try:
            user = validate_init_data(
                body.init_data,
                settings_now.bot_token,
                max_age=settings_now.init_data_max_age,
            )
        except AuthError:
            raise APIError(401, "auth", "Telegram kimliği doğrulanamadı.") from None
        telegram_id = int(user["id"])
        await require_panel_access(request, telegram_id)
        await platform.db.upsert_user(
            telegram_id,
            user.get("username"),
            user.get("first_name"),
            user.get("last_name"),
        )
        try:
            token = issue_session(telegram_id, settings_now.session_secret, settings_now.session_ttl_seconds)
        except AuthError as exc:
            raise APIError(500, "error", exc.message) from None
        actor = await platform.load_actor(telegram_id)
        payload = await profile(platform, actor)
        payload["token"] = token
        return payload

    @app.post("/api/dev/session")
    async def dev_session(body: DevIn, request: Request):
        settings_now: Settings = request.app.state.settings
        host = request.headers.get("host", "")
        local = host.startswith("127.0.0.1") or host.startswith("localhost")
        if not settings_now.allow_local_preview or not local:
            raise APIError(404, "not_found", "Bulunamadı.")
        telegram_id = int(body.telegram_id or 10001)
        await require_panel_access(request, telegram_id)
        platform = platform_of(request)
        await platform.db.upsert_user(telegram_id, None, body.first_name, None)
        token = issue_session(telegram_id, settings_now.session_secret, settings_now.session_ttl_seconds)
        actor = await platform.load_actor(telegram_id)
        payload = await profile(platform, actor)
        payload["token"] = token
        payload["preview"] = True
        return payload

    @app.get("/api/me")
    async def me(request: Request, actor: Actor = Depends(current_actor)):
        return await profile(platform_of(request), actor)

    @app.get("/api/dashboard")
    async def dashboard(request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).dashboard(actor))}

    @app.get("/api/my/groups")
    async def my_groups(request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, "groups": await platform_of(request).my_groups(actor.telegram_id)}

    @app.get("/api/my/confessions")
    async def my_confessions(request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, "confessions": await platform_of(request).my_confessions(actor.telegram_id)}

    @app.get("/api/my/inbox")
    async def inbox(request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, "items": await platform_of(request).inbox(actor.telegram_id)}

    @app.post("/api/my/confessions")
    async def create_confession(body: ConfessionIn, request: Request, actor: Actor = Depends(current_actor)):
        user = await platform_of(request).db.get_user(actor.telegram_id)
        result = await platform_of(request).submit_confession(
            author_id=actor.telegram_id,
            group_id=body.group_id,
            body=body.body,
            identity_mode=body.identity_mode,
            display_name=body.display_name,
            username=None if user is None else user["username"],
            upload_id=body.upload_id,
            client_key=body.client_key,
        )
        return {"ok": True, **result}

    @app.post("/api/my/confessions/{confession_id}/reply")
    async def reply_confession(confession_id: int, body: ReplyIn, request: Request, actor: Actor = Depends(current_actor)):
        user = await platform_of(request).db.get_user(actor.telegram_id)
        result = await platform_of(request).submit_author_reply(
            author_id=actor.telegram_id,
            body=body.body,
            username=None if user is None else user["username"],
            confession_id=confession_id,
            client_key=body.client_key,
        )
        return {"ok": True, **result}

    @app.post("/api/my/confessions/{confession_id}/notifications")
    async def confession_notifications(
        confession_id: int,
        body: EnabledIn,
        request: Request,
        actor: Actor = Depends(current_actor),
    ):
        await platform_of(request).set_confession_notifications(actor.telegram_id, confession_id, body.enabled)
        return {"ok": True}

    @app.post("/api/my/notifications")
    async def my_notifications(body: EnabledIn, request: Request, actor: Actor = Depends(current_actor)):
        await platform_of(request).set_user_notifications(actor.telegram_id, body.enabled)
        return {"ok": True}

    @app.post("/api/reports")
    async def create_report(body: ReportIn, request: Request, actor: Actor = Depends(current_actor)):
        platform = platform_of(request)
        if body.kind == "appeal" or body.confession_id is None:
            result = await platform.create_appeal(actor.telegram_id, body.reason)
        else:
            result = await platform.create_report(actor.telegram_id, body.confession_id, body.reason)
        return {"ok": True, **result}

    @app.post("/api/uploads")
    async def upload(request: Request, actor: Actor = Depends(current_actor), file: UploadFile = File(...)):
        data = await file.read(12_000_001)
        result = await platform_of(request).save_upload(actor.telegram_id, data)
        return {"ok": True, **result}

    @app.get("/api/groups")
    async def groups(request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, "groups": await platform_of(request).list_groups(actor)}

    @app.patch("/api/groups/{group_id}")
    async def patch_group(group_id: int, body: GroupPatch, request: Request, actor: Actor = Depends(current_actor)):
        updated = await platform_of(request).update_group(actor, group_id, body.model_dump(exclude_unset=True))
        return {"ok": True, "group": updated}

    @app.post("/api/groups/{group_id}/archive")
    async def archive_group(group_id: int, request: Request, actor: Actor = Depends(current_actor)):
        await platform_of(request).archive_group(actor, group_id)
        return {"ok": True}

    @app.post("/api/groups/{group_id}/links")
    async def create_link(group_id: int, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).create_group_link(actor, group_id))}

    @app.post("/api/groups/{group_id}/links/revoke")
    async def revoke_links(group_id: int, request: Request, actor: Actor = Depends(current_actor)):
        await platform_of(request).revoke_links(actor, group_id)
        return {"ok": True}

    @app.get("/api/groups/{group_id}/approvers")
    async def approvers(group_id: int, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, "approvers": await platform_of(request).list_approvers(actor, group_id)}

    @app.post("/api/groups/{group_id}/approvers")
    async def add_approver(group_id: int, body: ApproverIn, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).add_approver(actor, group_id, body.telegram_id))}

    @app.delete("/api/groups/{group_id}/approvers/{telegram_id}")
    async def remove_approver(group_id: int, telegram_id: int, request: Request, actor: Actor = Depends(current_actor)):
        await platform_of(request).remove_approver(actor, group_id, telegram_id)
        return {"ok": True}

    @app.post("/api/confessions/notify-pending")
    async def notify_pending(request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).notify_pending_now(actor))}

    @app.get("/api/confessions")
    async def confessions(request: Request, actor: Actor = Depends(current_actor), status: str | None = None):
        return {"ok": True, "confessions": await platform_of(request).list_confessions(actor, status)}

    @app.get("/api/confessions/{confession_id}")
    async def confession_detail(confession_id: int, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).confession_detail(actor, confession_id))}

    @app.post("/api/confessions/{confession_id}/approve")
    async def approve(confession_id: int, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).approve_confession(actor, confession_id))}

    @app.post("/api/confessions/{confession_id}/reject")
    async def reject(confession_id: int, body: ReasonIn, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).reject_confession(actor, confession_id, body.reason))}

    @app.post("/api/confessions/{confession_id}/retry")
    async def retry(confession_id: int, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).retry_publish(actor, confession_id))}

    @app.delete("/api/confessions/{confession_id}")
    async def delete_confession(confession_id: int, request: Request, actor: Actor = Depends(current_actor)):
        return await platform_of(request).delete_confession(actor, confession_id)

    @app.get("/api/replies")
    async def replies(request: Request, actor: Actor = Depends(current_actor), status: str = "pending"):
        platform = platform_of(request)
        await platform.require(actor, "confessions.moderate")
        ids = platform._ids(actor)

        def work(conn):
            if ids is not None and not ids:
                return []
            params: list = [status]
            where = "r.status=?"
            if ids is not None:
                where += f" AND r.group_id IN ({','.join('?' for _ in ids)})"
                params.extend(ids)
            rows = conn.execute(
                f"""SELECT r.id, r.confession_id, r.group_id, r.body, r.status, r.created_at,
                           c.public_number, g.title AS group_title
                    FROM replies r
                    JOIN confessions c ON c.id=r.confession_id
                    JOIN groups g ON g.id=r.group_id
                    WHERE {where} AND r.kind='author_private'
                    ORDER BY r.id DESC LIMIT 50""",
                params,
            ).fetchall()
            return [dict(row) for row in rows]

        return {"ok": True, "replies": await platform.db.call(work)}

    @app.post("/api/replies/{reply_id}/approve")
    async def approve_reply(reply_id: int, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).approve_reply(actor, reply_id))}

    @app.post("/api/replies/{reply_id}/reject")
    async def reject_reply(reply_id: int, body: ReasonIn, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).reject_reply(actor, reply_id, body.reason))}

    @app.get("/api/users")
    async def users(request: Request, actor: Actor = Depends(current_actor), q: str | None = None):
        return {"ok": True, "users": await platform_of(request).list_users(actor, q)}

    @app.post("/api/users/{telegram_id}/ban")
    async def ban(telegram_id: int, body: BanIn, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).ban_user(actor, telegram_id, body.hours, body.reason, body.group_id))}

    @app.post("/api/users/{telegram_id}/unban")
    async def unban(telegram_id: int, body: UnbanIn, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).unban_user(actor, telegram_id, body.group_id))}

    @app.get("/api/reports")
    async def reports(request: Request, actor: Actor = Depends(current_actor), status: str | None = None):
        return {"ok": True, "reports": await platform_of(request).list_reports(actor, status)}

    @app.post("/api/reports/{report_id}/resolve")
    async def resolve(report_id: int, body: ResolveIn, request: Request, actor: Actor = Depends(current_actor)):
        return await platform_of(request).resolve_report(actor, report_id, body.status, body.resolution)

    @app.get("/api/stats")
    async def stats(request: Request, actor: Actor = Depends(current_actor), days: int = 7):
        return {"ok": True, **(await platform_of(request).stats(actor, days))}

    @app.get("/api/admins")
    async def admins(request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, "admins": await platform_of(request).list_admins(actor)}

    @app.post("/api/admins")
    async def add_admin(body: AdminIn, request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).add_admin(actor, body.telegram_id, body.role, body.group_ids))}

    @app.patch("/api/admins/{telegram_id}")
    async def patch_admin(telegram_id: int, body: AdminPatch, request: Request, actor: Actor = Depends(current_actor)):
        await platform_of(request).update_admin(actor, telegram_id, body.role, body.is_active, body.group_ids)
        return {"ok": True}

    @app.get("/api/system")
    async def system(request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).system_status(actor))}

    @app.post("/api/system/backup")
    async def backup(request: Request, actor: Actor = Depends(current_actor)):
        return {"ok": True, **(await platform_of(request).create_backup(actor))}

    @app.post("/api/system/restart")
    async def restart(request: Request, actor: Actor = Depends(current_actor)):
        platform = platform_of(request)
        await platform.require(actor, "system.write")
        await platform.db.audit(actor.telegram_id, "system.restart", "system", "api", {})
        ctl.request_restart()
        return {
            "ok": True,
            "message": "Yeniden başlatma istendi. Yalnızca bu projenin süreçleri kapanıp açılır.",
        }

    @app.get("/")
    async def root():
        return _static(settings, "")

    @app.get("/{asset_path:path}")
    async def assets(asset_path: str):
        if asset_path.startswith("api"):
            raise APIError(404, "not_found", "Bulunamadı.")
        response = _static(settings, asset_path)
        if response is None:
            raise APIError(404, "not_found", "Dosya bulunamadı.")
        return response

    return app


def _static(settings: Settings, rel: str):
    dist = (ROOT / "web" / "dist").resolve()
    index = dist / "index.html"
    if rel:
        candidate = (dist / rel).resolve()
        try:
            candidate.relative_to(dist)
        except ValueError:
            return None
        if candidate.is_file():
            return FileResponse(candidate)
        if Path(rel).suffix:
            return None
    if index.is_file():
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return JSONResponse(
        {
            "ok": False,
            "message": "Mini App arayüzü henüz derlenmedi. web klasöründe npm install ve npm run build çalıştır.",
        },
        status_code=503,
    )


async def _heartbeat() -> None:
    while True:
        try:
            write_heartbeat("api")
        except Exception:
            log.warning("API nabzı yazılamadı")
        await asyncio.sleep(15)


def main() -> None:
    settings = load_settings()
    setup_logging(settings.secrets, "api", settings.log_level)
    app = create_app(settings)
    uvicorn.run(app, host=settings.host, port=settings.port, access_log=False, log_level="warning")


if __name__ == "__main__":
    main()
