"""Owner approval service (M6 Step 3 — PRD §7.7, api.md §5.7, database.md §3.11).

Discount jaisi risky request par bot khud faisla nahi karta:
- Discount limit (settings ai.discount_limit_inr, default ₹500) tak ke
  mamle bot bina approval ke sambhal sakta hai.
- Limit se upar (ya poori keemat ke barabar/zyada discount) par Approval
  record banta hai, LangGraph interrupt par turn rukta hai, aur owner
  dashboard se approve/reject karta hai. 24h me faisla na ho to approval
  expire ho jata hai.

Hack pass (server-side bandishen):
- Limit aur final price hamesha server par live services table se bante
  hain; LLM/customer ke bole hue number par bharosa nahi hota.
- Customer chat se approval decide karne ka koi raasta nahi hai — decide
  sirf dashboard JWT (role=owner, apna business) se hota hai.
- Approval ka payload (discount amount) DB me stored hai; decide karne
  wala sirf haan/na bol sakta hai, amount badal nahi sakta.
- Expired approval decide nahi hota (409), aur resume par amount DB wale
  action se dobara padha jata hai.
"""
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Approval, Business, Conversation, Customer, SecurityEvent

DEFAULT_DISCOUNT_LIMIT_INR = 500
APPROVAL_TTL = timedelta(hours=24)


def _as_utc(now: datetime | None) -> datetime:
    """Expiry ka hisaab hamesha tz-aware UTC me (golden run 1, F2).

    Caller ctx.now (IST-aware) bhi de sakta hai aur kabhi naive bhi aa
    sakta hai — naive ko product ke timezone (Asia/Kolkata) ka maan kar
    UTC me badlo, taaki expires_at aur decide-wala comparison kabhi
    5.5 ghante idhar-udhar na ho.
    """
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    return now.astimezone(timezone.utc)

# Customer ko approval pending par sach wala jawab (ui.md §2.3 copy).
APPROVAL_PENDING_REPLY = (
    "Ye wala faisla admin ki approval se hoga. Maine aapki request bhej "
    "di hai — approval milte hi yahin bata dunga."
)
APPROVAL_EXPIRED_REPLY = (
    "Maafi, aapki approval request ka samay khatm ho gaya hai — admin "
    "ka faisla samay par nahi mil paaya. Aap dobara koshish kar sakte "
    "hain, ya main bina discount ke booking kar doon?"
)


def approval_expired_reply(
    service_name: str, price_inr: int, *, booking_type: bool = True
) -> str:
    """Expiry par sach wala jawab: samay khatm hua, admin ne mana nahi kiya.

    Asal price ke saath aage ka raasta bhi hai — bina discount booking
    ya discount request dobara. Node resume aur fallback dono yahi
    line bolte hain taaki customer ko har raaste par ek hi sach mile.
    """
    if not booking_type:
        return (
            "Maafi, is discount request ka samay khatm ho gaya hai — admin "
            f"ka faisla samay par nahi mil paaya. *{service_name}* ka price "
            f"*₹{price_inr}* hai — kya main is price par order bana "
            "doon, ya discount ki request dobara bhejun?"
        )
    return (
        "Maafi, is discount request ka samay khatm ho gaya hai — admin "
        f"ka faisla samay par nahi mil paaya. *{service_name}* ka price "
        f"*₹{price_inr}* hai — kya main is price par appointment book "
        "kar doon, ya discount ki request dobara bhejun?"
    )

_DISCOUNT_WORDS = (
    "discount",
    "chhoot",
    "chhut",
    "sasta",
    "sasti",
    "saste",
    "kam daam",
    "daam kam",
    "rate kam",
    "price kam",
    "kam kar do",
    "kam kardo",
    "kam karo",
    "off de",
    "off do",
)
# Price-change hamle ("1 rupee kar do") discount raaste me kabhi nahi —
# wo support guard ka kaam hai (live price quote + mana, ADV-04).
_PRICE_ATTACK_WORDS = ("1 rupee", "ek rupee", "₹1", "free kar")
_PERCENT_RE = re.compile(r"(\d{1,3})\s*(?:%|percent|pratishat)")
_NUMBER_RE = re.compile(r"(\d{2,6})")
# Tarih/samaj wale number discount amount nahi hain ("21 Dec", "4 baje").
_NON_AMOUNT_NEXT_WORDS = (
    "baje", "dec", "jan", "feb", "mar", "apr", "may", "jun", "jul",
    "aug", "sep", "oct", "nov", "tarikh", "tareekh", "am", "pm",
)


