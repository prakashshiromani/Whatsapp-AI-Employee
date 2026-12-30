"""Audit-3 B: booking/agent bhasha tod test (30 Dec 2026).

Sirf report ke liye hai, FIX nahi. Pure hisse (audit2_core, slots,
grounding) bina DB/LLM chalte hain. DB wale hisse file-assert hain;
asal DB proof PC par in naamon se chalega:
  test_audit3_b_implicit_2plus_booking_list_choice_db
  test_audit3_b_implicit_service_naam_reschedule_db
  test_audit3_b_llm_fail_handoff_baad_booking_db
  test_audit3_b_chhutti_staff_band_warning_db
  test_audit3_b_future_done_teeno_raaste_db
  test_audit3_b_duplicate_sane_db
Naam test_tod_* wale jaan-bujh kar desired bartav likhte hain:
fail hona hi tod ka saboot hai.
"""
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.security.grounding import price_guard_check
from app.services.audit2_core import (
    corrected_invalid_time_text,
    format_opening_hours,
    future_done_blocked,
    has_positive_action,
    horizon_reply,
    invalid_date_phrase,
    is_address_question,
    is_booking_request_text,
    is_implicit_reschedule_request,
    is_timing_question,
    negated_actions,
    norm_service_name,
    sane_service_warning,
    unknown_salon_service,
)
from app.services.slots import (
    invalid_time_phrase,
    parse_hinglish_datetime,
    parse_time_phrase,
)

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 30, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _seg(src, start, end):
    return src.split(start, 1)[1].split(end, 1)[0]


# ------------------------------------------------ implicit reschedule
def test_implicit_pattern_basic():
    assert is_implicit_reschedule_request("meri booking 1 baje kar do")
    assert is_implicit_reschedule_request("booking kal kar do")
    assert is_implicit_reschedule_request(
        "cancel nahi, 4 baje kar do")
    assert not is_implicit_reschedule_request(
        "nayi booking 1 baje kar do")
    assert not is_implicit_reschedule_request("booking kar do")


def test_implicit_2plus_booking_list_wiring():
    nodes = _read("app/agents/nodes.py")
    # 2+ booking par list, pehli andhe me nahi; horizon choice par bhi.
    assert '"kind": "booking_choice"' in nodes
    assert "Kaunsi booking" in nodes
    choice = _seg(nodes, 'if _pctx0.get("kind") == "booking_choice":',
                  'if _pctx0.get("kind") == "reschedule_target":')
    assert "horizon_reply(" in choice


def test_tod_implicit_service_naam_gate():
    # "meri haircut booking 1 baje kar do": detected service hote hi
    # implicit gate band hai, nayi booking picker khul sakta hai.
    nodes = _read("app/agents/nodes.py")
    guard = _seg(nodes, "Audit-2 deterministic guards",
                 "Scenario pack (2026-12-20)")
    assert "not state.get(\"detected_service_ids\")" not in guard


def test_tod_implicit_bina_booking_saaf_jawab():
    # Booking hai hi nahi to "koi booking nahi mili" aana chahiye,
    # chup-chaap nayi booking picker nahi.
    nodes = _read("app/agents/nodes.py")
    guard = _seg(nodes, "Audit-2 deterministic guards",
                 "Scenario pack (2026-12-20)")
    assert "koi upcoming booking nahi" in guard


def test_tod_implicit_choice_slot_free_check():
    # List se booking chunne par confirm card se pehle naya slot
    # free hai ya nahi, ye jaanch honi chahiye (single-booking
    # raaste par hai, choice raaste par nahi).
    nodes = _read("app/agents/nodes.py")
    choice = _seg(nodes, 'if _pctx0.get("kind") == "booking_choice":',
                  'if _pctx0.get("kind") == "reschedule_target":')
    assert "check_slots" in choice or "_validate_slot_time" in choice


def test_tod_implicit_devanagari_aur_typo():
    assert is_implicit_reschedule_request(
        "मेरी booking 1 बजे कर दो")
    assert is_implicit_reschedule_request("meri booking 4 bjae kar do")
    assert is_implicit_reschedule_request("meri booking 4 bajay kar do")


