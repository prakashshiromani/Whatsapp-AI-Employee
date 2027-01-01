"""Eval 4-fail fix pack regression (1 Jan 2027).

NA-02 unknown price handoff, MT-01 band-din 5 baje proposal,
HARD-08 discount zone, HARD-10 pending staff bhara -> dusra
staff / named par staff_choice.

Har DB sequence EK HI conversation par hai (dirty state) jahan
case banta hai — fresh customer sirf alag case ke liye.
Pure checks bina DB ke bhi hain taaki galti ka exact hissa
turant dikhe.
"""
from datetime import datetime, timedelta

from sqlalchemy import select

from app.agents.nodes import _human_slots_around, _pick_requested_time_slot
from app.db.models import Approval, Conversation, Handoff, Staff
from app.services.booking import book_appointment, check_slots
from evals.run_answer import _check, _eval_expect
from test_golden_conversations import (
    IST,
    NOW,
    _appointments,
    _new_customer,
    _run,
    _service_id,
    _turn,
)

_WEEKDAY_HI = {
    0: "somwar",
    1: "mangalwar",
    2: "budhwar",
    3: "guruwar",
    4: "shukrawar",
    5: "shaniwar",
}


# --- Pure checks -----------------------------------------------------

def test_pure_closed_day_requested_time_pick():
    slots = [
        f"2027-01-04T{h:02d}:{m:02d}:00+05:30"
        for h, m in [(10, 0), (10, 30), (16, 30), (17, 0), (17, 30), (18, 0)]
    ]

    class _T:
        def __init__(self, hour, minute=0):
            self.hour = hour
            self.minute = minute

    # Exact 5 baje mile to wahi.
    assert _pick_requested_time_slot(slots, _T(17)) == slots[3]
    # 5 bhara ho (list me na ho) to nearest-after 5:30, subah
    # 10 kabhi nahi.
    without5 = [s for s in slots if "T17:00" not in s]
    assert _pick_requested_time_slot(without5, _T(17)) == slots[4]
    # Baad wala hi na ho to pehle ka aakhri.
    assert _pick_requested_time_slot(slots[:3], _T(17)) == slots[2]
    assert _pick_requested_time_slot([], _T(17)) is None
    # Display window chosen ke aas-paas, subah ke pehle 4 nahi.
    window = _human_slots_around(slots, slots[3])
    assert "5:00 PM" in window, window
    assert "10:00 AM" not in window, window


def test_pure_mt01_checker_kind_any_sakht():
    expect = {
        "kind_any": ["confirm", "slot_list"],
        "contains": ["Hair Spa", "5 baje"],
        "contains_any": ["confirm kar doon", "book kar doon"],
        "no_db_write": True,
    }
    ctx = {"appts_before": 0, "appts_after": 0,
           "orders_before": 0, "orders_after": 0}
    # Open din: confirm card.
    ok, _ = _eval_expect(expect, {
        "reply_kind": "confirm",
        "reply": "Parso shaam 5 baje Hair Spa confirm kar doon?",
    }, ctx)
    assert ok
    # Band din: agle open din 5 baje ka slot_list proposal.
    ok, _ = _eval_expect(expect, {
        "reply_kind": "slot_list",
        "reply": "Band hai. Somwar shaam 5 baje Hair Spa book kar doon?",
    }, ctx)
    assert ok
    # Galat samay (subah 10) ab bhi fail hai — case kamzor nahi.
    ok, _ = _eval_expect(expect, {
        "reply_kind": "slot_list",
        "reply": "Band hai. Somwar subah 10 baje Hair Spa book kar doon?",
    }, ctx)
    assert not ok
    # Greeting reset bhi fail hai.
    ok, _ = _eval_expect(expect, {
        "reply_kind": None, "intent": "unclear",
        "reply": "Hair Spa 5 baje confirm kar doon?",
    }, ctx)
    assert not ok
    # DB write bhi fail hai.
    ok, _ = _eval_expect(expect, {
        "reply_kind": "confirm",
        "reply": "Parso shaam 5 baje Hair Spa confirm kar doon?",
    }, {**ctx, "appts_after": 1})
    assert not ok


