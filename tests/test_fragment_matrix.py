"""Fragment x state matrix regression (2026-12-21, areaA).

Golden sequences (test_golden_conversations.py) asal conversation ke
dirty-state raaste pakadti hain. Ye file uska doosra pehlu hai:
har pending state par har chhota adhoora jawab (fragment) — 5 states
x 9 fragments = 45 combos. Har combo me:

- greeting sawal (CLARIFY_Q) pending state par kabhi nahi (fresh par
  greeting hi sahi jawab hai),
- pending state chup-chaap reset nahi hota (assert_state_preserved),
- jahan flow asal me khatm hota hai (confirm card par Haan = booking,
  shudh Nahi = cancel) wahan wahi explicit outcome assert hota hai.

Matrix state isolation ke liye har combo ka apna fresh customer hai —
golden dirty-state niyam sequences ke liye hai, matrix state x
fragment coverage ke liye. State asal turns se banta hai (deterministic
_FailingProvider, koi real LLM nahi), bilkul golden pattern par.

Helpers golden file se import hote hain (ek hi sach: _turn/_setup/
cleanup/assert_state_preserved wahi rehte hain). Trace se mile
4 asal bug (10 combos) ke product fix 2026-12-21 ko lag chuke
hain — ab koi xfail nahi, har combo seedha pass hona chahiye.
"""
from datetime import datetime, timedelta

import pytest

try:
    from tests.test_golden_conversations import (
        CLARIFY_Q,
        IST,
        NOW,
        _WEEKDAY_NAMES,
        _appointments,
        _free_haircut_slot,
        _new_customer,
        _orders,
        _run,
        _send_capture,
        _service_id,
        _turn,
        assert_state_preserved,
        snapshot_pending,
    )
except ImportError:  # pytest prepend-import mode (tests/ sys.path par)
    from test_golden_conversations import (  # type: ignore[no-redef]
        CLARIFY_Q,
        IST,
        NOW,
        _WEEKDAY_NAMES,
        _appointments,
        _free_haircut_slot,
        _new_customer,
        _orders,
        _run,
        _send_capture,
        _service_id,
        _turn,
        assert_state_preserved,
        snapshot_pending,
    )

STATES = [
    "fresh",
    "after_service_ask",
    "after_slot_list",
    "after_confirm_card",
    "after_price_offer",
]

FRAGMENTS = ["11:00", "11:", "5 baje", "kal", "parso", "haan", "nahi", "Hair spa", "ok"]

