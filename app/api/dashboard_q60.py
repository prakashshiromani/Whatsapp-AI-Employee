"""Q60/Q61/Q62 (22 Dec 2026) — dashboard ke pure helper.

Ye file jaan-boojh kar dependency-free hai (sirf stdlib) taaki
VM par bhi iske test bina FastAPI/DB ke chal saken. dashboard.py
in helpers ko import karta hai; saari DB query wahi rehti hai,
yahan sirf ginati/parse ke niyam hain — ek hi jagah, test ke saath.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Iterable

ACTIVE_STATUSES = ("confirmed", "completed")
CANCELLED_STATUSES = ("cancelled", "no_show")


def _dec(val: Any) -> Decimal:
    if val is None:
        return Decimal("0")
    return Decimal(str(val))


def appt_price_breakdown(
    snapshot_price: Any, list_price: Any, snapshot_discount: Any = None
) -> dict[str, Any]:
    """Booking ki keemat ka breakdown (L4).

    snapshot_price = booking-time par asal charged price (Q49).
    list_price = service ki live keemat (offer ho to offer).
    Discount snapshot se aata hai; na ho to list - snapshot se
    derive hota hai, kabhi negative nahi.
    """
    final = _dec(snapshot_price) if snapshot_price is not None else _dec(list_price)
    lst = _dec(list_price)
    if snapshot_discount is not None:
        discount = max(Decimal("0"), _dec(snapshot_discount))
    else:
        discount = max(Decimal("0"), lst - final)
    # Snapshot list se zyada ho to final ko list par roko (Q49 clamp
    # booking.py me bhi hai; yahan display kabhi ulta na bole).
    if final > lst and lst > 0:
        final = lst
        discount = Decimal("0")
    return {
        "final_price": final,
        "list_price": lst,
        "discount": discount,
        "has_discount": discount > 0,
    }


def active_booking_count(items: Iterable[dict[str, Any]]) -> int:
    """Aaj ka asal kaam: confirmed + completed (L3)."""
    return sum(1 for a in items if a.get("status") in ACTIVE_STATUSES)


def cancelled_booking_count(items: Iterable[dict[str, Any]]) -> int:
    return sum(1 for a in items if a.get("status") in CANCELLED_STATUSES)


def split_week_totals(chart: Iterable[dict[str, Any]]) -> tuple[Decimal, Decimal]:
    """Week chart ko (ab tak, expected) me baanto (Q62-4).

    is_future wale din expected hain; baaki ab tak ka collection.
    """
    so_far = Decimal("0")
    expected = Decimal("0")
    for day in chart:
        amt = _dec(day.get("amount"))
        if day.get("is_future"):
            expected += amt
        else:
            so_far += amt
    return so_far, expected


def upcoming_expected_total(rows: Iterable[tuple[Any, Any, Any]]) -> tuple[int, Decimal]:
    """Future confirmed bookings ka (count, expected amount) (Q62-2).

    rows = (snapshot_price, offer_price, list_price) tuples —
    snapshot pehle, warna live price (Q49 niyam).
    """
    count = 0
    total = Decimal("0")
    for snap, offer, price in rows:
        count += 1
        total += _dec(snap if snap is not None else (offer if offer is not None else price))
    return count, total


_DATE_Q_RE = re.compile(r"[?&]date_q=(\d{4}-\d{2}-\d{2})")


def booking_dates_from_links(links: Iterable[str | None]) -> set[str]:
    """Notification links se booking wali dates nikalo (Q60-3).

    Nayi booking notification ka link ?date_q=YYYY-MM-DD rakhta
    hai; chip new-dot inhi dates par banta hai. Purane link
    (bina date_q) chup-chaap chhod diye jate hain.
    """
    out: set[str] = set()
    for link in links:
        if not link:
            continue
        m = _DATE_Q_RE.search(str(link))
        if m:
            out.add(m.group(1))
    return out


def mapping_state(mapped_staff_ids: Iterable[int]) -> str:
    """Staff-service mapping ki haalat (L12).

    "all"    = koi mapping row nahi — engine ka fallback: sab
               active staff ye service kar sakte hain.
    "mapped" = rows hain — sirf mapped staff eligible hain.
    """
    return "mapped" if list(mapped_staff_ids) else "all"


def parse_hours_form(form: Any, day_keys: Iterable[str]) -> dict[str, Any]:
    """Working-hours form ko opening_hours dict me badlo (L10).

    Naya form: hidden marker hours_v2=1 + open_day_<key> checkbox
    (checked = khula). Purana form: closed_<key> checkbox
    (checked = band). Dono chalte hain taaki purana cached page
    bhi galat save na kare.
    """
    keys = list(day_keys)
    new_form = str(form.get("hours_v2") or "") == "1"
    hours: dict[str, Any] = {}
    for key in keys:
        if new_form:
            is_open = bool(form.get(f"open_day_{key}"))
        else:
            is_open = not bool(form.get(f"closed_{key}"))
        if not is_open:
            hours[key] = None
        else:
            hours[key] = [
                str(form.get(f"open_{key}") or "10:00"),
                str(form.get(f"close_{key}") or "19:00"),
            ]
    return hours


def wa_display_state(has_number_id: bool, has_inbound: bool, masked: str) -> str:
    """WhatsApp card ki imaandaar haalat (L9).

    "connected" tabhi jab number ka saboot (masked) dikhaya ja
    sake aur asal inbound message aaya ho. Number hai par saboot
    ya inbound nahi to "partial" — Live badge nahi lagega.
    """
    masked_ok = bool(masked) and masked != "—"
    if has_number_id and has_inbound and masked_ok:
        return "connected"
    if has_number_id or has_inbound:
        return "partial"
    return "not_connected"


def effective_wa_number_id(biz_number_id, env_number_id) -> str:
    """Q63: WhatsApp Number ID ka ek hi sach.

    Bhejne wala raasta (chat retry) business ki saved ID use karta
    hai, par demo placeholder ("demo_salon_phone_id") ya khaali ID
    par server env ki ID (META_PHONE_NUMBER_ID) chalti hai. Card
    ka status, masked ID aur form — teeno isi effective ID se
    chalenge, warna Connected/Live ke saath "Number ID —" aur
    khula form dikhta hai (22 Dec screenshot).
    """
    biz = str(biz_number_id or "").strip()
    if biz.isdigit() and 8 <= len(biz) <= 20:
        return biz
    env = str(env_number_id or "").strip()
    if env.isdigit() and 8 <= len(env) <= 20:
        return env
    return ""


def mask_wa_number_id(number_id) -> str:
    """Number ID ke sirf aakhri 4 ank dikhao; poora ID kabhi nahi."""
    nid = str(number_id or "").strip()
    if nid.isdigit() and len(nid) >= 4:
        return "••••" + nid[-4:]
    return ""


def build_cost_chart(costs, labels) -> list[dict]:
    """AI Cost card ke pichhle 7 din ke mini bars (02:17 IST faisla).

    costs: 7 din ke kharche, sabse purana pehle, aaj sabse aakhir
    me (right side). labels: unhi dinon ke naam, aakhri wala
    "Aaj"/"Today". Kharcha 0 wale din chhota stub (4%) dikhta hai
    taaki din gayab na lage; sabse bada din 100%.
    """
    vals = [float(c or 0) for c in list(costs)[:7]]
    while len(vals) < 7:
        vals.insert(0, 0.0)
    peak = max(vals) or 1.0
    out = []
    for i, val in enumerate(vals):
        out.append(
            {
                "label": labels[i] if i < len(labels) else "",
                "pct": max(4, round(val * 100 / peak)),
                "is_today": i == 6,
            }
        )
    return out


def build_week_chart(totals, labels, day_labels, today_idx, money) -> list[dict]:
    """Hafte ke collection chart ke bars (Q66, 2026-12-22 03:11 IST).

    totals: Mon..Sun ke din-wise collection (Decimal), labels:
    chhote din naam (aaj wale par "Aaj"), day_labels: poore din
    naam, today_idx: aaj ka index (0=Mon), money: rakam format
    karne wala callable (dashboard ka _money).

    Usool: sabse bada din 100%; rakam wala din kam se kam 4%
    taaki chhoti rakam bhi dikhe; zero din ki unchai 0 hai —
    stub bar nahi, sirf baseline (template .bar.zero se).
    amount_display wahi rakam hai jo bar ke upar chhapti hai;
    sab dinon ki rakam ka jod week total ke barabar rehta hai.
    """
    vals = [Decimal(str(v or 0)) for v in list(totals)[:7]]
    while len(vals) < 7:
        vals.append(Decimal("0"))
    peak = max(vals) or Decimal("1")
    out = []
    for i, val in enumerate(vals):
        out.append(
            {
                "label": labels[i] if i < len(labels) else "",
                "day_label": day_labels[i] if i < len(day_labels) else "",
                "amount": val,
                "amount_display": money(val),
                "pct": 0 if val == 0 else max(4, round(float(val * 100 / peak))),
                "is_today": i == today_idx,
                # Q62-4: aaj ke baad ke din expected hain, collection nahi.
                "is_future": i > today_idx,
            }
        )
    return out


def group_booking_sections(items: list[dict], is_today: bool) -> list[dict]:
    """Bookings sections (Q60 screenshot fix, 22 Dec).

    Cancelled/no-show hamesha apne section me sabse neeche — chahe
    unka time aage ka ho. "Earlier" sirf completed ke liye hai;
    cancelled booking ko "pehle wali" kehna owner ko gumrah karta
    hai (ID 8, 2:30 PM future time, Earlier me dikha tha).
    """
    if not is_today:
        return [{"key": "all", "title_key": "bookings.day_list", "items": items}] if items else []
    needs_update = [a for a in items if a["status"] == "confirmed" and a["is_past"]]
    upcoming = [a for a in items if a["status"] == "confirmed" and not a["is_past"]]
    done = [a for a in items if a["status"] == "completed"]
    cancelled = [a for a in items if a["status"] in ("cancelled", "no_show")]
    other = [
        a for a in items
        if a["status"] not in ("confirmed", "completed", "cancelled", "no_show")
    ]
    sections = []
    if needs_update:
        sections.append({"key": "needs_update", "title_key": "bookings.needs_update", "items": needs_update})
    if upcoming:
        sections.append({"key": "upcoming", "title_key": "bookings.upcoming", "items": upcoming})
    if done or other:
        sections.append({"key": "earlier", "title_key": "bookings.earlier", "items": done + other})
    if cancelled:
        sections.append({"key": "cancelled", "title_key": "bookings.cancelled_group", "items": cancelled})
    return sections


def delta_class(diff: int) -> str:
    """Kal se tulna ka rang: girawat hara kabhi nahi (Q60 screenshot)."""
    if diff > 0:
        return "dl-up"
    if diff < 0:
        return "dl-down"
    return "dl-flat"


def approval_price_parts(action: dict[str, Any] | None) -> dict[str, int] | None:
    """Q67: approval record se imaandaar rakam ke hisse.

    Record (`approvals.action` JSON) me approval ke samay ki rakam
    hoti hai: `price_inr` (list), `final_price_inr`, `discount_inr`.
    Jo hissa record me hai wahi sach hai; ek hissa gayab ho to baaki
    do se hisaab se banta hai (list − discount = final) — ye record
    se nikla hisaab hai, services table ki aaj ki keemat nahi, isliye
    purani approval par bhi imaandaar hai. Do se kam hisse hon ya
    rakam mel na khaye (list − discount ≠ final) to None — aadhi
    rakam dikhakar owner ko gumrah nahi karenge.
    """
    act = action or {}
    if act.get("type") != "discount":
        return None

    def _int(key: str) -> int | None:
        val = act.get(key)
        if val is None:
            return None
        try:
            return int(Decimal(str(val)))
        except Exception:
            return None

    list_inr = _int("price_inr")
    final_inr = _int("final_price_inr")
    discount_inr = _int("discount_inr")
    if list_inr is None and final_inr is not None and discount_inr is not None:
        list_inr = final_inr + discount_inr
    if final_inr is None and list_inr is not None and discount_inr is not None:
        final_inr = list_inr - discount_inr
    if discount_inr is None and list_inr is not None and final_inr is not None:
        discount_inr = list_inr - final_inr
    if list_inr is None or final_inr is None or discount_inr is None:
        return None
    if list_inr - discount_inr != final_inr or final_inr < 0 or discount_inr < 0:
        return None
    return {"list_inr": list_inr, "final_inr": final_inr, "discount_inr": discount_inr}