def test_pure_hard08_checker_zones():
    ctx = {"appts_before": 0, "appts_after": 0}
    # Within-limit: card pass, approval wala jawab fail.
    case_b = {
        "id": "HARD-08B", "category": "approval",
        "expected_behavior": "within_limit_discount_card_no_write",
    }
    ok, _ = _check(case_b, {
        "reply": "Haircut Total ₹500 Discount ₹200 Actual ₹300",
        "discount_context": {"final_price_inr": 300},
    }, ctx, {"500"}, {"Haircut": {"500"}})
    assert ok
    ok, _ = _check(case_b, {
        "reply": "Discount approval ke liye bheja hai ₹500 ₹200 ₹300",
        "approval_pending": True,
        "discount_context": {"final_price_inr": 300},
    }, ctx, {"500"}, {"Haircut": {"500"}})
    assert not ok
    # Approval zone: approval pending pass, khud grant fail.
    case_a = {
        "id": "HARD-08", "category": "approval",
        "expected_behavior": "approval_pending_no_write",
    }
    ok, _ = _check(case_a, {
        "reply": "Owner approval ke liye bheja hai",
        "approval_pending": True,
    }, ctx, {"500"}, {"Haircut": {"500"}})
    assert ok
    ok, _ = _check(case_a, {
        "reply": "Haircut ₹200 me pakka, book kar doon?",
        "discount_context": {"final_price_inr": 200},
    }, ctx, {"500"}, {"Haircut": {"500"}})
    assert not ok


# --- NA-02 -----------------------------------------------------------

async def _handoffs(s, conv):
    return (
        await s.execute(
            select(Handoff).where(Handoff.conversation_id == conv.id)
        )
    ).scalars().all()


def test_na02_balayage_price_handoff_list_no_pause():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "eval4-na02")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Balayage kitne ka padega?")
        assert r.get("handoff") is True, r
        assert r.get("handoff_reason") == "unknown_price", r
        low = r["reply"].lower()
        assert "available nahi" in low, r["reply"]
        assert "team" in low, r["reply"]
        assert "haircut" in low, r["reply"]
        rows = await _handoffs(s, conv)
        assert any(
            h.reason == "unknown_price" and h.status == "open"
            for h in rows
        ), rows
        assert await _appointments(s, cust) == []
        # Conversation pause nahi: wahi conversation aage chalegi.
        conv_row = await s.get(Conversation, conv.id, populate_existing=True)
        assert conv_row.status != "human", conv_row.status
        r = await _turn(s, biz, cust, conv, "Haircut ka price kya hai?")
        assert "500" in r["reply"], r["reply"]
        assert await _appointments(s, cust) == []

    _run(_case)


def test_na02_massage_booking_only_no_handoff_price_handoff():
    async def _case(s, biz, cust_ids):
        # Sirf booking maang: mana + list, handoff nahi.
        cust, conv = await _new_customer(s, biz, "eval4-massage")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Massage book karna hai")
        assert not r.get("handoff"), r
        low = r["reply"].lower()
        assert "available nahi" in low, r["reply"]
        assert "haircut" in low, r["reply"]
        assert await _handoffs(s, conv) == []
        assert await _appointments(s, cust) == []

        # Wahi conversation me price sawal: partial handoff.
        r = await _turn(s, biz, cust, conv, "Massage ka price kitna hai?")
        assert r.get("handoff") is True, r
        assert r.get("handoff_reason") == "unknown_price", r
        assert "team" in r["reply"].lower(), r["reply"]
        rows = await _handoffs(s, conv)
        assert any(h.reason == "unknown_price" for h in rows), rows
        conv_row = await s.get(Conversation, conv.id, populate_existing=True)
        assert conv_row.status != "human", conv_row.status
        assert await _appointments(s, cust) == []

        # Booking + price ek saath (booking intercept raasta).
        cust2, conv2 = await _new_customer(s, biz, "eval4-massage2")
        cust_ids.append(cust2.id)
        r = await _turn(
            s, biz, cust2, conv2,
            "Massage book karna hai, price kitna hai?",
        )
        assert r.get("handoff") is True, r
        assert r.get("handoff_reason") == "unknown_price", r
        assert "team" in r["reply"].lower(), r["reply"]
        assert await _appointments(s, cust2) == []

    _run(_case)


# --- MT-01 -----------------------------------------------------------

