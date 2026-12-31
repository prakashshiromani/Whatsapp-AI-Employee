"""Bas-loop golden (31 Dec 2026 screenshot, Shivam).

Screenshot sequence EK HI conversation par: Hello -> Appointment ->
Kal sham ko -> list se Beard Trim -> list se "Bas, aage badho" ->
slots aane chahiye, wahi add-on message repeat NAHI.

Asal WhatsApp list reply: reply_id "service_0" (worker
build_service_row_id(0) bhejta hai), body sirf title
"Bas, aage badho". Purane golden test service_tap_id="addon_done"
bhejhte the — wo id asal me kabhi aata hi nahi, isliye loop pakda
nahi gaya. Ye test asal id bhejta hai.

Saath me: "Pichhli baar..." sujhaav line sirf pehli service list
par, add-on list par repeat nahi; typed "Bas" aur dusri service
add karna toote nahi.
"""
from datetime import timedelta

from app.channels.whatsapp import build_service_row_id
from test_golden_conversations import (
    CLARIFY_Q,
    NOW,
    _appointments,
    _drop_created_service,
    _ensure_beard_service,
    _new_customer,
    _run,
    _send_capture,
    _service_id,
    _turn,
)


def _date_message() -> str:
    """Screenshot wala "Kal sham ko"; kal Sunday (band) ho to agla
    khula din wahi sham wale shabdon me (test din par nirbhar na ho)."""
    tomorrow = NOW.date() + timedelta(days=1)
    if tomorrow.weekday() == 6:
        return "Agle hafte somwar sham ko"
    return "Kal sham ko"


def test_bas_list_tap_service0_slots_no_loop():
    async def _case(s, biz, cust_ids):
        beard, created_id = await _ensure_beard_service(s, biz)
        # Memory sujhaav ON + pasand Hair Spa (screenshot wali haalat).
        settings = dict(biz.settings or {})
        ai = dict(settings.get("ai") or {})
        old_memory = ai.get("memory")
        ai["memory"] = True
        settings["ai"] = ai
        biz.settings = settings
        await s.commit()
        try:
            cust, conv = await _new_customer(s, biz, "basloop")
            cust_ids.append(cust.id)
            hair_spa_id = await _service_id(s, biz, "Hair Spa")
            cust.preferences = {
                "memory": {
                    "preferred_service": {"id": hair_spa_id, "name": "Hair Spa"},
                    "bookings_count": 1,
                }
            }
            await s.commit()

            r = await _turn(s, biz, cust, conv, "Hello")
            assert CLARIFY_Q in r["reply"], r["reply"]

            r = await _turn(s, biz, cust, conv, "Appointment")
            assert CLARIFY_Q not in r["reply"], r["reply"]

            r = await _turn(s, biz, cust, conv, _date_message())
            assert r.get("reply_kind") == "service_list", r
            sender = await _send_capture(s, biz, cust, conv, r)
            assert len(sender.lists) == 1, vars(sender)
            _wa, body, sections = sender.lists[0]
            # Pehli list par sujhaav line ek baar aati hai.
            assert "Pichhli baar aapne" in body, body
            row_ids = [row["id"] for sec in sections for row in sec["rows"]]
            assert build_service_row_id(int(beard.id)) in row_ids, row_ids

            # List se Beard Trim chuna (asal list reply: title + id).
            r = await _turn(
                s, biz, cust, conv, beard.name,
                service_tap_id=build_service_row_id(int(beard.id)),
            )
            assert r.get("reply_kind") == "service_list", r
            assert "Kuch aur add karein" in r["reply"], r["reply"]
            ctx = r.get("pending_booking_context") or {}
            assert ctx.get("kind") == "addon_choice", ctx
            sender = await _send_capture(s, biz, cust, conv, r)
            assert len(sender.lists) == 1, vars(sender)
            _wa, body, sections = sender.lists[0]
            # Add-on list par sujhaav line repeat NAHI hoti.
            assert "Pichhli baar" not in body, body
            rows = [row for sec in sections for row in sec["rows"]]
            bas_rows = [row for row in rows if row["title"].startswith("Bas")]
            assert len(bas_rows) == 1, rows
            # Asal WhatsApp id service_0 hai, addon_done nahi.
            assert bas_rows[0]["id"] == "service_0", bas_rows

            # List se "Bas, aage badho" — slots aane chahiye, wahi
            # add-on message repeat nahi (screenshot wala loop).
            r = await _turn(
                s, biz, cust, conv, "Bas, aage badho",
                service_tap_id=bas_rows[0]["id"],
            )
            assert "Kuch aur add karein" not in r["reply"], r["reply"]
            assert r.get("reply_kind") == "slot_list", r
            assert r.get("pending_offer"), r
            assert r["pending_offer"].get("slots"), r["pending_offer"]
            assert await _appointments(s, cust) == []
        finally:
            settings = dict(biz.settings or {})
            ai = dict(settings.get("ai") or {})
            if old_memory is None:
                ai.pop("memory", None)
            else:
                ai["memory"] = old_memory
            settings["ai"] = ai
            biz.settings = settings
            await s.commit()
            await _drop_created_service(s, created_id)

    _run(_case)


def test_typed_bas_and_add_second_service_still_work():
    """Regression: dusri service add + typed "Bas" (bina tap) slots par."""

    async def _case(s, biz, cust_ids):
        beard, created_id = await _ensure_beard_service(s, biz)
        try:
            cust, conv = await _new_customer(s, biz, "basloop-typed")
            cust_ids.append(cust.id)
            haircut_id = await _service_id(s, biz, "Haircut")

            r = await _turn(s, biz, cust, conv, "Appointment")
            r = await _turn(s, biz, cust, conv, _date_message())
            assert r.get("reply_kind") == "service_list", r

            r = await _turn(
                s, biz, cust, conv, "Haircut",
                service_tap_id=build_service_row_id(haircut_id),
            )
            assert "Kuch aur add karein" in r["reply"], r["reply"]

            # Dusri service list se add karo — loop khula rahe.
            r = await _turn(
                s, biz, cust, conv, beard.name,
                service_tap_id=build_service_row_id(int(beard.id)),
            )
            ctx = r.get("pending_booking_context") or {}
            assert ctx.get("kind") == "addon_choice", ctx
            assert ctx.get("service_ids") == [haircut_id, int(beard.id)], ctx

            # Typed "Bas" — tap nahi, phir bhi slots par jaye.
            r = await _turn(s, biz, cust, conv, "Bas")
            assert "Kuch aur add karein" not in r["reply"], r["reply"]
            assert r.get("reply_kind") in ("slot_list", "confirm"), r
            assert await _appointments(s, cust) == []
        finally:
            await _drop_created_service(s, created_id)

    _run(_case)
