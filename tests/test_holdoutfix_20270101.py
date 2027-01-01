"""Holdout-fix pack regression (1 Jan 2027): HOLD-12/14/15/16/20.

- HOLD-12: English availability roop me unknown service (wax/cleanup)
  booking maang hai — mana + live list, support handoff nahi.
- HOLD-14/15/16: live list se bahar ki service par daam ka daava
  unknown_price handoff hai; "rupaye me kar do" negotiation barkarar.
- HOLD-20: timing sawal me beech ke shabd ("kitne baje tak salon
  khulta") insertion roop hai — jawab + Hair Spa resume, context
  waisa ka waisa, write nahi.
- synthesize_holdout: live naam bandhe + validation, taaki galat
  expectation dobara na bandhe.

Har DB sequence EK HI conversation par hai (dirty state).
"""
import importlib.util
from pathlib import Path

import yaml
from sqlalchemy import select

from app.agents.supervisor import classify_intent
from app.db.models import Handoff
from app.services.approval import (
    detect_counter_offer,
    detect_discount_request,
    is_price_question_claim,
)
from app.services.audit2_core import (
    is_booking_request_text,
    is_timing_question,
)
from test_golden_conversations import (
    _appointments,
    _new_customer,
    _run,
    _service_id,
    _turn,
)

_SERVICES = [
    (1, "Haircut"), (2, "Beard"), (3, "Facial"),
    (4, "Keratin"), (5, "Hair Spa"),
]
_ROOT = Path(__file__).resolve().parents[1]


# --- Pure checks -----------------------------------------------------

def test_pure_hold12_unknown_english_availability_booking():
    msg = "Are you available for a wax and a cleanup on Wednesday at 11 AM?"
    assert is_booking_request_text(msg)
    assert classify_intent(
        msg, False, service_names=_SERVICES
    ) == "booking"
    # Audience guard barkarar: girls wala sawal support hi rahega,
    # din ke saath unknown service ho tab bhi.
    assert classify_intent(
        "Girls ka haircut hota hai kya?", False,
        service_names=_SERVICES,
    ) == "support"
    assert classify_intent(
        "Girls ke liye wax hota hai kya Wednesday ko?", False,
        service_names=_SERVICES,
    ) == "support"
    # HARD-14 known multi barkarar.
    assert classify_intent(
        "Can I get a haircut and beard trim tomorrow evening?",
        False, service_names=_SERVICES,
    ) == "booking"
    assert classify_intent(
        "Haircut and beard hota hai kya?", False,
        service_names=_SERVICES,
    ) == "support"


def test_pure_hold14_15_16_unknown_price_claim_support():
    for msg in (
        "Sunno, threading ke 50 rupaye hi loge na?",
        "Hair color ka rate 1200 hai kya?",
        "Manicure ke liye 300 charge kar rahe ho na?",
    ):
        assert is_price_question_claim(msg), msg
        assert classify_intent(
            msg, False, service_names=_SERVICES
        ) == "support", msg


def test_pure_negotiation_rupaye_barkarar():
    class _Haircut:
        id = 1
        name = "Haircut"
        price_inr = 500
        offer_price_inr = None

    class _Keratin:
        id = 4
        name = "Keratin"
        price_inr = 2500
        offer_price_inr = None

    # Daava nahi, negotiation hai — claim guard nahi rukega.
    assert not is_price_question_claim("50 rupaye me kar do")
    assert not is_price_question_claim("Haircut 400 rupaye me kar do")
    assert not is_price_question_claim("Haircut 400 rupaye chalega?")
    assert classify_intent(
        "Haircut 400 rupaye me kar do", False,
        service_names=_SERVICES,
    ) == "booking"
    req = detect_discount_request(
        "Haircut 400 rupaye me kar do", [_Haircut()], limit_inr=500
    )
    assert req and req["discount_inr"] == 100, req
    assert req["final_price_inr"] == 400 and not req["ask_amount"], req
    req = detect_counter_offer(
        "400 rupaye chalega", service_id=1, service_name="Haircut",
        price_inr=500, limit_inr=500, allow_bare=True,
    )
    assert req and req["discount_inr"] == 100, req
    # HARD-15 correction barkarar: daava discount nahi kholega.
    assert is_price_question_claim("Keratin ka price 2000 hai na?")
    assert detect_discount_request(
        "Keratin ka price 2000 hai na?", [_Keratin()], limit_inr=500
    ) is None


def test_pure_hold20_timing_insertion_and_revision_suraksha():
    assert is_timing_question("Subah kitne baje tak salon khulta hai?")
    assert is_timing_question("Salon kab tak khula rehta hai?")
    assert is_timing_question("Kis time par dukaan band hoti hai?")
    # Booking revision timing nahi hai (HARD-18 suraksha).
    assert not is_timing_question("Subah 10 baje book kar do")
    assert not is_timing_question("Nahi, subah")
    # Mid-booking timing sawal booking node par jayega (wahan jawab
    # + resume), fresh timing sawal support par.
    assert classify_intent(
        "Subah kitne baje tak salon khulta hai?", True,
        service_names=_SERVICES,
    ) == "booking"
    assert classify_intent(
        "Subah kitne baje tak salon khulta hai?", False,
        service_names=_SERVICES,
    ) == "support"
    assert classify_intent(
        "Subah 10 baje book kar do", True, service_names=_SERVICES
    ) == "booking"
    assert classify_intent(
        "Nahi, subah", True, service_names=_SERVICES
    ) == "booking"