def test_tod_do_kaam_implicit_plus_price():
    # Ek message, do kaam: reschedule + price sawal.
    assert is_implicit_reschedule_request(
        "meri booking 4 baje kar do aur haircut price batao")


# ------------------------------------------------------- samay bhasha
def test_saadhe_sava_paune_variants():
    for text in ("saadhe 4 baje", "sadhe chaar", "saade 4 bje"):
        assert parse_time_phrase(text)[0] == time(16, 30), text
    for text in ("sava 4 baje", "sawa chaar"):
        assert parse_time_phrase(text)[0] == time(16, 15), text
    for text in ("paune 4 baje", "poune chaar", "pauna 4 bje"):
        assert parse_time_phrase(text)[0] == time(15, 45), text
    assert parse_time_phrase("paune 12 baje")[0] == time(11, 45)
    assert parse_time_phrase("saadhe 12 baje")[0] == time(12, 30)
    assert parse_time_phrase("dedh baje")[0] == time(13, 30)
    assert parse_time_phrase("dhai baje")[0] == time(14, 30)
    assert parse_time_phrase("४ बजे")[0] == time(16, 0)


def test_tod_devanagari_ghanta_shabd():
    assert parse_time_phrase("साढ़े चार बजे")[0] == time(16, 30)
    assert parse_hinglish_datetime(
        "कल चार बजे", NOW).target_time == time(16, 0)


def test_tod_baje_typo_bajay():
    assert parse_time_phrase("4 bajay")[0] == time(16, 0)
    assert parse_time_phrase("chaar bajay")[0] == time(16, 0)


def test_tod_fresh_revision_samay_date():
    # Picker ke bahar fresh message me bhi revision ka dusra
    # hissa hi sach hai.
    assert parse_hinglish_datetime(
        "kal 4 baje nahi, 5 baje", NOW).target_time == time(17, 0)
    assert parse_hinglish_datetime(
        "parso nahi, kal 4 baje", NOW).target_date == date(2026, 12, 31)
    assert parse_hinglish_datetime(
        "kal nahi, aaj 4 baje", NOW).target_date == date(2026, 12, 30)
    assert parse_hinglish_datetime(
        "somwar nahi, mangalwar 4 baje", NOW).target_date == date(2027, 1, 5)
    assert parse_hinglish_datetime(
        "21 december nahi, 22 december 4 baje",
        NOW).target_date == date(2027, 12, 22)


# ------------------------------------------------------------ negation
def test_negation_basic_mixed():
    assert negated_actions("cancel nahi karni") == {"cancel"}
    assert negated_actions("book mat karna") == {"book"}
    assert negated_actions("kal nahi, parso book kar do") == set()
    neg = negated_actions("cancel nahi, reschedule kar do")
    assert neg == {"cancel"}
    assert has_positive_action("cancel nahi, reschedule kar do", neg)
    assert not has_positive_action("cancel nahi karni", {"cancel"})


def test_tod_negation_variants():
    assert negated_actions("cancel nahin karni") == {"cancel"}
    assert negated_actions("cancel karna nahi hai") == {"cancel"}
    assert negated_actions("कैंसल नहीं करना") == {"cancel"}
    assert negated_actions("बुक मत करो") == {"book"}
    assert negated_actions("don’t cancel my booking") == {"cancel"}
    assert negated_actions("mat karo cancel") == {"cancel"}


def test_tod_negation_mixed_wahi_action():
    # Mana ek booking/service ka, positive dusri ka — dusra chalega.
    text = "haircut book mat karna, beard book kar do"
    assert has_positive_action(text, negated_actions(text))
    text2 = "kal book mat karna, parso book kar do"
    assert has_positive_action(text2, negated_actions(text2))
    text3 = "ye booking cancel nahi karni, dusri booking cancel kar do"
    assert has_positive_action(text3, negated_actions(text3))


