"""WS-E: outbound Message rows par Meta ka asal wamid (wa_message_id).

Background: worker ke outbound Message rows pehle wa_message_id
kabhi nahi likhte the, isliye webhook ka status UPDATE
(WHERE wa_message_id = :mid) asal rows par kabhi match nahi karta
tha aur delivery status hamesha 'sent' rehta tha. Sender (Meta
client) response pehle se return karta tha — jobs.py use phenk
deta tha. Ye tests wahi taar pakka karte hain:

- har successful send (text/buttons/list/voice) ke baad outbound
  row me sender response ka messages[0].id likha hai;
- list fail -> numbered text fallback jaye to row par fallback
  text ka wamid hai (list ka nahi, jo gaya hi nahi);
- wamid na dene wala fake sender (golden _FakeSender jaisa
  {"ok": True}) bhi chalta hai — row wa_message_id=NULL, crash
  nahi;
- send fail (exception) par status='failed' wali row banti hai
  aur exception upar jata hai (purana job-fail behaviour:
  _process_claimed_job use job 'failed' me badalta hai).

Harness golden wala hi hai (tests.test_golden_conversations):
har case fresh customer/conversation par _run ke andar chalta
hai, taaki rows ek dusre se na takrayen (wa_message_id unique
hai — stub har send par alag wamid deta hai).
"""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.channels.whatsapp import build_slot_row_id, extract_wa_message_id
from app.db.models import Message
from app.worker.jobs import _send_list_page, _send_whatsapp_reply
from tests.test_golden_conversations import (
    NOW,
    _cleanup,  # noqa: F401  (harness pattern — _run andar use karta hai)
    _new_customer,
    _run,
    _setup,  # noqa: F401
    _turn,
)


def _meta_ok(wa_id: str, mid: str) -> dict:
    """Meta /messages success jawab ka asal shape."""
    return {
        "messaging_product": "whatsapp",
        "contacts": [{"input": wa_id, "wa_id": wa_id}],
        "messages": [{"id": mid}],
    }


class _WamidSender:
    """Meta jaisa sender: har send par naya wamid (unique column)."""

    def __init__(self):
        self._n = 0
        self.texts: list[tuple[str, str]] = []
        self.buttons: list[tuple[str, str, list]] = []
        self.lists: list[tuple[str, str, list]] = []
        self.voices: list[tuple[str, int]] = []

    def _next_mid(self) -> str:
        self._n += 1
        return f"wamid.TEST{self._n}"

    async def send_text(self, wa_id, text):
        self.texts.append((wa_id, text))
        return _meta_ok(wa_id, self._next_mid())

    async def send_interactive_buttons(self, wa_id, text, buttons):
        self.buttons.append((wa_id, text, list(buttons)))
        return _meta_ok(wa_id, self._next_mid())

    async def send_list_message(self, wa_id, body, button, sections):
        self.lists.append((wa_id, body, sections))
        # MetaWhatsAppClient.send_list_message ki tarah lapeto.
        return {"ok": True, **_meta_ok(wa_id, self._next_mid())}

    async def send_voice(self, wa_id, ogg_bytes):
        self.voices.append((wa_id, len(ogg_bytes)))
        return _meta_ok(wa_id, self._next_mid())

    async def send_audio(self, wa_id, audio_bytes):
        self.voices.append((wa_id, len(audio_bytes)))
        return _meta_ok(wa_id, self._next_mid())


class _NoWamidSender:
    """Golden _FakeSender jaisa: {"ok": True}, koi wamid nahi."""

    async def send_text(self, wa_id, text):
        return {"ok": True}

    async def send_interactive_buttons(self, wa_id, text, buttons):
        return {"ok": True}

    async def send_list_message(self, wa_id, body, button, sections):
        return {"ok": True}


class _ListFailTextOkSender(_WamidSender):
    """List hamesha fail (Meta client jaisa ok=False), text chalta hai."""

    async def send_list_message(self, wa_id, body, button, sections):
        self.lists.append((wa_id, body, sections))
        return {"ok": False, "error": "simulated"}


