"""Meta WhatsApp Cloud API adapter & payload parsers (TRD §6, api.md §5.1)."""
import asyncio
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

GRAPH_BASE = "https://graph.facebook.com/v21.0"


@dataclass(frozen=True)
class InboundMessage:
    phone_number_id: str
    wa_id: str
    wa_message_id: str
    msg_type: str
    body: str | None = None
    media_id: str | None = None
    profile_name: str | None = None
    media_mime: str | None = None
    media_voice: bool = False


@dataclass(frozen=True)
class StatusUpdate:
    wa_message_id: str
    status: str


class WebhookPayload(BaseModel):
    object: str = "whatsapp_business_account"
    entry: list[dict[str, Any]] = Field(default_factory=list)


def parse_webhook_events(
    payload: WebhookPayload,
) -> tuple[list[InboundMessage], list[StatusUpdate]]:
    """Extract inbound messages (text, interactive, audio, etc.) and status updates."""
    inbound: list[InboundMessage] = []
    statuses: list[StatusUpdate] = []

    for entry in payload.entry:
        for change in entry.get("changes", []):
            value = change.get("value", {})
            metadata = value.get("metadata", {})
            phone_number_id = str(metadata.get("phone_number_id", ""))

            contacts = {
                c.get("wa_id"): c.get("profile", {}).get("name")
                for c in value.get("contacts", [])
                if c.get("wa_id")
            }

            for st in value.get("statuses", []):
                mid = st.get("id")
                st_val = st.get("status")
                if mid and st_val in ("sent", "delivered", "read", "failed", "played"):
                    statuses.append(StatusUpdate(wa_message_id=mid, status=st_val))

            for msg in value.get("messages", []):
                wa_id = str(msg.get("from", ""))
                wa_msg_id = str(msg.get("id", ""))
                msg_type = str(msg.get("type", "text"))
                if not wa_id or not wa_msg_id:
                    continue

                body: str | None = None
                media_id: str | None = None
                media_mime: str | None = None
                media_voice = False

                if msg_type == "text":
                    body = str(msg.get("text", {}).get("body", ""))
                elif msg_type == "interactive":
                    inter = msg.get("interactive", {})
                    if "button_reply" in inter:
                        body = str(
                            inter["button_reply"].get("title")
                            or inter["button_reply"].get("id")
                            or ""
                        )
                    elif "list_reply" in inter:
                        body = str(
                            inter["list_reply"].get("title")
                            or inter["list_reply"].get("id")
                            or ""
                        )
                elif msg_type == "audio":
                    audio = msg.get("audio", {})
                    media_id = str(audio.get("id", "")) or None
                    media_mime = str(audio.get("mime_type", "")) or None
                    media_voice = bool(audio.get("voice", False))
                elif msg_type in ("image", "video", "document", "sticker"):
                    media = msg.get(msg_type, {})
                    media_id = str(media.get("id", "")) or None
                    media_mime = str(media.get("mime_type", "")) or None
                    caption = media.get("caption")
                    if caption:
                        body = str(caption)

                inbound.append(
                    InboundMessage(
                        phone_number_id=phone_number_id,
                        wa_id=wa_id,
                        wa_message_id=wa_msg_id,
                        msg_type=msg_type,
                        body=body,
                        media_id=media_id,
                        profile_name=contacts.get(wa_id),
                        media_mime=media_mime,
                        media_voice=media_voice,
                    )
                )

    return inbound, statuses


class WhatsAppSender(Protocol):
    async def send_text(self, to_wa_id: str, text: str) -> dict[str, Any]: ...
    async def send_interactive_buttons(
        self, to_wa_id: str, body_text: str, buttons: list[tuple[str, str]]
    ) -> dict[str, Any]: ...
    async def send_audio(self, to_wa_id: str, audio_bytes: bytes) -> dict[str, Any]: ...
    async def send_voice(self, to_wa_id: str, ogg_bytes: bytes) -> dict[str, Any]: ...
    async def upload_media(
        self, media_bytes: bytes, *, mime: str = "audio/ogg", filename: str = "reply.ogg"
    ) -> str: ...
    async def download_media(self, media_id: str) -> bytes: ...