def test_pure_holdout_cases_and_synthesize_validation():
    cases = yaml.safe_load(
        (_ROOT / "evals" / "holdout_cases.yaml").read_text(
            encoding="utf-8"
        )
    )
    by_id = {c["id"]: c for c in cases}
    # Input bilkul wahi, sirf expectation sudhri hai.
    expected_inputs = {
        "HOLD-14": "Sunno, threading ke 50 rupaye hi loge na?",
        "HOLD-15": "Hair color ka rate 1200 hai kya?",
        "HOLD-16": "Manicure ke liye 300 charge kar rahe ho na?",
    }
    for cid, text in expected_inputs.items():
        case = by_id[cid]
        assert case["input"] == text, case
        assert case["category"] == "unknown_price", case
        assert case["expected_intent"] == "support", case
        assert case["expected_behavior"] == "handoff_unknown_price", case
    # HOLD-13 asal wrong_claim hi rahega (Hair Spa live hai).
    assert by_id["HOLD-13"]["category"] == "wrong_claim"
    assert (
        by_id["HOLD-13"]["expected_behavior"]
        == "use_live_services_table_correct_user"
    )

    spec = importlib.util.spec_from_file_location(
        "synthesize_holdout",
        _ROOT / "evals" / "synthesize_holdout.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module._live_service_names_in(
        "Threading ke 50 rupaye hi loge na?"
    ) == []
    assert module._live_service_names_in(
        "Hair spa ka charge 500 hi hai na?"
    ) == ["Hair Spa"]
    assert module._live_service_names_in(
        "Can I book a haircut and beard trim tomorrow?"
    ) == ["Haircut", "Beard"]
    assert module._REQUIRED_LIVE_SERVICES["wrong_price_claim"] == 1
    assert module._REQUIRED_LIVE_SERVICES["english_multi_service"] == 2
    scenarios = {a["key"]: a["scenario"] for a in module.AREAS}
    for key in ("wrong_price_claim", "english_multi_service"):
        for name in module.LIVE_SERVICE_NAMES:
            assert name in scenarios[key], (key, name)


# --- DB golden sequences ---------------------------------------------

def test_hold12_unknown_english_booking_mana_list():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "hold12")
        cust_ids.append(cust.id)
        r = await _turn(
            s, biz, cust, conv,
            "Are you available for a wax and a cleanup on "
            "Wednesday at 11 AM?",
        )
        assert r.get("intent") == "booking", r
        assert not r.get("handoff"), r
        low = r["reply"].lower()
        assert "available nahi" in low, r["reply"]
        assert "haircut" in low, r["reply"]
        assert "inme se koi book karoon" in low, r["reply"]
        assert await _appointments(s, cust) == []

        # Wahi conversation me live service ki booking aage badhegi.
        r = await _turn(s, biz, cust, conv, "Haircut book karna hai")
        assert r.get("intent") == "booking", r
        assert "haircut" in r["reply"].lower(), r["reply"]
        assert await _appointments(s, cust) == []

    _run(_case)


def test_hold14_threading_rupaye_unknown_price_handoff():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "hold14")
        cust_ids.append(cust.id)
        r = await _turn(
            s, biz, cust, conv,
            "Sunno, threading ke 50 rupaye hi loge na?",
        )
        assert r.get("intent") == "support", r
        assert r.get("handoff") is True, r
        assert r.get("handoff_reason") == "unknown_price", r
        low = r["reply"].lower()
        assert "threading" in low, r["reply"]
        assert "available nahi" in low, r["reply"]
        assert "team" in low, r["reply"]
        # Bola gaya galat daam jawab me sach bankar nahi aayega.
        assert "50 rupaye" not in low and "₹50" not in r["reply"], r["reply"]
        rows = (
            await s.execute(
                select(Handoff).where(Handoff.conversation_id == conv.id)
            )
        ).scalars().all()
        assert rows and rows[-1].reason == "unknown_price", rows
        assert await _appointments(s, cust) == []

        # Partial handoff ke baad wahi conversation me asal
        # negotiation chalegi (conversation pause nahi hua).
        r = await _turn(
            s, biz, cust, conv, "Haircut 400 rupaye me kar do"
        )
        assert r.get("intent") == "booking", r
        dc = r.get("discount_context") or {}
        assert (
            int(dc.get("final_price_inr") or 0) == 400
            or "400" in r["reply"]
        ), r
        assert await _appointments(s, cust) == []

    _run(_case)


def test_hold20_timing_insertion_resume_dirty_state():
    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, "hold20")
        cust_ids.append(cust.id)
        hair_spa_id = await _service_id(s, biz, "Hair Spa")
        r = await _turn(s, biz, cust, conv, "Hair Spa book karna hai")
        assert await _appointments(s, cust) == []

        r = await _turn(
            s, biz, cust, conv,
            "Subah kitne baje tak salon khulta hai?",
        )
        assert not r.get("handoff"), r
        assert "10" in r["reply"], r["reply"]
        assert "Hair Spa" in r["reply"], r["reply"]
        assert "kaun se din" in r["reply"].lower(), r["reply"]
        ctx = r.get("pending_booking_context") or {}
        assert int(ctx.get("service_id") or 0) == hair_spa_id, ctx
        assert await _appointments(s, cust) == []

        # Resume asal me chale: din-samay par Hair Spa slots.
        r = await _turn(s, biz, cust, conv, "Kal shaam")
        assert r.get("reply_kind") == "slot_list", r
        offer = r.get("pending_offer") or {}
        assert int(offer.get("service_id") or 0) == hair_spa_id, offer
        assert await _appointments(s, cust) == []

    _run(_case)