class _FailingSender:
    """Har send exception — Meta non-200 (raise_for_status) jaisa."""

    async def send_text(self, wa_id, text):
        raise RuntimeError("meta 400 simulated")

    async def send_interactive_buttons(self, wa_id, text, buttons):
        raise RuntimeError("meta 400 simulated")

    async def send_list_message(self, wa_id, body, button, sections):
        raise RuntimeError("meta 400 simulated")


class _VoiceFailSender(_WamidSender):
    """Text chalta hai, voice send fail hota hai."""

    async def send_voice(self, wa_id, ogg_bytes):
        raise RuntimeError("meta 400 simulated")

    async def send_audio(self, wa_id, audio_bytes):
        raise RuntimeError("meta 400 simulated")


class _FakeVoiceClient:
    """_send_voice_note jitne attributes padhta hai, utne hi do."""

    async def synthesize(self, text):
        return SimpleNamespace(
            audio_bytes=b"fake-ogg-bytes",
            latency_ms=10,
            provider="sarvam",
            cache_hit=True,
            chars=len(text),
            is_voice_note=True,
        )


def _offer() -> dict:
    day = NOW + timedelta(days=1)
    slot1 = day.replace(hour=16, minute=0, second=0, microsecond=0)
    slot2 = day.replace(hour=17, minute=30, second=0, microsecond=0)
    return {
        "service_id": 1,
        "service_name": "Haircut",
        "price_inr": "500",
        "human_date": "Kal",
        "slots": [slot1.isoformat(), slot2.isoformat()],
        "staff_id": 1,
    }


async def _out_rows(s, conv_id: int) -> list[Message]:
    return (
        (
            await s.execute(
                select(Message)
                .where(Message.conversation_id == conv_id, Message.direction == "out")
                .order_by(Message.id)
            )
        )
        .scalars()
        .all()
    )


