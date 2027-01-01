"""Step 4 — price-list PDF se draft, Confirm, rollback (M6 Step 4).

Usool (pakka): price truth hamesha services table hai, PDF kabhi nahi.
Price-list document RAG me index NAHI hota — usse sirf draft Service
rows banti hain (status="draft"). Bot sirf status="live" rows padhta
hai, isliye draft price customer ko kabhi nahi jata. Owner Confirm
kare tabhi ek transaction me draft live hota hai; rollback usi ka
ulta hai (settings["price_rollback"] me prev/new ids).

Commit policy (saaf): is module ka koi function commit NAHI karta —
sab flush-only hain. Caller (admin upload / dashboard route / test)
ek hi commit karta hai, isliye aadha commit kabhi nahi hota. Block
check par confirm_draft ValueError deta hai aur kuch badla nahi hota
(checks pehle, writes baad me).

Document status ka matlab price_list ke liye:
- pending_index = draft owner ke Confirm ka intezaar kar raha hai
  (vectors bane hi nahi, chunk_count=0). Dashboard label
  documents.draft_pending_line yahi sach dikhata hai.
- indexed = draft Confirm ho gaya, prices live hain. Yahan "indexed"
  ka matlab RAG vectors nahi hai — price_list kabhi vector nahi banta.
- superseded = purana version / discard kiya gaya draft, band hai.
Naya status nahi joda gaya (migration nahi chahiye tha).
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Business, Document, SecurityEvent, Service, StaffService
from app.services.price_draft_checks import (
    DraftRow,
    check_price_draft,
    find_live_match,
    draft_can_confirm,
)

# ---------------------------------------------------------------- parse

_DURATION_RE = re.compile(
    r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>hours?|hrs?|minutes?|mins?|mint)\b",
    re.IGNORECASE,
)
_PERCENT_RE = re.compile(r"\d+(?:\.\d+)?\s*%\s*(?:off)?\b", re.IGNORECASE)
# ₹2,500 / Rs. 899 / INR 1,499.00 / -₹500 (negative checks pakdega).
# Sign sirf symbol se chipka ho tabhi negative hai — "Hair Spa - Rs. 899"
# wala dash separator hai, negative nahi.
_CURRENCY_RE = re.compile(
    r"(?:(?P<sign>-)₹|₹(?P<sign2>-)|₹|rs\.?|inr|rupees?)\s*"
    r"(?P<amt>\d[\d,]*(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
# 2,500/- ya 899 rupees (rakam pehle, nishan baad me)
_SUFFIX_RE = re.compile(
    r"(?P<amt>\d[\d,]*(?:\.\d{1,2})?)\s*(?:/-|rupees?\b|rs\.?\b)",
    re.IGNORECASE,
)
# Aakhri me khaali rakam: "Keratin - 2500" / "Haircut: 300" / "Atta 10kg 450"
_BARE_RE = re.compile(
    r"^(?P<name>.+?)[\s:\-–—|]+\s*"
    r"(?P<amt>\d[\d,]*(?:\.\d{1,2})?)\s*(?:/-)?\s*$"
)

_HEADER_WORDS = frozenset({
    "service", "services", "item", "items", "name", "price", "prices",
    "rate", "rates", "amount", "duration", "time", "particulars",
    "description", "s", "no", "sr", "sno", "list", "menu", "offer",
    "charges", "charge", "fee", "fees", "cost", "inr", "rs",
})
_FOOTER_PREFIXES = (
    "total", "subtotal", "sub total", "grand total", "page", "thank",
    "contact", "phone", "mobile", "call", "address", "gst", "tax",
    "terms", "valid", "note", "www", "http", "visit", "follow",
)
_TRAILING_WORDS = frozenset({
    "only", "onwards", "onward", "starting", "from", "just", "flat",
    "each", "per",
})
_MAX_PRICE = Decimal("99999999.99")  # Numeric(10,2) ki hadd


def _clean_name(raw: str) -> str:
    name = (raw or "").strip()
    # Shuru ki numbering/bullet: "1. Haircut", "2) Facial", "- Spa", "• Spa"
    name = re.sub(r"^(?:\d+\s*[.)]\s*|[-•*·>]+\s*)", "", name)
    # Leader dots / separator: "Keratin ....", "Haircut -", "Facial :"
    name = re.sub(r"[\s.\-–—|:]+$", "", name)
    name = re.sub(r"^[\s.\-–—|:]+", "", name)
    name = " ".join(name.split())
    words = name.split(" ")
    while len(words) > 1 and words[-1].lower().strip(".,") in _TRAILING_WORDS:
        words.pop()
    return " ".join(words).strip(" .,-–—|:")


def _is_header_or_footer(name: str) -> bool:
    low = " ".join(name.lower().split())
    if not low:
        return True
    if low.startswith(_FOOTER_PREFIXES):
        return True
    words = [w.strip(".,:()") for w in low.split(" ")]
    # "Service Price Duration" jaisi header line — saare shabd header ke.
    return all(w in _HEADER_WORDS for w in words if w)


def _to_decimal(sign: str | None, amt: str) -> Decimal | None:
    try:
        value = Decimal(amt.replace(",", ""))
    except InvalidOperation:
        return None
    if sign:
        value = -value
    if abs(value) > _MAX_PRICE:
        return None
    return value


def parse_price_rows(text: str) -> list[DraftRow]:
    """Price-list text ki har line se (naam, price, duration) nikalo.

    Pure function — DB nahi. Header/footer aur bina-price wali line
    chhod di jati hai. Duplicate naam rakha jata hai taaki
    price_draft_checks use block kare (owner ko wajah dikhe).
    Negative rakam bhi rakhi jati hai (checks block karega), par
    services.price_inr par DB check >= 0 hai, isliye create_draft
    use store karne se pehle ValueError deta hai.
    """
    rows: list[DraftRow] = []
    for raw_line in (text or "").splitlines():
        line = raw_line.strip().strip("|").strip()
        if len(line) < 3:
            continue

        duration_min: int | None = None
        dur = _DURATION_RE.search(line)
        if dur:
            num = Decimal(dur.group("num"))
            unit = dur.group("unit").lower()
            minutes = num * 60 if unit.startswith(("hour", "hr")) else num
            if minutes > 0:
                duration_min = int(minutes.to_integral_value())
            line = (line[: dur.start()] + " " + line[dur.end():]).strip()
        line = _PERCENT_RE.sub(" ", line).strip()
        if len(line) < 3:
            continue

        price: Decimal | None = None
        name_raw = ""
        match = _CURRENCY_RE.search(line) or _SUFFIX_RE.search(line)
        if match:
            sign = match.groupdict().get("sign") or match.groupdict().get("sign2")
            price = _to_decimal(sign, match.group("amt"))
            name_raw = line[: match.start()]
            if not _clean_name(name_raw):
                # "₹500 Haircut" — naam rakam ke baad hai.
                name_raw = line[match.end():]
        else:
            bare = _BARE_RE.match(line)
            if not bare:
                continue
            amt_digits = bare.group("amt").replace(",", "").split(".")[0]
            # Bina comma 7+ ank = phone/id jaisa, price nahi.
            if "," not in bare.group("amt") and len(amt_digits) >= 7:
                continue
            price = _to_decimal(None, bare.group("amt"))
            name_raw = bare.group("name")
        if price is None:
            continue

        name = _clean_name(name_raw)
        if not name or len(name) > 100:
            continue
        if not any(ch.isalpha() for ch in name):
            continue
        if _is_header_or_footer(name):
            continue
        rows.append(DraftRow(name=name, price_inr=price,
                             duration_min=duration_min))
    return rows


def format_price(value: Decimal | None) -> str | None:
    """Dashboard wala format: ₹2,500 / ₹899.50 (dashboard._money jaisa)."""
    if value is None:
        return None
    d = Decimal(value)
    body = f"{d:,.0f}" if d == d.to_integral_value() else f"{d:,.2f}"
    return f"₹{body}"


def _norm(name: str) -> str:
    # Audit3-C: ek hi duplicate norm (Hair-Spa = Hair Spa,
    # Massage. = Massage, zero-width gayab).
    from app.services.audit2_core import norm_service_name

    return norm_service_name(name or "")


# ---------------------------------------------------------------- queries


async def _services(db: AsyncSession, business_id: int,
                    status: str) -> list[Service]:
    return list((
        await db.execute(
            select(Service)
            .where(Service.business_id == business_id,
                   Service.status == status)
            .order_by(Service.id)
        )
    ).scalars().all())


async def _doc_rows(db: AsyncSession, business_id: int, doc_id: int,
                    status: str) -> list[Service]:
    return list((
        await db.execute(
            select(Service)
            .where(Service.business_id == business_id,
                   Service.source_document_id == doc_id,
                   Service.status == status)
            .order_by(Service.id)
        )
    ).scalars().all())


def _rollback_info(biz: Business) -> dict[str, Any] | None:
    info = (biz.settings or {}).get("price_rollback")
    return info if isinstance(info, dict) else None


# ---------------------------------------------------------------- draft


async def delete_draft_rows_for_document(db: AsyncSession,
                                         doc: Document) -> int:
    """Ek document ki draft rows hatao (doc delete/discard par).

    Live rows ko haath nahi lagta — confirmed doc delete ho to bhi
    live prices chalte rehte hain. Flush-only; commit caller ka.
    """
    result = await db.execute(
        delete(Service).where(
            Service.business_id == doc.business_id,
            Service.source_document_id == doc.id,
            Service.status == "draft",
        )
    )
    await db.flush()
    return int(result.rowcount or 0)


async def discard_draft(db: AsyncSession, biz: Business,
                        doc: Document | None = None) -> int:
    """Draft phenko: doc diya ho to uski, warna business ki saari
    draft rows. Flush-only; commit caller ka."""
    stmt = delete(Service).where(
        Service.business_id == biz.id, Service.status == "draft"
    )
    if doc is not None:
        stmt = stmt.where(Service.source_document_id == doc.id)
    result = await db.execute(stmt)
    await db.flush()
    return int(result.rowcount or 0)


async def create_draft_from_document(db: AsyncSession, biz: Business,
                                     doc: Document) -> list[Service]:
    """Price-list doc se nayi draft rows banao.

    Purani draft rows (usi business ki) hat jati hain aur purane
    pending price-list docs superseded ho jate hain, taaki panel sirf
    sabse naye draft par dikhe. Live rows chhui nahi jati.
    Duration/unit PDF me na ho to naam-match wali live row se le lo,
    taaki Confirm par booking duration gayab na ho.
    Flush-only; commit caller ka.
    """
    if doc.kind != "price_list":
        raise ValueError("Draft sirf price-list document se banta hai")
    parsed = parse_price_rows(doc.content or "")
    negative = [r.name for r in parsed if r.price_inr < 0]
    if negative:
        # DB check price_inr >= 0 hai — negative row store hi nahi ho
        # sakti. Purana draft chhue bina ruk jao; caller doc ko
        # failed mark karega (imaandaar badge, purana live safe).
        raise ValueError(
            "Price list me negative price hai: " + ", ".join(negative[:3])
        )

    live_rows_all = await _services(db, biz.id, "live")

    await db.execute(
        delete(Service).where(
            Service.business_id == biz.id, Service.status == "draft"
        )
    )
    stale_docs = (
        await db.execute(
            select(Document).where(
                Document.business_id == biz.id,
                Document.kind == "price_list",
                Document.status == "pending_index",
                Document.id != doc.id,
            )
        )
    ).scalars().all()
    for stale in stale_docs:
        stale.status = "superseded"
        stale.superseded_by = doc.id

    rows: list[Service] = []
    for parsed_row in parsed:
        old = find_live_match(parsed_row.name, live_rows_all)
        row = Service(
            business_id=biz.id,
            name=parsed_row.name,
            duration_min=(
                parsed_row.duration_min
                if parsed_row.duration_min is not None
                else (old.duration_min if old else None)
            ),
            unit_label=old.unit_label if old else None,
            price_inr=parsed_row.price_inr,
            offer_price_inr=None,
            status="draft",
            source_document_id=doc.id,
            active=True,
        )
        db.add(row)
        rows.append(row)
    await db.flush()
    return rows


async def draft_panel_data(db: AsyncSession, biz: Business,
                           doc: Document) -> dict[str, Any] | None:
    """Documents/onboarding draft panel ka data, ya None jab panel
    dikhana hi nahi hai (price_list nahi / deleted / superseded /
    failed doc).

    Shape pakka:
      {doc_id, rows:[{id,name,price,live_price,diff_label,
      duration_min}], issues:[{level,code,message}], can_confirm,
      confirmed, can_rollback}
    price/live_price ₹ ke saath formatted string ya None.
    confirmed = is doc ki rows live hain; can_rollback = settings ka
    price_rollback isi doc ka hai.
    """
    if doc is None or doc.kind != "price_list":
        return None
    if doc.status in ("deleted", "superseded", "failed"):
        return None

    rollback = _rollback_info(biz)
    can_rollback = bool(rollback and rollback.get("doc_id") == doc.id)

    draft_rows = await _doc_rows(db, biz.id, doc.id, "draft")
    if draft_rows or doc.status == "pending_index":
        # Pending doc par draft rows na hon (khali PDF) to bhi panel
        # dikhao — empty_draft block wajah ke saath.
        live = await _services(db, biz.id, "live")
        issues = check_price_draft(
            [DraftRow(r.name, Decimal(r.price_inr), r.duration_min)
             for r in draft_rows],
            [DraftRow(s.name, Decimal(s.price_inr), s.duration_min)
             for s in live],
        )
        rows = []
        summary = {"total": len(draft_rows), "changed": 0,
                   "new": 0, "same": 0, "net_label": "₹0"}
        net = Decimal(0)  # sirf matched rows ka kul farak (nayi alag)
        for r in draft_rows:
            old = find_live_match(r.name, live)
            if old is None:
                diff_label, diff_kind = "Nayi service", "new"
                summary["new"] += 1
            else:
                net += Decimal(r.price_inr) - Decimal(old.price_inr)
                if Decimal(r.price_inr) == Decimal(old.price_inr):
                    diff_label, diff_kind = "Wahi price", "same"
                    summary["same"] += 1
                elif Decimal(r.price_inr) < Decimal(old.price_inr):
                    diff_label = (
                        f"{format_price(Decimal(old.price_inr) - Decimal(r.price_inr))} kam"
                    )
                    diff_kind = "down"
                    summary["changed"] += 1
                else:
                    diff_label = (
                        f"{format_price(Decimal(r.price_inr) - Decimal(old.price_inr))} zyada"
                    )
                    diff_kind = "up"
                    summary["changed"] += 1
            rows.append({
                "id": r.id,
                "name": r.name,
                "price": format_price(Decimal(r.price_inr)),
                "price_raw": format(Decimal(r.price_inr).normalize(), "f"),
                "live_price": (
                    format_price(Decimal(old.price_inr)) if old else None
                ),
                "diff_label": diff_label,
                "diff_kind": diff_kind,
                "live_name": old.name if old else None,
                "duration_min": r.duration_min,
            })
        summary["net_label"] = (
            f"−{format_price(-net)}" if net < 0
            else f"+{format_price(net)}" if net > 0 else "₹0"
        )
        summary["net_kind"] = "down" if net < 0 else "up" if net > 0 else "same"
        return {
            "doc_id": doc.id,
            "rows": rows,
            "summary": summary,
            "issues": [
                {"level": i.level, "code": i.code, "message": i.message}
                for i in issues
            ],
            "can_confirm": bool(draft_rows) and draft_can_confirm(issues),
            "confirmed": False,
            "can_rollback": False,
        }

    live_rows = await _doc_rows(db, biz.id, doc.id, "live")
    if live_rows:
        return {
            "doc_id": doc.id,
            "rows": [
                {
                    "id": r.id,
                    "name": r.name,
                    "price": format_price(Decimal(r.price_inr)),
                "price_raw": format(Decimal(r.price_inr).normalize(), "f"),
                    "live_price": format_price(Decimal(r.price_inr)),
                    "diff_label": "Live hai",
                    "diff_kind": "live",
                    "live_name": r.name,
                    "duration_min": r.duration_min,
                }
                for r in live_rows
            ],
            "issues": [],
            "can_confirm": False,
            "confirmed": True,
            "can_rollback": can_rollback,
        }
    return None


# ---------------------------------------------------------------- confirm


async def confirm_draft(db: AsyncSession, biz: Business, doc: Document,
                        admin_id: int) -> dict[str, Any]:
    """Draft ko live karo — ek transaction (flush-only, commit caller).

    Block check ho to ValueError, kuch nahi badalta. Safal ho to:
    purani live rows superseded, draft rows live, StaffService
    mapping naam-match se purani live se nayi live par copy (purani
    mapping superseded rows par rehti hai taaki rollback par wapas
    mile), settings["price_rollback"] save, purane price-list docs
    superseded, ye doc indexed (= Confirm ho gaya, vectors nahi),
    onboarding draft_confirmed (completed ko haath nahi),
    SecurityEvent price_draft_confirmed.
    """
    if doc.kind != "price_list" or doc.status in (
            "deleted", "superseded", "failed"):
        raise ValueError("Ye document confirm nahi ho sakta")
    draft_rows = await _doc_rows(db, biz.id, doc.id, "draft")
    if not draft_rows and doc.status == "indexed":
        # Double-click / dobara Confirm: prices pehle hi live hain.
        # Empty-draft block se err dikhana jhooth hoga — idempotent
        # safalta do, kuch badlo mat (24 Dec phone proof: Confirm
        # par Internal Server Error ke baad haalat saaf nahi thi).
        already = await _doc_rows(db, biz.id, doc.id, "live")
        if already:
            return {"doc_id": doc.id, "prev_ids": [],
                    "new_ids": [r.id for r in already],
                    "already_confirmed": True}
    live_rows = await _services(db, biz.id, "live")
    issues = check_price_draft(
        [DraftRow(r.name, Decimal(r.price_inr), r.duration_min)
         for r in draft_rows],
        [DraftRow(s.name, Decimal(s.price_inr), s.duration_min)
         for s in live_rows],
    )
    if not draft_can_confirm(issues):
        blocks = [i.message for i in issues if i.level == "block"]
        raise ValueError(" ".join(blocks) or "Draft confirm nahi ho sakta")

    prev_ids = [s.id for s in live_rows]
    new_ids = [r.id for r in draft_rows]

    # Staff mapping copy: purani live (naam match, Beard Trim=Beard
    # jaisa milta-julta bhi) -> nayi live.
    if prev_ids:
        mappings = (
            await db.execute(
                select(StaffService).where(
                    StaffService.service_id.in_(prev_ids)
                )
            )
        ).scalars().all()
        existing = {
            (m.staff_id, m.service_id)
            for m in (
                await db.execute(
                    select(StaffService).where(
                        StaffService.service_id.in_(new_ids)
                    )
                )
            ).scalars().all()
        }
        old_by_id = {s.id: s for s in live_rows}
        for m in mappings:
            old = old_by_id.get(m.service_id)
            target = find_live_match(old.name, draft_rows) if old else None
            if target is None or (m.staff_id, target.id) in existing:
                continue
            db.add(StaffService(staff_id=m.staff_id, service_id=target.id))
            existing.add((m.staff_id, target.id))

    for s in live_rows:
        s.status = "superseded"
    # Flush pehle: live naam ka partial unique index
    # (uq_services_business_name_live) ek hi flush me id-order
    # update par tod sakta hai jab draft row ki id purani live
    # row se chhoti ho. Supersede pehle pakka, phir live.
    await db.flush()
    for r in draft_rows:
        r.status = "live"
        r.active = True

    other_docs = (
        await db.execute(
            select(Document).where(
                Document.business_id == biz.id,
                Document.kind == "price_list",
                Document.status.in_(("pending_index", "indexed")),
                Document.id != doc.id,
            )
        )
    ).scalars().all()
    for other in other_docs:
        other.status = "superseded"
        other.superseded_by = doc.id
    doc.status = "indexed"
    doc.superseded_by = None
    doc.chunk_count = 0  # price_list ke vectors bane hi nahi

    settings = dict(biz.settings or {})
    settings["price_rollback"] = {
        "doc_id": doc.id,
        "prev_ids": prev_ids,
        "new_ids": new_ids,
    }
    biz.settings = settings

    if (biz.onboarding_status or "pending") != "completed":
        biz.onboarding_status = "draft_confirmed"

    db.add(SecurityEvent(
        business_id=biz.id,
        event_type="price_draft_confirmed",
        severity="low",
        details={
            "action": "confirm",
            "doc_id": doc.id,
            "admin_id": admin_id,
            "prev_ids": prev_ids,
            "new_ids": new_ids,
            "row_count": len(new_ids),
        },
    ))
    await db.flush()
    return {"doc_id": doc.id, "prev_ids": prev_ids, "new_ids": new_ids}


async def rollback_draft(db: AsyncSession, biz: Business,
                         admin_id: int | None = None) -> dict[str, Any]:
    """Confirm ulta karo — purani rows phir live, nayi superseded.

    settings["price_rollback"] se prev/new ids aate hain; rollback ke
    baad settings saaf (doosra rollback nahi hoga). Doc status bhi
    sach par: confirm wala doc superseded, purani rows wala doc
    (source_document_id se) phir indexed. Onboarding status nahi
    badalta. Flush-only; commit caller ka. Rollback data na ho to
    ValueError, kuch nahi badalta.
    """
    info = _rollback_info(biz)
    if not info:
        raise ValueError("Purana price wapas lane ke liye kuch nahi hai")
    prev_ids = [int(i) for i in (info.get("prev_ids") or [])]
    new_ids = [int(i) for i in (info.get("new_ids") or [])]
    doc_id = info.get("doc_id")

    async def _by_ids(ids: list[int]) -> list[Service]:
        if not ids:
            return []
        return list((
            await db.execute(
                select(Service).where(
                    Service.business_id == biz.id, Service.id.in_(ids)
                )
            )
        ).scalars().all())

    prev_rows = await _by_ids(prev_ids)
    new_rows = await _by_ids(new_ids)
    if prev_ids and not prev_rows:
        raise ValueError("Purani price rows mil nahi rahi, rollback nahi hua")

    for r in new_rows:
        r.status = "superseded"
    # Flush pehle: ek hi flush me update id-order me chalte hain,
    # purani row (chhoti id) nayi row ke supersede se pehle live
    # ho jati thi aur uq_services_business_name_live todta tha
    # (rollback 500). Supersede pehle pakka, phir live.
    await db.flush()
    for r in prev_rows:
        r.status = "live"

    prev_doc_id = next(
        (r.source_document_id for r in prev_rows if r.source_document_id),
        None,
    )
    if doc_id:
        doc = await db.get(Document, int(doc_id))
        if doc is not None and doc.business_id == biz.id \
                and doc.status != "deleted":
            doc.status = "superseded"
            doc.superseded_by = prev_doc_id
    if prev_doc_id and prev_doc_id != doc_id:
        prev_doc = await db.get(Document, int(prev_doc_id))
        if prev_doc is not None and prev_doc.business_id == biz.id \
                and prev_doc.status == "superseded":
            prev_doc.status = "indexed"
            prev_doc.superseded_by = None

    settings = dict(biz.settings or {})
    settings.pop("price_rollback", None)
    biz.settings = settings

    db.add(SecurityEvent(
        business_id=biz.id,
        event_type="price_draft_confirmed",
        severity="low",
        details={
            "action": "rollback",
            "doc_id": doc_id,
            "admin_id": admin_id,
            "prev_ids": prev_ids,
            "new_ids": new_ids,
        },
    ))
    await db.flush()
    return {"doc_id": doc_id, "prev_ids": prev_ids, "new_ids": new_ids}


def clear_rollback_if_doc(biz: Business, doc_id: int) -> bool:
    """Doc delete ho raha hai aur rollback usi ka hai to settings
    saaf karo — panel/button gaya, to rollback ka vaada bhi gaya.
    Flush/commit caller ka (sirf dict badalta hai)."""
    info = _rollback_info(biz)
    if info and info.get("doc_id") == doc_id:
        settings = dict(biz.settings or {})
        settings.pop("price_rollback", None)
        biz.settings = settings
        return True
    return False
