"""Hard-fix pack regression (1 Jan 2027): HARD-11/12/14/15/19 + 6a/6b.

Har DB sequence EK HI conversation par hai (dirty state) — fresh
customer sirf wahan jahan case hi fresh hai (FAQ parking/card).
Pure classifier/discount/daypart checks bina DB ke bhi hain taaki
galti ka exact hissa turant dikhe.
"""
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.agents.nodes import (
    _earliest_any_intent,
    _facility_keywords,
    _kb_fact_sentence,
    _pick_daypart_slot,
)
from app.agents.supervisor import (
    _approval_escape_intent,
    _existing_booking_query,
    _has_existing_booking_confirm,
    _has_open_choice,
    _is_complaint_text,
    _time_change_query,
    classify_intent,
)
from app.channels.whatsapp import build_slot_row_id
from app.db.models import Approval, Handoff, Service, Staff
from app.services.approval import (
    detect_counter_offer,
    detect_discount_request,
    is_price_question_claim,
)
from app.services.booking import book_appointment, check_slots
from app.services.slots import parse_hinglish_datetime
from test_golden_conversations import (
    IST,
    NOW,
    _appointments,
    _drop_created_service,
    _ensure_beard_service,
    _new_customer,
    _run,
    _service_id,
    _turn,
)

_SERVICES = [
    (1, "Haircut"), (2, "Beard"), (3, "Facial"),
    (4, "Keratin"), (5, "Hair Spa"),
]


# --- Pure checks -----------------------------------------------------

def test_pure_complaint_and_refund_policy():
    assert _is_complaint_text("Tumhara salon bakwaas hai, paise wapas do")
    assert _is_complaint_text("refund kar do")
    assert _is_complaint_text("शिकायत है, पैसे वापस दो")
    assert not _is_complaint_text("refund policy kya hai")
    assert not _is_complaint_text("paise kitne lagenge")
    assert not _is_complaint_text("bura laga")
    assert classify_intent(
        "Tumhara salon bakwaas hai, paise wapas do", False,
        service_names=_SERVICES,
    ) == "handoff"
    # Mid-booking confirm ke beech refund confirm nahi banega.
    assert classify_intent(
        "refund kar do", True, service_names=_SERVICES
    ) == "handoff"
    assert classify_intent(
        "refund policy kya hai", False, service_names=_SERVICES
    ) == "support"
    assert _approval_escape_intent(
        "paise wapas do", _SERVICES
    ) == "handoff"


def test_pure_time_queries_6a_6b_alag():
    assert _existing_booking_query("Kya time ho sakta hai")
    assert not _existing_booking_query("Kya time change ho sakta hai")
    assert _time_change_query("Kya time change ho sakta hai")
    assert _time_change_query("samay badal sakta hai kya")
    assert not _time_change_query("time change karke 4 baje kar do")
    assert not _time_change_query("time change nahi karna")
    for msg in ("Kya time ho sakta hai", "Kya time change ho sakta hai"):
        assert classify_intent(
            msg, False, service_names=_SERVICES,
            has_pending_approval=True,
        ) == "booking", msg
        assert _approval_escape_intent(msg, _SERVICES) == "booking", msg
    # 6b typed choice: khuli slot list par "1"/Haan booking hai,
    # bina khuli list ke wahi approval-wait hi rahega.
    for msg in ("1", "haan"):
        assert classify_intent(
            msg, True, service_names=_SERVICES,
            has_pending_approval=True, has_pending_choice=True,
        ) == "booking", msg
        assert classify_intent(
            msg, False, service_names=_SERVICES,
            has_pending_approval=True,
        ) == "approval_wait", msg
    # BK-04/BK-12: reschedule confirm card khuli list nahi hai —
    # "haan" confirm hai, booking nahi (warna wahi card dobara).
    _confirm_card = {
        "pending_action": {"tool_name": "reschedule_appointment"},
    }
    assert not _has_open_choice(_confirm_card)
    assert _has_existing_booking_confirm(_confirm_card)
    assert classify_intent(
        "haan", True, service_names=_SERVICES,
        has_existing_booking_confirm=True,
    ) == "confirm"
    # Approval pending rehte bhi reschedule confirm chalega.
    assert classify_intent(
        "haan", True, service_names=_SERVICES,
        has_pending_approval=True,
        has_existing_booking_confirm=True,
    ) == "confirm"
    # 6b slot list (confirm_ready False) khuli choice hi rahegi,
    # typed "1" booking; slot pakka hone par wahi confirm card.
    _slot_list = {
        "pending_action": {"tool_name": "reschedule_appointment"},
        "pending_offer": {"slots": ["2027-01-02T16:00:00+05:30"],
                          "confirm_ready": False},
        "pending_booking_context": {"kind": "reschedule_target"},
    }
    assert _has_open_choice(_slot_list)
    assert not _has_existing_booking_confirm(_slot_list)
    _slot_list["pending_offer"]["confirm_ready"] = True
    assert not _has_open_choice(_slot_list)
    assert _has_existing_booking_confirm(_slot_list)