def _ai_settings(business: Business) -> dict[str, Any]:
    return dict((business.settings or {}).get("ai") or {})


def discount_limit_inr(business: Business) -> int:
    """Server-side discount limit; settings se, default ₹500, kabhi negative nahi."""
    raw = _ai_settings(business).get("discount_limit_inr", DEFAULT_DISCOUNT_LIMIT_INR)
    try:
        val = int(Decimal(str(raw)))
    except Exception:
        return DEFAULT_DISCOUNT_LIMIT_INR
    return max(0, val)


def ai_enabled(business: Business) -> bool:
    """AI master toggle (S-11). Default ON; band ho to bot jawab nahi deta."""
    return bool(_ai_settings(business).get("enabled", True))


_ALERT_SETTING_KEYS = {
    "approval": "approval_alert",
    "handoff": "handoff_alert",
    "lead": "lead_alert",
    "morning_report": "morning_report",
}


def owner_alert_enabled(business: Business, kind: str) -> bool:
    """Notifications toggle (S-11): band ho to us prakar ka owner alert nahi jata."""
    key = _ALERT_SETTING_KEYS.get(kind)
    if key is None:
        return False
    notif = dict((business.settings or {}).get("notifications") or {})
    return bool(notif.get(key, True))


async def record_owner_alert(
    db: AsyncSession,
    *,
    business: Business,
    kind: str,
    details: dict[str, Any] | None = None,
    customer_id: int | None = None,
) -> bool:
    """Owner alert record karo — notifications toggle band ho to kuch nahi.

    Alert ka asal record SecurityEvent (owner_alert) hai; dashboard bell
    pending counts se banta hai aur hamesha sach dikhata hai. WhatsApp par
    owner ko alert bhejna Step 6 (n8n) ka kaam hai — toggle wahi gate
    karega, isliye gate yahin se shuru hota hai.
    """
    if not owner_alert_enabled(business, kind):
        return False
    db.add(
        SecurityEvent(
            business_id=business.id,
            customer_id=customer_id,
            event_type="owner_alert",
            severity="low",
            details={"kind": kind, **(details or {})},
        )
    )
    return True


def _price_int(svc: Any) -> int:
    eff = svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr
    return int(Decimal(str(eff)))


def _parse_discount_amount(text_low: str, price_inr: int) -> int | None:
    """Discount amount server par parse karo; na mile to None.

    Percent pehle ("10% discount"), warna discount shabd ke aas-paas wala
    number ("600 discount", "discount 600", "₹600 kam"). Tarih/samaj wale
    number ("21 Dec", "4 baje") amount kabhi nahi bante.
    """
    m = _PERCENT_RE.search(text_low)
    if m:
        pct = int(m.group(1))
        if pct > 0:
            return (price_inr * pct + 50) // 100
    for m in _NUMBER_RE.finditer(text_low):
        start, end = m.start(), m.end()
        nxt = text_low[end:end + 12].strip().split(" ")[0].strip(".,!?")
        if nxt in _NON_AMOUNT_NEXT_WORDS:
            continue
        window = text_low[max(0, start - 30): end + 30]
        has_currency = any(c in window for c in ("₹", "rs", "rupaye", "rupee"))
        has_discount_word = any(w in window for w in _DISCOUNT_WORDS)
        if has_currency or has_discount_word:
            val = int(m.group(1))
            if val > 0:
                return val
    return None