async def _send(s, biz, cust, conv, sender, **kwargs):
    conv.last_inbound_at = NOW
    await s.commit()
    await _send_whatsapp_reply(
        s,
        sender=sender,
        business_id=biz.id,
        customer=cust,
        conversation=conv,
        now=NOW,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Pure helper (DB nahi chahiye)
# ---------------------------------------------------------------------------

def test_extract_wa_message_id_shapes():
    meta = _meta_ok("919999999999", "wamid.ABC123")
    assert extract_wa_message_id(meta) == "wamid.ABC123"
    # send_list_message ka {"ok": True, **result} wrapper.
    assert extract_wa_message_id({"ok": True, **meta}) == "wamid.ABC123"
    # Wamid na dene wale jawab: crash nahi, None.
    assert extract_wa_message_id({"ok": True}) is None
    assert extract_wa_message_id({"dry_run": True, "payload": {}}) is None
    assert extract_wa_message_id({"ok": False, "error": "no_rows"}) is None
    assert extract_wa_message_id(None) is None
    assert extract_wa_message_id("wamid.x") is None
    assert extract_wa_message_id({}) is None
    assert extract_wa_message_id({"messages": []}) is None
    assert extract_wa_message_id({"messages": [{}]}) is None
    assert extract_wa_message_id({"messages": [{"id": ""}]}) is None
    assert extract_wa_message_id({"messages": [{"id": 123}]}) is None


# ---------------------------------------------------------------------------
# Successful sends: row par asal wamid
# ---------------------------------------------------------------------------

def test_turn_text_reply_row_captures_wamid():
    """Asal turn (agent) ke baad worker send: row par wamid set hai."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "wse-text")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Hi")
        sender = _WamidSender()
        await _send(
            s,
            biz,
            cust,
            conv,
            sender,
            reply_text=r["reply"],
            pending_action=r.get("pending_action"),
            pending_offer=r.get("pending_offer"),
            pending_order=r.get("pending_order"),
            reply_kind=r.get("reply_kind"),
            pending_booking_context=r.get("pending_booking_context"),
        )
        rows = await _out_rows(s, conv.id)
        assert len(rows) == 1, rows
        assert rows[0].status == "sent"
        assert rows[0].wa_message_id == "wamid.TEST1", rows[0].wa_message_id

    _run(_case)


def test_slot_list_row_captures_list_wamid():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "wse-list")
        cust_ids.append(cust.id)
        sender = _WamidSender()
        await _send(
            s,
            biz,
            cust,
            conv,
            sender,
            reply_text="Order mil gaya hai. Ab time pakka kar lete hain",
            pending_action=None,
            pending_offer=_offer(),
            reply_kind="slot_list",
        )
        assert len(sender.lists) == 1 and sender.texts == [], vars(sender)
        rows = await _out_rows(s, conv.id)
        assert len(rows) == 1, rows
        assert rows[0].type == "interactive"
        assert rows[0].status == "sent"
        assert rows[0].wa_message_id == "wamid.TEST1", rows[0].wa_message_id

    _run(_case)


def test_confirm_buttons_row_captures_wamid():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "wse-buttons")
        cust_ids.append(cust.id)
        sender = _WamidSender()
        await _send(
            s,
            biz,
            cust,
            conv,
            sender,
            reply_text="Kya main kal 4 baje Haircut confirm kar doon?",
            pending_action={
                "tool_name": "book_appointment",
                "arguments": {"service_id": 1, "staff_id": 1},
                "human_summary": "kal 4 baje Haircut",
            },
            pending_offer=_offer(),
            reply_kind="confirm",
        )
        assert len(sender.buttons) == 1 and sender.texts == [], vars(sender)
        rows = await _out_rows(s, conv.id)
        assert len(rows) == 1, rows
        assert rows[0].type == "interactive"
        assert rows[0].wa_message_id == "wamid.TEST1", rows[0].wa_message_id

    _run(_case)


def test_list_failure_fallback_row_captures_text_wamid():
    """List gaya hi nahi — row par fallback text ka wamid hona chahiye."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "wse-fallback")
        cust_ids.append(cust.id)
        sender = _ListFailTextOkSender()
        await _send(
            s,
            biz,
            cust,
            conv,
            sender,
            reply_text="Order mil gaya hai. Ab time pakka kar lete hain",
            pending_action=None,
            pending_offer=_offer(),
            reply_kind="slot_list",
        )
        assert len(sender.lists) == 1 and len(sender.texts) == 1, vars(sender)
        rows = await _out_rows(s, conv.id)
        assert len(rows) == 1, rows
        assert rows[0].type == "text"
        assert rows[0].status == "sent"
        # List fail par wamid nahi bana; text ka TEST1 hi asal hai.
        assert rows[0].wa_message_id == "wamid.TEST1", rows[0].wa_message_id

    _run(_case)


def test_list_page_row_captures_wamid():
    """_send_list_page (pagination/media resend raasta) bhi wamid likhe."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "wse-page")
        cust_ids.append(cust.id)
        conv.last_inbound_at = NOW
        await s.commit()
        items = [
            {
                "id": build_slot_row_id(
                    (NOW + timedelta(days=1)).replace(hour=16, minute=0, second=0, microsecond=0), 1
                ),
                "title": "4:00 PM",
                "description": "Kal · Haircut · ₹500",
            },
            {
                "id": build_slot_row_id(
                    (NOW + timedelta(days=1)).replace(hour=17, minute=30, second=0, microsecond=0), 1
                ),
                "title": "5:30 PM",
                "description": "Kal · Haircut · ₹500",
            },
        ]
        sender = _WamidSender()
        ok = await _send_list_page(
            s,
            sender=sender,
            customer=cust,
            conversation=conv,
            stored={
                "kind": "slot",
                "body": "Kal ke available slots — Haircut (₹500). Apna slot choose karein:",
                "items": items,
                "section_title": "Kal",
                "button_text": "Slots dekhein",
            },
            page=0,
            now=NOW,
        )
        assert ok is True
        rows = await _out_rows(s, conv.id)
        assert len(rows) == 1, rows
        assert rows[0].type == "interactive"
        assert rows[0].wa_message_id == "wamid.TEST1", rows[0].wa_message_id

    _run(_case)


def test_voice_row_captures_wamid():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "wse-voice")
        cust_ids.append(cust.id)
        sender = _WamidSender()
        await _send(
            s,
            biz,
            cust,
            conv,
            sender,
            reply_text="Haircut ka price ₹500 hai.",
            pending_action=None,
            reply_kind=None,
            voice_client=_FakeVoiceClient(),
            reply_with_voice=True,
        )
        rows = await _out_rows(s, conv.id)
        assert len(rows) == 2, rows
        text_row, audio_row = rows
        assert text_row.type == "text" and text_row.wa_message_id == "wamid.TEST1"
        assert audio_row.type == "audio" and audio_row.status == "sent"
        assert audio_row.wa_message_id == "wamid.TEST2", audio_row.wa_message_id

    _run(_case)


def test_no_wamid_fake_sender_still_sends():
    """Golden _FakeSender shape ({"ok": True}): row bane, wamid NULL."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "wse-nowamid")
        cust_ids.append(cust.id)
        await _send(
            s,
            biz,
            cust,
            conv,
            _NoWamidSender(),
            reply_text="Haircut ka price ₹500 hai.",
            pending_action=None,
            reply_kind=None,
        )
        rows = await _out_rows(s, conv.id)
        assert len(rows) == 1, rows
        assert rows[0].status == "sent"
        assert rows[0].wa_message_id is None

    _run(_case)


# ---------------------------------------------------------------------------
# Send failure: failed row + exception upar (job fail behaviour purana)
# ---------------------------------------------------------------------------

def test_send_failure_records_failed_row_and_raises():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "wse-fail")
        cust_ids.append(cust.id)
        conv_id = int(conv.id)
        conv.last_inbound_at = NOW
        await s.commit()
        with pytest.raises(RuntimeError):
            await _send_whatsapp_reply(
                s,
                sender=_FailingSender(),
                business_id=biz.id,
                customer=cust,
                conversation=conv,
                reply_text="Haircut ka price ₹500 hai.",
                pending_action=None,
                reply_kind=None,
                now=NOW,
            )
        rows = await _out_rows(s, conv_id)
        assert len(rows) == 1, rows
        assert rows[0].status == "failed"
        assert rows[0].type == "text"
        assert rows[0].wa_message_id is None
        assert rows[0].body == "Haircut ka price ₹500 hai."

    _run(_case)