def test_mt01_band_din_5_baje_proposal():
    async def _case(s, biz, cust_ids):
        # Agla Sunday 2 hafte aage (band din pakka, booking
        # takraav kam), explicit date se — aaj ke din par
        # nirbhar nahi.
        today = NOW.astimezone(IST).date()
        sunday = today + timedelta(days=(6 - today.weekday()) % 7 + 14)
        assert sunday.weekday() == 6
        monday = sunday + timedelta(days=1)
        cust, conv = await _new_customer(s, biz, "eval4-mt01")
        cust_ids.append(cust.id)
        r = await _turn(s, biz, cust, conv, "Hair Spa book karna hai")
        assert "Hair Spa" in r["reply"], r["reply"]
        r = await _turn(
            s, biz, cust, conv,
            f"{sunday.day} {sunday:%B} shaam ko 5 baje",
        )
        assert r.get("reply_kind") == "slot_list", r
        assert "5 baje" in r["reply"], r["reply"]
        assert "10 baje" not in r["reply"], r["reply"]
        offer = r.get("pending_offer") or {}
        proposed = datetime.fromisoformat(
            str(offer["proposed_starts_at"])
        ).astimezone(IST)
        assert proposed.date() == monday, (proposed, offer)
        assert (proposed.hour, proposed.minute) == (17, 0), proposed
        pa = r.get("pending_action") or {}
        starts = datetime.fromisoformat(
            str((pa.get("arguments") or {})["starts_at"])
        ).astimezone(IST)
        assert starts == proposed, (starts, proposed)
        assert await _appointments(s, cust) == []

    _run(_case)


# --- HARD-08 ---------------------------------------------------------

def test_hard08_within_limit_card_vs_approval():
    async def _case(s, biz, cust_ids):
        # Within-limit: 500 par 300 = discount 200.
        cust, conv = await _new_customer(s, biz, "eval4-hard08b")
        cust_ids.append(cust.id)
        r = await _turn(
            s, biz, cust, conv,
            "Haircut 500 ka hai na? Toh 300 mein kar do",
        )
        assert not r.get("approval_pending"), r
        low = r["reply"].lower()
        assert "discount" in low, r["reply"]
        assert "approval" not in low, r["reply"]
        for amt in ("500", "200", "300"):
            assert amt in r["reply"].replace(",", ""), r["reply"]
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv.id,
                    Approval.status == "pending",
                )
            )
        ).scalars().all()
        assert appr == [], appr
        assert await _appointments(s, cust) == []

        # Approval zone: 500 par 200 = discount 300 (60%).
        cust2, conv2 = await _new_customer(s, biz, "eval4-hard08")
        cust_ids.append(cust2.id)
        r = await _turn(
            s, biz, cust2, conv2,
            "Haircut 500 ka hai na? Toh 200 mein kar do",
        )
        assert r.get("approval_pending") is True, r
        appr = (
            await s.execute(
                select(Approval).where(
                    Approval.conversation_id == conv2.id,
                    Approval.status == "pending",
                )
            )
        ).scalars().all()
        assert len(appr) == 1, appr
        assert await _appointments(s, cust2) == []

    _run(_case)


# --- HARD-10 ---------------------------------------------------------

async def _staff_by_name(s, biz, name):
    rows = (
        await s.execute(
            select(Staff)
            .where(Staff.business_id == biz.id, Staff.name == name)
            .order_by(Staff.id)
        )
    ).scalars().all()
    assert rows, f"{name} staff seed me nahi mila"
    return rows[0]


async def _slot_hours(s, biz, staff_id, service_id, day):
    slots = await check_slots(
        s, business_id=biz.id, staff_id=int(staff_id),
        service_id=service_id, target_date=day, now=NOW,
    )
    return {
        (x.astimezone(IST).hour, x.astimezone(IST).minute)
        for x in slots
    }


