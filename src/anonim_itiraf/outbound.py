from __future__ import annotations

from pathlib import Path
from typing import Protocol

import httpx


class TelegramError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class TelegramAuthError(TelegramError):
    pass


class DeliveryError(TelegramError):
    pass


class MembershipError(TelegramError):
    pass


class AdminRequiredError(TelegramError):
    pass


class Outbound(Protocol):
    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_to: int | None = None,
        buttons: list[list[dict]] | None = None,
    ) -> int: ...

    async def send_media(
        self,
        chat_id: int,
        kind: str,
        *,
        caption: str,
        reply_to: int | None = None,
        file_id: str | None = None,
        path: Path | None = None,
        buttons: list[list[dict]] | None = None,
    ) -> int: ...

    async def delete_message(self, chat_id: int, message_id: int) -> None: ...

    async def edit_message(self, chat_id: int, message_id: int, text: str) -> None: ...

    async def pin_message(self, chat_id: int, message_id: int) -> None: ...

    async def get_chat_member(self, chat_id: int, user_id: int) -> str: ...

    async def get_chat_administrators(self, chat_id: int) -> list[dict]: ...

    async def export_chat_invite_link(self, chat_id: int) -> str | None: ...

    async def get_chat(self, chat_id: int) -> dict | None: ...

    async def get_me(self) -> dict: ...

    async def delete_webhook(self) -> None: ...

    async def set_my_commands(
        self, commands: list[tuple[str, str]], chat_id: int | None = None, scope: str | None = None
    ) -> None: ...

    async def set_menu_button(self, text: str, url: str, chat_id: int | None = None) -> None: ...

    async def reset_menu_button(self, chat_id: int | None = None) -> None: ...

    async def close(self) -> None: ...


def _markup(buttons: list[list[dict]] | None) -> dict | None:
    if not buttons:
        return None
    rows = []
    for row in buttons:
        built = []
        for button in row:
            if button.get("url"):
                built.append({"text": button["text"], "url": button["url"]})
            else:
                built.append({"text": button["text"], "callback_data": button["callback_data"]})
        rows.append(built)
    return {"inline_keyboard": rows}


class FakeOutbound:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.deleted: list[tuple[int, int]] = []
        self.fail_ids: set[int] = set()
        self.member_status: dict[tuple[int, int], str] = {}
        self.commands: list[tuple[str, str]] = []
        self.menu_url: str | None = None
        self.webhook_deleted = False
        self._next_id = 100
        self.chat_administrators: dict[int, list[dict]] = {}
        self.invite_links: dict[int, str] = {}
        self.chats: dict[int, dict] = {}

    async def send_message(self, chat_id, text, *, reply_to=None, buttons=None) -> int:
        if chat_id in self.fail_ids:
            raise DeliveryError("Kullanıcıya ulaşılamadı.")
        self._next_id += 1
        self.messages.append(
            {
                "chat_id": chat_id,
                "text": text,
                "reply_to": reply_to,
                "buttons": buttons,
                "kind": "text",
                "message_id": self._next_id,
            }
        )
        return self._next_id

    async def send_media(self, chat_id, kind, *, caption, reply_to=None, file_id=None, path=None, buttons=None) -> int:
        if chat_id in self.fail_ids:
            raise DeliveryError("Kullanıcıya ulaşılamadı.")
        self._next_id += 1
        self.messages.append(
            {
                "chat_id": chat_id,
                "text": caption,
                "reply_to": reply_to,
                "buttons": buttons,
                "kind": kind,
                "file_id": file_id,
                "path": str(path) if path else None,
                "message_id": self._next_id,
            }
        )
        return self._next_id

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        if chat_id in self.fail_ids:
            raise DeliveryError("Mesaj silinemedi.")
        self.deleted.append((chat_id, message_id))

    async def edit_message(self, chat_id: int, message_id: int, text: str) -> None:
        self.edits = [*getattr(self, "edits", []), (chat_id, message_id, text)]

    async def pin_message(self, chat_id: int, message_id: int) -> None:
        if chat_id in self.fail_ids or chat_id in getattr(self, "no_pin_ids", set()):
            raise DeliveryError("Bad Request: not enough rights to manage pinned messages in the chat")
        self.pins = [*getattr(self, "pins", []), (chat_id, message_id)]

    async def get_chat_member(self, chat_id: int, user_id: int) -> str:
        status = self.member_status.get((chat_id, user_id), "left")
        if status == "admin_required":
            raise AdminRequiredError("Bad Request: CHAT_ADMIN_REQUIRED")
        return status

    async def get_chat_administrators(self, chat_id: int) -> list[dict]:
        return list(self.chat_administrators.get(chat_id, []))

    async def export_chat_invite_link(self, chat_id: int) -> str | None:
        return self.invite_links.get(chat_id)

    async def get_chat(self, chat_id: int) -> dict | None:
        return self.chats.get(chat_id)

    async def get_me(self) -> dict:
        return {"id": 4242, "username": "anonim_itiraf_bot", "first_name": "Anonim İtiraf"}

    async def delete_webhook(self) -> None:
        self.webhook_deleted = True

    async def set_my_commands(self, commands, chat_id=None, scope=None) -> None:
        if scope is not None:
            self.scope_commands = {**getattr(self, "scope_commands", {}), scope: list(commands)}
        elif chat_id is None:
            self.commands = list(commands)
        else:
            self.chat_commands = {**getattr(self, "chat_commands", {}), chat_id: list(commands)}

    async def set_menu_button(self, text: str, url: str, chat_id=None) -> None:
        self.menu_buttons = {**getattr(self, "menu_buttons", {}), chat_id: url}

    async def reset_menu_button(self, chat_id=None) -> None:
        buttons = dict(getattr(self, "menu_buttons", {}))
        buttons.pop(chat_id, None)
        self.menu_buttons = buttons

    async def close(self) -> None:
        return None