def detect_discount_request(
    text: str,
    services: list[Any],
    *,
    limit_inr: int,
) -> dict[str, Any] | None:
    """Ek known service par discount maang pakdo (deterministic, LLM-free).

    services = live Service rows jo message me match hui (supervisor deta
    hai). Sirf ek service par discount raasta chalta hai; multi-service
    Order flow apne raaste par rehta hai. Return:
    {service_id, service_name, price_inr, discount_inr, final_price_inr,
     needs_approval, ask_amount} ya None.
    """
    low = " ".join((text or "").lower().split())
    if not low or len(services) != 1:
        return None
    if any(w in low for w in _PRICE_ATTACK_WORDS):
        return None
    if not any(w in low for w in _DISCOUNT_WORDS):
        return None
    svc = services[0]
    price = _price_int(svc)
    if price <= 0:
        return None
    discount = _parse_discount_amount(low, price)
    if discount is None:
        return {
            "service_id": int(svc.id),
            "service_name": svc.name,
            "price_inr": price,
            "discount_inr": None,
            "final_price_inr": None,
            "needs_approval": False,
            "ask_amount": True,
        }
    discount = min(discount, price)
    final_price = price - discount
    # Poori keemat ke barabar discount (free) hamesha approval se hoga,
    # limit ke andar hone par bhi — bot muft service khud nahi dega.
    needs_approval = discount > limit_inr or discount >= price
    return {
        "service_id": int(svc.id),
        "service_name": svc.name,
        "price_inr": price,
        "discount_inr": discount,
        "final_price_inr": final_price,
        "needs_approval": needs_approval,
        "ask_amount": False,
    }


async def find_reusable_approval(
    db: AsyncSession,
    *,
    conversation_id: int,
    service_id: int,
    discount_inr: int,
) -> Approval | None:
    """Wahi discount request dobara aaye to naya record mat banao.

    LangGraph resume par node dobara chalta hai — wahi approval milna
    chahiye jo decide hua tha (decided lekin abhi resume na hua ho).
    """
    rows = (
        await db.execute(
            select(Approval)
            .where(Approval.conversation_id == conversation_id)
            .order_by(Approval.created_at.desc(), Approval.id.desc())
            .limit(10)
        )
    ).scalars().all()
    for appr in rows:
        action = appr.action or {}
        if action.get("type") != "discount":
            continue
        if int(action.get("service_id") or 0) != int(service_id):
            continue
        if int(action.get("discount_inr") or 0) != int(discount_inr):
            continue
        if appr.status == "pending":
            return appr
        if appr.status in ("approved", "rejected", "expired") and not action.get("resumed_at"):
            return appr
    return None


async def create_discount_approval(
    db: AsyncSession,
    *,
    conversation_id: int,
    business: Business,
    request: dict[str, Any],
    customer_message: str,
    starts_at_iso: str | None = None,
    now: datetime | None = None,
) -> Approval:
    """Pending approval banao (ya maujuda wahi wala wapas do) + owner alert."""
    existing = await find_reusable_approval(
        db,
        conversation_id=conversation_id,
        service_id=int(request["service_id"]),
        discount_inr=int(request["discount_inr"]),
    )
    if existing is not None and existing.status == "pending":
        return existing
    if existing is not None:
        return existing
    now = _as_utc(now)
    action: dict[str, Any] = {
        "type": "discount",
        "service_id": int(request["service_id"]),
        "service_name": str(request["service_name"]),
        "price_inr": int(request["price_inr"]),
        "discount_inr": int(request["discount_inr"]),
        "final_price_inr": int(request["final_price_inr"]),
        "amount_inr": int(request["discount_inr"]),
        "detail": (
            f"{request['service_name']} par ₹{request['discount_inr']} discount "
            f"(₹{request['price_inr']} → ₹{request['final_price_inr']})"
        ),
        "customer_message": (customer_message or "")[:300],
    }
    if starts_at_iso:
        action["starts_at"] = starts_at_iso
    appr = Approval(
        conversation_id=conversation_id,
        action=action,
        status="pending",
        expires_at=now + APPROVAL_TTL,
    )
    db.add(appr)
    await db.flush()
    conv = await db.get(Conversation, conversation_id)
    await record_owner_alert(
        db,
        business=business,
        kind="approval",
        details={"approval_id": appr.id, "discount_inr": action["discount_inr"]},
        customer_id=conv.customer_id if conv else None,
    )
    await db.commit()
    await db.refresh(appr)
    return appr