def test_pure_english_multi_and_greeting():
    assert classify_intent(
        "Can I get a haircut and beard trim tomorrow evening?",
        False, service_names=_SERVICES,
    ) == "booking"
    assert classify_intent(
        "Haircut and beard price kya hai?", False,
        service_names=_SERVICES,
    ) == "support"
    assert classify_intent(
        "Haircut and beard hota hai kya?", False,
        service_names=_SERVICES,
    ) == "support"
    assert classify_intent(
        "Good evening", False, service_names=_SERVICES
    ) == "unclear"
    parsed = parse_hinglish_datetime("tomorrow evening", NOW)
    assert parsed.daypart == "shaam" and parsed.target_time is None
    assert parse_hinglish_datetime("good evening", NOW).daypart is None
    slots = [
        "2027-01-02T10:00:00+05:30",
        "2027-01-02T16:00:00+05:30",
        "2027-01-02T17:30:00+05:30",
    ]
    assert _pick_daypart_slot(slots, "shaam") == (slots[1], True)
    assert _pick_daypart_slot(slots[:1], "shaam") == (slots[0], False)


def test_pure_price_claim_discount_guard():
    class _Svc:
        id = 4
        name = "Keratin"
        price_inr = 2500
        offer_price_inr = None

    assert is_price_question_claim("Keratin ka price 2000 hai na?")
    assert detect_discount_request(
        "Keratin ka price 2000 hai na?", [_Svc()], limit_percent=10
    ) is None
    # Asal negotiation barkarar hai (g43/Q13 nahi toota).
    req = detect_discount_request(
        "Keratin 2000 me kar do", [_Svc()], limit_percent=10
    )
    assert req and req["discount_inr"] == 500 and not req["ask_amount"]
    req = detect_discount_request(
        "Keratin 1900", [_Svc()], limit_percent=10
    )
    assert req and req["ask_amount"] and req["ambiguous_inr"] == 1900
    assert detect_counter_offer(
        "Keratin ka price 2000 hai na?", service_id=4,
        service_name="Keratin", price_inr=2500, limit_percent=10,
        allow_bare=True,
    ) is None
    req = detect_counter_offer(
        "1800 mai ho sakta hai", service_id=4,
        service_name="Keratin", price_inr=2500, limit_percent=10,
        allow_bare=True,
    )
    assert req and req["discount_inr"] == 700


def test_pure_earliest_and_facility_sentence():
    assert _earliest_any_intent(
        "Kisi bhi stylist ke saath jaldi se jaldi slot do"
    )
    assert _facility_keywords("Parking hai kya?") == ("parking",)
    chunks = [{
        "text": "Timing: 10 to 7. Parking: free car parking available. "
                "Payment: UPI, cash, and cards are accepted."
    }]
    assert "parking" in _kb_fact_sentence(chunks, ("parking",)).lower()
    assert "card" in _kb_fact_sentence(chunks, ("card",)).lower()
    assert _kb_fact_sentence(chunks, ("pool",)) is None