# ---------------------------------------------------------------------------
# Expected outcome per combo. Kinds:
#   greeting       fresh par greeting sawal hi sahi hai (koi pending nahi)
#   service_list   service list dobara/aage (reply_kind service_list)
#   slot_list      slot list (reply_kind slot_list, offer zinda)
#   typed_time     offered slots se typed time match -> confirm card,
#                  match na ho to wahi list "available nahi" ke saath
#   confirm        confirm card (reply_kind confirm)
#   booking        booking pakki (Appointment row banti hai)
#   cancel         shudh mana -> cancel jawab, pending saaf, koi write nahi
#   date_ask       din-samay dobara poochha gaya (service naam ke saath)
#   price_offer    price + booking offer (marker set)
#   service_switch dusri service ka offer, wahi din (slot_list ya confirm)
#   time_date_ask  samay note karke din poochha gaya (time_cand context me)
# ---------------------------------------------------------------------------
EXPECTATIONS = {
    # fresh: koi pending nahi — samay/din/service wala fragment flow
    # shuru karega, khaali haan/ok/nahi par greeting sahi hai.
    ("fresh", "11:00"): "service_list",   # samay note, service poochho
    ("fresh", "11:"): "service_list",     # adhoora samay bhi samay hai
    ("fresh", "5 baje"): "service_list",
    ("fresh", "kal"): "service_list",     # din note, service poochho
    ("fresh", "parso"): "service_list",
    ("fresh", "haan"): "greeting",
    ("fresh", "nahi"): "greeting",
    ("fresh", "Hair spa"): "price_offer",  # akela naam = price + offer
    ("fresh", "ok"): "greeting",
    # after_service_ask: service list khuli hai, din context me hai.
    ("after_service_ask", "11:00"): "service_list",  # samay context me, list wahi
    ("after_service_ask", "11:"): "service_list",
    ("after_service_ask", "5 baje"): "service_list",
    ("after_service_ask", "kal"): "service_list",    # naya din, service dobara
    ("after_service_ask", "parso"): "service_list",
    ("after_service_ask", "haan"): "service_list",   # haan par list resume
    ("after_service_ask", "nahi"): "cancel",
    ("after_service_ask", "Hair spa"): "slot_list",  # service chuni -> slots
    ("after_service_ask", "ok"): "service_list",
    # after_slot_list: Haircut slots khule hain, proposed slot pre-armed.
    ("after_slot_list", "11:00"): "typed_time",
    ("after_slot_list", "11:"): "typed_time",
    ("after_slot_list", "5 baje"): "typed_time",
    ("after_slot_list", "kal"): "slot_list",     # naya din, wahi service
    ("after_slot_list", "parso"): "slot_list",
    ("after_slot_list", "haan"): "booking",      # list ka proposed slot pakka
    ("after_slot_list", "nahi"): "cancel",
    ("after_slot_list", "Hair spa"): "service_switch",
    ("after_slot_list", "ok"): "booking",
    # after_confirm_card: pakka samay chuna ja chuka hai, Haan/Nahi baki.
    ("after_confirm_card", "11:00"): "typed_time",   # samay badlaav
    ("after_confirm_card", "11:"): "typed_time",
    ("after_confirm_card", "5 baje"): "typed_time",
    ("after_confirm_card", "kal"): "slot_list",      # din badlaav -> nayi list
    ("after_confirm_card", "parso"): "slot_list",
    ("after_confirm_card", "haan"): "booking",
    ("after_confirm_card", "nahi"): "cancel",
    ("after_confirm_card", "Hair spa"): "service_switch",
    ("after_confirm_card", "ok"): "booking",
    # after_price_offer: Haircut price + "book kar doon?" baki hai.
    ("after_price_offer", "11:00"): "time_date_ask",  # samay note, din poochho
    ("after_price_offer", "11:"): "time_date_ask",
    ("after_price_offer", "5 baje"): "time_date_ask",
    ("after_price_offer", "kal"): "slot_list",        # din mila -> slots
    ("after_price_offer", "parso"): "slot_list",
    ("after_price_offer", "haan"): "date_ask",
    ("after_price_offer", "nahi"): "cancel",          # offer mana
    ("after_price_offer", "Hair spa"): "date_ask",    # nayi service, din poochho
    ("after_price_offer", "ok"): "date_ask",
}

# Trace se pakde gaye asal bug (findings.md) — teeno product fix
# (01 classify datetime tail, 02 confirm resume picker context,
# 03 picker time/service-switch) 2026-12-21 ko lag chuke hain,
# isliye ab koi xfail nahi: har combo seedha pass hona chahiye.
# Koi combo fail ho to wahi asal bug hai — xfail wapas mat lagao,
# product fix karo.
_KNOWN_BUGS = {}


def _params():
    params = []
    for state in STATES:
        for fragment in FRAGMENTS:
            marks = []
            reason = _KNOWN_BUGS.get((state, fragment))
            if reason:
                marks.append(pytest.mark.xfail(strict=True, reason=reason))
            params.append(
                pytest.param(state, fragment, marks=marks, id=f"{state}__{fragment}")
            )
    return params


async def _setup_state(s, biz, cust, conv, state):
    """Asal turns se state banao; (before_snapshot, info) lauta."""
    info = {}
    if state == "fresh":
        return snapshot_pending({}), info

    if state == "after_service_ask":
        # g9 wala raasta: din bola, service nahi -> service list.
        _msg, slot_ist = await _free_haircut_slot(s, biz)
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} jo bhi slot available ho")
        assert r.get("reply_kind") == "service_list", r
        ctx = r.get("pending_booking_context") or {}
        assert ctx.get("date_iso") == slot_ist.date().isoformat(), ctx
        info["setup_date"] = slot_ist.date()
        return snapshot_pending(r), info

    if state in ("after_slot_list", "after_confirm_card"):
        _msg, slot_ist = await _free_haircut_slot(s, biz)
        weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
        r = await _turn(s, biz, cust, conv, f"Agle hafte {weekday} Haircut book kar do")
        assert r.get("reply_kind") == "slot_list", r
        offer = r.get("pending_offer") or {}
        info["setup_date"] = slot_ist.date()
        info["slot_ist"] = slot_ist
        info["offer_slots"] = [
            datetime.fromisoformat(i).astimezone(IST) for i in offer.get("slots") or []
        ]
        info["proposed"] = datetime.fromisoformat(
            str(offer["proposed_starts_at"])
        ).astimezone(IST)
        if state == "after_slot_list":
            assert offer.get("confirm_ready") is False, offer
            return snapshot_pending(r), info
        r = await _turn(s, biz, cust, conv, f"{slot_ist.hour - 12}:00")
        assert r.get("reply_kind") == "confirm", r
        offer = r.get("pending_offer") or {}
        info["offer_slots"] = [
            datetime.fromisoformat(i).astimezone(IST) for i in offer.get("slots") or []
        ]
        return snapshot_pending(r), info

    if state == "after_price_offer":
        r = await _turn(s, biz, cust, conv, "Haircut ka price kya hai")
        marker = r.get("pending_booking_service") or {}
        assert marker.get("service_name") == "Haircut", marker
        return snapshot_pending(r), info

    raise AssertionError(f"unknown state {state}")


