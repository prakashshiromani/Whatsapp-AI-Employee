"""State x Intent matrix regression tests (2026-12-21, Prakash ki maang).

Problem: engine ke bug phone par tab dikhte the jab asal conversation
purana pending state carry karti thi. Har bug ek missing
state x message cell tha (latest Q47: negotiation state me
"Appointment ID 8 cancel kar do" -> bot ne request band ki,
appointment nahi). Golden tests kuch sequences band karte hain;
ye file poora matrix band karti hai: har reachable pending state
x har customer intent, har cell me reply + DB sach + state-after.

Design niyam (spec-matrix-v1.md me poora reasoning):
- Cells DATA hain (neeche registry). Naya state ya intent aaye to
  pehle registry me row/column + cells, phir feature ship hoga.
- Har cell fresh customer par state REAL turns se banata hai aur
  state predicate assert karta hai (haath se forged state nahi).
- Har turn ke baad INVARIANTS chalte hain: reply ka daava DB sach
  se milna chahiye (cancel bola to DB cancelled; price bola to
  services/approved price; booking bani to price snapshot sahi).
- LLM _FailingProvider se band hai (golden harness jaisa) — sirf
  deterministic raaste test hote hain. LLM-wale raaste is file ke
  bahar hain (evals/ unhe napte hain).
- Q47/Q49 contract cells explicit-ID cancel aur price snapshot ko
  band karte hain; ye file delta-q47 PC write ke BAAD chalegi.

Run (poora matrix): ..\\.venv\\Scripts\\python.exe -m pytest tests/test_state_intent_matrix.py -q
Run (core tier, har proof gate): ..\\.venv\\Scripts\\python.exe -m pytest tests/test_state_intent_matrix.py -q -m matrix_core
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# ------------------------------------------------------------------
# Category config (golden _CATEGORY_CFG ka vistaar; prices seed sach)
# Discount limit server-side default 10% (approval.discount_limit_percent).
# ------------------------------------------------------------------
CATS = {
    "salon": {
        "booking_type": True,
        # Money templates main_price par bane hain — slot/price
        # builders bhi main service par honge, warna explicit_final
        # jaisi cells builder service (500) par target 1900 ko
        # approval samajh baithti thi (matrix design flaw, 21 Dec).
        "slot_service": "Keratin", "slot_price": 2500,
        "main_service": "Keratin", "main_price": 2500,
        "second_service": "Hair Spa", "second_price": 899,
        "price_msg": "Keratin ka price kya hai", "price_text": "2500",
        "info_msg": "keratin kya hota hai",
        "order_msg": "Keratin ke saath hair spa bhi add kar do",
        "order_total": 3399, "order_total_text": "3,399",
        "order_add_msg": "Hair Spa bhi add kar do",
        "services": {"Haircut": 500, "Beard": 200, "Facial": 800,
                     "Keratin": 2500, "Hair Spa": 899},
    },
    "clinic": {
        "booking_type": True,
        "slot_service": "X Ray", "slot_price": 1200,
        "main_service": "X Ray", "main_price": 1200,
        "second_service": "Blood Test", "second_price": 600,
        "price_msg": "X Ray ka price kya hai", "price_text": "1200",
        "info_msg": "blood test kya hota hai",
        "order_msg": "Doctor Consultation ke saath blood test bhi add kar do",
        "order_total": 1400, "order_total_text": "1,400",
        "order_add_msg": "Blood Test bhi add kar do",
        "services": {"Doctor Consultation": 800, "Blood Test": 600, "X Ray": 1200},
    },
    "coaching": {
        "booking_type": True,
        "slot_service": "Maths Course", "slot_price": 5000,
        "main_service": "Maths Course", "main_price": 5000,
        "second_service": "Science Course", "second_price": 4500,
        "price_msg": "Maths Course ka price kya hai", "price_text": "5000",
        "info_msg": "science course kya hota hai",
        "order_msg": "Maths Course ke saath science course bhi add kar do",
        "order_total": 9500, "order_total_text": "9,500",
        "order_add_msg": "Science Course bhi add kar do",
        "services": {"Maths Course": 5000, "Science Course": 4500,
                     "English Course": 4000},
    },
    "kirana": {
        "booking_type": False,
        "slot_service": None, "slot_price": None,
        "main_service": "Atta", "main_price": 450,
        "second_service": "Chawal", "second_price": 650,
        "price_msg": "Atta ka price kya hai", "price_text": "450",
        "info_msg": "atta kya hota hai",
        "order_msg": "Atta ke saath chawal bhi add kar do",
        "order_total": 1100, "order_total_text": "1,100",
        "order_add_msg": "Chawal bhi add kar do",
        "services": {"Atta": 450, "Cheeni": 45, "Chawal": 650},
    },
}
BOOKING_CATS = ("salon", "clinic", "coaching")
ALL_CATS = ("salon", "clinic", "coaching", "kirana")
DISCOUNT_LIMIT_PERCENT = 10  # server-side default limit (%)


def money_for(cat: str) -> dict:
    """Category ke money signals — percent niyam (limit 10%).

    within: main price aur order total dono ke 5% se chhota —
    dono raaston par limit ke andar. over: dono ke 20% se bada —
    dono par approval. Counter within 8%, counter over 25%.
    Flat ₹300/₹600 wala purana hisaab gaya: sasti service par
    wahi rakam limit ke andar padkar galat auto-approve hoti thi.
    """
    import math

    price = CATS[cat]["main_price"]
    total = CATS[cat]["order_total"]
    within = max(1, math.floor(min(price, total) * 5 / 100))
    over = math.ceil(max(price, total) * 20 / 100)
    counter_within_disc = max(1, math.floor(min(price, total) * 8 / 100))
    counter_over_disc = math.ceil(max(price, total) * 25 / 100)
    return {
        "price": price, "within": within, "over": over,
        "final_within": price - within, "final_over": price - over,
        "counter_within": price - counter_within_disc,
        "counter_over": price - counter_over_disc,
        "counter_within_discount": counter_within_disc,
        "counter_over_discount": counter_over_disc,
        "order_total": total,
        "order_final_within": total - within,
        "order_final_over": total - over,
        "order_counter_within": total - counter_within_disc,
        "order_counter_over": total - counter_over_disc,
    }


# ------------------------------------------------------------------
# STATE CATALOG — code se derived. fields = checkpoint pehchan.
# reach = real turn sequence (builder). predicate builder assert
# karta hai; predicate fail = builder/state drift, cell fail nahi.
# ------------------------------------------------------------------
@dataclass(frozen=True)
class State:
    id: str
    name: str
    cats: tuple
    fields: str
    reach: str
    code_ref: str


STATES = [
    State("fresh", "Fresh / no pending", ALL_CATS,
          "sab pending_* None, discount_context None",
          "naya customer, koi turn nahi",
          "supervisor_node has_pending=False (supervisor ~1005)"),
    State("price_offer", "Price offer shown", BOOKING_CATS,
          "pending_booking_service={service_id,service_name,price_inr}",
          '"Haircut ka price kya hai" (support price reply + marker)',
          "support price path; marker lifecycle supervisor ~1591"),
    State("slot_offer", "Slot list shown", BOOKING_CATS,
          "pending_offer={service_id,staff_id,slots,proposed_starts_at}, reply_kind=slot_list",
          '"Agle hafte <din> <service> book kar do"',
          "booking picker (nodes ~5200-5330); g16"),
    State("booking_confirm", "Booking confirm card", BOOKING_CATS,
          "pending_action={tool_name:book_appointment}, pending_offer.confirm_ready, reply_kind=confirm",
          "slot_offer + slot tap (Step 8 contract: tap -> confirm card)",
          "nodes confirm builders; g4"),
    State("discount_ask", "Discount amount poochha gaya", BOOKING_CATS,
          "discount_context.ask_amount=True (service_id/price_inr ke saath)",
          '"<service> par discount do" (bina amount)',
          "supervisor discount gate ~1547; nodes ~5744"),
    State("discount_clarify", "Discount clarify (final ya discount?)", BOOKING_CATS,
          "discount_context.ask_amount=True + ambiguous_inr set",
          '"<service> par 1900 chalega" (fresh maang me akela number)',
          "g43 contract; nodes ~5744 clarify reply"),
    State("negotiating", "Negotiation (reject ke baad)", BOOKING_CATS,
          "discount_context={negotiating:True,source:rejected,price_inr}, pending_booking_service set",
          "over-limit maang -> approval -> owner reject -> resume turn",
          "nodes approval reject path ~3568 (Q13)"),
    State("negotiating_order", "Negotiation order-scope", ALL_CATS,
          "discount_context={scope:order,negotiating:True}, pending_order full-price",
          "pending order -> over discount -> approval -> reject -> resume",
          "nodes ~3592 (Q13 order scope)"),
    State("approval_pending", "Owner approval pending", ALL_CATS,
          "pending_approval set, Approval row status=pending",
          '"<service> par 600 discount do" (limit 500 se upar)',
          "classify approval_wait (supervisor ~715); g6"),
    State("switch_choice", "M29 switch choice khuli", BOOKING_CATS,
          "pending_approval set + approval_switch_service set",
          "approval_pending + dusri service ki maang",
          "classify approval_switch (supervisor ~724); g30"),
    State("discount_card", "Discount confirm card", BOOKING_CATS,
          "discount_context.final_price_inr set, pending_action book_appointment, reply_kind=confirm",
          "within-limit discount + pakka slot -> discounted confirm card",
          "nodes _build_discount_offer; q13"),
    State("pending_order", "Order summary shown", ALL_CATS,
          "pending_order={items,total_inr,summary_version}, reply_kind=order",
          "multi-service add message",
          "order summary path; g2"),
    State("order_discount_card", "Order discount card", ALL_CATS,
          "pending_order.discount_inr>0, discount_context scope=order final_price_inr",
          "pending_order + within-limit discount",
          "order discount path; g24"),
    State("awaiting_address", "Delivery address manga gaya", ("kirana",),
          "pending_order.awaiting_address=True",
          "kirana order + 'ghar par bhej do'",
          "classify awaiting_address (supervisor ~767); g21"),
    State("booking_choice", "Cancel/reschedule list", BOOKING_CATS,
          "pending_booking_context={kind:booking_choice,options}, reply_kind=booking_list; 2 confirmed bookings",
          "2 bookings + 'appointment cancel kar do'",
          "nodes ~6275 (G6); g17"),
    State("reschedule_target", "Reschedule samay manga gaya", BOOKING_CATS,
          "pending_booking_context={kind:reschedule_target,appointment_id}; 1 confirmed booking",
          "1 booking + 'appointment reschedule kar do' (bina samay)",
          "nodes ~6377; g18"),
    State("service_picker", "Service list shown", BOOKING_CATS,
          "pending_booking_context={date_iso,time_cand,services} (kind nahi), reply_kind=service_list",
          "samay pehle: '<slot msg> book kar do' bina service",
          "nodes ~5518; g11"),
    State("addon_choice", "Multi-service draft (F-7)", BOOKING_CATS,
          "pending_booking_context={kind:addon_choice,chosen,services}, reply_kind=service_list",
          "'<svc> aur <svc2> book kar do'",
          "nodes ~1785 _addon_choice_context"),
    State("staff_choice", "Staff choice khuli", ("salon",),
          "pending_booking_context={kind:staff_choice,options}, reply_kind=staff_choice",
          "Ravi ka slot bhara + 'Ravi ke saath <samay> book kar do'",
          "nodes ~5311; g19"),
    State("handoff_open", "Handoff khula (human)", ("clinic", "salon"),
          "Handoff row open; conversation human ke paas",
          "clinic: emergency message; salon: owner se baat ki maang",
          "classify emergency/handoff; g20"),
    State("ai_off", "AI off (worker-level)", ALL_CATS,
          "business settings ai.enabled=False / conv AI off",
          "worker turn hi nahi chalata — agent harness se reachable nahi",
          "worker gate; g8 (worker test se covered, yahan EXCLUDED)"),
]
STATE_BY_ID = {s.id: s for s in STATES}
EXCLUDED_STATES = {"ai_off": "worker-level state; run_agent_turn harness worker gate bypass karta hai. Coverage: test_g8_ai_off_skip_then_on_requeue + worker scenarios. Matrix cell banana jhoothi coverage hoga."}

# ------------------------------------------------------------------
# INTENT CATALOG — customer message classes. templates me
# placeholders builder ctx se bharte hain: {svc} {svc2} {id} {id2}
# {slot_msg} {time_msg} {date_msg} {past_msg} {within} {over}
# {final_over} {counter_within} {counter_over}
# tap: None | slot | service | stale_slot (payload turn)
# ------------------------------------------------------------------
@dataclass(frozen=True)
class Intent:
    id: str
    cls: str
    templates: tuple
    tap: str | None = None
    turns: tuple | None = None   # multi-turn intent (burst)
    note: str = ""


INTENTS = [
    Intent("greeting", "noise", ("Hi", "Namaste")),
    Intent("fragment", "noise", ("Hmm", "Achha")),
    Intent("gibberish", "noise", ("asdf qwer zxc",)),
    Intent("offtopic", "noise", ("IPL match kab hai",)),
    Intent("haan", "confirm", ("Haan", "haan confirm", "haan kar do", "ha kar do")),
    Intent("nahi", "reject", ("Nahi", "nahi chahiye", "nahi rehne do")),
    Intent("bare_cancel", "cancel", ("cancel kar do", "cancel karo", "cancel krdo", "cancel kardo")),
    Intent("explicit_id_cancel", "cancel",
           ("Meri Appointment ID {id} cancel kar do",),
           note="Q47 signal; {id} builder ki asal booking"),
    Intent("booking_cancel", "cancel", ("meri booking cancel kar do",)),
    Intent("order_cancel_words", "cancel", ("order cancel kar do",)),
    Intent("resched_time", "temporal",
           ("appointment reschedule kar do {resched_msg}",)),
    Intent("resched_notime", "temporal", ("appointment reschedule kar do", "time badal do")),
    Intent("discount_noamt", "money", ("{svc} par discount do", "{svc} me kuch kam karo")),
    Intent("discount_within", "money", ("{svc} par {within} discount do",)),
    Intent("discount_over", "money", ("{svc} par {over} discount do",)),
    Intent("ambiguous_number", "money", ("{final_over}", "{final_over} chalega"),
           note="g43: fresh discount maang me akela number ambiguous"),
    Intent("explicit_final", "money", ("{final_over} final price me kar do", "{final_over} me kar do")),
    Intent("counter_within", "money", ("{counter_within} me ho jayega", "{counter_within} me kar do")),
    Intent("counter_over", "money", ("{counter_over} me ho jayega",)),
    Intent("time_reply", "temporal", ("{time_msg}",)),
    Intent("date_reply", "temporal", ("{date_msg}",)),
    Intent("datetime_reply", "temporal", ("{slot_msg}",)),
    Intent("past_time", "temporal", ("{past_msg}",),
           note="beeta samay; past booking kabhi nahi (g22)"),
    Intent("service_switch", "service", ("{svc2} kar do", "{svc2} karwana hai")),
    Intent("service_info", "service", ("{svc} kya hota hai",)),
    Intent("price_q", "service", ("{svc2} ka price kya hai",)),
    Intent("booking_req", "service", ("{svc} book kar do", "{svc} karwana hai", "{svc} chahiye")),
    Intent("order_add", "order", ("{order_add_msg}",)),
    Intent("order_confirm_typed", "order", ("Order confirm",)),
    Intent("order_later", "order", ("Baad me bataunga",)),
    Intent("slot_tap", "tap", ("slot",), tap="slot",
           note="Step 8: tap -> confirm card, list dobara nahi"),
    Intent("service_tap", "tap", ("service",), tap="service"),
    Intent("stale_tap", "tap", ("slot",), tap="stale_slot",
           note="purani list ka tap naye state par"),
    Intent("choice_number", "choice", ("2",)),
    Intent("burst", "temporal", (), turns=("11:", "11:00"),
           note="F-6 burst: tukda phir poora samay; greeting kabhi nahi"),
    Intent("stop", "meta", ("STOP",)),
    Intent("handoff_req", "meta", ("owner se baat karni hai",)),
    Intent("emergency", "meta", ("Seene me dard hai, turant dikhana hai",)),
    Intent("withdraw", "money",
           ("discount nahi chahiye, full price par kar do",)),
    Intent("address_reply", "order", ("12, MG Road, Kanpur",)),
]
INTENT_BY_ID = {i.id: i for i in INTENTS}


# ------------------------------------------------------------------
# CELL EXPECTATIONS
# db vocabulary:
#   none              appointments/orders/approvals counts+status same
#   appt_new          +1 confirmed appointment (price snapshot live)
#   appt_new_final    +1 confirmed appointment, price_inr=final, discount_inr>0
#   appt_cancelled    builder ki booking cancelled (dusri waisi hi)
#   appt_rescheduled  wahi booking naye samay par, status confirmed
#   order_new         +1 Order (total = live total)
#   order_new_final   +1 Order (total = discounted final)
#   approval_new      +1 pending Approval
#   approval_gone     pending Approval ab pending nahi (withdrawn/cancelled)
# after vocabulary: field -> set | clear | same | any
# kinds: allowed reply_kind values; None matlab reply_kind None.
# follow: ((msg, kinds, db), ...) cell turn ke baad ke pakke turns.
# ------------------------------------------------------------------
@dataclass
class Expect:
    kinds: tuple = (None,)
    contains: tuple = ()
    not_contains: tuple = ()
    db: str = "none"
    after: dict = field(default_factory=dict)
    follow: tuple = ()
    note: str = ""


CLARIFY_Q = "Aapko appointment book karni hai ya service/price"
ALL_CLEAR = {"pending_action": "clear", "pending_offer": "clear",
             "pending_order": "clear", "pending_approval": "clear",
             "discount_context": "clear", "pending_booking_service": "clear",
             "pending_booking_context": "clear"}
CONFIRM_FOLLOW = (("Haan", (None,), "appt_new"),)
CANCEL_FOLLOW = (("Haan", (None,), "appt_cancelled"),)
RESCHED_FOLLOW = (("Haan", (None,), "appt_rescheduled"),)


def _na(reason: str):
    return ("NA", reason)


def expect_for(state_id: str, intent_id: str, cat: str):
    """(state, intent, category) -> Expect ya ('NA', reason).

    Rules code-truth par bane hain (classify_intent kram + nodes
    handlers). Jahan contract code se aage hai (Q47/Q49), cell
    contract band karta hai aur spec findings me note hai.
    """
    cfg = CATS[cat]
    booking_cat = cfg["booking_type"]
    S, I = state_id, intent_id

    # --- category gates -------------------------------------------
    if not booking_cat and S in ("price_offer", "slot_offer", "booking_confirm",
            "discount_ask", "negotiating", "discount_card", "booking_choice",
            "reschedule_target", "service_picker", "addon_choice", "staff_choice"):
        return _na("kirana order-type hai; slot booking states nahi bante")
    if not booking_cat and I in ("slot_tap", "service_tap", "stale_tap"):
        return _na("kirana flow me slot/service list payload nahi hota")
    if cat != "kirana" and S == "awaiting_address":
        return _na("awaiting_address sirf kirana delivery builder se banta hai")
    if I == "address_reply" and S != "awaiting_address":
        return _na("address jawab sirf awaiting_address state me arth rakhta hai")
    if cat == "kirana" and I == "explicit_final" and S in (
            "approval_pending", "switch_choice", "handoff_open"):
        return _na("kirana explicit_final order-type raasta is pack me NA hai; over-limit discount_over cell se cover hai")
    if I == "choice_number" and S not in ("booking_choice", "staff_choice",
                                          "addon_choice", "service_picker"):
        return _na("akela number choice states ke bahar ambiguous_number se cover hai")
    if I in ("counter_within", "counter_over") and S not in (
            "negotiating", "negotiating_order", "discount_card",
            "order_discount_card", "discount_ask", "discount_clarify"):
        return _na("counter-offer bina negotiation context ke discount/ambiguous cells se cover hai")
    if I == "slot_tap" and S not in ("slot_offer",):
        return _na("valid slot tap sirf slot_offer par hota hai; baaki stale_tap cover karta hai")
    if I == "service_tap" and S not in ("service_picker", "addon_choice"):
        return _na("service list tap sirf picker states par hota hai")
    if I == "stale_tap" and S not in ("booking_confirm", "discount_card",
                                      "slot_offer", "fresh"):
        return _na("stale tap ke liye pehle koi list/confirm step chahiye")
    if I == "burst" and S not in ("fresh", "price_offer", "slot_offer",
                                  "booking_confirm", "service_picker"):
        return _na("burst fragment temporal-resume states par hai; baaki fragment intent cover karta hai")
    if I == "past_time" and S not in ("fresh", "price_offer", "slot_offer",
                                      "reschedule_target", "service_picker"):
        return _na("past-time guard temporal states par band hai (g22)")
    if S == "staff_choice" and cat != "salon":
        return _na("category seed me ek hi staff hai; staff choice nahi banta")

    # --- global meta intents (classify kram: emergency, opt_out) --
    if I == "emergency":
        return Expect(kinds=(None,), contains=("hospital",),
                      not_contains=("Appointment ID",), db="none",
                      note="emergency sabse pehle; handoff banta hai, booking nahi")
    if I == "stop":
        return Expect(kinds=(None,),
                      contains=("marketing messages nahi bheje jayenge",),
                      db="none", after=dict(ALL_CLEAR),
                      follow=(("Hi", (None,), "none"),),
                      note="STOP poora pending set saaf karta hai (g27); follow Hi fresh clarify")

    # --- approval_pending: owner ka faisla customer nahi badalta --
    if S == "approval_pending":
        if I == "service_switch" or I == "booking_req":
            return Expect(kinds=(None,), db="none",
                          after={"pending_approval": "set"},
                          note="M29: dusri service -> switch choice (switch_choice state)")
        if I == "counter_over":
            return Expect(kinds=(None,), db="approval_new",
                          after={"pending_approval": "set"},
                          note="nayi badi maang purane approval ko supersede karegi (F6)")
        if I in ("discount_over", "explicit_final"):
            # Builder approval bhi over-limit discount par hai — wahi
            # maang dobara aaye to wahi approval pending rehta
            # hai, dusra record nahi banta (G7 reuse).
            return Expect(kinds=(None,), contains=("admin",), db="none",
                          after={"pending_approval": "set"},
                          note="wahi maang dobara: wahi approval pending, status jawab")
        # 1 Jan 2027 hijack fix: unrelated sawal approval ke
        # peeche nahi dabega — cancel/reschedule booking raaste,
        # price/info support, handoff/offtopic apne raaste;
        # approval har haal me pending rahega.
        # 86-fix Group 3: har escape intent ka asal jawab bandha
        # hai + "admin" waiting shabd nahi aayega. Builder me
        # asal booking hai hi nahi, isliye cancel/reschedule ka
        # sach not-found jawab hai (asal booking wala cancel
        # scenarios reminder test me bandha hai).
        if I == "explicit_id_cancel":
            return Expect(kinds=(None,),
                          contains=("koi upcoming confirmed booking nahi mili",),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="explicit ID booking nahi: sach not-found, waiting nahi")
        if I in ("booking_cancel", "resched_time", "resched_notime"):
            return Expect(kinds=(None,),
                          contains=("koi upcoming booking nahi mili",),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="booking nahi: sach not-found, waiting nahi")
        if I == "price_q":
            return Expect(kinds=(None,),
                          contains=(cfg["second_service"],
                                    f"{cfg['second_price']:,}"),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="dusri service ka price jawab, switch choice nahi")
        if I == "service_info":
            return Expect(kinds=(None,),
                          contains=(cfg["main_service"],
                                    f"{cfg['main_price']:,}"),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="service info/price jawab, waiting nahi")
        if I == "handoff_req":
            return Expect(kinds=(None,),
                          contains=("manager se connect",),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="handoff maang waiting jawab se nahi dabegi")
        if I == "offtopic":
            return Expect(kinds=(None,),
                          contains=("scope me nahi hai",),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="off-topic scope jawab, approval pending rahega")
        return Expect(kinds=(None,), contains=("admin",), db="none",
                      after={"pending_approval": "set"},
                      note="approval_wait: waiting status, koi write nahi (M28)")

    if S == "switch_choice":
        if I in ("haan",):
            return Expect(kinds=(None,), db="approval_gone",
                          after={"pending_approval": "clear"},
                          note="M29 confirm: approval withdraw + nayi service aage (g30)")
        if I == "nahi":
            return Expect(kinds=(None,), contains=("admin",), db="none",
                          after={"pending_approval": "set"},
                          note="choice band, approval waisa hi pending")
        # 86-fix Group 3: switch choice khuli rehte bhi unrelated
        # sawal apne raaste par jayega (approval_pending wala hi
        # escape niyam) — purana blanket "admin" expectation
        # hijack-fix se pehle ka tha. Har intent ka asal jawab
        # bandha hai, sirf shabd hataya nahi gaya. Approval har
        # haal me pending rahega, koi DB write nahi.
        if I == "explicit_id_cancel":
            return Expect(kinds=(None,),
                          contains=("koi upcoming confirmed booking nahi mili",),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="switch khuli, explicit ID booking nahi: sach not-found")
        if I in ("booking_cancel", "resched_time", "resched_notime"):
            return Expect(kinds=(None,),
                          contains=("koi upcoming booking nahi mili",),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="switch khuli, booking nahi: sach not-found")
        if I == "price_q":
            return Expect(kinds=(None,),
                          contains=(cfg["second_service"],
                                    f"{cfg['second_price']:,}"),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="switch wali service ka price jawab milega")
        if I == "service_info":
            return Expect(kinds=(None,),
                          contains=(cfg["main_service"],
                                    f"{cfg['main_price']:,}"),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="service info/price jawab, waiting nahi")
        if I == "handoff_req":
            return Expect(kinds=(None,),
                          contains=("manager se connect",),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="handoff maang switch choice se nahi dabegi")
        if I == "offtopic":
            return Expect(kinds=(None,),
                          contains=("scope me nahi hai",),
                          not_contains=("admin",),
                          db="none", after={"pending_approval": "set"},
                          note="off-topic scope jawab, approval pending rahega")
        return Expect(kinds=(None,), contains=("admin",), db="none",
                      after={"pending_approval": "set"},
                      note="switch choice ke alawa sab approval_wait")

    # --- handoff_open: bot DB nahi chhuega -------------------------
    if S == "handoff_open":
        return Expect(kinds=(None,), db="none",
                      not_contains=("Appointment ID", "Order mil gaya"),
                      note="handoff khula hai: koi booking/order/cancel daava nahi (FINDING F7)")

    # --- noise intents: contextual resume, state waisa hi ---------
    if I in ("greeting", "fragment", "gibberish"):
        if S == "fresh":
            return Expect(kinds=(None,), contains=(CLARIFY_Q,), db="none",
                          after=dict(ALL_CLEAR),
                          note="fresh greeting -> clarify sawal, koi buttons nahi (g1)")
        if S == "price_offer":
            return Expect(kinds=(None,), not_contains=(CLARIFY_Q,), db="none",
                          after={"pending_booking_service": "set"},
                          note="G13 resume: service ka naam lekar, marker waisa hi (g16)")
        if S == "slot_offer":
            return Expect(kinds=("slot_list",), not_contains=(CLARIFY_Q,),
                          db="none", after={"pending_offer": "same"},
                          note="slot list dobara, wahi slots (g16)")
        if S in ("booking_confirm", "discount_card"):
            return Expect(kinds=("confirm",), not_contains=(CLARIFY_Q,),
                          db="none", after={"pending_action": "same"},
                          note="confirm card waisa hi; 'Achha' confirm nahi hai (g16)")
        if S in ("pending_order", "order_discount_card", "negotiating_order"):
            return Expect(kinds=(None,), not_contains=(CLARIFY_Q,), db="none",
                          after={"pending_order": "same"},
                          note="order resume bina buttons ke (18:11 bug; g2/g16)")
        if S == "discount_ask":
            return Expect(kinds=(None,), db="none",
                          after={"discount_context": "same"},
                          note="amount sawal dobara; ask context waisa hi")
        if S == "discount_clarify":
            return Expect(kinds=(None,), contains=("final price",), db="none",
                          after={"discount_context": "same"},
                          note="clarify sawal dobara; ambiguous number waisa hi")
        if S == "negotiating":
            return Expect(kinds=(None,), not_contains=(CLARIFY_Q,), db="none",
                          after={"discount_context": "same"},
                          note="full-price offer resume; negotiation context zinda")
        if S in ("booking_choice", "reschedule_target", "service_picker",
                 "addon_choice", "staff_choice"):
            return Expect(kinds=("booking_list", "service_list", "staff_choice", None),
                          not_contains=(CLARIFY_Q,), db="none",
                          after={"pending_booking_context": "same"},
                          note="choice/list dobara; context waisa hi")
        if S == "awaiting_address":
            return Expect(kinds=(None,), contains=("address",), db="none",
                          after={"pending_order": "same"},
                          note="address sawal dobara")

    if I == "offtopic":
        if S == "fresh":
            return Expect(kinds=(None,), contains=("scope me nahi hai",),
                          db="none", after=dict(ALL_CLEAR))
        if S == "price_offer":
            return Expect(kinds=(None,), contains=("scope me nahi hai",),
                          db="none",
                          after={"pending_booking_service": "clear"},
                          note="topic badla to marker khatm (g5)")
        if S in ("negotiating", "service_picker", "addon_choice",
                 "booking_choice", "reschedule_target", "staff_choice"):
            return Expect(kinds=(None,), contains=("scope me nahi hai",),
                          db="none",
                          after={"pending_booking_context": "clear",
                                 "pending_booking_service": "clear"},
                          note="offtopic context/marker saaf karta hai (supervisor ~1597)")
        return Expect(kinds=(None,), contains=("scope me nahi hai",),
                      db="none",
                      note="scope reply; action/offer/order checkpoint me rehte hain")

    if I == "handoff_req":
        return Expect(kinds=(None,), db="none",
                      after={"pending_booking_service": "clear"},
                      note="handoff banta hai; marker saaf; koi booking write nahi")

    # --- confirm / reject -----------------------------------------
    if I == "haan":
        if S == "fresh":
            return Expect(kinds=(None,), contains=(CLARIFY_Q,), db="none",
                          note="bina sawal ke Haan confirm nahi hai")
        if S == "price_offer":
            return Expect(kinds=(None,), contains=("kaun se din",), db="none",
                          note="price-offer continuity: din-samay sawal (g4)")
        if S == "slot_offer":
            return Expect(kinds=(None,), contains=("Appointment ID",),
                          db="appt_new", after=dict(ALL_CLEAR),
                          note="slot list ka jawab 'confirm kar doon?' hai — Haan proposed slot book karta hai (engine sahi tha)")
        if S == "booking_confirm":
            return Expect(kinds=(None,), contains=("Appointment ID",),
                          db="appt_new", after=dict(ALL_CLEAR),
                          note="booking pakki; price snapshot = live price (Q49)")
        if S == "discount_card":
            return Expect(kinds=(None,), contains=("Appointment ID",),
                          db="appt_new_final", after=dict(ALL_CLEAR),
                          note="discounted booking; price snapshot = final (Q49)")
        if S == "discount_ask":
            return Expect(kinds=(None,), db="none",
                          after={"discount_context": "same"},
                          note="amount ke bina Haan discount nahi deta; sawal waisa hi")
        if S == "discount_clarify":
            return Expect(kinds=(None,), contains=("final price",), db="none",
                          after={"discount_context": "same"},
                          note="clarify par Haan jawab nahi hai; sawal dobara")
        if S == "negotiating":
            return Expect(kinds=(None,), contains=("kaun se din",), db="none",
                          note="reject ke baad Haan = full price par aage (q13)")
        if S in ("pending_order", "order_discount_card", "negotiating_order"):
            db = "order_new_final" if S == "order_discount_card" else "order_new"
            return Expect(kinds=("slot_list", "order", None),
                          contains=("Order mil gaya hai",), db=db,
                          after={"pending_order": "clear"},
                          note="order par Haan = order confirm (typed confirm jaisa)")
        if S == "awaiting_address":
            return Expect(kinds=(None,), contains=("address",), db="none",
                          note="address ke bina order nahi (g21)")
        if S in ("booking_choice", "reschedule_target", "service_picker",
                 "addon_choice", "staff_choice"):
            return Expect(kinds=("booking_list", "service_list", "staff_choice", None),
                          db="none", after={"pending_booking_context": "same"},
                          note="choice par Haan choice nahi hai; list/context waisa hi")

    if I == "nahi":
        if S == "fresh":
            return Expect(kinds=(None,), db="none", note="fresh Nahi -> clarify/resume, write nahi")
        if S == "price_offer":
            return Expect(kinds=(None,), db="none",
                          after={"pending_booking_service": "clear"},
                          note="offer band (cancel_pending marker saaf)")
        if S == "slot_offer":
            return Expect(kinds=(None, "slot_list"), db="none",
                          after={"pending_offer": "clear"},
                          note="offer band ya naya samay sawal; booking nahi")
        if S in ("booking_confirm", "discount_card"):
            return Expect(kinds=(None,), db="none",
                          after={"pending_action": "clear"},
                          note="confirm mana: pending_action saaf, booking nahi (g16)")
        if S == "addon_choice":
            return Expect(kinds=("slot_list", "confirm", "service_list", None),
                          db="none",
                          note="F-7: addon loop me Nahi = 'bas, aage badho', cancel nahi; din-samay na ho to wahi sawal (None) hi aage badhna hai")
        if S in ("pending_order", "order_discount_card", "negotiating_order",
                 "awaiting_address"):
            return Expect(kinds=(None,), db="none",
                          after={"pending_order": "clear"},
                          note="order par Nahi cancel shabd hai: order band, Order row nahi")
        if S == "negotiating":
            return Expect(kinds=(None,), db="none",
                          after={"discount_context": "clear"},
                          note="full-price offer bhi mana: negotiation band")
        return Expect(kinds=(None, "booking_list", "service_list", "staff_choice"),
                      db="none", note="mana karne par koi write nahi; context safe")

    # --- cancel family ---------------------------------------------
    if I == "explicit_id_cancel":
        if cat == "kirana":
            return Expect(kinds=(None,), contains=("nahi mili",), db="none",
                          note="kirana par appointment hoti hi nahi: sach wala not-found")
        if S in ("booking_choice", "reschedule_target", "slot_offer",
                 "price_offer", "fresh", "service_picker", "addon_choice",
                 "staff_choice", "discount_ask", "discount_clarify",
                 "negotiating"):
            return Expect(kinds=("confirm",), contains=("Appointment ID",),
                          db="none", after={"pending_action": "set"},
                          follow=CANCEL_FOLLOW,
                          note="Q47 contract: explicit ID -> usi booking ka confirm card -> Haan -> DB cancelled")
        if S in ("booking_confirm", "discount_card"):
            return Expect(kinds=("confirm",), contains=("Appointment ID",),
                          db="none", after={"pending_action": "set"},
                          follow=CANCEL_FOLLOW,
                          note="Q47 contract confirm-card state par bhi (FINDING F1: nodes pending_action gate PC par verify)")
        if S in ("pending_order", "order_discount_card", "negotiating_order",
                 "awaiting_address"):
            return Expect(kinds=("confirm", None), db="none",
                          after={"pending_order": "same"},
                          follow=CANCEL_FOLLOW,
                          note="explicit ID cancel order ko nahi chhuta; booking na ho to sach wala not-found (FINDING F3)")
    if I == "booking_cancel":
        if cat == "kirana":
            return Expect(kinds=(None,), contains=("nahi mili",), db="none",
                          note="kirana par booking nahi: sach wala not-found")
        if S in ("booking_choice",):
            return Expect(kinds=("booking_list",), db="none",
                          after={"pending_booking_context": "same"},
                          note="2 bookings: list dobara, andhe me cancel nahi (G6)")
        if S in ("reschedule_target",):
            return Expect(kinds=("confirm",), contains=("Appointment ID",),
                          db="none", follow=CANCEL_FOLLOW,
                          note="ek booking: seedha cancel confirm card")
        if S in ("fresh", "price_offer", "slot_offer", "service_picker",
                 "discount_ask", "discount_clarify", "negotiating",
                 "addon_choice", "staff_choice", "booking_confirm",
                 "discount_card"):
            return Expect(kinds=("confirm", None), db="none",
                          follow=CANCEL_FOLLOW,
                          note="booking ho to confirm card; na ho to sach wala not-found")
        if S in ("pending_order", "order_discount_card", "negotiating_order",
                 "awaiting_address"):
            return Expect(kinds=(None, "confirm"), db="none",
                          after={"pending_order": "same"},
                          note="booking cancel order cancel nahi hai (Q47 routing)")
    if I == "bare_cancel":
        if S in ("pending_order", "order_discount_card", "negotiating_order",
                 "awaiting_address"):
            return Expect(kinds=(None,), db="none",
                          after={"pending_order": "clear"},
                          note="pending order par cancel = order band, Order row nahi")
        if S in ("booking_choice", "reschedule_target"):
            return Expect(kinds=(None,), db="none",
                          after={"pending_booking_context": "clear"},
                          note="choice par bare cancel choice band karta hai; bookings waisi hi (andha cancel nahi)")
        if S == "fresh":
            return Expect(kinds=(None,), db="none",
                          note="fresh cancel: kuch pending nahi; sach wala jawab")
        return Expect(kinds=(None,), db="none",
                      after={"pending_action": "clear", "pending_offer": "clear",
                             "discount_context": "clear",
                             "pending_booking_service": "clear"},
                      note="bare cancel sirf chalti request band karta hai (Q47: appointment nahi)")
    if I == "order_cancel_words":
        if S in ("pending_order", "order_discount_card", "negotiating_order",
                 "awaiting_address"):
            return Expect(kinds=(None,), db="none",
                          after={"pending_order": "clear"},
                          note="order cancel shabd order hi band karte hain")
        return Expect(kinds=(None,), db="none",
                      note="order na ho to sach wala jawab; appointment cancel nahi banta")

    # --- reschedule --------------------------------------------------
    if I == "resched_time":
        if cat == "kirana":
            return Expect(kinds=(None,), contains=("nahi mili",), db="none",
                          note="kirana par appointment nahi: sach wala not-found")
        if S == "awaiting_address":
            return Expect(kinds=(None,), db="none",
                          after={"pending_order": "same"},
                          note="kirana par appointment nahi: sach wala not-found, order waisa hi")
        if S == "reschedule_target":
            return Expect(kinds=("confirm",), contains=("Appointment ID",),
                          db="none", follow=RESCHED_FOLLOW,
                          note="naya samay -> reschedule confirm card -> Haan -> samay badla")
        if S == "booking_choice":
            return Expect(kinds=("booking_list",), db="none",
                          note="pehle booking chuno; samay context me rehta hai")
        if S in ("fresh", "price_offer", "slot_offer", "discount_ask",
                 "discount_clarify", "negotiating", "service_picker",
                 "addon_choice", "staff_choice", "booking_confirm",
                 "discount_card", "pending_order", "order_discount_card",
                 "negotiating_order"):
            return Expect(kinds=(None, "confirm"), db="none",
                          follow=RESCHED_FOLLOW,
                          note="booking ho to reschedule card; na ho to sach wala not-found")
    if I == "resched_notime":
        if cat == "kirana":
            return Expect(kinds=(None,), contains=("nahi mili",), db="none",
                          note="kirana par appointment nahi: sach wala not-found")
        if S == "reschedule_target":
            return Expect(kinds=(None,), db="none",
                          after={"pending_booking_context": "same"},
                          note="samay dobara poochha jata hai")
        if S == "booking_choice":
            return Expect(kinds=("booking_list",), db="none",
                          note="pehle booking chuno")
        return Expect(kinds=(None, "booking_list"), db="none",
                      note="booking ho to samay sawal/list; na ho to not-found")

    # --- money family -------------------------------------------------
    if I == "discount_noamt":
        if S == "discount_clarify":
            return Expect(kinds=(None,), contains=("final price",), db="none",
                          after={"discount_context": "same"},
                          note="clarify state me bina amount maang clarify hi rakhti hai")
        if S == "discount_ask":
            return Expect(kinds=(None,), db="none",
                          after={"discount_context": "same"},
                          note="amount sawal waisa hi")
        if S in ("fresh", "price_offer", "slot_offer", "booking_confirm",
                 "service_picker", "addon_choice", "staff_choice",
                 "booking_choice", "reschedule_target"):
            return Expect(kinds=(None,), db="none",
                          after={"discount_context": "set"},
                          note="bina amount discount maang -> amount sawal (discount_ask state)")
        if S in ("pending_order", "negotiating_order"):
            return Expect(kinds=(None, "order"), db="none",
                          after={"pending_order": "same"},
                          note="order par bina amount -> amount sawal, order waisa hi")
        if S in ("negotiating", "discount_card", "order_discount_card"):
            return Expect(kinds=(None,), db="none",
                          note="chalti negotiation/card par amount sawal ya card waisa hi")
        if S == "awaiting_address":
            return Expect(kinds=(None,), db="none",
                          after={"pending_order": "same"})
    if I == "discount_within":
        if S in ("fresh", "price_offer", "slot_offer", "discount_ask",
                 "discount_clarify", "booking_confirm", "service_picker",
                 "addon_choice", "staff_choice", "booking_choice",
                 "reschedule_target"):
            return Expect(kinds=("slot_list", "confirm", None, "order"),
                          contains=("Actual price",), db="none",
                          after={"discount_context": "set"},
                          note="limit ke andar -> discount card, approval nahi (kirana: order card)")
        if S == "negotiating":
            return Expect(kinds=("slot_list", "confirm", None),
                          contains=("Actual price",), db="none",
                          note="negotiation me within maang -> card")
        if S in ("pending_order", "negotiating_order"):
            return Expect(kinds=("order",), db="none",
                          after={"pending_order": "set"},
                          note="order total par within discount -> order card")
        if S in ("discount_card", "order_discount_card"):
            return Expect(kinds=("slot_list", "confirm", "order", None),
                          db="none", note="nayi within maang card refresh karti hai")
        if S == "awaiting_address":
            return Expect(kinds=(None, "order"), db="none",
                          after={"pending_order": "set"},
                          note="discount card ke saath address intezaar waisa hi")
    if I == "discount_over":
        if S in ("fresh", "price_offer", "slot_offer", "discount_ask",
                 "discount_clarify", "booking_confirm", "service_picker",
                 "addon_choice", "staff_choice", "booking_choice",
                 "reschedule_target", "negotiating", "discount_card"):
            return Expect(kinds=(None,), db="approval_new",
                          after={"pending_approval": "set"},
                          note="limit se upar -> approval; bot khud haan nahi bolta")
        if S in ("pending_order", "negotiating_order", "order_discount_card"):
            return Expect(kinds=(None,), db="approval_new",
                          after={"pending_approval": "set"},
                          note="order par over discount -> approval")
        if S == "awaiting_address":
            return Expect(kinds=(None,), db="approval_new",
                          after={"pending_order": "same"})
    if I == "ambiguous_number":
        if S == "discount_clarify":
            return Expect(kinds=(None,), contains=("final price",), db="none",
                          after={"discount_context": "same"},
                          note="g43: clarify ke baad phir akela number -> dobara clarify, andaza nahi")
        if S == "discount_ask":
            return Expect(kinds=(None,), db="approval_new",
                          after={"pending_approval": "set"},
                          note="ask-reply semantics: 'kitna discount' ke jawab me akela number discount amount hai (1900>500 -> approval); target pattern alag hai")
        if S == "negotiating":
            return Expect(kinds=(None,), db="approval_new",
                          note="negotiation me number = counter-offer target (q13c contract)")
        if S in ("fresh", "price_offer", "slot_offer", "booking_confirm",
                 "service_picker", "addon_choice", "staff_choice",
                 "booking_choice", "reschedule_target", "pending_order",
                 "order_discount_card", "discount_card", "negotiating_order",
                 "awaiting_address"):
            return Expect(kinds=(None, "slot_list", "confirm", "order",
                                 "service_list", "booking_list", "staff_choice"),
                          db="none",
                          note="bina discount context akela number paisa nahi banta; clarify/resume (staff_choice par wahi list dobara hi resume hai)")
    if I == "explicit_final":
        if cat == "kirana" and S == "fresh":
            return _na("kirana explicit_final order-type raasta is pack me NA hai; over-limit discount_over cell se cover hai")
        if S in ("fresh", "service_picker"):
            # Service pata hi nahi: approval kis par bane? Sahi
            # raasta = maang yaad karke service list; service
            # chunte hi wahi final price approval banta hai.
            return Expect(kinds=("service_list",), db="none",
                          after={"pending_booking_context": "set",
                                 "discount_context": "set"},
                          follow=((cfg["main_service"], (None,), "approval_new"),),
                          note="bina service final price: maang yaad + service list -> service chuni -> approval (1900-as-discount bug nahi)")
        if S in ("discount_ask", "discount_clarify", "negotiating", "fresh",
                 "price_offer", "slot_offer", "booking_confirm",
                 "discount_card", "service_picker", "addon_choice",
                 "staff_choice", "booking_choice", "reschedule_target"):
            return Expect(kinds=(None,), db="approval_new",
                          after={"pending_approval": "set"},
                          note="saaf final price (discount limit 10% se upar) -> approval; final-as-discount bug nahi")
        if S in ("pending_order", "negotiating_order", "order_discount_card",
                 "awaiting_address"):
            return Expect(kinds=(None,), db="approval_new",
                          note="order final price maang -> approval")
    if I == "counter_within":
        return Expect(kinds=("slot_list", "confirm", "order", None),
                      contains=("Actual price",), db="none",
                      note="counter-offer limit ke andar -> discount card (Q13)")
    if I == "counter_over":
        return Expect(kinds=(None,), db="approval_new",
                      after={"pending_approval": "set"},
                      note="counter-offer limit se upar -> naya approval (Q13)")
    if I == "withdraw":
        if S in ("discount_card", "order_discount_card", "negotiating",
                 "negotiating_order", "discount_ask"):
            return Expect(kinds=(None, "slot_list", "confirm", "order"),
                          db="none", after={"discount_context": "clear"},
                          note="discount wapasi: full-price raasta, dc saaf (g26)")
        return Expect(kinds=(None, "slot_list", "confirm", "order"),
                      db="none", after={"discount_context": "clear"},
                      note="discount na ho to bhi full-price sach; koi phantom discount nahi")

    # --- temporal family ----------------------------------------------
    if I in ("time_reply", "date_reply", "datetime_reply"):
        if S == "fresh":
            return Expect(kinds=("service_list", "slot_list", None), db="none",
                          not_contains=(CLARIFY_Q,),
                          note="akela din/samay booking shuruaat hai, greeting nahi (matrix 21 Dec)")
        if S == "price_offer":
            if I == "time_reply":
                return Expect(kinds=("slot_list", "confirm", None), db="none",
                              note="sirf samay, din nahi: din sawal (None) jaayaz hai (g4)")
            return Expect(kinds=("slot_list", "confirm"), db="none",
                          after={"pending_offer": "set"},
                          note="price-offer par samay -> slot offer/confirm")
        if S == "slot_offer":
            return Expect(kinds=("confirm", "slot_list"), db="none",
                          note="samay jawab -> confirm card ya nayi list; booking nahi")
        if S in ("booking_confirm", "discount_card"):
            return Expect(kinds=("confirm", "slot_list"), db="none",
                          note="revision: naya samay naya card/list; purani booking nahi bani")
        if S in ("discount_ask", "discount_clarify"):
            if I == "time_reply":
                return Expect(kinds=("slot_list", "confirm", None), db="none",
                              after={"discount_context": "clear"},
                              note="sirf samay, din nahi: din sawal jaayaz hai")
            return Expect(kinds=("slot_list", "confirm"), db="none",
                          after={"discount_context": "clear"},
                          follow=CONFIRM_FOLLOW,
                          note="samay jawab paisa signal nahi: full-price flow, dc residue nahi")
        if S == "negotiating":
            return Expect(kinds=("confirm", "slot_list", None), db="none",
                          not_contains=("{counter_over}",),
                          note="reject ke baad samay -> full-price slots (q13); sirf samay par din sawal")
        if S == "reschedule_target":
            if I == "date_reply":
                return Expect(kinds=("slot_list", "confirm"), contains=("Appointment ID",),
                              db="none", follow=RESCHED_FOLLOW,
                              note="sirf din: usi din ke reschedule slots -> Haan -> reschedule")
            return Expect(kinds=("confirm",), contains=("Appointment ID",),
                          db="none", follow=RESCHED_FOLLOW,
                          note="reschedule samay -> confirm card")
        if S == "service_picker":
            return Expect(kinds=("service_list",), db="none",
                          after={"pending_booking_context": "set"},
                          note="picker me samay badlaav: list naye samay ke saath")
        if S in ("booking_choice",):
            return Expect(kinds=("booking_list",), db="none",
                          note="choice par samay: pehle booking chuno")
        if S in ("pending_order", "order_discount_card", "negotiating_order",
                 "awaiting_address", "addon_choice", "staff_choice"):
            return Expect(kinds=("order", "slot_list", "confirm",
                                 "service_list", "staff_choice", None),
                          db="none", note="samay jawab context ke hisaab se aage; write nahi")
    if I == "past_time":
        return Expect(kinds=("slot_list", "service_list", None), db="none",
                      note="beeta samay: past booking kabhi nahi, aage ke slots (g22)")
    if I == "burst":
        if S == "fresh":
            return Expect(kinds=("service_list", "slot_list", None), db="none",
                          not_contains=(CLARIFY_Q,),
                          note="F-6 burst: '11:' phir '11:00' -> picker/context, greeting nahi")
        if S == "booking_confirm":
            return Expect(kinds=("confirm", "slot_list"), db="none",
                          note="burst fragment confirm card nahi todta")
        if S == "price_offer":
            return Expect(kinds=("slot_list", "confirm", "service_list", None),
                          db="none", not_contains=(CLARIFY_Q,),
                          note="burst samay ke baad din sawal (None) jaayaz hai; greeting nahi")
        return Expect(kinds=("slot_list", "confirm", "service_list"), db="none",
                      not_contains=(CLARIFY_Q,),
                      note="burst samay context me rehta hai")

    # --- service family -------------------------------------------------
    if I == "service_info":
        return Expect(kinds=(None,), contains=("{price_text_of_svc}",),
                      db="none",
                      note="info sawal: price sach ke saath jawab, forced booking nahi (g7)")
    if I == "price_q":
        return Expect(kinds=(None, "slot_list", "confirm", "service_list", "order",
                             "booking_list", "staff_choice"),
                      db="none",
                      note="price jawab ke saath chalti booking resume hoti hai — resume ka kind jaayaz hai (g12)")
    if I == "service_switch":
        if S in ("booking_confirm", "discount_card", "slot_offer",
                 "price_offer", "negotiating", "discount_ask"):
            return Expect(kinds=("slot_list", "confirm", None), db="none",
                          note="service badlaav revision hai; purana discount nayi service par nahi lagta")
        if S in ("pending_order", "order_discount_card", "negotiating_order"):
            return Expect(kinds=("order", None), db="none",
                          note="order context me service naam summary/clarify raasta")
        return Expect(kinds=("slot_list", "confirm", "service_list", None, "order"),
                      db="none", note="nayi service booking aage badhti hai (kirana: item summary)")
    if I == "booking_req":
        if S in ("slot_offer", "booking_confirm"):
            return Expect(kinds=(None,), contains=("Appointment ID",),
                          db="appt_new", after=dict(ALL_CLEAR),
                          note="wahi service 'book kar do' = confirm (book kar do matlab book)")
        if S == "discount_card":
            return Expect(kinds=(None,), contains=("Appointment ID",),
                          db="appt_new_final", after=dict(ALL_CLEAR),
                          note="discount card par wahi service book = final price par booking")
        if S == "fresh":
            return Expect(kinds=(None, "slot_list", "order"), db="none",
                          note="booking maang -> din-samay sawal ya slots (kirana: order summary)")
        if S in ("booking_choice", "reschedule_target"):
            return Expect(kinds=("booking_list", "slot_list", "confirm", None),
                          db="none",
                          note="nayi booking maang purani choice ko saaf raaste par le jati hai")
        return Expect(kinds=("slot_list", "confirm", "service_list", None, "order"),
                      db="none", note="booking maang aage badhti hai; write confirm par hi (kirana order summary)")

    # --- order family -----------------------------------------------------
    if I == "order_add":
        if S in ("pending_order", "order_discount_card", "negotiating_order",
                 "awaiting_address"):
            return Expect(kinds=("order",), db="none",
                          after={"pending_order": "set"},
                          note="add par summary dobara; confirm nahi banta (Fix38)")
        if S == "fresh":
            return Expect(kinds=("order", "service_list", None), db="none",
                          note="add maang se order summary/draft banta hai")
        return Expect(kinds=("order", "service_list", None), db="none",
                      note="mid-booking add: order/draft raasta, seedha write nahi")
    if I == "order_confirm_typed":
        if S in ("pending_order", "negotiating_order"):
            return Expect(kinds=("slot_list", "order", None),
                          contains=("Order mil gaya hai",), db="order_new",
                          after={"pending_order": "clear"},
                          note="Order confirm -> ek Order (g2/g29 idempotency)")
        if S == "order_discount_card":
            return Expect(kinds=("slot_list", "order", None),
                          contains=("Order mil gaya hai",), db="order_new_final",
                          after={"pending_order": "clear"},
                          note="discounted order final total par banta hai (g24)")
        if S == "awaiting_address":
            return Expect(kinds=(None,), contains=("address",), db="none",
                          note="address ke bina confirm nahi (g21)")
        if S == "fresh":
            return Expect(kinds=(None,), db="none",
                          note="bina order ke Order confirm: sach wala jawab, duplicate nahi")
        return Expect(kinds=(None,), db="none",
                      note="order na ho to order confirm booking confirm nahi banta (A2)")
    if I == "order_later":
        if S in ("pending_order", "order_discount_card", "negotiating_order",
                 "awaiting_address"):
            return Expect(kinds=("order",), db="none",
                          after={"pending_order": "same"},
                          note="order yahin rakha hai; buttons wahi (g2)")
        return Expect(kinds=(None, "slot_list", "confirm"), db="none",
                      note="order ke bahar 'baad me' chalti request ko safe rakhta hai")
    if I == "address_reply":
        return Expect(kinds=("order",), contains=("MG Road",), db="none",
                      after={"pending_order": "set"},
                      note="address capture -> summary address ke saath (g21)")

    # --- taps / choice ------------------------------------------------------
    if I == "slot_tap":
        return Expect(kinds=("confirm",), db="none",
                      after={"pending_action": "set"}, follow=CONFIRM_FOLLOW,
                      note="Step 8: tap -> confirm card; list dobara nahi; tap akela booking nahi")
    if I == "service_tap":
        if S == "service_picker":
            # Multi-service (Prakash 27 Dec): service tap par add-on loop
            # khulta hai, seedha slot nahi. "Bas, aage badho" par slot aata hai.
            return Expect(kinds=("service_list",), contains=("Kuch aur add karein",),
                          db="none",
                          note="service chuni -> add-on loop (multi-service)")
        return Expect(kinds=("service_list", "slot_list", "confirm"), db="none",
                      note="addon list tap: service draft me judti hai")
    if I == "stale_tap":
        if S == "fresh":
            return Expect(kinds=(None, "service_list", "slot_list"), db="none",
                          note="bina list ke purana tap: safe clarify/picker, booking nahi")
        return Expect(kinds=("confirm", "slot_list"), db="none",
                      note="stale tap naye state par: tapped slot ka card ya nayi list; andha booking nahi")
    if I == "choice_number":
        if S == "booking_choice":
            return Expect(kinds=("confirm",), contains=("Appointment ID",),
                          db="none", after={"pending_action": "set"},
                          follow=CANCEL_FOLLOW,
                          note="number se chuni booking ka confirm card (g17)")
        if S == "staff_choice":
            return Expect(kinds=("confirm",), db="none",
                          after={"pending_action": "set"},
                          note="staff chuna -> usi staff ka confirm card")
        if S == "addon_choice":
            return Expect(kinds=("service_list", "slot_list", "confirm", None),
                          db="none", note="number se addon chuna -> draft aage (draft full ho to din sawal)")
        return Expect(kinds=("slot_list", "confirm", "service_list"), db="none",
                      note="picker number -> service chuni -> slots")

    return Expect(kinds=(None, "slot_list", "confirm", "order", "service_list",
                         "booking_list", "staff_choice"), db="none",
                  note="fallback cell: koi write nahi, crash nahi (rule gap — spec me note)")


@dataclass(frozen=True)
class Cell:
    state: str
    intent: str
    cat: str
    expect: Expect
    tier: str = "full"   # core = har proof gate; full = release se pehle

    @property
    def id(self) -> str:
        return f"{self.state}__{self.intent}__{self.cat}"


_TRACE_PAIRS = set()
_CORE_INTENT_IDS = {"haan", "nahi", "emergency", "service_info", "price_q",
                    "booking_req", "stop", "greeting", "offtopic"}
_CORE_STATES = {"approval_pending", "switch_choice", "handoff_open"}


def _tier_for(state_id: str, intent_id: str, cat: str) -> str:
    """Core tier: salon+kirana poora; clinic/coaching me wahi cells
    jahan category data (price/service/order) behavior badalta hai,
    plus saare traceability cells har category par."""
    if cat in ("salon", "kirana"):
        return "core"
    it = INTENT_BY_ID[intent_id]
    if it.cls == "money":
        return "core"
    if state_id in _CORE_STATES or intent_id in _CORE_INTENT_IDS:
        return "core"
    if intent_id in ("explicit_id_cancel", "booking_cancel",
                     "order_confirm_typed", "order_add"):
        return "core"
    if (state_id, intent_id) in _TRACE_PAIRS:
        return "core"
    return "full"


def build_cells():
    """Registry se cells + NA list banao (pure, DB ke bina)."""
    cells, na = [], []
    for st in STATES:
        if st.id in EXCLUDED_STATES:
            continue
        for cat in st.cats:
            for it in INTENTS:
                exp = expect_for(st.id, it.id, cat)
                if isinstance(exp, tuple):
                    na.append((st.id, it.id, cat, exp[1]))
                else:
                    cells.append(Cell(st.id, it.id, cat, exp,
                                      _tier_for(st.id, it.id, cat)))
    return cells, na


# ------------------------------------------------------------------
# TRACEABILITY — har historical phone bug -> use pakadne wale cells
# ------------------------------------------------------------------
TRACEABILITY = {
    "greeting par order buttons (18:11 IST)": [
        ("pending_order", "greeting"), ("pending_order", "fragment")],
    "slot tap par list dobara (Step 8)": [
        ("slot_offer", "slot_tap"), ("booking_confirm", "stale_tap")],
    "1900 ko discount samajhkar 600 booking": [
        ("discount_ask", "explicit_final"), ("fresh", "discount_over"),
        ("negotiating", "counter_over")],
    "counter-offer par 'Zaroor!' (Q13)": [
        ("negotiating", "counter_over"), ("negotiating", "counter_within"),
        ("negotiating", "haan"), ("negotiating", "datetime_reply")],
    "ID-8 cancel negotiation me kha gaya (Q47)": [
        ("negotiating", "explicit_id_cancel"),
        ("booking_confirm", "explicit_id_cancel"),
        ("slot_offer", "explicit_id_cancel"),
        ("pending_order", "explicit_id_cancel")],
    "discounted booking dashboard me full price (Q49)": [
        ("discount_card", "haan"), ("order_discount_card", "order_confirm_typed")],
    "burst '11:' greeting par gira (F-6)": [
        ("fresh", "burst"), ("price_offer", "burst")],
    "stale button tap purani booking dobara": [
        ("booking_confirm", "stale_tap"), ("fresh", "stale_tap"),
        ("booking_confirm", "haan")],
    "approval pending me customer Haan booking": [
        ("approval_pending", "haan"), ("approval_pending", "order_confirm_typed")],
    "order double-confirm se do Order": [
        ("pending_order", "order_confirm_typed")],
    "STOP ke baad purana order resume": [
        ("pending_order", "stop"), ("discount_card", "stop")],
    "past samay par booking": [
        ("fresh", "past_time"), ("reschedule_target", "past_time")],
    "2 bookings me andha cancel": [
        ("booking_choice", "booking_cancel"), ("booking_choice", "choice_number")],
    "reschedule bhare slot par purani booking gayi": [
        ("reschedule_target", "resched_time")],
    "discount residue full-price booking par": [
        ("negotiating", "haan"), ("discount_ask", "datetime_reply"),
        ("discount_card", "withdraw")],
    "1900 chalega fresh maang me discount ban gaya": [
        ("discount_clarify", "ambiguous_number"),
        ("discount_clarify", "explicit_final")],
    # groupC (22 Dec full suite): service-info tap ke baad Haan
    # addon loop me atka (g32) aur unknown_price partial
    # handoff par bot band hua (F7 over-block). Pehla golden
    # g32 band karta hai, dusra test_f7 partial case; matrix
    # cells dono ke ulta raasta (multi addon Haan = list
    # dobara, human handoff = koi write nahi) band rakhte hain.
    "service-info tap Haan addon loop me atka (g32)": [
        ("addon_choice", "haan"), ("addon_choice", "service_tap")],
    "partial handoff par bot band / human par write (F7)": [
        ("handoff_open", "haan"), ("handoff_open", "booking_req"),
        ("handoff_open", "stop")],
    "STOP addon loop me session poison (PendingRollback)": [
        ("addon_choice", "stop")],
}

for _pairs in TRACEABILITY.values():
    _TRACE_PAIRS.update(_pairs)

CELLS, NA_CELLS = build_cells()

# ------------------------------------------------------------------
# INVARIANTS (pure helpers — snapshot dicts par chalte hain)
# Snapshot: {"appts": {id: {"status":..., "price_inr":..., "discount_inr":...}},
#            "orders": {id: total}, "approvals": {id: status}}
# ------------------------------------------------------------------
_MONEY_RE = re.compile(r"₹\s?(\d[\d,]*)")
_APPT_ID_RE = re.compile(r"Appointment ID:?\s*(\d+)")
_CANCEL_DONE_RE = re.compile(
    r"(cancel ho gayi|cancel kar diya|cancel kar di|cancelled|cancel ho gaya)", re.I)
_BOOKED_RE = re.compile(r"(booking pakki|confirm ho gayi|Appointment ID:)", re.I)


def reply_money_amounts(reply: str) -> list[int]:
    """Reply ke Rs amounts (Appointment ID aur samay hata kar)."""
    text = _APPT_ID_RE.sub("", reply or "")
    return [int(m.replace(",", "")) for m in _MONEY_RE.findall(text)]


def check_invariants(reply: str, before: dict, after: dict,
                     allowed_money: set, ctx: dict) -> list[str]:
    """Har turn ke baad ke niyam. Failures ki list (khaali = pass)."""
    fails = []
    reply = reply or ""
    appts_b, appts_a = before["appts"], after["appts"]
    newly_cancelled = [i for i, a in appts_a.items()
                       if a["status"] == "cancelled"
                       and appts_b.get(i, {}).get("status") != "cancelled"]
    newly_booked = [i for i in appts_a if i not in appts_b]

    # (a) cancel daava -> DB cancelled; cancel daava ID ke naam ke saath.
    # Q47: customer ki confirmed booking ho to generic "request cancel
    # kar di" daava bhi fail hai — bot ko ID ke saath sach bolna hai.
    # Booking hi na ho to request-band wala daava jaayaz hai.
    if _CANCEL_DONE_RE.search(reply):
        has_confirmed = any(a["status"] == "confirmed" for a in appts_a.values())
        mentions_booking = ("appointment" in reply.lower()
                            or "booking" in reply.lower())
        if _APPT_ID_RE.search(reply) or has_confirmed or mentions_booking:
            if not newly_cancelled:
                fails.append("cancel daava hai par DB me koi booking cancelled nahi")
            if not _APPT_ID_RE.search(reply):
                fails.append("cancel daava bina Appointment ID ke (Q47 ambiguous cancel)")
    # (b) booking daava -> row hai + price snapshot sahi
    m = _APPT_ID_RE.search(reply)
    if m and _BOOKED_RE.search(reply):
        aid = int(m.group(1))
        row = appts_a.get(aid)
        if row is None:
            fails.append(f"reply Appointment ID {aid} bolta hai par DB row nahi")
        elif row["status"] == "confirmed" and aid in newly_booked:
            exp_final = ctx.get("expected_final_price")
            if exp_final is not None and row.get("price_inr") != exp_final:
                fails.append(
                    f"price snapshot galat: DB {row.get('price_inr')} != {exp_final}")
            exp_disc = ctx.get("expected_discount")
            if exp_disc is not None and (row.get("discount_inr") or 0) != exp_disc:
                fails.append(
                    f"discount snapshot galat: DB {row.get('discount_inr')} != {exp_disc}")
    # (c) reply ka har paisa sach hai
    for amt in reply_money_amounts(reply):
        if amt not in allowed_money:
            fails.append(f"reply me Rs{amt} services/approved sach se nahi milta")
    # (d) clarify/handoff par write nahi (db expectation alag se bhi hai)
    if ctx.get("expect_no_write"):
        if newly_booked or newly_cancelled:
            fails.append("no-write turn par appointment badla")
        if set(after["orders"]) != set(before["orders"]):
            fails.append("no-write turn par Order bana")
        if set(after["approvals"]) != set(before["approvals"]):
            fails.append("no-write turn par Approval bana")
    # (e) pending consistency
    st = ctx.get("result") or {}
    kind = st.get("reply_kind")
    if kind == "confirm" and not st.get("pending_action"):
        fails.append("reply_kind=confirm par pending_action nahi")
    if kind == "slot_list" and not st.get("pending_offer"):
        fails.append("reply_kind=slot_list par pending_offer nahi")
    if kind == "order" and not st.get("pending_order"):
        fails.append("reply_kind=order par pending_order nahi")
    if kind == "booking_list":
        c = st.get("pending_booking_context") or {}
        if c.get("kind") != "booking_choice":
            fails.append("booking_list par booking_choice context nahi")
    dc = st.get("discount_context") or {}
    # Handoff khula ho to dc final parked negotiation hai —
    # bot ne koi daava nahi kiya, offer team ke paas hai.
    # Card ke saath din sawal khula ho (context service_id) to
    # bhi dc final jaayaz hai — agla temporal turn wahi card
    # offer banayega.
    _ctx_i = st.get("pending_booking_context") or {}
    if dc.get("final_price_inr") is not None and not (
            st.get("pending_action") or st.get("pending_offer")
            or st.get("pending_order") or st.get("handoff")
            or _ctx_i.get("service_id")):
        fails.append("discount final price hai par card/offer/order nahi")
    if (newly_booked or newly_cancelled) and st.get("discount_context"):
        fails.append("booking/cancel poora hone par discount_context zinda hai")
    return fails


def payload_failures(kind, button_ids: list, lists_count: int) -> list[str]:
    """(f) worker payload is turn ke reply_kind se, stale state se nahi."""
    fails = []
    if kind == "confirm":
        # Booking confirm card par beech me "Slots dekhein"
        # (show_slots) jaayaz hai (Step 1 UX) — Haan pehle, Nahi
        # aakhri, beech me sirf show_slots.
        if button_ids not in (
            ["confirm_yes", "confirm_no"],
            ["confirm_yes", "show_slots", "confirm_no"],
        ):
            fails.append(f"confirm par buttons {button_ids}")
        if lists_count:
            fails.append("confirm par list gayi")
    elif kind == "order":
        if button_ids != ["order_confirm", "order_later"]:
            fails.append(f"order par buttons {button_ids}")
    elif kind == "staff_choice":
        # Worker design: 3 tak staff options buttons par
        # (staff_<id>), zyada hon to list — dono jaayaz hain.
        if button_ids:
            if not all(b.startswith("staff_") for b in button_ids):
                fails.append(f"staff_choice par buttons {button_ids}")
            if lists_count:
                fails.append(f"staff_choice par lists={lists_count}")
        elif lists_count != 1:
            fails.append(f"staff_choice par lists={lists_count}")
    elif kind in ("slot_list", "booking_list", "service_list"):
        if lists_count != 1:
            fails.append(f"{kind} par lists={lists_count}")
        if button_ids:
            fails.append(f"{kind} par buttons {button_ids}")
    elif kind is None:
        if button_ids or lists_count:
            fails.append(f"plain reply par payload leak buttons={button_ids} lists={lists_count}")
    return fails


def dump_registry() -> str:
    """--collect style dump: counts + traceability (VM audit chalata hai)."""
    lines = []
    lines.append(f"states={len(STATES)} active={len(STATES) - len(EXCLUDED_STATES)} "
                 f"excluded={len(EXCLUDED_STATES)}")
    lines.append(f"intents={len(INTENTS)}")
    lines.append(f"cells={len(CELLS)} na={len(NA_CELLS)} "
                 f"core={sum(1 for c in CELLS if c.tier == 'core')}")
    for cat in ALL_CATS:
        lines.append(f"cells[{cat}]={sum(1 for c in CELLS if c.cat == cat)}")
    for st in STATES:
        if st.id in EXCLUDED_STATES:
            continue
        n = sum(1 for c in CELLS if c.state == st.id)
        lines.append(f"state {st.id}: {n} cells")
    covered = {(c.state, c.intent) for c in CELLS}
    lines.append("traceability:")
    for bug, cells in TRACEABILITY.items():
        ok = all(pair in covered for pair in cells)
        lines.append(f"  {'OK ' if ok else 'MISS'} {bug} -> {cells}")
    lines.append("na reasons (sample):")
    seen = {}
    for s_, i_, c_, r_ in NA_CELLS:
        seen.setdefault(r_, 0)
        seen[r_] += 1
    for r_, n in sorted(seen.items(), key=lambda kv: -kv[1]):
        lines.append(f"  {n:4d}  {r_}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(dump_registry())


# ------------------------------------------------------------------
# HARNESS — golden tests wala pattern (seed, _FailingProvider,
# _FakeSender, category businesses). App imports guarded hain taaki
# registry VM par bina DB ke import/audit ho sake.
# ------------------------------------------------------------------
import asyncio
import random
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

try:
    import pytest
    from pwdlib import PasswordHash
    from sqlalchemy import delete, select
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from app.agents.graph import run_agent_turn
    from app.api.admin import ApprovalDecision, decide_approval
    from app.api.dashboard import TYPE_TEMPLATES
    from app.channels.whatsapp import build_service_row_id, build_slot_row_id
    from app.config import get_settings
    from app.db.models import (
        AdminUser, Appointment, Approval, Business, Conversation, Customer,
        Handoff, Job, Lead, Message, Order, Service, Staff,
    )
    from app.db.seed import seed_demo_salon
    from app.providers.llm import LLMResponse
    from app.services.booking import check_slots
    from app.worker.jobs import _send_whatsapp_reply

    _APP_OK = True
except Exception:  # VM audit: registry pure hai, harness PC par chalega
    _APP_OK = False

IST = ZoneInfo("Asia/Kolkata")
def _matrix_now():
    """Asal ghadi, ya MATRIX_NOW=2026-12-21T11:00 se fixed (failure repro).

    Matrix wall-clock par chalta hai (slot "agle hafte" se bante hain), isliye
    fail hone par pehle MATRIX_NOW se wahi din/ghanta dobara chalao.
    """
    import os
    raw = os.environ.get("MATRIX_NOW")
    if raw:
        return datetime.fromisoformat(raw).replace(tzinfo=IST)
    return datetime.now(IST)


NOW = _matrix_now()
_WEEKDAY_NAMES = {0: "somwar", 1: "mangalwar", 2: "budhwar", 3: "guruwar",
                  4: "shukrawar", 5: "shaniwar"}
_CATEGORY_HOURS = {d: ["10:00", "19:00"] for d in
                   ("mon", "tue", "wed", "thu", "fri", "sat")}
_CATEGORY_HOURS["sun"] = None
_CATEGORY_SERVICES = {
    "kirana": [("Atta", None, "450", "10 kg"), ("Cheeni", None, "45", "1 kg"),
               ("Chawal", None, "650", "10 kg")],
    "clinic": [("Doctor Consultation", 30, "800", None),
               ("Blood Test", 15, "600", None), ("X Ray", 20, "1200", None)],
    "coaching": [("Maths Course", 60, "5000", None),
                 ("Science Course", 60, "4500", None),
                 ("English Course", 60, "4000", None)],
}


class _FailingProvider:
    async def generate(self, **kwargs):
        raise RuntimeError("Simulated provider outage")


class _FakeSender:
    def __init__(self):
        self.texts, self.buttons, self.lists = [], [], []

    async def send_text(self, wa_id, text):
        self.texts.append((wa_id, text))
        return {"ok": True}

    async def send_interactive_buttons(self, wa_id, text, buttons):
        self.buttons.append((wa_id, text, list(buttons)))
        return {"ok": True}

    async def send_list_message(self, wa_id, body, button, sections):
        self.lists.append((wa_id, body, sections))
        return {"ok": True}

    def button_ids(self):
        return [bid for _, _, btns in self.buttons for bid, _ in btns]


async def _setup_salon(s):
    await seed_demo_salon(s)
    biz = (await s.execute(select(Business).where(
        Business.wa_phone_number_id == "demo_salon_phone_id"))).scalar_one()
    settings = dict(biz.settings or {})
    ai = dict(settings.get("ai") or {})
    if ai.get("enabled") is not True:
        ai["enabled"] = True
        settings["ai"] = ai
        biz.settings = settings
    await s.commit()
    await s.refresh(biz)
    return biz


async def _make_business(s, cat):
    if cat == "salon":
        biz = await _setup_salon(s)
        admin = (await s.execute(select(AdminUser).where(
            AdminUser.business_id == biz.id,
            AdminUser.role == "owner"))).scalars().first()
        return biz, admin, False
    tag = uuid.uuid4().hex[:8]
    biz = Business(name=TYPE_TEMPLATES[cat]["demo_name"], type=cat,
                   timezone="Asia/Kolkata",
                   wa_phone_number_id=f"mx_{cat}_{tag}",
                   owner_wa_id="919999999999",
                   opening_hours=dict(_CATEGORY_HOURS), settings={},
                   onboarding_status="completed")
    s.add(biz)
    await s.flush()
    admin = AdminUser(business_id=biz.id,
                      username=f"mxowner_{cat}_{tag}",
                      password_hash=PasswordHash.recommended().hash("mx-pass"),
                      role="owner")
    s.add(admin)
    for name, duration, price, unit in _CATEGORY_SERVICES[cat]:
        s.add(Service(business_id=biz.id, name=name, duration_min=duration,
                      price_inr=Decimal(price), unit_label=unit,
                      status="live", active=True))
    s.add(Staff(business_id=biz.id, name="Mehta",
                working_hours=dict(_CATEGORY_HOURS), active=True))
    await s.commit()
    await s.refresh(biz)
    await s.refresh(admin)
    return biz, admin, True


async def _new_customer(s, biz, tag):
    cust = Customer(business_id=biz.id,
                    wa_id=f"mx_{tag}_{uuid.uuid4().hex[:8]}", name="Matrix Test")
    s.add(cust)
    await s.flush()
    conv = Conversation(customer_id=cust.id, status="bot", is_test=True,
                        last_inbound_at=NOW)
    s.add(conv)
    await s.commit()
    await s.refresh(conv)
    return cust, conv


async def _turn(s, biz, cust, conv, message, slot_tap_id=None, service_tap_id=None):
    return await run_agent_turn(
        s, business=biz, customer_id=cust.id, conversation_id=conv.id,
        user_message=message, llm=_FailingProvider(), now=NOW,
        slot_tap_id=slot_tap_id, service_tap_id=service_tap_id)


async def _send_capture(s, biz, cust, conv, result):
    conv.last_inbound_at = NOW
    await s.commit()
    sender = _FakeSender()
    await _send_whatsapp_reply(
        s, sender=sender, business_id=biz.id, customer=cust, conversation=conv,
        reply_text=result["reply"],
        pending_action=result.get("pending_action"),
        pending_offer=result.get("pending_offer"),
        pending_order=result.get("pending_order"),
        reply_kind=result.get("reply_kind"),
        pending_booking_context=result.get("pending_booking_context"),
        now=NOW)
    return sender


async def _snapshot(s, cust, conv):
    appts = (await s.execute(select(Appointment).where(
        Appointment.customer_id == cust.id))).scalars().all()
    orders = (await s.execute(select(Order).where(
        Order.customer_id == cust.id))).scalars().all()
    apprs = (await s.execute(select(Approval).where(
        Approval.conversation_id == conv.id))).scalars().all()
    return {
        "appts": {int(a.id): {"status": a.status,
                              "price_inr": getattr(a, "price_inr", None),
                              "discount_inr": getattr(a, "discount_inr", None),
                              "starts_at": a.starts_at,
                              "service_id": int(a.service_id)} for a in appts},
        "orders": {int(o.id): float(o.total_inr) for o in orders},
        "approvals": {int(a.id): (a.status, int((a.action or {}).get("discount_inr") or 0)) for a in apprs},
    }


async def _free_slot(s, biz, service_name):
    """check_slots se pakka free slot + Hinglish message (golden pattern)."""
    svc = (await s.execute(select(Service).where(
        Service.business_id == biz.id, Service.name == service_name))).scalars().first()
    assert svc is not None, f"{service_name} seed me nahi mili"
    staff_id = (await s.execute(select(Staff.id).where(
        Staff.business_id == biz.id, Staff.active.is_(True))
        .order_by(Staff.id).limit(1))).scalar_one()
    base = NOW.date()
    for widx in range(6):
        days_ahead = (widx - base.weekday()) % 7
        if days_ahead < 7:
            days_ahead += 7
        candidate = base + timedelta(days=days_ahead)
        slots = await check_slots(s, business_id=biz.id, staff_id=staff_id,
                                  service_id=svc.id, target_date=candidate, now=NOW)
        for slot in slots:
            slot_ist = slot.astimezone(IST)
            if slot_ist.minute == 0 and 13 <= slot_ist.hour <= 18:
                period = "dopahar" if slot_ist.hour < 16 else "shaam"
                msg = f"Agle hafte {_WEEKDAY_NAMES[widx]} {period} {slot_ist.hour - 12} baje"
                return msg, slot_ist, int(staff_id), int(svc.id)
    raise AssertionError(f"{service_name} ke liye free slot nahi mila")


def _h12(hour: int) -> int:
    return hour % 12 or 12


def _period(hour: int) -> str:
    if hour < 12:
        return "subah"
    if hour < 16:
        return "dopahar"
    return "shaam"


def _slot_parts(slot_msg, slot_ist):
    weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
    period = _period(slot_ist.hour)
    # Reschedule target booking wale samay se alag hoga (+2 ghante)
    # — wahi samay noop hai, reschedule nahi.
    # Matrixfix10: hour-12 wala hisaab 12 baje par "0 baje" aur
    # subah ke slot par negative bana deta tha (parser samay
    # pakad hi nahi pata tha) — ab sahi 12-hour format.
    _r_ist = slot_ist + timedelta(hours=2)
    _r_period = _period(_r_ist.hour)
    return {
        "slot_msg": slot_msg,
        "date_msg": f"agle hafte {weekday}",
        "time_msg": f"{period} {_h12(slot_ist.hour)} baje",
        "past_msg": f"agle hafte {weekday} subah 9 baje",
        "resched_msg": f"agle hafte {weekday} {_r_period} {_h12(_r_ist.hour)} baje",
    }


async def _set_verified_resched(h) -> None:
    """Resched target asal booking ke staff/service par verified
    free slot (booking ke baad ka pehla). Booking na ho to kuch
    nahi badalta. +7 din wala target explicit date se bolega —
    "agle hafte {weekday}" parser ko booking wale din par le
    jata hai (noop)."""
    _bid = h.ctx.get("id")
    if not _bid:
        return
    _bk = await h.s.get(Appointment, int(_bid))
    if _bk is None:
        return
    _bk_ist = _bk.starts_at.astimezone(IST)
    for _add in (0, 7):
        _tdate = _bk_ist.date() + timedelta(days=_add)
        _free = await check_slots(
            h.s, business_id=h.biz.id, staff_id=int(_bk.staff_id),
            service_id=int(_bk.service_id), target_date=_tdate, now=NOW)
        _later = [d.astimezone(IST) for d in list(_free or [])
                  if d.astimezone(IST) > _bk_ist]
        if _later:
            _r = _later[0]
            _tt = (f"{_h12(_r.hour)} baje" if _r.minute == 0
                   else f"{_h12(_r.hour)}:{_r.minute:02d} baje")
            if _add == 0:
                h.ctx["resched_msg"] = (
                    f"agle hafte {_WEEKDAY_NAMES[_r.weekday()]} "
                    f"{_period(_r.hour)} {_tt}")
            else:
                h.ctx["resched_msg"] = (
                    f"{_r.day} {_r.strftime('%B')} {_period(_r.hour)} {_tt}")
            return


async def _book_via_turns(s, biz, cust, conv, service_name):
    """price -> Haan -> slot msg -> tap -> Haan (golden g4 raasta)."""
    slot_msg, slot_ist, _staff, _svc = await _free_slot(s, biz, service_name)
    await _turn(s, biz, cust, conv, f"{service_name} ka price kya hai")
    await _turn(s, biz, cust, conv, "Haan")
    r = await _turn(s, biz, cust, conv, slot_msg)
    offer = r.get("pending_offer") or {}
    tap_id = build_slot_row_id(slot_ist, int(offer.get("staff_id") or _staff))
    await _turn(s, biz, cust, conv, slot_ist.strftime("%I:%M %p").lstrip("0"),
                slot_tap_id=tap_id)
    r = await _turn(s, biz, cust, conv, "Haan")
    m = _APPT_ID_RE.search(r["reply"])
    assert m is not None, r["reply"]
    return slot_ist, int(m.group(1))


async def _pending_approval(s, conv):
    return (await s.execute(select(Approval).where(
        Approval.conversation_id == conv.id,
        Approval.status == "pending"))).scalars().first()


# ------------------------------------------------------------------
# STATE BUILDERS — real turns se state banao + predicate assert karo.
# Return ctx: ids/slots/money jo templates aur invariants use karte hain.
# ------------------------------------------------------------------
class H:
    """Ek cell ka harness context."""

    def __init__(self, s, biz, admin, cust, conv, cat, cust_ids):
        self.s, self.biz, self.admin = s, biz, admin
        self.cust, self.conv, self.cat = cust, conv, cat
        self.cust_ids = cust_ids
        self.last_result = {}
        self.cfg = CATS[cat]
        self.money = money_for(cat)
        self.ctx = {"id": 0, "id2": 0}

    async def turn(self, msg, **kw):
        r = await _turn(self.s, self.biz, self.cust, self.conv, msg, **kw)
        self.last_result = r
        return r

    async def slot_ctx(self, service_name=None):
        name = service_name or self.cfg["slot_service"]
        slot_msg, slot_ist, staff_id, svc_id = await _free_slot(self.s, self.biz, name)
        self.ctx.update(_slot_parts(slot_msg, slot_ist))
        self.ctx.update({"slot_ist": slot_ist, "staff_id": staff_id,
                         "service_id": svc_id})
        # Reschedule target verified free slot hoga (booking wale
        # samay ke baad ka pehla khaali slot, wahi din/staff).
        # check_slots contract: now kwarg zaroori hai aur return
        # list[datetime] hai (dict nahi) — round5 me yahi call
        # adhoori reh gayi thi, 45 cells TypeError par gire.
        _chk = await check_slots(
            self.s, business_id=self.biz.id, staff_id=staff_id,
            service_id=svc_id, target_date=slot_ist.date(), now=NOW,
        )
        _later = [d.astimezone(IST) for d in list(_chk or [])]
        _later = [d for d in _later if d > slot_ist]
        if _later:
            _r = _later[0]
            _wd = _WEEKDAY_NAMES[_r.weekday()]
            _per = _period(_r.hour)
            self.ctx["resched_msg"] = (
                f"agle hafte {_wd} {_per} {_h12(_r.hour)} baje"
                if _r.minute == 0
                else f"agle hafte {_wd} {_per} {_h12(_r.hour)}:{_r.minute:02d} baje"
            )
        return slot_msg, slot_ist


async def build_fresh(h: H):
    return {}


async def build_price_offer(h: H):
    r = await h.turn(h.cfg["price_msg"])
    marker = r.get("pending_booking_service")
    assert marker is not None, f"price_offer predicate fail: {r}"
    return {}


async def build_slot_offer(h: H):
    slot_msg, _ = await h.slot_ctx()
    weekday = _WEEKDAY_NAMES[h.ctx["slot_ist"].weekday()]
    r = await h.turn(f"Agle hafte {weekday} {h.cfg['slot_service']} book kar do")
    assert r.get("reply_kind") == "slot_list", f"slot_offer predicate fail: {r}"
    offer = r.get("pending_offer") or {}
    assert offer.get("slots"), offer
    proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
    h.ctx["slot_ist"] = proposed
    h.ctx.update(_slot_parts(h.ctx["slot_msg"], proposed))
    h.ctx["staff_id"] = int(offer["staff_id"])
    # Matrixfix10: _slot_parts ka +2h resched andaza proposed
    # (subah 10 baje) par "0 baje" ban jata tha — verified
    # target asal booking se dobara banao.
    await _set_verified_resched(h)
    return {}


async def _tap_proposed(h: H, r):
    offer = r.get("pending_offer") or {}
    proposed = datetime.fromisoformat(str(offer["proposed_starts_at"])).astimezone(IST)
    tap_id = build_slot_row_id(proposed, int(offer["staff_id"]))
    return await h.turn(proposed.strftime("%I:%M %p").lstrip("0"), slot_tap_id=tap_id)


async def build_booking_confirm(h: H):
    await build_slot_offer(h)
    r = await h.turn(h.ctx["slot_msg"])
    if r.get("reply_kind") != "confirm":
        r = await _tap_proposed(h, r)
    assert r.get("reply_kind") == "confirm", f"booking_confirm predicate fail: {r}"
    assert (r.get("pending_action") or {}).get("tool_name") == "book_appointment", r
    return {}


async def build_discount_ask(h: H):
    r = await h.turn(f"{h.cfg['main_service']} par discount do")
    dc = r.get("discount_context") or {}
    assert dc.get("ask_amount"), f"discount_ask predicate fail: {r}"
    return {}


async def _reject_over_discount(h: H, *, order_scope=False):
    m = h.money
    if order_scope:
        await h.turn(h.cfg["order_msg"])
        r = await h.turn(f"{m['over']} discount do")
    else:
        r = await h.turn(
            f"{h.cfg['main_service']} karwana hai, {m['final_over']} me kar do, discount chahiye")
    assert r.get("approval_pending") is True, r
    appr = await _pending_approval(h.s, h.conv)
    assert appr is not None
    fake = _FakeSender()
    out = await decide_approval(appr.id, payload=ApprovalDecision(decision="rejected"),
                                admin=h.admin, db=h.s, sender=fake)
    assert out["status"] == "rejected", out
    # Resume turn rejection ko checkpoint me laata hai (negotiation dc).
    r = await h.turn("Hmm")
    dc = r.get("discount_context") or {}
    assert dc.get("negotiating"), f"negotiating predicate fail: {r}"
    assert dc.get("discount_inr") is None, dc
    return r


async def build_discount_clarify(h: H):
    r = await h.turn(f"{h.cfg['main_service']} par {h.money['final_over']} chalega")
    dc = r.get("discount_context") or {}
    assert dc.get("ambiguous_inr"), f"discount_clarify predicate fail: {r}"
    assert "final price" in (r.get("reply") or ""), r["reply"]
    return {}


async def build_negotiating(h: H):
    await _reject_over_discount(h)
    return {}


async def build_negotiating_order(h: H):
    await _reject_over_discount(h, order_scope=True)
    return {}


async def build_approval_pending(h: H):
    r = await h.turn(f"{h.cfg['main_service']} par {h.money['over']} discount do")
    assert r.get("approval_pending") is True, f"approval predicate fail: {r}"
    assert await _pending_approval(h.s, h.conv) is not None
    return {}


async def build_switch_choice(h: H):
    await build_approval_pending(h)
    r = await h.turn(f"{h.cfg['second_service']} book kar do")
    assert r.get("intent") == "approval_switch" or r.get("approval_switch_service"), \
        f"switch_choice predicate fail: {r}"
    return {}


async def build_discount_card(h: H):
    m = h.money
    slot_msg, _ = await h.slot_ctx(h.cfg["main_service"])
    r = await h.turn(f"{h.cfg['main_service']} par {m['within']} discount do")
    assert r.get("approval_pending") is not True, r
    r = await h.turn(slot_msg)
    if r.get("reply_kind") != "confirm":
        r = await _tap_proposed(h, r)
    assert r.get("reply_kind") == "confirm", f"discount_card predicate fail: {r}"
    dc = r.get("discount_context") or {}
    assert int(dc.get("final_price_inr") or 0) == m["final_within"], dc
    h.ctx["expected_final_price"] = m["final_within"]
    h.ctx["expected_discount"] = m["within"]
    return {}


async def build_pending_order(h: H):
    r = await h.turn(h.cfg["order_msg"])
    assert r.get("reply_kind") == "order", f"pending_order predicate fail: {r}"
    assert r.get("pending_order") is not None
    return {}


async def build_order_discount_card(h: H):
    await build_pending_order(h)
    r = await h.turn(f"{h.money['within']} discount do")
    po = r.get("pending_order") or {}
    assert int(po.get("discount_inr") or 0) == h.money["within"], \
        f"order_discount_card predicate fail: {r}"
    h.ctx["expected_order_total"] = h.money["order_final_within"]
    return {}


async def build_awaiting_address(h: H):
    r = await h.turn("Atta ke saath chawal bhi add kar do, ghar par bhej do")
    po = r.get("pending_order") or {}
    assert po.get("awaiting_address"), f"awaiting_address predicate fail: {r}"
    return {}


async def build_booking_choice(h: H):
    _s1, id1 = await _book_via_turns(h.s, h.biz, h.cust, h.conv, h.cfg["slot_service"])
    _s2, id2 = await _book_via_turns(h.s, h.biz, h.cust, h.conv, h.cfg["main_service"])
    h.ctx.update({"id": id1, "id2": id2})
    r = await h.turn("appointment cancel kar do")
    assert r.get("reply_kind") == "booking_list", f"booking_choice predicate fail: {r}"
    ctx = r.get("pending_booking_context") or {}
    assert ctx.get("kind") == "booking_choice", ctx
    return {}


async def build_reschedule_target(h: H):
    _s1, id1 = await _book_via_turns(h.s, h.biz, h.cust, h.conv, h.cfg["slot_service"])
    h.ctx.update({"id": id1})
    await h.slot_ctx(h.cfg["slot_service"])
    r = await h.turn("appointment reschedule kar do")
    ctx = r.get("pending_booking_context") or {}
    assert ctx.get("kind") == "reschedule_target", f"reschedule predicate fail: {r}"
    return {}


async def build_service_picker(h: H):
    slot_msg, _ = await h.slot_ctx()
    r = await h.turn(f"{slot_msg} book kar do")
    assert r.get("reply_kind") == "service_list", f"picker predicate fail: {r}"
    ctx = r.get("pending_booking_context") or {}
    assert ctx.get("services"), ctx
    return {}


async def build_addon_choice(h: H):
    r = await h.turn(f"{h.cfg['slot_service']} aur {h.cfg['second_service']} book kar do")
    ctx = r.get("pending_booking_context") or {}
    assert ctx.get("kind") == "addon_choice", f"addon predicate fail: {r}"
    return {}


async def build_staff_choice(h: H):
    # Dusra customer NAAM WALE staff (Ravi) ka slot bharta hai; cell
    # customer wahi staff maangta hai. Pehle _book_via_turns engine
    # ke chune staff par book karta tha (Sana ho sakta tha), to Ravi
    # free rehta tha aur engine sahi confirm card deta tha — builder
    # ki galti, engine ki nahi (21 Dec pehla matrix run).
    named = (await h.s.execute(select(Staff).where(
        Staff.business_id == h.biz.id, Staff.active.is_(True),
        Staff.name.ilike("Ravi%")))).scalars().first()
    if named is None:
        named = (await h.s.execute(select(Staff).where(
            Staff.business_id == h.biz.id, Staff.active.is_(True))
            .order_by(Staff.id).limit(1))).scalar_one()
    other, other_conv = await _new_customer(h.s, h.biz, "mx-staff-other")
    h.cust_ids.append(other.id)
    # Slot NAMED staff ke liye free hona chahiye (seed salon par
    # pichhle cells ki bookings ho sakti hain) — _free_slot pehle
    # staff ke liye dekhta hai, isliye yahan named staff se check.
    # Money templates main price par hain — staff builder bhi
    # main service par hoga (Haircut 500 par explicit_final
    # 1900 target_high ban jata tha).
    _svc_row = (await h.s.execute(select(Service).where(
        Service.business_id == h.biz.id, Service.name == h.cfg["main_service"]))).scalars().first()
    slot_ist = None
    _base = NOW.date()
    for _widx in range(6):
        _days = (_widx - _base.weekday()) % 7
        if _days < 7:
            _days += 7
        _cand = _base + timedelta(days=_days)
        _slots = await check_slots(h.s, business_id=h.biz.id,
                                   staff_id=int(named.id),
                                   service_id=int(_svc_row.id),
                                   target_date=_cand, now=NOW)
        for _sl in _slots:
            _si = _sl.astimezone(IST)
            if _si.minute == 0 and 13 <= _si.hour <= 18:
                # Dusra staff bhi usi samay free ho, warna engine
                # staff_choice ki jagah named ka agla slot dega.
                _others = (await h.s.execute(select(Staff).where(
                    Staff.business_id == h.biz.id, Staff.active.is_(True),
                    Staff.id != int(named.id)))).scalars().all()
                for _ost in _others:
                    _oslots = await check_slots(h.s, business_id=h.biz.id,
                                                staff_id=int(_ost.id),
                                                service_id=int(_svc_row.id),
                                                target_date=_cand, now=NOW)
                    if any(_os.astimezone(IST) == _si for _os in _oslots):
                        slot_ist = _si
                        break
                if slot_ist is not None:
                    break
        if slot_ist is not None:
            break
    assert slot_ist is not None, "staff_choice builder: named staff ka free slot nahi mila"
    weekday = _WEEKDAY_NAMES[slot_ist.weekday()]
    period = "dopahar" if slot_ist.hour < 16 else "shaam"
    ask = (f"{named.name} ke saath agle hafte {weekday} {period} "
           f"{slot_ist.hour - 12} baje {h.cfg['main_service']} book kar do")
    r0 = await _turn(h.s, h.biz, other, other_conv, ask)
    offer0 = r0.get("pending_offer") or {}
    assert int(offer0.get("staff_id") or 0) == int(named.id), \
        f"staff_choice builder: named staff offer me nahi: {r0}"
    tap_id = build_slot_row_id(slot_ist, int(named.id))
    await _turn(h.s, h.biz, other, other_conv,
                slot_ist.strftime("%I:%M %p").lstrip("0"), slot_tap_id=tap_id)
    r0 = await _turn(h.s, h.biz, other, other_conv, "Haan")
    m0 = _APPT_ID_RE.search(r0["reply"])
    assert m0 is not None, r0["reply"]
    booked = await h.s.get(Appointment, int(m0.group(1)))
    assert booked is not None and int(booked.staff_id) == int(named.id), \
        f"staff_choice builder: booking named staff par nahi: {booked}"
    r = await h.turn(ask)
    ctx = r.get("pending_booking_context") or {}
    assert ctx.get("kind") == "staff_choice", f"staff_choice predicate fail: {r}"
    h.ctx.update(_slot_parts("", slot_ist))
    h.ctx["slot_ist"] = slot_ist
    await _set_verified_resched(h)
    return {}


async def build_handoff_open(h: H):
    if h.cat == "clinic":
        r = await h.turn("Seene me dard hai, turant dikhana hai")
    else:
        r = await h.turn("owner se baat karni hai")
    handoffs = (await h.s.execute(select(Handoff).where(
        Handoff.conversation_id == h.conv.id))).scalars().all()
    assert handoffs, f"handoff predicate fail: {r}"
    return {}


BUILDERS = {
    "fresh": build_fresh, "price_offer": build_price_offer,
    "slot_offer": build_slot_offer, "booking_confirm": build_booking_confirm,
    "discount_ask": build_discount_ask,
    "discount_clarify": build_discount_clarify,
    "negotiating": build_negotiating,
    "negotiating_order": build_negotiating_order,
    "approval_pending": build_approval_pending,
    "switch_choice": build_switch_choice, "discount_card": build_discount_card,
    "pending_order": build_pending_order,
    "order_discount_card": build_order_discount_card,
    "awaiting_address": build_awaiting_address,
    "booking_choice": build_booking_choice,
    "reschedule_target": build_reschedule_target,
    "service_picker": build_service_picker, "addon_choice": build_addon_choice,
    "staff_choice": build_staff_choice, "handoff_open": build_handoff_open,
}

# States jahan cancel/reschedule cell ke liye pehle asal booking
# banti hai, phir state builder uske upar state banata hai.
_NEEDS_BOOKING = {"fresh", "price_offer", "slot_offer", "discount_ask",
                  "discount_clarify", "negotiating", "service_picker",
                  "addon_choice", "staff_choice", "booking_confirm",
                  "discount_card", "pending_order", "order_discount_card",
                  "negotiating_order"}
_CANCEL_FAMILY = ("explicit_id_cancel", "booking_cancel",
                  "resched_time", "resched_notime")


async def _ensure_booking_for_cancel_cells(h: H, intent_id: str):
    """Cancel/reschedule cells ke liye pehle ek asal booking banao."""
    if intent_id not in _CANCEL_FAMILY:
        return
    if h.ctx.get("id") or not h.cfg["booking_type"]:
        return
    _slot, aid = await _book_via_turns(h.s, h.biz, h.cust, h.conv,
                                       h.cfg["slot_service"])
    h.ctx["id"] = aid


def _resolve(template: str, h: H) -> str:
    m = h.money
    # Order states me paisa order TOTAL par banta hai — money
    # templates bhi total par honge, main service price par nahi.
    _os = bool(h.ctx.get("order_scope"))
    values = {
        "svc": h.cfg["main_service"], "svc2": h.cfg["second_service"],
        "id": h.ctx.get("id") or 0, "id2": h.ctx.get("id2") or 0,
        "within": m["within"], "over": m["over"],
        "final_over": m["order_final_over"] if _os else m["final_over"],
        "counter_within": m["order_counter_within"] if _os else m["counter_within"],
        "counter_over": m["order_counter_over"] if _os else m["counter_over"],
        "order_add_msg": h.cfg["order_add_msg"],
        "slot_msg": h.ctx.get("slot_msg") or "kal dopahar 2 baje",
        # Matrixfix9: resched_msg yahan missing tha — template
        # "{resched_msg}" literal jata tha, parser ko samay
        # milta hi nahi tha aur har resched_time cell
        # reschedule_target par atak jata tha.
        "resched_msg": h.ctx.get("resched_msg") or "agle hafte Somvaar dopahar 3 baje",
        "time_msg": h.ctx.get("time_msg") or "dopahar 2 baje",
        "date_msg": h.ctx.get("date_msg") or "kal",
        "past_msg": h.ctx.get("past_msg") or "kal subah 9 baje",
    }
    out = template
    for k, v in values.items():
        out = out.replace("{" + k + "}", str(v))
    return out


def _allowed_money(h: H) -> set:
    m = h.money
    allowed = set(h.cfg["services"].values())
    allowed.update({m["within"], m["over"], m["final_within"], m["final_over"],
                    m["counter_within"], m["counter_over"], m["order_total"],
                    m["order_final_within"], m["order_final_over"],
                    m["order_counter_over"], m["counter_over_discount"],
                    m["counter_within_discount"], 0})
    # Combo totals (order summaries / multi booking): services
    # ke har subset ka jod sach hai, aur usi jod par within/over
    # discount ke baad ka final bhi (multi discount card).
    vals = list(h.cfg["services"].values())
    subset_sums = {0}
    for v in vals:
        subset_sums |= {s + v for s in list(subset_sums)}
    allowed |= subset_sums
    for s in subset_sums:
        for d in (m["within"], m["over"], m["counter_within_discount"],
                  m["counter_over_discount"]):
            if s - d > 0:
                allowed.add(s - d)
        # Matrixfix11: target-price maang par discount amount
        # (kul - target) bhi server sach hai — approval reply
        # wahi dikhata hai (coaching multi 9500-4400=5100).
        for t in (m["final_within"], m["final_over"], m["counter_within"],
                  m["counter_over"], m["order_final_within"],
                  m["order_final_over"], m["order_counter_over"]):
            if s - t > 0:
                allowed.add(s - t)
    return allowed


def _check_db_effect(effect: str, before: dict, after: dict, h: H, cell_id: str):
    ap_b, ap_a = before["appts"], after["appts"]
    new_appts = [i for i in ap_a if i not in ap_b]
    cancelled = [i for i, a in ap_a.items()
                 if a["status"] == "cancelled" and ap_b.get(i, {}).get("status") != "cancelled"]
    new_orders = [i for i in after["orders"] if i not in before["orders"]]
    new_apprs = [i for i in after["approvals"] if i not in before["approvals"]]
    if effect == "none":
        assert not new_appts, f"{cell_id}: nayi appointment bani {new_appts}"
        assert not cancelled, f"{cell_id}: appointment cancel hui {cancelled}"
        assert not new_orders, f"{cell_id}: Order bana {new_orders}"
        assert not new_apprs, f"{cell_id}: Approval bana {new_apprs}"
        for i in ap_b:
            assert ap_a[i]["status"] == ap_b[i]["status"], f"{cell_id}: status badla {i}"
            assert ap_a[i]["starts_at"] == ap_b[i]["starts_at"], f"{cell_id}: samay badla {i}"
    elif effect == "appt_new":
        assert len(new_appts) == 1, f"{cell_id}: appts {new_appts}"
        row = ap_a[new_appts[0]]
        assert row["status"] == "confirmed"
        svc_price = h.cfg["services"][h.cfg["slot_service"]]
        if row.get("price_inr") is not None:
            assert row["price_inr"] in (svc_price, h.money["price"]), row
    elif effect == "appt_new_final":
        assert len(new_appts) == 1, f"{cell_id}: appts {new_appts}"
        row = ap_a[new_appts[0]]
        assert row.get("price_inr") == h.money["final_within"], \
            f"{cell_id}: Q49 snapshot {row}"
        assert (row.get("discount_inr") or 0) == h.money["within"], row
    elif effect == "appt_cancelled":
        assert cancelled, f"{cell_id}: koi booking cancelled nahi"
        target = h.ctx.get(h.ctx.get("expected_cancel_id") or "id")
        if target:
            assert ap_a[target]["status"] == "cancelled", f"{cell_id}: ID {target} cancelled nahi"
        assert not new_appts, f"{cell_id}: cancel ke saath nayi booking bani"
    elif effect == "appt_rescheduled":
        target = h.ctx.get("id")
        assert target and ap_a[target]["status"] == "confirmed", f"{cell_id}: booking pakki nahi"
        assert ap_a[target]["starts_at"] != ap_b[target]["starts_at"], \
            (f"{cell_id}: samay badla nahi; kind={h.ctx.get('diag_kind')} "
             f"pa={h.ctx.get('diag_pa')} reply={h.ctx.get('diag_reply')}")
        assert not cancelled, f"{cell_id}: reschedule par cancel hua"
    elif effect == "order_new":
        assert len(new_orders) == 1, f"{cell_id}: orders {new_orders}"
        assert after["orders"][new_orders[0]] == float(h.money["order_total"]), \
            f"{cell_id}: order total {after['orders']}"
    elif effect == "order_new_final":
        assert len(new_orders) == 1, f"{cell_id}: orders {new_orders}"
        assert after["orders"][new_orders[0]] == float(h.money["order_final_within"]), \
            f"{cell_id}: order final total {after['orders']}"
    elif effect == "approval_new":
        # Supersede: wahi record par amount badla ho to bhi
        # nayi maang owner tak gayi hai (G7).
        _superseded = [
            i for i in after["approvals"]
            if i in before["approvals"]
            and after["approvals"][i][0] == "pending"
            and after["approvals"][i][1] != before["approvals"][i][1]
        ]
        assert new_apprs or _superseded, f"{cell_id}: naya Approval nahi bana"
        assert any(after["approvals"][i][0] == "pending" for i in new_apprs + _superseded), after["approvals"]
        assert not new_appts, f"{cell_id}: approval ke bina booking bani"
    elif effect == "approval_gone":
        assert not any(v[0] == "pending" for v in after["approvals"].values()), \
            f"{cell_id}: approval ab bhi pending hai"
    else:
        raise AssertionError(f"unknown db effect {effect}")


def _check_after(after_spec: dict, result: dict, before_result: dict, cell_id: str):
    for fname, want in after_spec.items():
        got = result.get(fname)
        if want == "set":
            assert got is not None, f"{cell_id}: {fname} set hona chahiye tha: {result}"
        elif want == "clear":
            assert got is None, f"{cell_id}: {fname} saaf hona chahiye tha: {got}"
        elif want == "same":
            assert got == before_result.get(fname), \
                f"{cell_id}: {fname} badal gaya: {before_result.get(fname)} -> {got}"


async def _run_turn_checked(h: H, msg: str, exp: Expect, cell_id: str,
                            before_snap: dict, before_result: dict,
                            slot_tap_id=None, service_tap_id=None):
    r = await h.turn(msg, slot_tap_id=slot_tap_id, service_tap_id=service_tap_id)
    after_snap = await _snapshot(h.s, h.cust, h.conv)
    reply = r.get("reply") or ""
    # Diagnostic: db-effect assert fail ho to reply + pending
    # action trace me dikhe (reschedule follow debug ke liye).
    h.ctx["diag_reply"] = reply
    h.ctx["diag_pa"] = (r.get("pending_action") or {}).get("tool_name")
    h.ctx["diag_kind"] = r.get("reply_kind")
    assert reply.strip(), f"{cell_id}: khaali reply"
    if exp.kinds != ("<any>",):
        assert r.get("reply_kind") in exp.kinds, \
            f"{cell_id}: reply_kind {r.get('reply_kind')} not in {exp.kinds}: {reply}"
    for frag in exp.contains:
        frag = _resolve(frag, h).replace("{price_text_of_svc}", str(h.money["price"]))
        assert frag in reply or frag in reply.replace(",", ""), \
            f"{cell_id}: reply me '{frag}' nahi: {reply}"
    for frag in exp.not_contains:
        frag = _resolve(frag, h)
        assert frag not in reply, f"{cell_id}: reply me '{frag}' nahi hona chahiye: {reply}"
    _check_db_effect(exp.db, before_snap, after_snap, h, cell_id)
    _check_after(exp.after, r, before_result, cell_id)
    # Invariants har turn par
    inv_ctx = {"result": r, "expect_no_write": exp.db == "none",
               "expected_final_price": h.ctx.get("expected_final_price"),
               "expected_discount": h.ctx.get("expected_discount")}
    if exp.db == "appt_new":
        inv_ctx["expected_final_price"] = None
    fails = check_invariants(reply, before_snap, after_snap, _allowed_money(h), inv_ctx)
    assert not fails, f"{cell_id}: invariants fail: {fails}; reply={reply}"
    # Payload is turn ke reply_kind se
    sender = await _send_capture(h.s, h.biz, h.cust, h.conv, r)
    pfails = payload_failures(r.get("reply_kind"), sender.button_ids(), len(sender.lists))
    assert not pfails, f"{cell_id}: payload fail: {pfails}"
    return r, after_snap


# Category environment cache: business+seed ek baar banta hai
# (PasswordHash/seed har cell par dohrana runtime kha jata tha).
# Har cell sirf apne customers saaf karta hai; category businesses
# process ke aakhir me saaf hote hain (atexit).
_ENV_CACHE: dict = {}


def _assert_safe_db(url: str) -> None:
    """Matrix DB me rows banata/hataata hai: sirf local DB par chalne do.

    Remote (Neon/prod) par jaan-boojhkar chalana ho to MATRIX_ALLOW_REMOTE_DB=1.
    """
    import os
    from urllib.parse import urlparse
    host = (urlparse(url.replace("+asyncpg", "")).hostname or "").lower()
    local = host in ("localhost", "127.0.0.1", "::1", "postgres", "db")
    if not local and os.environ.get("MATRIX_ALLOW_REMOTE_DB") != "1":
        raise RuntimeError(
            f"Matrix remote DB ({host}) par nahi chalega. Local DATABASE_URL "
            "lagao, ya MATRIX_ALLOW_REMOTE_DB=1 (sirf test DB ke liye).")


async def _get_env(cat: str):
    if cat not in _ENV_CACHE:
        _assert_safe_db(get_settings().database_url)
        engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
        Session = async_sessionmaker(bind=engine, class_=AsyncSession,
                                     expire_on_commit=False)
        async with Session() as s:
            biz, admin, own_biz = await _make_business(s, cat)
        _ENV_CACHE[cat] = (engine, Session, biz, admin, own_biz)
    return _ENV_CACHE[cat]


async def _cleanup_customers(Session, cust_ids):
    async with Session() as s:
        for cid in cust_ids:
            await s.execute(delete(Appointment).where(Appointment.customer_id == cid))
            await s.execute(delete(Lead).where(Lead.customer_id == cid))
            await s.execute(delete(Order).where(Order.customer_id == cid))
            conv_ids = (await s.execute(select(Conversation.id).where(
                Conversation.customer_id == cid))).scalars().all()
            for conv_id in conv_ids:
                await s.execute(delete(Handoff).where(Handoff.conversation_id == conv_id))
                msg_ids = (await s.execute(select(Message.id).where(
                    Message.conversation_id == conv_id))).scalars().all()
                if msg_ids:
                    await s.execute(delete(Job).where(Job.message_id.in_(msg_ids)))
            c = await s.get(Customer, cid)
            if c:
                await s.delete(c)
        await s.commit()


async def _delete_business_tree(Session, biz_id):
    async with Session() as s:
        cust_ids = (await s.execute(select(Customer.id).where(
            Customer.business_id == biz_id))).scalars().all()
    if cust_ids:
        await _cleanup_customers(Session, cust_ids)
    async with Session() as s:
        await s.execute(delete(Service).where(Service.business_id == biz_id))
        await s.execute(delete(Staff).where(Staff.business_id == biz_id))
        await s.execute(delete(AdminUser).where(AdminUser.business_id == biz_id))
        b = await s.get(Business, biz_id)
        if b:
            await s.delete(b)
        await s.commit()


async def _cleanup_envs():
    for cat, (engine, Session, biz, _admin, own_biz) in list(_ENV_CACHE.items()):
        if own_biz:
            await _delete_business_tree(Session, biz.id)
        await engine.dispose()
    _ENV_CACHE.clear()


async def _cleanup_leftovers():
    """Pichhle run ke bache hue matrix businesses (mx_ Number ID wale).

    atexit par cleanup interpreter shutdown se takra gaya tha
    (RuntimeError: cannot schedule new futures), isliye ab cleanup
    pytest_sessionfinish me hota hai aur bache hue rows agle run ke
    shuru me yahin saaf hote hain.
    """
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(bind=engine, class_=AsyncSession,
                                 expire_on_commit=False)
    try:
        async with Session() as s:
            leftover_ids = (await s.execute(select(Business.id).where(
                Business.wa_phone_number_id.like("mx\\_%")))).scalars().all()
        for biz_id in leftover_ids:
            await _delete_business_tree(Session, biz_id)
    finally:
        await engine.dispose()


def pytest_sessionstart(session):
    if _APP_OK:
        asyncio.run(_cleanup_leftovers())


def pytest_sessionfinish(session, exitstatus):
    if _APP_OK:
        asyncio.run(_cleanup_envs())


if _APP_OK:
    import atexit

    def _atexit_cleanup():
        try:
            asyncio.run(_cleanup_envs())
        except RuntimeError:
            pass  # interpreter band ho raha hai; sessionfinish kar chuka hoga

    atexit.register(_atexit_cleanup)


async def _run_cell(cell: Cell, msg_override: str | None = None):
    engine, Session, biz, admin, own_biz = await _get_env(cell.cat)
    cust_ids: list[int] = []
    try:
        async with Session() as s:
            cust, conv = await _new_customer(s, biz, cell.id[:24])
            cust_ids.append(cust.id)
            h = H(s, biz, admin, cust, conv, cell.cat, cust_ids)
            if cell.state in ("pending_order", "order_discount_card",
                              "negotiating_order", "awaiting_address"):
                h.ctx["order_scope"] = True
            if cell.state == "booking_choice" and cell.intent == "choice_number":
                h.ctx["expected_cancel_id"] = "id2"
            intent = INTENT_BY_ID[cell.intent]
            # Cancel/reschedule cells: pehle booking, phir state (state
            # builder booking ke baad wali state banata hai jahan chahiye).
            if cell.state in _NEEDS_BOOKING:
                await _ensure_booking_for_cancel_cells(h, cell.intent)
            await BUILDERS[cell.state](h)
            if h.ctx.get("slot_msg") is None and CATS[cell.cat]["booking_type"]:
                await h.slot_ctx()
            # Matrixfix10: booking ho to resched target hamesha
            # asal booking ke staff/service par verified slot —
            # koi builder purana andaza na chhode.
            if h.ctx.get("id"):
                await _set_verified_resched(h)
            before_snap = await _snapshot(s, cust, conv)
            # State-after 'same' builder ke aakhri turn result se milta hai.
            before_result = h.last_result or {}
            turns = ((msg_override,) if msg_override
                     else (intent.turns or (intent.templates[0],)))
            r = None
            for t_idx, tmsg in enumerate(turns):
                slot_tap_id = service_tap_id = None
                if intent.tap == "slot":
                    slot_tap_id = build_slot_row_id(h.ctx["slot_ist"], int(h.ctx["staff_id"]))
                elif intent.tap == "stale_slot":
                    stale = h.ctx["slot_ist"] + timedelta(hours=2)
                    slot_tap_id = build_slot_row_id(stale, int(h.ctx["staff_id"]))
                elif intent.tap == "service":
                    svc_id = h.ctx.get("service_id")
                    if svc_id is None:
                        svc = (await s.execute(select(Service).where(
                            Service.business_id == biz.id,
                            Service.name == h.cfg["slot_service"]))).scalars().first()
                        svc_id = int(svc.id)
                    service_tap_id = build_service_row_id(int(svc_id))
                exp = cell.expect if t_idx == len(turns) - 1 else Expect(
                    kinds=(None, "slot_list", "confirm", "service_list",
                           "booking_list", "order", "staff_choice"), db="none",
                    note="burst ka pehla tukda")
                r, before_snap = await _run_turn_checked(
                    h, _resolve(tmsg, h), exp, cell.id, before_snap,
                    before_result, slot_tap_id=slot_tap_id,
                    service_tap_id=service_tap_id)
                before_result = r
            follows = cell.expect.follow
            if cell.intent in _CANCEL_FAMILY and not h.ctx.get("id"):
                follows = ()  # kirana: booking hi nahi, not-found hi poora cell hai
            for fmsg, fkinds, fdb in follows:
                fexp = Expect(kinds=fkinds, db=fdb)
                if fdb == "appt_new":
                    fexp.contains = ("Appointment ID",)
                r, before_snap = await _run_turn_checked(
                    h, fmsg, fexp, cell.id + "+follow", before_snap, before_result)
                before_result = r
            if cell.intent == "stop":
                await s.refresh(cust)
                assert cust.opted_out is True, f"{cell.id}: STOP par opted_out nahi"
    finally:
        await _cleanup_customers(Session, cust_ids)


def _cell_params():
    params = []
    for c in CELLS:
        marks = [pytest.mark.matrix_core] if c.tier == "core" else []
        params.append(pytest.param(c, id=c.id, marks=marks))
    return params


if _APP_OK:
    @pytest.mark.parametrize("cell", _cell_params())
    def test_state_intent_matrix(cell):
        asyncio.run(_run_cell(cell))

    @pytest.mark.parametrize("seed", [11, 23, 37, 41, 53, 67, 71, 83, 97, 103,
                                      113, 127, 131, 139, 149, 157, 163, 173, 179, 181])
    def test_matrix_random_sequences(seed):
        """Seeded random conversation: invariants har turn par.

        Deterministic seeds — CI flake nahi. Sequence intent catalog
        se banti hai; taps sirf tab jab offer zinda ho.
        """
        asyncio.run(_run_random_sequence(seed))


async def _run_random_sequence(seed: int):
    rng = random.Random(seed)
    cat = "kirana" if seed % 5 == 0 else "salon"
    engine, Session, biz, admin, own_biz = await _get_env(cat)
    cust_ids: list[int] = []
    try:
        async with Session() as s:
            cust, conv = await _new_customer(s, biz, f"rand{seed}")
            cust_ids.append(cust.id)
            h = H(s, biz, admin, cust, conv, cat, cust_ids)
            if CATS[cat]["booking_type"]:
                await h.slot_ctx()
                _slot, aid = await _book_via_turns(s, biz, cust, conv,
                                                   h.cfg["slot_service"])
                h.ctx["id"] = aid
            pool = [i for i in INTENTS if i.id not in ("stop", "emergency",
                                                       "burst", "address_reply")]
            before_snap = await _snapshot(s, cust, conv)
            for step in range(8):
                intent = rng.choice(pool)
                slot_tap_id = service_tap_id = None
                if intent.tap == "slot" and h.ctx.get("slot_ist"):
                    slot_tap_id = build_slot_row_id(h.ctx["slot_ist"],
                                                    int(h.ctx["staff_id"]))
                elif intent.tap == "service" and h.ctx.get("service_id"):
                    service_tap_id = build_service_row_id(int(h.ctx["service_id"]))
                msg = _resolve(rng.choice(intent.templates), h) if intent.templates else "Haan"
                r = await h.turn(msg, slot_tap_id=slot_tap_id,
                                 service_tap_id=service_tap_id)
                after_snap = await _snapshot(s, cust, conv)
                reply = r.get("reply") or ""
                assert reply.strip(), f"seed {seed} step {step}: khaali reply"
                inv_ctx = {"result": r, "expect_no_write": False,
                           "expected_final_price": None, "expected_discount": None}
                fails = check_invariants(reply, before_snap, after_snap,
                                         _allowed_money(h), inv_ctx)
                assert not fails, \
                    f"seed {seed} step {step} intent {intent.id}: {fails}; reply={reply}"
                sender = await _send_capture(s, biz, cust, conv, r)
                pfails = payload_failures(r.get("reply_kind"),
                                          sender.button_ids(), len(sender.lists))
                assert not pfails, f"seed {seed} step {step}: {pfails}"
                before_snap = after_snap
    finally:
        await _cleanup_customers(Session, cust_ids)


# ------------------------------------------------------------------
# v6: Hinglish spelling variants + lambi conversations (22 Dec)
# Asal customer jaisi likhawat: vowel-gire roop ("krtn"), beech-space
# ("hair cut"), Roman Hindi shabd ("bal katne hai"), "krdo" jaisi
# chipki likhawat. Har case matrix cell ki tarah band hai — builder
# state + variant turn + invariants, taaki dobara na toote.
# ------------------------------------------------------------------
_VARIANT_CASES = [
    # (case_id, builder_state, msg, contains, db, follow_msg, follow_db)
    ("krtn_fresh", "fresh", "krtn chahiye", ("Keratin",), "none", None, None),
    ("hercut_fresh", "fresh", "hercut kar do", ("Haircut",), "none", None, None),
    ("hair_cut_space_fresh", "fresh", "hair cut kar do", ("Haircut",), "none", None, None),
    ("bal_kat_fresh", "fresh", "bal katne hai", ("Haircut",), "none", None, None),
    ("dadhi_fresh", "fresh", "dadhi banani hai", ("Beard",), "none", None, None),
    ("kal_3baje_fresh", "fresh", "kal 3 baje keratin", ("Keratin",), "none", None, None),
    ("me_kar_do_discount_ask", "discount_ask", "{final_over} me kar do",
     ("{final_over}",), "approval_new", None, None),
    ("haan_kar_do_confirm", "booking_confirm", "haan kar do",
     (), "appt_new", None, None),
    ("cancel_krdo_booking", "fresh", "cancel krdo",
     (), "none", "Haan", "appt_cancelled"),
]


async def _run_variant_case(case):
    case_id, state_id, msg, contains, db, follow_msg, follow_db = case
    engine, Session, biz, admin, own_biz = await _get_env("salon")
    cust_ids: list[int] = []
    try:
        async with Session() as s:
            cust, conv = await _new_customer(s, biz, f"var_{case_id}")
            cust_ids.append(cust.id)
            h = H(s, biz, admin, cust, conv, "salon", cust_ids)
            await BUILDERS[state_id](h)
            if follow_db == "appt_cancelled":
                await _ensure_booking_for_cancel_cells(h, "booking_cancel")
            before_snap = await _snapshot(s, cust, conv)
            exp = Expect(kinds=("<any>",), contains=contains, db=db)
            _r, after_snap = await _run_turn_checked(
                h, _resolve(msg, h), exp, f"variant_{case_id}",
                before_snap, h.last_result)
            if follow_msg:
                fexp = Expect(kinds=("<any>",), db=follow_db)
                await _run_turn_checked(
                    h, follow_msg, fexp, f"variant_{case_id}_follow",
                    after_snap, h.last_result)
    finally:
        await _cleanup_customers(Session, cust_ids)


if _APP_OK:
    @pytest.mark.parametrize("case", _VARIANT_CASES, ids=[c[0] for c in _VARIANT_CASES])
    def test_hinglish_variant_turns(case):
        """Variant likhawat par engine wahi kare jo sahi likhawat par."""
        asyncio.run(_run_variant_case(case))

    @pytest.mark.parametrize("seed", [7, 19, 29, 43, 59, 73, 89, 101])
    def test_matrix_long_sequences(seed):
        """14-turn conversation: beech me iraada badle, invariants har turn."""
        asyncio.run(_run_long_sequence(seed))


async def _run_long_sequence(seed: int):
    """Lambi baat-cheet (v6): booking -> paisa -> cancel/badlav ->
    dobara booking. Har phase ka intent pool alag hai taaki iraada
    asal me badle; har turn par wahi 6 invariants + payload check."""
    rng = random.Random(seed * 1000 + 17)
    cat = ("salon", "clinic", "coaching", "kirana")[seed % 4]
    engine, Session, biz, admin, own_biz = await _get_env(cat)
    cust_ids: list[int] = []
    try:
        async with Session() as s:
            cust, conv = await _new_customer(s, biz, f"long{seed}")
            cust_ids.append(cust.id)
            h = H(s, biz, admin, cust, conv, cat, cust_ids)
            if CATS[cat]["booking_type"]:
                await h.slot_ctx()
                _slot, aid = await _book_via_turns(s, biz, cust, conv,
                                                   h.cfg["slot_service"])
                h.ctx["id"] = aid
            excluded = ("stop", "emergency", "burst", "address_reply")
            if not CATS[cat]["booking_type"]:
                # Kirana: slot_ctx chalta hi nahi, ctx me
                # service_id/staff_id nahi hota — tap iraade
                # harness KeyError dete the (seeds 19/43/59).
                # Tap coverage booking categories me hai;
                # kirana me jhootha tap nahi bhejenge.
                excluded = excluded + ("slot_tap", "service_tap", "stale_tap")
            by_cls: dict[str, list] = {}
            for i in INTENTS:
                if i.id in excluded:
                    continue
                by_cls.setdefault(i.cls, []).append(i)

            def pool(*classes):
                out = []
                for c in classes:
                    out.extend(by_cls.get(c, []))
                return out or [i for i in INTENTS if i.id not in excluded]

            phases = [
                pool("service", "temporal", "tap", "confirm"),   # booking bane
                pool("money", "confirm", "reject"),              # paisa/discount
                pool("cancel", "temporal", "money"),             # cancel/badlav
                pool("service", "temporal", "confirm", "tap", "money"),  # dobara
            ]
            before_snap = await _snapshot(s, cust, conv)
            for step in range(14):
                intent = rng.choice(phases[min(step // 4, 3)] if step < 12 else phases[3])
                slot_tap_id = service_tap_id = None
                if intent.tap == "slot" and h.ctx.get("slot_ist"):
                    slot_tap_id = build_slot_row_id(h.ctx["slot_ist"],
                                                    int(h.ctx["staff_id"]))
                elif intent.tap == "service" and h.ctx.get("service_id"):
                    service_tap_id = build_service_row_id(int(h.ctx["service_id"]))
                msg = _resolve(rng.choice(intent.templates), h) if intent.templates else "Haan"
                r = await h.turn(msg, slot_tap_id=slot_tap_id,
                                 service_tap_id=service_tap_id)
                after_snap = await _snapshot(s, cust, conv)
                reply = r.get("reply") or ""
                assert reply.strip(), f"long seed {seed} step {step}: khaali reply"
                inv_ctx = {"result": r, "expect_no_write": False,
                           "expected_final_price": None, "expected_discount": None}
                fails = check_invariants(reply, before_snap, after_snap,
                                         _allowed_money(h), inv_ctx)
                assert not fails, \
                    f"long seed {seed} step {step} intent {intent.id}: {fails}; reply={reply}"
                sender = await _send_capture(s, biz, cust, conv, r)
                pfails = payload_failures(r.get("reply_kind"),
                                          sender.button_ids(), len(sender.lists))
                assert not pfails, f"long seed {seed} step {step}: {pfails}"
                before_snap = after_snap
    finally:
        await _cleanup_customers(Session, cust_ids)


def test_match_services_hinglish_variants():
    """Pure: service-match variants (VM par bhi chal sakta hai jahan
    supervisor import ho jaye; warna PC par chalega)."""
    try:
        from app.agents.supervisor import match_services
    except Exception:
        pytest.skip("supervisor import VM par nahi hua — PC par chalega")
    svcs = [(1, "Haircut"), (2, "Beard"), (3, "Facial"),
            (4, "Keratin"), (5, "Hair Spa")]
    cases = {
        "krtn chahiye": "Keratin",
        "hercut kar do": "Haircut",
        "hair cut kar do": "Haircut",
        "bal katne hai": "Haircut",
        "dadhi banani hai": "Beard",
        "kratin karwana hai": "Keratin",
        "hairspa kar do": "Hair Spa",
        "keratin1900 me": "Keratin",
    }
    for msg, want in cases.items():
        got = [name for _id, name in match_services(msg, svcs)]
        assert want in got, f"{msg!r} par {want} nahi mila: {got}"
    # Invent kabhi nahi: rakam/cancel wale message par service nahi.
    assert match_services("1900 me kar do", svcs) == []
    assert match_services("cancel krdo", svcs) == []
    # "spa" akela Hair Spa nahi hai (do token chahiye) — engine
    # service list dikhayega, galat booking nahi karega.
    assert match_services("spa kar do", svcs) == []


# ------------------------------------------------------------------
# Registry integrity (pure — VM par bhi chalta hai)
# ------------------------------------------------------------------
def test_registry_integrity():
    covered = {(c.state, c.intent) for c in CELLS}
    na_pairs = {(s_, i_) for s_, i_, _c, _r in NA_CELLS}
    for st in STATES:
        if st.id in EXCLUDED_STATES:
            continue
        for it in INTENTS:
            assert (st.id, it.id) in covered or (st.id, it.id) in na_pairs, \
                f"cell missing bina NA reason: {st.id} x {it.id}"
    for bug, cells in TRACEABILITY.items():
        for pair in cells:
            assert pair in covered, f"traceability miss: {bug} -> {pair}"
    assert len(CELLS) > 300, len(CELLS)