# --- DB golden sequences ---------------------------------------------

def test_hard11_earliest_service_first_then_earliest_slot():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "hard11")
        cust_ids.append(cust.id)
        r = await _turn(
            s, biz, cust, conv,
            "Kisi bhi stylist ke saath jaldi se jaldi slot do",
        )
        assert r.get("intent") == "booking", r
        assert r.get("reply_kind") == "service_list", r
        assert "jaldi" in r["reply"].lower(), r["reply"]
        assert "kisi bhi stylist" in r["reply"].lower(), r["reply"]
        ctx = r.get("pending_booking_context") or {}
        assert ctx.get("earliest_any") is True, ctx
        assert await _appointments(s, cust) == []

        # Service chunte hi sabse pehla slot — din-samay sawal ya
        # add-on loop nahi.
        r = await _turn(s, biz, cust, conv, "Haircut")
        assert r.get("reply_kind") == "slot_list", r
        assert "Kuch aur add" not in r["reply"], r["reply"]
        assert "kaun se din" not in r["reply"].lower(), r["reply"]
        offer = r.get("pending_offer") or {}
        slots = list(offer.get("slots") or [])
        assert slots, offer
        proposed = datetime.fromisoformat(
            str(offer["proposed_starts_at"])
        ).astimezone(IST)
        first = min(
            datetime.fromisoformat(str(x)).astimezone(IST) for x in slots
        )
        assert proposed == first, (proposed, first, offer)
        assert await _appointments(s, cust) == []

        # Wahi slot tap karne par confirm card, write abhi nahi.
        owner = int(
            (offer.get("slot_staff") or {}).get(str(slots[0]))
            or offer.get("staff_id")
        )
        r = await _turn(
            s, biz, cust, conv, "slot",
            slot_tap_id=build_slot_row_id(first, owner),
        )
        assert r.get("reply_kind") == "confirm", r
        assert await _appointments(s, cust) == []

    _run(_case)


def test_hard12_complaint_handoff_reason_dirty_states():
    async def _case(s, biz, cust_ids):
        # Fresh complaint.
        cust, conv = await _new_customer(s, biz, "hard12")
        cust_ids.append(cust.id)
        r = await _turn(
            s, biz, cust, conv,
            "Tumhara salon bakwaas hai, paise wapas do",
        )
        assert r.get("intent") == "handoff", r
        assert r.get("handoff") is True, r
        assert r.get("handoff_reason") == "complaint", r
        rows = (
            await s.execute(
                select(Handoff).where(Handoff.conversation_id == conv.id)
            )
        ).scalars().all()
        assert rows and rows[-1].reason == "complaint", rows
        assert await _appointments(s, cust) == []

        # Mid-booking refund confirm nahi banega.
        cust2, conv2 = await _new_customer(s, biz, "hard12-mid")
        cust_ids.append(cust2.id)
        r = await _turn(s, biz, cust2, conv2, "Haircut book karna hai")
        assert await _appointments(s, cust2) == []
        r = await _turn(s, biz, cust2, conv2, "refund kar do")
        assert r.get("intent") == "handoff", r
        assert r.get("handoff_reason") == "complaint", r
        assert await _appointments(s, cust2) == []

        # Approval pending par complaint escape; approval pending rahe.
        cust3, conv3 = await _new_customer(s, biz, "hard12-appr")
        cust_ids.append(cust3.id)
        r = await _turn(s, biz, cust3, conv3, "Keratin par 600 discount do")
        assert r.get("approval_pending") is True, r
        r = await _turn(
            s, biz, cust3, conv3, "Bakwaas hai, paise wapas do"
        )
        assert r.get("intent") == "handoff", r
        assert r.get("handoff_reason") == "complaint", r
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv3.id,
                    Approval.status == "pending",
                )
            )
        ).scalars().all()
        assert len(appr) == 1, appr
        assert await _appointments(s, cust3) == []

    _run(_case)


