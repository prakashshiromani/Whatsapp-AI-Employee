"""Meta WhatsApp Cloud API adapter & payload parsers (TRD §6, api.md §5.1)."""
import asyncio
import json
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
_SERVICE_ROW_RE = re.compile(r"^service_(\d+)$")
# Scenario pack G11 (2026-12-20): list pagination row ids. Meta list cap
# 10 rows hai; 10 se zyada slots/services hon to page par 9 item rows +
# ek "Aur ..." row jata hai, uska tap agla page kholta hai. Page id
# slot_ prefix se shuru hota hai lekin parse_slot_row_id use kabhi slot
# nahi samjhega (pattern alag hai) — worker page tap pehle pakadta hai.
_SLOT_PAGE_RE = re.compile(r"^slot_page_(\d+)$")
_SERVICE_PAGE_RE = re.compile(r"^service_page_(\d+)$")

LIST_PAGE_SIZE = 9  # 9 item rows + 1 pagination row = Meta cap 10


def build_slot_page_row_id(page: int) -> str:
    """Pagination row id for the next slot-list page."""
    return f"slot_page_{int(page)}"


def build_service_page_row_id(page: int) -> str:
    """Pagination row id for the next service-list page."""
    return f"service_page_{int(page)}"


def parse_slot_page_row_id(row_id: str | None) -> int | None:
    """Parse a slot pagination row id; None if not a page row."""
    if not row_id:
        return None
    m = _SLOT_PAGE_RE.match(row_id.strip())
    return int(m.group(1)) if m else None


def parse_service_page_row_id(row_id: str | None) -> int | None:
    """Parse a service pagination row id; None if not a page row."""
    if not row_id:
        return None
    m = _SERVICE_PAGE_RE.match(row_id.strip())
    return int(m.group(1)) if m else None


# Area A contract (2026-12-20): booking disambiguation list rows
# (booking_<appointment_id>) aur staff-choice rows (staff_<staff_id>).
# Ids sirf pointer hain — server har tap ko DB/checkpoint se dobara
# verify karta hai.
_BOOKING_ROW_RE = re.compile(r"^booking_(\d+)$")
_STAFF_ROW_RE = re.compile(r"^staff_(\d+)$")
_BOOKING_PAGE_RE = re.compile(r"^booking_page_(\d+)$")
_STAFF_PAGE_RE = re.compile(r"^staff_page_(\d+)$")


def build_booking_row_id(appointment_id: int) -> str:
    """List row id for a booking-choice option."""
    return f"booking_{int(appointment_id)}"


def parse_booking_row_id(row_id: str | None) -> int | None:
    """Parse a booking row id back to appointment_id; None if malformed."""
    if not row_id:
        return None
    m = _BOOKING_ROW_RE.match(row_id.strip())
    return int(m.group(1)) if m else None


def build_staff_row_id(staff_id: int) -> str:
    """List/button id for a staff-choice option."""
    return f"staff_{int(staff_id)}"


def parse_staff_row_id(row_id: str | None) -> int | None:
    """Parse a staff row id back to staff_id; None if malformed."""
    if not row_id:
        return None
    m = _STAFF_ROW_RE.match(row_id.strip())
    return int(m.group(1)) if m else None


def parse_booking_page_row_id(row_id: str | None) -> int | None:
    if not row_id:
        return None
    m = _BOOKING_PAGE_RE.match(row_id.strip())
    return int(m.group(1)) if m else None


def parse_staff_page_row_id(row_id: str | None) -> int | None:
    if not row_id:
        return None
    m = _STAFF_PAGE_RE.match(row_id.strip())
    return int(m.group(1)) if m else None


def truncate_list_title(text: str, limit: int = 24) -> str:
    """Meta list title limit (24) ke andar safe truncation.

    Lamba naam beech me katne ki jagah "…" ke saath kata jata hai taaki
    customer ko pata chale naam aur lamba hai; row id alag se stable
    rehta hai, isliye tap ka mapping kabhi nahi tootta.
    """
    s = str(text or "")
    if len(s) <= limit:
        return s
    return s[: max(0, limit - 1)].rstrip() + "…"


def build_slot_row_id(slot_dt: datetime, staff_id: int) -> str:
    """List row id for a slot (Meta limit: 200 chars)."""
    ist = slot_dt.astimezone(IST)
    return f"slot_{ist.strftime('%Y%m%d')}_{ist.strftime('%H%M')}_{int(staff_id)}"


def build_service_row_id(service_id: int) -> str:
    """List row id for a service (service picker)."""
    return f"service_{int(service_id)}"