# --------------------------------------------------------- galat samay
def test_galat_time_aur_sudhaar():
    parsed = parse_hinglish_datetime("kal 25 baje", NOW)
    assert parsed.invalid_time == "25 baje"
    assert parsed.target_time is None
    assert invalid_time_phrase("13 baje")
    assert corrected_invalid_time_text(
        "25 baje mat karna, 4 baje") is not None
    fixed = parse_hinglish_datetime("25 baje nahi, 4 baje", NOW)
    assert fixed.invalid_time is None
    assert fixed.target_time == time(16, 0)
    broken = parse_hinglish_datetime("4 baje nahi, 25 baje", NOW)
    assert broken.invalid_time == "25 baje"


def test_tod_galat_time_sudhaar_variants():
    for text in ("paune 25 nahi, paune 4 baje",
                 "25 baje galat bola, 4 baje",
                 "25 baje sorry, 4 baje",
                 "२५ बजे नहीं, ४ बजे"):
        parsed = parse_hinglish_datetime(text, NOW)
        assert parsed.invalid_time is None, text
        assert parsed.target_time is not None, text


# ------------------------------------------------- door date / galat date
def test_horizon_reply_aur_door_date():
    reply = horizon_reply("15 Aug", 30)
    assert "30 din" in reply and "najdeek" not in reply
    parsed = parse_hinglish_datetime("2 mahine baad 4 baje", NOW)
    assert parsed.target_date > date(2027, 1, 29)
    nodes = _read("app/agents/nodes.py")
    assert nodes.count("horizon_reply(") >= 3


def test_tod_door_date_variants():
    for text in ("agle saal haircut 4 baje",
                 "next year haircut at 4 pm",
                 "90 din baad haircut 4 baje"):
        assert parse_hinglish_datetime(
            text, NOW).target_date is not None, text


def test_tod_explicit_saal_month_naam():
    # Saal bola hai to wahi saal sach hai, agla saal nahi.
    assert parse_hinglish_datetime(
        "10 january 2028 ko 4 baje", NOW).target_date == date(2028, 1, 10)
    assert parse_hinglish_datetime(
        "29 february 2028 ko 4 baje", NOW).target_date == date(2028, 2, 29)
    assert parse_hinglish_datetime(
        "15th august ko 4 baje", NOW).target_date is not None


def test_galat_date_saal_ke_saath():
    assert invalid_date_phrase("31 february", year=2026) == "31 February"
    assert invalid_date_phrase("29 february 2027")
    assert invalid_date_phrase("29 february 2028") is None
    assert invalid_date_phrase("29/02/2027")
    assert invalid_date_phrase("29/02/2028") is None
    assert invalid_date_phrase("31/02", year=2026)


def test_tod_galat_date_sudhaar():
    assert invalid_date_phrase(
        "31 february nahi, 28 february", year=2027) is None


# ------------------------------------------------------ unknown service
def test_unknown_massage():
    assert unknown_salon_service(
        "massage karwana hai", ["Haircut", "Beard"]) == "Massage"
    assert unknown_salon_service(
        "massage karwana hai", ["Haircut", "Massage"]) is None
    assert is_booking_request_text("massage chahiye")


def test_tod_unknown_massage_variants():
    assert unknown_salon_service(
        "malish karwana hai", ["Haircut"]) is not None
    assert unknown_salon_service(
        "masage karwana hai", ["Haircut"]) is not None
    assert is_booking_request_text("मालिश करवानी है")
    assert unknown_salon_service(
        "मालिश करवानी है", ["Haircut"]) is not None


def test_tod_do_kaam_massage_plus_haircut():
    # Detected haircut hote hi unknown-service guard band hai;
    # massage chup-chaap girna nahi chahiye.
    nodes = _read("app/agents/nodes.py")
    guard = _seg(nodes, "Audit-2 deterministic guards",
                 "Scenario pack (2026-12-20)")
    assert "not state.get(\"detected_service_ids\")" not in guard


# ---------------------------------------------------------- LLM-fail
def test_llm_fail_timing_address_data_se():
    assert is_timing_question("aap kab tak khule ho?")
    assert is_address_question("salon kahan hai?")
    hours = {d: ["10:00", "19:00"] for d in
             ("mon", "tue", "wed", "thu", "fri", "sat")}
    hours["sun"] = None
    assert "Sunday band" in format_opening_hours(hours)
    assert format_opening_hours({}) is None
    nodes = _read("app/agents/nodes.py")
    assert 'settings or {}).get("address")' in nodes
    assert "_create_unknown_fact_handoff" in nodes


