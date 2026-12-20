"""Meta WhatsApp Cloud API adapter & payload parsers (TRD §6, api.md §5.1)."""
import asyncio
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, Field

GRAPH_BASE = "https://graph.facebook.com/v21.0"
IST = ZoneInfo("Asia/Kolkata")

# M6 Step 1: interactive list row id for a bookable slot.
# Format: slot_YYYYMMDD_HHMM_staffId (IST wall time). The id is only a
# pointer — the server re-validates the slot against the DB on tap, so a
# stale or forged id can never book anything by itself.
_SLOT_ROW_RE = re.compile(r"^slot_(\d{8})_(\d{4})_(\d+)$")


def build_slot_row_id(slot_dt: datetime, staff_id: int) -> str:
    """List row id for a slot (Meta limit: 200 chars)."""
    ist = slot_dt.astimezone(IST)
    return f"slot_{ist.strftime('%Y%m%d')}_{ist.strftime('%H%M')}_{int(staff_id)}"


def parse_slot_row_id(row_id: str | None) -> tuple[date, time, int] | None:
    """Parse a slot row id back to (IST date, IST time, staff_id); None if malformed."""
    if not row_id:
        return None
    m = _SLOT_ROW_RE.match(row_id.strip())
    if not m:
        return None
    try:
        d = datetime.strptime(m.group(1), "%Y%m%d").date()
        t = datetime.strptime(m.group(2), "%H%M").time()
    except ValueError:
        return None
    return d, t, int(m.group(3))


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
    # M6 Step 1: interactive reply identity. reply_kind is "button" or
    # "list"; reply_id is the tapped button/row id (slot rows use
    # build_slot_row_id). body stays the human title for history/LLM.
    reply_id: str | None = None
    reply_kind: str | None = None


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
                reply_id: str | None = None
                reply_kind: str | None = None

                if msg_type == "text":
                    body = str(msg.get("text", {}).get("body", ""))
                elif msg_type == "interactive":
                    inter = msg.get("interactive", {})
                    if "button_reply" in inter:
                        reply_kind = "button"
                        reply_id = str(inter["button_reply"].get("id") or "") or None
                        body = str(
                            inter["button_reply"].get("title")
                            or inter["button_reply"].get("id")
                            or ""
                        )
                    elif "list_reply" in inter:
                        reply_kind = "list"
                        reply_id = str(inter["list_reply"].get("id") or "") or None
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
                        reply_id=reply_id,
                        reply_kind=reply_kind,
                    )
                )

    return inbound, statuses


class WhatsAppSender(Protocol):
    async def send_text(self, to_wa_id: str, text: str) -> dict[str, Any]: ...
    async def send_interactive_buttons(
        self, to_wa_id: str, body_text: str, buttons: list[tuple[str, str]]
    ) -> dict[str, Any]: ...
    async def send_list_message(
        self,
        to_wa_id: str,
        body_text: str,
        button_text: str,
        sections: list[dict[str, Any]],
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

    async def send_list_message(
        self,
        to_wa_id: str,
        body_text: str,
        button_text: str,
        sections: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Interactive list message (M6 Step 1, Meta list format).

        sections: [{"title": str, "rows": [{"id", "title", "description"}]}]
        Meta limits enforced here: button <=20, section/row title <=24,
        description <=72, row id <=200, max 10 rows total. Never raises:
        returns {"ok": False, "error": ...} so the caller can fall back
        to buttons/text when the list send fails.
        """
        clean_sections: list[dict[str, Any]] = []
        rows_total = 0
        for sec in sections[:10]:
            rows: list[dict[str, Any]] = []
            for row in sec.get("rows", []):
                if rows_total >= 10:
                    break
                rid = str(row.get("id", ""))[:200]
                title = str(row.get("title", ""))[:24]
                if not rid or not title:
                    continue
                item: dict[str, Any] = {"id": rid, "title": title}
                desc = str(row.get("description", ""))[:72]
                if desc:
                    item["description"] = desc
                rows.append(item)
                rows_total += 1
            if rows:
                entry: dict[str, Any] = {"rows": rows}
                stitle = str(sec.get("title", ""))[:24]
                if stitle:
                    entry["title"] = stitle
                clean_sections.append(entry)
        if not clean_sections:
            return {"ok": False, "error": "no_rows"}
        payload = {
            "messaging_product": "whatsapp",
            "to": to_wa_id,
            "type": "interactive",
            "interactive": {
                "type": "list",
                "body": {"text": body_text[:1024]},
                "action": {
                    "button": button_text[:20],
                    "sections": clean_sections,
                },
            },
        }
        try:
            result = await self._post(payload)
        except Exception as exc:
            print(f"send fail list {type(exc).__name__}", flush=True)
            return {"ok": False, "error": type(exc).__name__}
        return {"ok": True, **result}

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