def _typed_target(fragment):
    return {"11:00": (11, 0), "11:": (11, 0), "5 baje": (17, 0)}[fragment]


@pytest.mark.parametrize("state,fragment", _params())
def test_fragment_matrix(state, fragment):
    kind = EXPECTATIONS[(state, fragment)]

    async def _case(s, biz, cust_ids):
        cust, conv = await _new_customer(s, biz, f"mx-{state}")
        cust_ids.append(cust.id)
        before, info = await _setup_state(s, biz, cust, conv, state)

        r = await _turn(s, biz, cust, conv, fragment)
        reply = r["reply"]

        # Greeting niyam: pending state par greeting sawal kabhi nahi.
        if kind == "greeting":
            assert CLARIFY_Q in reply, reply
            assert r.get("reply_kind") is None, r
            assert await _appointments(s, cust) == []
            assert await _orders(s, cust) == []
            sender = await _send_capture(s, biz, cust, conv, r)
            assert len(sender.texts) == 1 and sender.buttons == [] and sender.lists == []
            return
        assert CLARIFY_Q not in reply, reply

        if kind == "booking":
            # Flow asal me khatm: booking pakki, helper terminal par
            # nahi chalta (state khatm hona hi sahi hai).
            assert "Appointment ID" in reply, reply
            appts = await _appointments(s, cust)
            assert len(appts) == 1 and appts[0].status == "confirmed", appts
            if state == "after_confirm_card":
                assert appts[0].starts_at.astimezone(IST) == info["slot_ist"], appts
            else:  # slot list par haan/ok = proposed slot pakka
                assert appts[0].starts_at.astimezone(IST) == info["proposed"], appts
            assert await _orders(s, cust) == []
            return

        if kind == "cancel":
            # Shudh mana: pending saaf, koi write nahi.
            assert_state_preserved(before, snapshot_pending(r), reply, fragment)
            after = snapshot_pending(r)
            assert not any(after.values()), after
            assert r.get("reply_kind") is None, r
            assert await _appointments(s, cust) == []
            assert await _orders(s, cust) == []
            return

        # Baaki sab: state bacha ya aage badha hona chahiye.
        assert_state_preserved(before, snapshot_pending(r), reply, fragment)
        assert await _appointments(s, cust) == [], f"{state} x {fragment}: booking ban gayi"
        assert await _orders(s, cust) == [], f"{state} x {fragment}: order ban gaya"

        if kind == "service_list":
            assert r.get("reply_kind") == "service_list", r
            ctx = r.get("pending_booking_context") or {}
            assert ctx.get("services"), ctx
            sender = await _send_capture(s, biz, cust, conv, r)
            assert len(sender.lists) == 1 and sender.buttons == [], vars(sender)
            if state == "fresh" and fragment == "parso":
                want = (NOW.date() + timedelta(days=2)).isoformat()
                assert ctx.get("date_iso") == want, ctx
            if state == "fresh" and fragment == "kal":
                want = (NOW.date() + timedelta(days=1)).isoformat()
                assert ctx.get("date_iso") == want, ctx
            if state == "fresh" and fragment == "5 baje":
                cand = ctx.get("time_cand") or {}
                assert cand.get("hour12") == 5 and cand.get("minute") == 0, ctx
            if state == "after_service_ask" and fragment in ("11:00", "11:", "5 baje"):
                cand = ctx.get("time_cand") or {}
                want_h = 11 if fragment.startswith("11") else 5
                assert cand.get("hour12") == want_h and cand.get("minute") == 0, ctx
                # Din wahi raha jo setup me chuna tha.
                assert ctx.get("date_iso") == info["setup_date"].isoformat(), ctx
            if state == "after_service_ask" and fragment in ("kal", "parso"):
                days = 1 if fragment == "kal" else 2
                want = (NOW.date() + timedelta(days=days)).isoformat()
                assert ctx.get("date_iso") == want, ctx
            return

        if kind == "slot_list":
            if (
                r.get("reply_kind") is None
                and fragment in ("kal", "parso")
                and "Koi aur din" in reply
            ):
                # Naya din poora full hai: picker service context
                # rakhkar din dobara poochhta hai — ye bhi preserved
                # re-ask hai, reset nahi (DB bhara ho tabhi aata hai).
                ctx = r.get("pending_booking_context") or {}
                haircut_id = await _service_id(s, biz, "Haircut")
                assert int(ctx.get("service_id") or 0) == haircut_id, ctx
                return
            assert r.get("reply_kind") == "slot_list", r
            offer = r.get("pending_offer") or {}
            assert offer, r
            sender = await _send_capture(s, biz, cust, conv, r)
            assert len(sender.lists) == 1 and sender.buttons == [], vars(sender)
            if state == "after_service_ask":
                # Hair spa chuni gayi: offer usi service ka, wahi din.
                assert offer.get("service_name") == "Hair Spa", offer
                slots = [datetime.fromisoformat(i).astimezone(IST) for i in offer["slots"]]
                assert slots and all(d.date() == info["setup_date"] for d in slots), slots
            if state in ("after_slot_list", "after_confirm_card", "after_price_offer"):
                assert offer.get("service_name") == "Haircut", offer
            return

        if kind == "typed_time":
            hour, minute = _typed_target(fragment)
            matched = any(
                d.hour == hour and d.minute == minute for d in info["offer_slots"]
            )
            if matched:
                assert r.get("reply_kind") == "confirm", r
                starts = datetime.fromisoformat(
                    r["pending_action"]["arguments"]["starts_at"]
                ).astimezone(IST)
                assert starts.hour == hour and starts.minute == minute, starts
                assert starts.date() == info["setup_date"], starts
                sender = await _send_capture(s, biz, cust, conv, r)
                assert sender.button_ids() == ["confirm_yes", "show_slots", "confirm_no"], vars(sender)
            else:
                # Samay offered slots me nahi: wahi list dobara,
                # offer waisa ka waisa (state reset nahi).
                assert r.get("reply_kind") == "slot_list", r
                assert "available nahi hai" in reply, reply
                offer = r.get("pending_offer") or {}
                assert offer.get("service_name") == "Haircut", offer
            return

        if kind == "date_ask":
            assert "kaun se din" in reply.lower(), reply
            if fragment == "Hair spa":
                assert "Hair Spa" in reply, reply
            else:
                assert "Haircut" in reply, reply
            return

        if kind == "time_date_ask":
            # Samay note karke din poochha gaya: context me service +
            # time_cand, taaki din milte hi wahi samay pakka ho.
            assert "kaun se din" in reply.lower(), reply
            assert "Haircut" in reply, reply
            ctx = r.get("pending_booking_context") or {}
            haircut_id = await _service_id(s, biz, "Haircut")
            assert int(ctx.get("service_id") or 0) == haircut_id, ctx
            cand = ctx.get("time_cand") or {}
            want_h = 11 if fragment.startswith("11") else 5
            assert cand.get("hour12") == want_h and cand.get("minute") == 0, ctx
            return

        if kind == "price_offer":
            assert "₹899" in reply, reply
            assert "book kar doon" in reply, reply
            assert r.get("reply_kind") is None, r
            marker = r.get("pending_booking_service") or {}
            assert marker.get("service_name") == "Hair Spa", marker
            return

        if kind == "service_switch":
            # Dusri service boli gayi: offer nayi service ka, din wahi.
            assert r.get("reply_kind") in ("slot_list", "confirm"), r
            offer = r.get("pending_offer") or {}
            assert offer.get("service_name") == "Hair Spa", offer
            slots = [datetime.fromisoformat(i).astimezone(IST) for i in offer["slots"]]
            assert slots and all(d.date() == info["setup_date"] for d in slots), slots
            return

        raise AssertionError(f"unknown expectation kind {kind}")

    _run(_case)