class HttpxOutbound:
    def __init__(self, token: str) -> None:
        self._client = httpx.AsyncClient(timeout=30)
        self._base = f"https://api.telegram.org/bot{token}"

    async def close(self) -> None:
        await self._client.aclose()

    async def _post(self, method: str, payload: dict | None = None, files=None, data=None):
        try:
            if files is not None:
                response = await self._client.post(f"{self._base}/{method}", data=data, files=files)
            else:
                response = await self._client.post(f"{self._base}/{method}", json=payload or {})
        except httpx.HTTPError:
            raise TelegramError("Telegram ağına ulaşılamadı.") from None
        try:
            body = response.json()
        except Exception:
            raise TelegramError("Telegram yanıtı okunamadı.") from None
        if response.status_code == 401 or body.get("error_code") == 401:
            raise TelegramAuthError("Telegram tokenını reddetti.")
        if not body.get("ok"):
            description = str(body.get("description") or "Telegram işlemi başarısız")
            lowered = description.lower()
            if "user not found" in lowered or "user_not_participant" in lowered or "participant_id_invalid" in lowered:
                raise MembershipError(description)
            if "chat_admin_required" in lowered:
                raise AdminRequiredError(description)
            delivery_markers = (
                "blocked",
                "initiate conversation",
                "bot was blocked",
                "user is deactivated",
                "chat not found",
                "not enough rights",
                "need administrator",
                "chat_write_forbidden",
                "have no rights",
            )
            if response.status_code == 403 or any(marker in lowered for marker in delivery_markers):
                raise DeliveryError(description)
            raise TelegramError(description)
        return body.get("result")

    def _base_payload(self, chat_id: int, reply_to: int | None, buttons) -> dict:
        payload = {
            "chat_id": chat_id,
            "link_preview_options": {"is_disabled": True},
        }
        if reply_to:
            payload["reply_to_message_id"] = reply_to
            payload["allow_sending_without_reply"] = True
        markup = _markup(buttons)
        if markup:
            payload["reply_markup"] = markup
        return payload

    async def send_message(self, chat_id, text, *, reply_to=None, buttons=None) -> int:
        payload = self._base_payload(chat_id, reply_to, buttons)
        payload["text"] = text
        payload["parse_mode"] = "HTML"
        result = await self._post("sendMessage", payload)
        return int(result["message_id"])

    async def send_media(self, chat_id, kind, *, caption, reply_to=None, file_id=None, path=None, buttons=None) -> int:
        method = {"photo": "sendPhoto", "voice": "sendVoice", "video": "sendVideo"}[kind]
        field = {"photo": "photo", "voice": "voice", "video": "video"}[kind]
        payload = self._base_payload(chat_id, reply_to, buttons)
        payload["caption"] = caption
        payload["parse_mode"] = "HTML"
        if file_id:
            payload[field] = file_id
            result = await self._post(method, payload)
            return int(result["message_id"])
        if path is None:
            raise TelegramError("Medya dosyası yok.")
        file_handle = path.open("rb")
        try:
            data = {key: str(value) if not isinstance(value, (dict, list)) else __import__("json").dumps(value) for key, value in payload.items()}
            result = await self._post(method, files={field: file_handle}, data=data)
        finally:
            file_handle.close()
        return int(result["message_id"])

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        await self._post("deleteMessage", {"chat_id": chat_id, "message_id": message_id})

    async def edit_message(self, chat_id: int, message_id: int, text: str) -> None:
        try:
            await self._post(
                "editMessageText",
                {
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "link_preview_options": {"is_disabled": True},
                },
            )
        except TelegramError as exc:
            if "no text in the message" not in exc.message.lower():
                raise
            await self._post(
                "editMessageCaption",
                {"chat_id": chat_id, "message_id": message_id, "caption": text[:1024], "parse_mode": "HTML"},
            )

    async def pin_message(self, chat_id: int, message_id: int) -> None:
        await self._post(
            "pinChatMessage",
            {"chat_id": chat_id, "message_id": message_id, "disable_notification": True},
        )

    async def get_chat_member(self, chat_id: int, user_id: int) -> str:
        try:
            result = await self._post("getChatMember", {"chat_id": chat_id, "user_id": user_id})
        except MembershipError:
            return "left"
        return str(result.get("status") or "left")

    async def get_chat_administrators(self, chat_id: int) -> list[dict]:
        try:
            result = await self._post("getChatAdministrators", {"chat_id": chat_id})
            return result if isinstance(result, list) else []
        except Exception:
            return []

    async def export_chat_invite_link(self, chat_id: int) -> str | None:
        try:
            result = await self._post("exportChatInviteLink", {"chat_id": chat_id})
            if isinstance(result, str):
                return result
            if isinstance(result, dict) and "invite_link" in result:
                return result["invite_link"]
            return None
        except Exception:
            return None

    async def get_chat(self, chat_id: int) -> dict | None:
        try:
            result = await self._post("getChat", {"chat_id": chat_id})
            return result if isinstance(result, dict) else None
        except Exception:
            return None

    async def get_me(self) -> dict:
        result = await self._post("getMe")
        return {"id": int(result["id"]), "username": result.get("username") or "", "first_name": result.get("first_name") or ""}

    async def delete_webhook(self) -> None:
        await self._post("deleteWebhook", {"drop_pending_updates": False})

    async def set_my_commands(self, commands, chat_id=None, scope=None) -> None:
        payload: dict = {"commands": [{"command": name, "description": description} for name, description in commands]}
        if scope is not None:
            payload["scope"] = {"type": scope}
        elif chat_id is not None:
            payload["scope"] = {"type": "chat", "chat_id": int(chat_id)}
        await self._post("setMyCommands", payload)

    async def set_menu_button(self, text: str, url: str, chat_id=None) -> None:
        payload: dict = {"menu_button": {"type": "web_app", "text": text, "web_app": {"url": url}}}
        if chat_id is not None:
            payload["chat_id"] = int(chat_id)
        await self._post("setChatMenuButton", payload)

    async def reset_menu_button(self, chat_id=None) -> None:
        payload: dict = {"menu_button": {"type": "commands"}}
        if chat_id is not None:
            payload["chat_id"] = int(chat_id)
        await self._post("setChatMenuButton", payload)


class DisabledOutbound(FakeOutbound):
    async def send_message(self, chat_id, text, *, reply_to=None, buttons=None) -> int:
        raise TelegramError("BOT_TOKEN tanımlı değil.")

    async def send_media(self, chat_id, kind, *, caption, reply_to=None, file_id=None, path=None, buttons=None) -> int:
        raise TelegramError("BOT_TOKEN tanımlı değil.")

    async def get_me(self) -> dict:
        raise TelegramAuthError("BOT_TOKEN tanımlı değil.")


def build_outbound(token: str) -> Outbound:
    if not token:
        return DisabledOutbound()
    return HttpxOutbound(token)