class MetaWhatsAppClient:
    """Meta Cloud API sender (httpx async)."""

    def __init__(
        self,
        phone_number_id: str,
        access_token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.phone_number_id = phone_number_id
        self.access_token = access_token
        self._transport = transport

    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout, transport=self._transport)

    async def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.phone_number_id or not self.access_token:
            return {"dry_run": True, "payload": payload}
        url = f"{GRAPH_BASE}/{self.phone_number_id}/messages"
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }
        async with self._client(15.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code >= 400:
                print(f"send fail {resp.status_code} {resp.text[:300]}", flush=True)
                resp.raise_for_status()
            print(f"send ok {resp.status_code}", flush=True)
            return resp.json()

    async def send_text(self, to_wa_id: str, text: str) -> dict[str, Any]:
        return await self._post(
            {
                "messaging_product": "whatsapp",
                "to": to_wa_id,
                "type": "text",
                "text": {"body": text},
            }
        )

    async def send_interactive_buttons(
        self, to_wa_id: str, body_text: str, buttons: list[tuple[str, str]]
    ) -> dict[str, Any]:
        btn_items = [
            {"type": "reply", "reply": {"id": bid[:256], "title": title[:20]}}
            for bid, title in buttons[:3]
        ]
        return await self._post(
            {
                "messaging_product": "whatsapp",
                "to": to_wa_id,
                "type": "interactive",
                "interactive": {
                    "type": "button",
                    "body": {"text": body_text[:1024]},
                    "action": {"buttons": btn_items},
                },
            }
        )

    async def upload_media(
        self, media_bytes: bytes, *, mime: str = "audio/ogg", filename: str = "reply.ogg"
    ) -> str:
        """Upload media and return its id (valid 30 days). One retry."""
        if not self.phone_number_id or not self.access_token:
            return "dry-run-media-id"
        upload_url = f"{GRAPH_BASE}/{self.phone_number_id}/media"
        headers = {"Authorization": f"Bearer {self.access_token}"}
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                async with self._client(20.0) as client:
                    up = await client.post(
                        upload_url,
                        headers=headers,
                        data={"messaging_product": "whatsapp", "type": mime},
                        files={"file": (filename, media_bytes, mime)},
                    )
                    up.raise_for_status()
                    return str(up.json()["id"])
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    await asyncio.sleep(0.5)
                    continue
                raise
        raise last_exc or RuntimeError("media upload failed")

    async def send_audio(
        self, to_wa_id: str, audio_bytes: bytes, *, mime: str = "audio/ogg"
    ) -> dict[str, Any]:
        """Basic audio message (no voice-note play UI)."""
        if not self.phone_number_id or not self.access_token:
            return {"dry_run": True, "type": "audio", "bytes": len(audio_bytes)}
        ext = "mp3" if mime == "audio/mpeg" else "ogg"
        media_id = await self.upload_media(audio_bytes, mime=mime, filename=f"reply.{ext}")
        return await self._post(
            {
                "messaging_product": "whatsapp",
                "to": to_wa_id,
                "type": "audio",
                "audio": {"id": media_id},
            }
        )

    async def send_voice(self, to_wa_id: str, ogg_bytes: bytes) -> dict[str, Any]:
        """Voice-note message: OGG/Opus/mono + audio.voice=true (brief §3.4)."""
        if not self.phone_number_id or not self.access_token:
            return {"dry_run": True, "type": "audio", "voice": True, "bytes": len(ogg_bytes)}
        media_id = await self.upload_media(ogg_bytes, mime="audio/ogg", filename="reply.ogg")
        return await self._post(
            {
                "messaging_product": "whatsapp",
                "to": to_wa_id,
                "type": "audio",
                "audio": {"id": media_id, "voice": True},
            }
        )

    async def download_media(self, media_id: str) -> bytes:
        if not self.access_token or not media_id:
            return b""
        headers = {"Authorization": f"Bearer {self.access_token}"}
        async with self._client(20.0) as client:
            meta = await client.get(
                f"{GRAPH_BASE}/{media_id}",
                headers=headers,
            )
            meta.raise_for_status()
            media_url = meta.json()["url"]
            dl = await client.get(media_url, headers=headers)
            dl.raise_for_status()
            return dl.content