def test_list_and_fallback_failure_records_failed_row():
    """List exception + fallback text exception: failed row, raise."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "wse-fail-list")
        cust_ids.append(cust.id)
        conv_id = int(conv.id)
        conv.last_inbound_at = NOW
        await s.commit()
        with pytest.raises(RuntimeError):
            await _send_whatsapp_reply(
                s,
                sender=_FailingSender(),
                business_id=biz.id,
                customer=cust,
                conversation=conv,
                reply_text="Order mil gaya hai. Ab time pakka kar lete hain",
                pending_action=None,
                pending_offer=_offer(),
                reply_kind="slot_list",
                now=NOW,
            )
        rows = await _out_rows(s, conv_id)
        assert len(rows) == 1, rows
        assert rows[0].status == "failed"
        assert rows[0].type == "text"  # fallback text hi aakhri koshish thi
        assert rows[0].wa_message_id is None

    _run(_case)


def test_voice_failure_records_failed_audio_row_text_stays_sent():
    """Voice extra hai: voice fail par text row sent rahe, audio failed."""

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "wse-voice-fail")
        cust_ids.append(cust.id)
        # Exception upar nahi jana chahiye (purana behaviour).
        await _send(
            s,
            biz,
            cust,
            conv,
            _VoiceFailSender(),
            reply_text="Haircut ka price ₹500 hai.",
            pending_action=None,
            reply_kind=None,
            voice_client=_FakeVoiceClient(),
            reply_with_voice=True,
        )
        rows = await _out_rows(s, conv.id)
        assert len(rows) == 2, rows
        text_row, audio_row = rows
        assert text_row.status == "sent" and text_row.wa_message_id == "wamid.TEST1"
        assert audio_row.type == "audio" and audio_row.status == "failed"
        assert audio_row.wa_message_id is None

    _run(_case)