def parse_service_row_id(row_id: str | None) -> int | None:
    """Parse a service row id back to service_id; None if malformed."""
    if not row_id:
        return None
    m = _SERVICE_ROW_RE.match(row_id.strip())
    if not m:
        return None
    return int(m.group(1))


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
    # M6 Step 1: interactive reply identity. reply_kind is "button",
    # "list" or "flow" (Flows nfm_reply: reply_id = signed flow_token,
    # body = "flow_selected:service_3,service_5"). reply_id is the
    # tapped button/row id (slot rows use build_slot_row_id). body
    # stays the human title for history/LLM (flow par ids wala sach).
    reply_id: str | None = None
    reply_kind: str | None = None
    # Scenario pack G3: Meta ka bheja hua message timestamp (epoch
    # seconds). Webhook arrival order hamesha send order nahi hota;
    # parser ek payload ke andar messages ko isi se sort karta hai.
    wa_timestamp: int | None = None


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
                    # "played" (voice note suna gaya) DB ke
                    # ck_messages_status CHECK me nahi hai — seedha
                    # UPDATE par jaata to poori webhook transaction
                    # CHECK violation se gir jaati (us payload ke
                    # inbound messages bhi rollback). Voice suna gaya
                    # matlab padha gaya — "read" par map karo.
                    if st_val == "played":
                        st_val = "read"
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
                    elif inter.get("type") == "nfm_reply" or "nfm_reply" in inter:
                        # Flows multi-select (27 Dec): webhook me
                        # flow_id NAHI aata — response_json (JSON
                        # string) me flow_token + selected_services
                        # aate hain. Token hi pehchan hai, worker
                        # use verify + whitelist karke hi aage
                        # badhta hai. Malformed par crash nahi:
                        # reply_id "flow_invalid" aur khaali ids —
                        # worker safe jawab dega, booking nahi.
                        reply_kind = "flow"
                        _token, _ids = parse_flow_response(
                            (inter.get("nfm_reply") or {}).get("response_json")
                        )
                        reply_id = _token or "flow_invalid"
                        body = "flow_selected:" + ",".join(_ids)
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
                elif msg_type == "location":
                    # Scenario pack G9: location pin ka naam/pata body me
                    # rakho taaki worker use note kar sake (delivery
                    # location). Coordinates bhi saath — worker inhe
                    # customer preferences me note karta hai.
                    loc = msg.get("location", {})
                    parts = [
                        str(loc.get("name") or "").strip(),
                        str(loc.get("address") or "").strip(),
                    ]
                    label = ", ".join(p for p in parts if p)
                    lat, lng = loc.get("latitude"), loc.get("longitude")
                    if lat is not None and lng is not None:
                        label = f"{label} ({lat},{lng})".strip()
                    body = f"Location: {label}" if label else "Location"

                try:
                    wa_ts = int(msg.get("timestamp")) if msg.get("timestamp") else None
                except (TypeError, ValueError):
                    wa_ts = None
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
                        wa_timestamp=wa_ts,
                    )
                )

    # G3: ek payload ke andar messages send-order me rakho (Meta
    # timestamp). Timestamp na ho to asal kram hi rehta hai (stable
    # sort). Alag-alag payloads ka kram worker ka per-customer lock +
    # burst coalescing sambhalta hai.
    inbound.sort(key=lambda m: (m.wa_id, m.wa_timestamp is None, m.wa_timestamp or 0))
    return inbound, statuses


def parse_flow_response(response_json: Any) -> tuple[str | None, list[str]]:
    """nfm_reply.response_json se (flow_token, selected ids) nikalo.

    response_json JSON string hota hai; kabhi dict bhi aa sakta
    hai. Galat shape par (None, []) — caller crash nahi karta.
    Ids yahan sirf saaf hoti hain, bharosa worker ke whitelist
    par hai (live DB), yahan nahi.
    """
    data: Any = response_json
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (TypeError, ValueError):
            return None, []
    if not isinstance(data, dict):
        return None, []
    token = str(data.get("flow_token") or "").strip() or None
    raw_ids = data.get("selected_services")
    ids: list[str] = []
    if isinstance(raw_ids, (list, tuple)):
        for value in raw_ids:
            text = str(value or "").strip()
            if text and text not in ids:
                ids.append(text)
    return token, ids