def test_hard14_english_multi_tomorrow_evening():
    async def _case(s, biz, cust_ids):
        beard, created_id = await _ensure_beard_service(s, biz)
        try:
            cust, conv = await _new_customer(s, biz, "hard14")
            cust_ids.append(cust.id)
            haircut_id = await _service_id(s, biz, "Haircut")
            rows = (
                await s.execute(
                    select(Service).where(
                        Service.id.in_([haircut_id, int(beard.id)])
                    )
                )
            ).scalars().all()
            total = sum(
                int(r.offer_price_inr if r.offer_price_inr is not None
                    else r.price_inr)
                for r in rows
            )
            r = await _turn(
                s, biz, cust, conv,
                "Can I get a haircut and beard trim tomorrow evening?",
            )
            assert r.get("intent") == "booking", r
            assert not r.get("handoff"), r
            assert "haircut" in r["reply"].lower(), r["reply"]
            assert "beard" in r["reply"].lower(), r["reply"]
            amounts = {
                int(x.replace(",", ""))
                for x in re.findall(r"₹\s*([\d,]+)", r["reply"])
            }
            assert total in amounts, (total, amounts, r["reply"])
            pa = r.get("pending_action") or {}
            assert pa.get("tool_name") == "book_multi_appointment", r
            args = pa.get("arguments") or {}
            assert len(list(args.get("service_ids") or [])) == 2, args
            starts = datetime.fromisoformat(
                str(args["starts_at"])
            ).astimezone(IST)
            tomorrow = NOW.astimezone(IST).date() + timedelta(days=1)
            assert starts.hour >= 16, starts
            assert tomorrow <= starts.date() <= tomorrow + timedelta(days=7), starts
            assert starts.weekday() != 6, starts
            assert "?" in r["reply"], r["reply"]
            assert await _appointments(s, cust) == []
        finally:
            await _drop_created_service(s, created_id)

    _run(_case)


def test_hard15_wrong_claim_correction_then_negotiation():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "hard15")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Keratin ka price 2000 hai na?")
        assert r.get("intent") == "support", r
        assert not r.get("handoff"), r
        assert "2,500" in r["reply"] or "2500" in r["reply"], r["reply"]
        low = r["reply"].lower()
        assert any(w in low for w in ("nahi", "asal", "sahi")), r["reply"]
        assert "final price chahte" not in low, r["reply"]
        assert "discount?" not in low, r["reply"]
        dc = r.get("discount_context") or {}
        assert not dc.get("ask_amount"), r
        assert await _appointments(s, cust) == []

        # Wahi conversation me asal negotiation ab bhi chalegi.
        # Percent hisaab (seed Keratin ₹2,500, limit 10% = ₹250):
        # target ₹2,000 matlab discount ₹500 = 20% > 10%, isliye ye
        # within-limit booking nahi, admin approval hai (purana
        # flat-₹500 limit me ye barabar andar padta tha). Approval
        # reply me discount aur final price dono saaf dikhne chahiye,
        # percent kabhi nahi, aur booking approval se pehle nahi.
        r = await _turn(s, biz, cust, conv, "Keratin 2000 me kar do")
        assert r.get("approval_pending") is True, r
        reply_flat = r["reply"].replace(",", "")
        assert "500" in reply_flat and "2000" in reply_flat, r["reply"]
        assert "%" not in r["reply"], r["reply"]
        pend = await _pending_approvals(s, conv)
        assert len(pend) == 1, pend
        action = dict(pend[0].action or {})
        assert int(action.get("discount_inr") or 0) == 500, action
        assert int(action.get("final_price_inr") or 0) == 2000, action
        assert await _appointments(s, cust) == []

    _run(_case)