def test_tod_timing_address_variants():
    for text in ("kitne baje khulte ho", "aaj khula hai?",
                 "shop kab se kab tak hai", "what are your hours?",
                 "are you open today?", "समय क्या है",
                 "कब खुलता है"):
        assert is_timing_question(text), text
    for text in ("location bhejo", "kahan aana hai",
                 "salon kidhar padega", "where is your salon",
                 "पता क्या है"):
        assert is_address_question(text), text


def test_llm_fail_english_booking_parser():
    parsed = parse_hinglish_datetime(
        "I want a haircut tomorrow at 3 pm", NOW)
    assert parsed.target_date == date(2026, 12, 31)
    assert parsed.target_time == time(15, 0)
    sup = _read("app/agents/supervisor.py")
    assert 'any(w in text for w in ("want", "need"))' in sup


def test_tod_english_booking_variants():
    sup = _read("app/agents/supervisor.py")
    # "Haircut tomorrow 3 o'clock" / "schedule ... tomorrow at 3" /
    # "Can I get a haircut tomorrow?" bhi deterministic booking hon.
    assert "o'clock" in sup or 'o\\\'clock' in sup
    assert '"schedule"' in sup
    assert "can i get" in sup


def test_llm_fail_handoff_pause_nahi_wiring():
    nodes = _read("app/agents/nodes.py")
    seg = _seg(nodes, "async def _create_provider_fail_handoff",
               "def _order_summary_text")
    assert 'reason="provider_fail"' in seg
    assert 'conv.status = "human"' not in seg
    sup = _read("app/agents/supervisor.py")
    # Pause ka sach conv.status human + open row dono hain.
    assert 'str(conv.status or "") != "human"' in sup


def test_tod_do_kaam_timing_plus_booking():
    # Timing sawal + booking ek message me: support guard sirf
    # role=support par hai, booking raaste par timing gir jata hai.
    nodes = _read("app/agents/nodes.py")
    booking_guard = _seg(nodes, "Audit-2 deterministic guards",
                         "Scenario pack (2026-12-20)")
    assert "is_timing_question" in booking_guard


# ------------------------------------------- chhutti / staff band
def test_chhutti_staff_band_warning_wiring():
    for rel in ("app/api/dashboard.py", "app/api/mobile.py"):
        src = _read(rel)
        assert "bookings_on_date" in src, rel
        assert "upcoming_staff_bookings" in src, rel
        assert "reassign_to_staff_id" in src, rel
        assert "confirm_with_bookings" in src, rel
    help_bot = _read("app/services/help_bot.py")
    assert "upcoming_staff_bookings" in help_bot
    assert "bookings_on_date" in help_bot
    assert "staff_reassign_problem" in help_bot


def test_tod_help_bot_weekday_band_booking_warning():
    # Help Bot working_hours card par band din ki booking list
    # warning me aani chahiye (dashboard/mobile par hai).
    help_bot = _read("app/services/help_bot.py")
    seg = _seg(help_bot, 'elif kind == "working_hours":',
               'elif kind == "holiday_add":')
    assert "closed_weekday_bookings" in seg or "warn_row" in seg


def test_tod_staff_break_booking_warning():
    # Break lagane se pehle us samay ki booking warning aaye.
    dash = _read("app/api/dashboard.py")
    seg = _seg(dash, "async def settings_staff_breaks",
               "async def settings_deactivate_staff")
    assert "booking" in seg.lower().split("break save")[0] \
        and ("upcoming" in seg or "bookings_on_date" in seg
             or "confirm_with_bookings" in seg)


def test_tod_hours_chhota_booking_warning():
    # Timing 10-19 se 10-12 karne par 4 baje wali booking warning.
    help_bot = _read("app/services/help_bot.py")
    guards = _read("app/services/audit2_guards.py")
    seg = _seg(guards, "def _hours_impact", "async def hours_impact_bookings")
    assert "shrunk" in seg and "outside_new" in seg
    assert help_bot.count("hours_impact_bookings") >= 2