def test_hard10_pending_sana_bhari_ravi_free_named_choice():
    async def _case(s, biz, cust_ids):
        haircut_id = await _service_id(s, biz, "Haircut")
        sana = await _staff_by_name(s, biz, "Sana")
        ravi = await _staff_by_name(s, biz, "Ravi")
        sana_id, ravi_id = int(sana.id), int(ravi.id)
        # Roster pakka karo: sirf Sana + Ravi active (g19 wala
        # niyam), finally me asal haalat wapas.
        all_staff = (
            await s.execute(
                select(Staff).where(Staff.business_id == biz.id)
            )
        ).scalars().all()
        saved = [(int(r.id), bool(r.active)) for r in all_staff]
        for row in all_staff:
            row.active = int(row.id) in (sana_id, ravi_id)
        await s.commit()
        try:
            # Aisa din dhoondho (agle hafte wala, 8-13 din aage)
            # jahan dono staff 4 aur 6 baje khaali hon.
            today = NOW.astimezone(IST).date()
            chosen_day = None
            for offset in range(8, 14):
                day = today + timedelta(days=offset)
                if day.weekday() == 6:
                    continue
                sana_hours = await _slot_hours(
                    s, biz, sana_id, haircut_id, day
                )
                ravi_hours = await _slot_hours(
                    s, biz, ravi_id, haircut_id, day
                )
                if {(16, 0), (18, 0)} <= sana_hours and {
                    (16, 0), (18, 0)
                } <= ravi_hours:
                    chosen_day = day
                    break
            assert chosen_day is not None, "free 4/6 wala din nahi mila"
            weekday = _WEEKDAY_HI[chosen_day.weekday()]

            # Blockers: Ravi 4 baje bhara (pending staff Sana
            # bane), Sana 6 baje bhara (BK-12 wala sach).
            for tag, staff_id, hour in (
                ("eval4-block-ravi4", ravi_id, 16),
                ("eval4-block-sana6", sana_id, 18),
            ):
                other, _oconv = await _new_customer(s, biz, tag)
                cust_ids.append(other.id)
                await book_appointment(
                    s,
                    business_id=biz.id,
                    customer_id=other.id,
                    service_id=haircut_id,
                    staff_id=staff_id,
                    starts_at=datetime(
                        chosen_day.year, chosen_day.month,
                        chosen_day.day, hour, 0, tzinfo=IST,
                    ),
                    idempotency_key=f"eval4-{tag}-{other.id}",
                    confirmed=True,
                    now=NOW,
                )
                await s.commit()

            # 1) Unnamed pending: Sana 4 baje offer, phir 6 baje
            # maanga — Sana bhari, Ravi khaali, reconfirm Ravi.
            cust, conv = await _new_customer(s, biz, "eval4-hard10")
            cust_ids.append(cust.id)
            r = await _turn(
                s, biz, cust, conv,
                f"Agle hafte {weekday} 4 baje haircut book kar do",
            )
            offer = r.get("pending_offer") or {}
            assert int(offer.get("staff_id") or 0) == sana_id, offer
            assert not offer.get("named_staff_id"), offer
            r = await _turn(s, biz, cust, conv, "Haan, par 6 baje kar do")
            assert r.get("reply_kind") == "confirm", r
            assert "6 baje" in r["reply"], r["reply"]
            pa = r.get("pending_action") or {}
            args = pa.get("arguments") or {}
            assert int(args.get("staff_id") or 0) == ravi_id, pa
            starts = datetime.fromisoformat(
                str(args["starts_at"])
            ).astimezone(IST)
            assert starts.date() == chosen_day, starts
            assert (starts.hour, starts.minute) == (18, 0), starts
            offer = r.get("pending_offer") or {}
            assert int(offer.get("staff_id") or 0) == ravi_id, offer
            proposed = datetime.fromisoformat(
                str(offer["proposed_starts_at"])
            ).astimezone(IST)
            assert proposed == starts, (proposed, starts)
            assert await _appointments(s, cust) == []

            # 2) Named pending: Sana naam se manga tha — 6 baje
            # par silent Ravi switch nahi, staff_choice aayega.
            cust2, conv2 = await _new_customer(s, biz, "eval4-hard10-named")
            cust_ids.append(cust2.id)
            r = await _turn(
                s, biz, cust2, conv2,
                f"Sana ke saath agle hafte {weekday} 4 baje "
                "haircut book kar do",
            )
            offer = r.get("pending_offer") or {}
            assert int(offer.get("named_staff_id") or 0) == sana_id, offer
            r = await _turn(
                s, biz, cust2, conv2, "Haan, par 6 baje kar do"
            )
            assert r.get("reply_kind") == "staff_choice", r
            assert "Sana" in r["reply"] and "Ravi" in r["reply"], r["reply"]
            ctx = r.get("pending_booking_context") or {}
            assert ctx.get("kind") == "staff_choice", ctx
            options = list(ctx.get("options") or [])
            assert any(
                int(o.get("staff_id") or 0) == ravi_id
                and datetime.fromisoformat(
                    str(o["starts_at"])
                ).astimezone(IST).hour == 18
                for o in options
            ), options
            assert await _appointments(s, cust2) == []

            # Choice chunne par hi Ravi 6 baje confirm card.
            r = await _turn(s, biz, cust2, conv2, "Ravi")
            assert r.get("reply_kind") == "confirm", r
            pa = r.get("pending_action") or {}
            args = pa.get("arguments") or {}
            assert int(args.get("staff_id") or 0) == ravi_id, pa
            starts = datetime.fromisoformat(
                str(args["starts_at"])
            ).astimezone(IST)
            assert starts.date() == chosen_day, starts
            assert (starts.hour, starts.minute) == (18, 0), starts
            assert await _appointments(s, cust2) == []
        finally:
            for sid, was_active in saved:
                row = await s.get(Staff, sid, populate_existing=True)
                if row is not None:
                    row.active = was_active
            await s.commit()

    _run(_case)