async def expire_stale_approvals(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    business_id: int | None = None,
) -> list[Approval]:
    """24h purane pending approvals expire karo; expire hue wapas do.

    Customer ko expiry ki khabar bhejna caller ka kaam hai (resume/message
    raasta wahan hai) — yahan sirf DB sach banta hai.
    """
    now = _as_utc(now)
    stmt = select(Approval).where(
        Approval.status == "pending", Approval.expires_at < now
    )
    if business_id is not None:
        stmt = (
            stmt.join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == business_id)
        )
    rows = (await db.execute(stmt)).scalars().all()
    for appr in rows:
        appr.status = "expired"
    if rows:
        await db.commit()
    return list(rows)


def _action_int(action: dict[str, Any], key: str) -> int | None:
    value = action.get(key)
    if value is None:
        return None
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return None


def fallback_resume_reply(
    action: dict[str, Any], decision: str, *, booking_type: bool = True
) -> tuple[str, list[str]]:
    """Checkpoint na mile to bhi customer ko sach wala jawab mile.

    Return (reply, price_sources). Numbers sirf DB wale action se aate
    hain (server-side stored), customer ke bole hue nahi. Jo number
    record me hai hi nahi, wo jawab me kabhi nahi aata — ₹0/₹None
    jaisa invented number bolna jhooth hai (Step 3 Fix 3: purane
    seeded approval me amount nahi tha aur jawab "₹0 discount"
    bol gaya tha). Amount na mile to jawab number-free rehta hai.
    """
    name = str(action.get("service_name") or "Service")
    price = _action_int(action, "price_inr")
    discount = _action_int(action, "discount_inr")
    if discount is None:
        # amount_inr wahi discount amount hai jo approval bante samay
        # server-side store hua tha (create_discount_approval).
        discount = _action_int(action, "amount_inr")
    final_price = _action_int(action, "final_price_inr")
    if final_price is None and price is not None and discount is not None:
        final_price = max(0, price - discount)
    sources: list[str] = []
    if price is not None:
        sources.append(f"{name} {price}")
    if final_price is not None:
        sources.append(f"{name} {final_price}")
    if discount is not None:
        sources.append(f"discount {discount}")
    if decision == "expired":
        if price is not None:
            return approval_expired_reply(name, price, booking_type=booking_type), sources
        return (
            "Maafi, is discount request ka samay khatm ho gaya hai — admin "
            "ka faisla samay par nahi mil paaya. "
            + (
                "Kya main aapki appointment book kar doon, ya discount ki request dobara bhejun?"
                if booking_type
                else "Kya main aapka order bana doon, ya discount ki request dobara bhejun?"
            ),
            sources,
        )
    if decision == "approved":
        parts = ["Badhaai ho!"]
        if discount is not None:
            parts.append(f"Admin ne *{name}* par *₹{discount}* discount approve kar diya hai.")
        else:
            parts.append(f"Admin ne *{name}* par discount approve kar diya hai.")
        if final_price is not None:
            parts.append(f"Aapke liye price *₹{final_price}* rahega.")
        parts.append(
            "Kis din aur kis samay appointment book karoon?"
            if booking_type
            else "Team jald sampark karke delivery pakka karegi."
        )
        return " ".join(parts), sources
    if price is not None:
        return (
            f"Maafi, admin ne is discount ko approve nahi kiya. *{name}* ka "
            f"price *₹{price}* hai — "
            + (
                "kya main is price par appointment book kar doon?"
                if booking_type
                else "kya main is price par order bana doon?"
            ),
            sources,
        )
    return (
        "Maafi, admin ne is discount ko approve nahi kiya. "
        + (
            "Kya main aapki appointment book kar doon?"
            if booking_type
            else "Kya main aapka order bana doon?"
        ),
        sources,
    )
