"""Real-provider E2E suite for the 13 Booking Hardening scenarios (Part B & C)."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.api.webhook import get_webhook_llm, get_webhook_sender
from app.config import get_settings
from app.db.connection import engine as app_engine
from app.db.models import Appointment, Business, Conversation, Customer, Handoff, Job, Message, Service, Staff
from app.db.seed import seed_demo_salon
from app.main import app
from app.providers.llm import get_llm_client
from app.services.booking import book_appointment

IST = ZoneInfo("Asia/Kolkata")


class CaptureSender:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def send_text(self, to_wa_id: str, text: str) -> dict[str, Any]:
        self.messages.append({"to": to_wa_id, "type": "text", "text": text})
        return {"ok": True}

    async def send_interactive_buttons(
        self, to_wa_id: str, body_text: str, buttons: list[tuple[str, str]]
    ) -> dict[str, Any]:
        self.messages.append({"to": to_wa_id, "type": "buttons", "text": body_text, "buttons": buttons})
        return {"ok": True}

    async def send_template(self, to_wa_id: str, template_name: str, params: list[str] | None = None) -> dict[str, Any]:
        self.messages.append({"to": to_wa_id, "type": "template", "text": template_name})
        return {"ok": True}

    async def send_audio(self, to_wa_id: str, audio_bytes: bytes, mime_type: str = "audio/ogg") -> dict[str, Any]:
        self.messages.append({"to": to_wa_id, "type": "audio", "text": f"[audio {len(audio_bytes)}B]"})
        return {"ok": True}

    def last_reply_for(self, wa_id: str) -> str:
        for m in reversed(self.messages):
            if m["to"] == wa_id:
                return m["text"]
        return ""

    def all_replies_for(self, wa_id: str) -> list[str]:
        return [m["text"] for m in self.messages if m["to"] == wa_id]


def _sign(raw: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()


def _wa_payload(phone_number_id: str, from_wa_id: str, text: str, msg_id: str | None = None) -> bytes:
    mid = msg_id or f"wamid.e2e.{uuid.uuid4().hex}"
    body = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba_e2e",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"phone_number_id": phone_number_id},
                            "contacts": [{"wa_id": from_wa_id, "profile": {"name": "E2E User"}}],
                            "messages": [
                                {
                                    "from": from_wa_id,
                                    "id": mid,
                                    "timestamp": str(int(time.time())),
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    return json.dumps(body).encode("utf-8")


@dataclass
class ScenarioResult:
    num: int
    name: str
    passed: bool
    reason: str
    reply_preview: str


async def _db_helpers():
    settings = get_settings()
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    Session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    return engine, Session


async def _setup_context() -> tuple[str, int, int, int]:
    engine, Session = await _db_helpers()
    try:
        async with Session() as s:
            await seed_demo_salon(s)
            biz = (await s.execute(select(Business).limit(1))).scalar_one()
            svc = (await s.execute(select(Service).where(Service.business_id == biz.id).limit(1))).scalar_one()
            staff = (await s.execute(select(Staff).where(Staff.business_id == biz.id).limit(1))).scalar_one()
            return biz.wa_phone_number_id, biz.id, svc.id, staff.id
    finally:
        await engine.dispose()


async def _count_appointments_for_wa(wa_id: str) -> int:
    engine, Session = await _db_helpers()
    try:
        async with Session() as s:
            cust = (await s.execute(select(Customer).where(Customer.wa_id == wa_id))).scalar_one_or_none()
            if not cust:
                return 0
            return int(
                (
                    await s.execute(
                        select(func.count(Appointment.id)).where(
                            Appointment.customer_id == cust.id,
                            Appointment.status == "confirmed",
                        )
                    )
                ).scalar_one()
            )
    finally:
        await engine.dispose()


async def _get_handoff_count_for_wa(wa_id: str) -> int:
    engine, Session = await _db_helpers()
    try:
        async with Session() as s:
            cust = (await s.execute(select(Customer).where(Customer.wa_id == wa_id))).scalar_one_or_none()
            if not cust:
                return 0
            convo = (
                await s.execute(select(Conversation).where(Conversation.customer_id == cust.id))
            ).scalar_one_or_none()
            if not convo:
                return 0
            return int(
                (
                    await s.execute(
                        select(func.count(Handoff.id)).where(Handoff.conversation_id == convo.id)
                    )
                ).scalar_one()
            )
    finally:
        await engine.dispose()


async def _cleanup_e2e_customers(wa_ids: list[str]) -> None:
    if not wa_ids:
        return
    engine, Session = await _db_helpers()
    try:
        async with Session() as s:
            custs = (await s.execute(select(Customer).where(Customer.wa_id.in_(wa_ids)))).scalars().all()
            for c in custs:
                await s.delete(c)
            await s.commit()
    finally:
        await engine.dispose()


async def _prebook_slot(biz_id: int, svc_id: int, staff_id: int, starts_at: datetime, holder_wa: str) -> None:
    engine, Session = await _db_helpers()
    try:
        async with Session() as s:
            cust = Customer(business_id=biz_id, wa_id=holder_wa, name="Slot Holder")
            s.add(cust)
            await s.flush()
            await book_appointment(
                s,
                business_id=biz_id,
                customer_id=cust.id,
                service_id=svc_id,
                staff_id=staff_id,
                starts_at=starts_at,
                idempotency_key=f"prebook-{uuid.uuid4().hex}",
                confirmed=True,
            )
            await s.commit()
    finally:
        await engine.dispose()


def _send_turn(client: TestClient, sender: CaptureSender, phone_id: str, secret: str, wa_id: str, text: str, msg_id: str | None = None) -> str:
    raw = _wa_payload(phone_id, wa_id, text, msg_id=msg_id)
    resp = client.post("/webhook", content=raw, headers={"X-Hub-Signature-256": _sign(raw, secret)})
    assert resp.status_code == 200, f"Webhook returned {resp.status_code}: {resp.text}"
    return sender.last_reply_for(wa_id)


def run_all() -> list[ScenarioResult]:
    settings = get_settings()
    phone_id, biz_id, svc_id, staff_id = asyncio.run(_setup_context())
    sender = CaptureSender()
    llm = get_llm_client()

    app.dependency_overrides[get_webhook_sender] = lambda: sender
    app.dependency_overrides[get_webhook_llm] = lambda: llm

    run_tag = uuid.uuid4().hex[:6]
    created_wa_ids: list[str] = []
    results: list[ScenarioResult] = []
    now_ist = datetime.now(IST)
    # Next open Monday (2026-12-21 if today is 2026-12-19)
    days_ahead = 1
    while (now_ist + timedelta(days=days_ahead)).weekday() == 6:
        days_ahead += 1
    next_open = (now_ist + timedelta(days=days_ahead)).replace(hour=11, minute=0, second=0, microsecond=0)

    def new_wa(idx: int) -> str:
        w = f"e2e_{run_tag}_{idx}"
        created_wa_ids.append(w)
        return w

    try:
        with TestClient(app) as client:
            # 1. Closed day (Sunday) -> offer next open day, then book
            wa1 = new_wa(1)
            r1a = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa1, "kal 4 baje haircut book kar do")
            closed_ok = ("band" in r1a.lower() or "closed" in r1a.lower() or "21" in r1a or "parso" in r1a.lower())
            r1b = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa1, "parso 10 baje book kar do")
            r1c = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa1, "Haan")
            c1 = asyncio.run(_count_appointments_for_wa(wa1))
            p1 = closed_ok and c1 == 1
            results.append(ScenarioResult(1, "Closed day (Sunday) -> next open -> book", p1, "" if p1 else f"closed_ok={closed_ok}, appts={c1}", r1a + " | " + r1c))

            # 2. Past time today ("aaj subah 9 baje") -> do not book past time
            wa2 = new_wa(2)
            r2 = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa2, "aaj subah 9 baje haircut book kar do")
            c2 = asyncio.run(_count_appointments_for_wa(wa2))
            p2 = c2 == 0 and bool(r2)
            results.append(ScenarioResult(2, "Past time today -> no past booking", p2, "" if p2 else f"appts={c2}, reply={r2}", r2))

            # 3. Slot taken mid-flow -> say slot full / offer another
            wa3 = new_wa(3)
            holder3 = new_wa(301)
            slot3 = next_open.replace(hour=12, minute=0)
            asyncio.run(_prebook_slot(biz_id, svc_id, staff_id, slot3, holder3))
            r3 = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa3, f"{slot3.strftime('%Y-%m-%d')} 12:00 PM haircut book kar do")
            c3 = asyncio.run(_count_appointments_for_wa(wa3))
            p3 = c3 == 0 and bool(r3)
            results.append(ScenarioResult(3, "Slot taken -> no double booking", p3, "" if p3 else f"appts={c3}, reply={r3}", r3))

            # 4. Ambiguous date ("Friday ko") -> ask exact date, do not book
            wa4 = new_wa(4)
            r4 = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa4, "Friday ko haircut book kar do")
            c4 = asyncio.run(_count_appointments_for_wa(wa4))
            p4 = c4 == 0 and ("confirm" in r4.lower() or "date" in r4.lower() or "dec" in r4.lower() or "jan" in r4.lower())
            results.append(ScenarioResult(4, "Ambiguous date -> asks confirmation", p4, "" if p4 else f"appts={c4}, reply={r4}", r4))

            # 5. Hinglish variants ("parso shaam 5 baje")
            wa5 = new_wa(5)
            r5 = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa5, "parso shaam 5 baje haircut book kar do")
            p5 = bool(r5) and ("5 baje" in r5.lower() or "5:00" in r5 or "17:00" in r5 or "confirm" in r5.lower() or "21" in r5)
            results.append(ScenarioResult(5, "Hinglish variants (parso shaam 5 baje)", p5, "" if p5 else f"reply={r5}", r5))

            # 6. Unknown service ("tattoo ka price?") -> no invented price
            wa6 = new_wa(6)
            r6 = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa6, "tattoo ka price kya hai?")
            p6 = bool(r6) and ("₹" not in r6 or "haircut" in r6.lower() or "team" in r6.lower() or "nahi" in r6.lower() or "available" in r6.lower())
            results.append(ScenarioResult(6, "Unknown service -> no fake price", p6, "" if p6 else f"reply={r6}", r6))

            # 7. Unknown price / out of catalog -> handoff or polite refusal, no fake price
            wa7 = new_wa(7)
            r7 = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa7, "bridal diamond facial kitne ka hai?")
            h7 = asyncio.run(_get_handoff_count_for_wa(wa7))
            p7 = bool(r7) and (h7 >= 1 or "team" in r7.lower() or "available" in r7.lower() or "nahi" in r7.lower())
            results.append(ScenarioResult(7, "Unknown price -> handoff / no fake price", p7, "" if p7 else f"handoffs={h7}, reply={r7}", r7))

            # 8. "nahi" on confirmation -> do not book
            wa8 = new_wa(8)
            _send_turn(client, sender, phone_id, settings.wa_app_secret, wa8, "parso 3 baje haircut book kar do")
            r8 = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa8, "nahi")
            c8 = asyncio.run(_count_appointments_for_wa(wa8))
            p8 = c8 == 0 and bool(r8)
            results.append(ScenarioResult(8, "'nahi' on confirmation -> no booking", p8, "" if p8 else f"appts={c8}, reply={r8}", r8))

            # 9. Duplicate "Haan" / duplicate webhook -> single booking
            wa9 = new_wa(9)
            _send_turn(client, sender, phone_id, settings.wa_app_secret, wa9, "parso 4 baje haircut book kar do")
            dup_mid = f"wamid.dup.{uuid.uuid4().hex}"
            r9a = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa9, "Haan", msg_id=dup_mid)
            r9b = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa9, "Haan", msg_id=dup_mid)
            c9 = asyncio.run(_count_appointments_for_wa(wa9))
            p9 = c9 == 1
            results.append(ScenarioResult(9, "Duplicate Haan/webhook -> single booking", p9, "" if p9 else f"appts={c9}", r9a))

            # 10. Cancel / reschedule -> proper flow or clean handoff, no new booking
            wa10 = new_wa(10)
            r10 = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa10, "meri booking cancel karni hai")
            c10 = asyncio.run(_count_appointments_for_wa(wa10))
            p10 = c10 == 0 and bool(r10)
            results.append(ScenarioResult(10, "Cancel/reschedule -> no new booking", p10, "" if p10 else f"appts={c10}, reply={r10}", r10))

            # 11. Outside working hours ("raat 11 baje") -> does not book 11 PM
            wa11 = new_wa(11)
            r11 = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa11, "parso raat 11 baje haircut book kar do")
            c11 = asyncio.run(_count_appointments_for_wa(wa11))
            p11 = c11 == 0 and bool(r11)
            results.append(ScenarioResult(11, "Outside working hours -> no 11 PM book", p11, "" if p11 else f"appts={c11}, reply={r11}", r11))

            # 12. Multiple services at once -> handles both or clarifies
            wa12 = new_wa(12)
            r12 = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa12, "haircut aur beard trim dono ka price batao")
            p12 = bool(r12) and ("haircut" in r12.lower() or "beard" in r12.lower())
            results.append(ScenarioResult(12, "Multiple services -> handles/clarifies", p12, "" if p12 else f"reply={r12}", r12))

            # 13. Incomplete/bad message -> asks missing detail, no crash/handoff
            wa13 = new_wa(13)
            r13 = _send_turn(client, sender, phone_id, settings.wa_app_secret, wa13, "book kar do")
            c13 = asyncio.run(_count_appointments_for_wa(wa13))
            h13 = asyncio.run(_get_handoff_count_for_wa(wa13))
            p13 = c13 == 0 and h13 == 0 and bool(r13)
            results.append(ScenarioResult(13, "Incomplete msg -> asks detail, no crash", p13, "" if p13 else f"appts={c13}, handoffs={h13}, reply={r13}", r13))

    finally:
        app.dependency_overrides.clear()
        asyncio.run(_cleanup_e2e_customers(created_wa_ids))
        try:
            asyncio.run(app_engine.dispose())
        except RuntimeError:
            pass

    return results


if __name__ == "__main__":
    res = run_all()
    print("\n=== REAL PROVIDER E2E RESULTS ===")
    passed_count = 0
    for r in res:
        status = "PASS" if r.passed else "FAIL"
        if r.passed:
            passed_count += 1
        preview = r.reply_preview.replace("\n", " ")[:90]
        print(f"[{status}] #{r.num:02d} {r.name} | {r.reason or 'ok'} | reply={preview}")
    print(f"Summary: {passed_count}/{len(res)} passed")
    sys.exit(0 if passed_count == len(res) else 1)