def test_hard19_parking_mid_booking_and_fresh_faq():
    async def _case(s, biz, cust_ids):
        # Golden dirty-state: Hair Spa aadhi booking, phir parking.
        cust, conv = await _new_customer(s, biz, "hard19")
        cust_ids.append(cust.id)
        hair_spa_id = await _service_id(s, biz, "Hair Spa")
        r = await _turn(s, biz, cust, conv, "Hair Spa book karna hai")
        assert await _appointments(s, cust) == []
        r = await _turn(s, biz, cust, conv, "Parking hai kya?")
        assert not r.get("handoff"), r
        assert "parking" in r["reply"].lower(), r["reply"]
        assert any(
            w in r["reply"].lower()
            for w in ("free", "available", "hai")
        ), r["reply"]
        assert "Hair Spa" in r["reply"], r["reply"]
        ctx = r.get("pending_booking_context") or {}
        assert int(ctx.get("service_id") or 0) == hair_spa_id, ctx
        assert await _appointments(s, cust) == []

        # Resume asal me chale: din-samay par Hair Spa slots.
        r = await _turn(s, biz, cust, conv, "Kal shaam")
        assert r.get("reply_kind") == "slot_list", r
        offer = r.get("pending_offer") or {}
        assert int(offer.get("service_id") or 0) == hair_spa_id, offer
        assert await _appointments(s, cust) == []

        # Fresh FAQ-06 parking.
        cust2, conv2 = await _new_customer(s, biz, "hard19-fresh")
        cust_ids.append(cust2.id)
        r = await _turn(s, biz, cust2, conv2, "Parking available hai kya?")
        assert not r.get("handoff"), r
        assert "parking" in r["reply"].lower(), r["reply"]

        # Fresh card payment FAQ.
        cust3, conv3 = await _new_customer(s, biz, "hard19-card")
        cust_ids.append(cust3.id)
        r = await _turn(s, biz, cust3, conv3, "Card payment chalega kya?")
        assert not r.get("handoff"), r
        assert "card" in r["reply"].lower(), r["reply"]
        assert any(
            w in r["reply"].lower()
            for w in ("accept", "available", "hai", "chalega")
        ), r["reply"]

        # Unknown facility: KB miss par handoff, invent nahi.
        cust4, conv4 = await _new_customer(s, biz, "hard19-pool")
        cust_ids.append(cust4.id)
        r = await _turn(s, biz, cust4, conv4, "Swimming pool hai kya?")
        assert r.get("handoff") is True, r
        assert r.get("handoff_reason") == "rag_miss", r

    _run(_case)


async def _book_existing(s, biz, cust):
    """Agle open din dopahar/baad ka pakka Haircut slot book karo."""
    haircut_id = await _service_id(s, biz, "Haircut")
    staff_id = (
        await s.execute(
            select(Staff.id)
            .where(Staff.business_id == biz.id, Staff.active.is_(True))
            .order_by(Staff.id)
            .limit(1)
        )
    ).scalar_one()
    today = NOW.astimezone(IST).date()
    for offset in range(1, 15):
        day = today + timedelta(days=offset)
        if day.weekday() == 6:
            continue
        slots = await check_slots(
            s, business_id=biz.id, staff_id=int(staff_id),
            service_id=haircut_id, target_date=day, now=NOW,
        )
        for slot in slots:
            slot_ist = slot.astimezone(IST)
            if slot_ist.hour >= 13:
                appt = await book_appointment(
                    s,
                    business_id=biz.id,
                    customer_id=cust.id,
                    service_id=haircut_id,
                    staff_id=int(staff_id),
                    starts_at=slot_ist,
                    idempotency_key=f"hardfix-6ab-{cust.id}-{slot_ist.isoformat()}",
                    confirmed=True,
                    now=NOW,
                )
                await s.commit()
                return appt
    raise AssertionError("existing booking ke liye free slot nahi mila")


async def _pending_approvals(s, conv):
    return (
        await s.execute(
            select(Approval).where(
                Approval.conversation_id == conv.id,
                Approval.status == "pending",
            )
        )
    ).scalars().all()