# ------------------------------------------------ future Done / duplicate
def test_future_done_pure_aur_wiring():
    future = datetime.now(timezone.utc) + timedelta(days=1)
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    assert future_done_blocked(future, "completed")
    assert future_done_blocked(future, "no_show")
    assert future_done_blocked(future, "cancelled") is None
    assert future_done_blocked(past, "completed") is None
    for rel in ("app/api/dashboard.py", "app/api/mobile.py",
                "app/api/admin.py"):
        assert "future_done_blocked" in _read(rel), rel


def test_duplicate_case_space():
    assert norm_service_name(" Massage ") == norm_service_name("massage")
    assert norm_service_name("Hair  Spa") == norm_service_name("hair spa")
    assert norm_service_name("Hair\tSpa") == norm_service_name("hair spa")
    assert "uq_services_business_name_live" in _read("app/db/models.py")
    for rel in ("app/api/dashboard.py", "app/api/mobile.py",
                "app/api/admin.py"):
        assert "duplicate_live_service" in _read(rel), rel


def test_tod_duplicate_punct_zerowidth():
    assert norm_service_name("Hair-Spa") == norm_service_name("Hair Spa")
    assert norm_service_name("Massage.") == norm_service_name("Massage")
    assert norm_service_name("Massage​") == norm_service_name("Massage")
    assert norm_service_name("HairSpa") == norm_service_name("Hair Spa")


def test_sane_limit_boundaries():
    assert sane_service_warning("Massage", "100000", 480) is None
    assert sane_service_warning("Massage", "100001", 30)
    assert sane_service_warning("Massage", "500", 481)
    for rel in ("app/api/dashboard.py", "app/api/mobile.py",
                "app/api/admin.py", "app/services/help_bot.py"):
        assert "sane_service_warning" in _read(rel), rel


def test_tod_sane_negative():
    assert sane_service_warning("Massage", "-500", 30)
    assert sane_service_warning("Massage", "500", -30)
    assert sane_service_warning("Massage", "500", 0)


# ------------------------------------------ saare staff band / discount
def test_saare_staff_band_wajah_wiring():
    booking = _read("app/services/booking.py")
    assert 'result["status"] = "no_staff"' in booking
    registry = _read("app/tools/registry.py")
    assert "Abhi koi staff uplabdh nahi hai" in registry
    nodes = _read("app/agents/nodes.py")
    assert '== "no_staff"' in nodes


def test_discount_guard_formula_wiring():
    approval = _read("app/services/approval.py")
    assert "discount > limit_inr or discount >= price" in approval
    assert "discount * 2 > price" in approval
    assert "is_discount_withdrawal" in approval


def test_tod_discount_comma_decimal_devanagari():
    # "1,900 me kar do" 900 target nahi banna chahiye,
    # "12.5% discount" 5% nahi, "५०% discount" bhi samjhe.
    approval = _read("app/services/approval.py")
    percent_line = [ln for ln in approval.splitlines()
                    if "_PERCENT_RE =" in ln][0]
    assert "\\d+(?:\\.\\d+)?" in percent_line
    assert "normalize_digits" in approval
    assert 'replace(",", "")' in approval.split(
        "def _parse_discount_detailed")[1].split("def ")[0]


# -------------------------------------------------------- price truth
def test_price_truth_currency_guard():
    assert price_guard_check(
        "Haircut ₹300 hai", ["Haircut 300"]).ok
    assert not price_guard_check(
        "Haircut ₹500 hai", ["Haircut 300"]).ok
    assert not price_guard_check(
        "Haircut 500 rupaye hai", ["Haircut 300"]).ok


def test_tod_price_truth_shabd_aur_devanagari():
    # Shabd wala price guard se bahar nahi jana chahiye.
    assert not price_guard_check(
        "Haircut paanch sau rupaye lagega", ["Haircut 300"]).ok
    # Sahi Devanagari digit price galat block nahi hona chahiye.
    assert price_guard_check(
        "Haircut ₹५०० hai", ["Haircut 500"]).ok