def extract_wa_message_id(response: Any) -> str | None:
    """Meta send response se outbound wamid nikalo (WS-E).

    Meta /messages ka success jawab:
    {"messaging_product": "whatsapp", "contacts": [...],
     "messages": [{"id": "wamid...."}]}
    send_list_message isi ko {"ok": True, **result} me lapet-ta
    hai — "messages" waisa hi rehta hai. Dry-run jawab, fake
    sender ({"ok": True}) ya galat shape par None milta hai:
    caller crash nahi karta, Message row wa_message_id=NULL ke
    saath banti hai (purana behaviour). Webhook ka status UPDATE
    (WHERE wa_message_id = :mid) isi asal id par match karta
    hai, isliye banaya hua id kabhi nahi likhna.
    """
    if not isinstance(response, dict):
        return None
    messages = response.get("messages")
    if not isinstance(messages, list) or not messages:
        return None
    first = messages[0]
    if not isinstance(first, dict):
        return None
    mid = first.get("id")
    if isinstance(mid, str) and mid.strip():
        return mid.strip()
    return None


class WhatsAppSender(Protocol):
    async def send_text(self, to_wa_id: str, text: str) -> dict[str, Any]: ...
    async def send_template(
        self, to_wa_id: str, template_name: str, language: str,
        params: list[str],
    ) -> dict[str, Any]: ...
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
    async def send_flow_message(
        self,
        to_wa_id: str,
        body_text: str,
        *,
        flow_id: str,
        flow_cta: str,
        flow_token: str,
        services_data: list[dict[str, Any]],
        mode: str = "draft",
        screen: str = "SERVICES",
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

    async def send_template(
        self,
        to_wa_id: str,
        template_name: str,
        language: str,
        params: list[str],
    ) -> dict[str, Any]:
        """Approved template message (24h window band ho tab).

        Template naam caller env se deta hai — customer/dashboard
        input kabhi template naam nahi banta (injection rok).
        Params pehle se saaf hote hain (delivery_core
        sanitize_template_param); yahan sirf shape banta hai.
        """
        name = (template_name or "").strip()
        if not name:
            return {"ok": False, "error": "template_name_khaali"}
        components = []
        if params:
            components.append(
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": str(x)[:1024]}
                        for x in params
                    ],
                }
            )
        return await self._post(
            {
                "messaging_product": "whatsapp",
                "to": to_wa_id,
                "type": "template",
                "template": {
                    "name": name,
                    "language": {"code": (language or "hi").strip() or "hi"},
                    "components": components,
                },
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
                title = truncate_list_title(str(row.get("title", "")), 24)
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
                stitle = truncate_list_title(str(sec.get("title", "")), 24)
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

    async def send_flow_message(
        self,
        to_wa_id: str,
        body_text: str,
        *,
        flow_id: str,
        flow_cta: str,
        flow_token: str,
        services_data: list[dict[str, Any]],
        mode: str = "draft",
        screen: str = "SERVICES",
    ) -> dict[str, Any]:
        """Static Flow message (multi-service CheckboxGroup).

        flow_action=navigate + flow_action_payload.data se is
        send ki live services Flow screen me jati hain — endpoint
        ki zaroorat nahi. mode draft = bina publish test,
        published = live customers ke liye (publish gate alag).
        Never raises: {"ok": False} par caller purani list par
        gir jata hai, customer dead-end par nahi rukta.
        """
        fid = str(flow_id or "").strip()
        token = str(flow_token or "").strip()
        services = [
            {
                "id": str(s.get("id") or "")[:200],
                "title": str(s.get("title") or "")[:40],
                "description": str(s.get("description") or "")[:72],
            }
            for s in (services_data or [])[:20]
            if str(s.get("id") or "").strip() and str(s.get("title") or "").strip()
        ]
        if not fid or not token or not services:
            return {"ok": False, "error": "flow_payload_khaali"}
        payload = {
            "messaging_product": "whatsapp",
            "to": to_wa_id,
            "type": "interactive",
            "interactive": {
                "type": "flow",
                "body": {"text": body_text[:1024]},
                "action": {
                    "name": "flow",
                    "parameters": {
                        "flow_message_version": "3",
                        "flow_token": token,
                        "flow_id": fid,
                        "flow_cta": str(flow_cta or "Services chunein")[:30],
                        "mode": "published" if str(mode).strip().lower() == "published" else "draft",
                        "flow_action": "navigate",
                        "flow_action_payload": {
                            "screen": str(screen or "SERVICES"),
                            "data": {"services": services, "flow_token": token},
                        },
                    },
                },
            },
        }
        try:
            result = await self._post(payload)
        except Exception as exc:
            print(f"send fail flow {type(exc).__name__}", flush=True)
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