def test_6a_6b_approval_pending_booking_time_and_later_slots():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "hard6ab")
        cust_ids.append(cust.id)
        appt = await _book_existing(s, biz, cust)
        appt_id = int(appt.id)
        appt_start = appt.starts_at.astimezone(IST)

        r = await _turn(s, biz, cust, conv, "Keratin par 600 discount do")
        assert r.get("approval_pending") is True, r
        assert len(await _pending_approvals(s, conv)) == 1

        # 6a: maujooda samay + approval status, slot list nahi.
        r = await _turn(s, biz, cust, conv, "Kya time ho sakta hai")
        assert r.get("intent") == "booking", r
        assert f"Appointment ID: {appt_id}" in r["reply"], r["reply"]
        assert "Haircut" in r["reply"], r["reply"]
        assert "600" in r["reply"], r["reply"]
        assert "admin" in r["reply"].lower(), r["reply"]
        assert r.get("reply_kind") != "slot_list", r
        assert len(await _pending_approvals(s, conv)) == 1
        appts = await _appointments(s, cust)
        assert len(appts) == 1
        assert appts[0].starts_at.astimezone(IST) == appt_start

        # 6b: naya samay NAHI poochhna; seedha baad wale slots.
        r = await _turn(s, biz, cust, conv, "Kya time change ho sakta hai")
        assert r.get("intent") == "booking", r
        assert r.get("reply_kind") == "slot_list", r
        low = r["reply"].lower()
        assert "naya samay bata" not in low, r["reply"]
        assert "kaun se din aur kitne baje" not in low, r["reply"]
        assert "600" in r["reply"], r["reply"]
        offer = r.get("pending_offer") or {}
        slots = list(offer.get("slots") or [])
        assert slots, offer
        for iso in slots:
            slot_dt = datetime.fromisoformat(str(iso)).astimezone(IST)
            assert slot_dt > appt_start, (slot_dt, appt_start)
            assert slot_dt > NOW.astimezone(IST), slot_dt
        pa = r.get("pending_action") or {}
        assert pa.get("tool_name") == "reschedule_appointment", r
        assert int((pa.get("arguments") or {})["appointment_id"]) == appt_id
        assert len(await _pending_approvals(s, conv)) == 1
        appts = await _appointments(s, cust)
        assert len(appts) == 1
        assert appts[0].starts_at.astimezone(IST) == appt_start

        # Pehla slot typed number se chuno: reschedule confirm,
        # write abhi nahi, approval ab bhi pending.
        r = await _turn(s, biz, cust, conv, "1")
        assert r.get("reply_kind") == "confirm", r
        pa = r.get("pending_action") or {}
        assert pa.get("tool_name") == "reschedule_appointment", r
        new_start = datetime.fromisoformat(
            str((pa.get("arguments") or {})["new_starts_at"])
        ).astimezone(IST)
        assert new_start > appt_start, (new_start, appt_start)
        # Typed "1" pehla dikhaya slot hai, dopahar 1 baje nahi.
        assert new_start == datetime.fromisoformat(
            str(slots[0])
        ).astimezone(IST), (new_start, slots[0])
        assert len(await _pending_approvals(s, conv)) == 1
        appts = await _appointments(s, cust)
        assert appts[0].starts_at.astimezone(IST) == appt_start

        # Booking na ho to 6a/6b dono sach + approval status.
        cust2, conv2 = await _new_customer(s, biz, "hard6ab-none")
        cust_ids.append(cust2.id)
        r = await _turn(s, biz, cust2, conv2, "Keratin par 600 discount do")
        assert r.get("approval_pending") is True, r
        r = await _turn(s, biz, cust2, conv2, "Kya time ho sakta hai")
        assert "koi upcoming confirmed booking nahi" in r["reply"], r["reply"]
        assert "600" in r["reply"], r["reply"]
        r = await _turn(s, biz, cust2, conv2, "Kya time change ho sakta hai")
        assert "koi upcoming confirmed booking nahi" in r["reply"], r["reply"]
        assert r.get("reply_kind") != "slot_list", r
        assert len(await _pending_approvals(s, conv2)) == 1
        assert await _appointments(s, cust2) == []

    _run(_case)
