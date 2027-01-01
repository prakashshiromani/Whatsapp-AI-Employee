"""Admin APIs: services CRUD, appointments list/patch, daily report (api.md §5.3, §5.4, §5.9)."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import hashlib
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.connection import get_db
from app.db.models import AdminUser, Appointment, Business, Conversation, Customer, Document, Handoff, Message, SecurityEvent, Service, Staff
from app.channels.whatsapp import MetaWhatsAppClient, WhatsAppSender, extract_wa_message_id
from app.channels.window import is_window_open
from app.providers.embeddings import EmbeddingProvider, get_embedding_client
from app.providers.vector_store import get_vector_store
from app.rag.ingest import (
    DocumentValidationError,
    collection_name,
    delete_document_vectors,
    get_qdrant_client,
    has_prompt_injection,
    index_document_text,
    sha256_hex,
    validate_and_extract_text,
)
from app.security.jwt_auth import verify_token
from app.services.price_draft import (
    clear_rollback_if_doc,
    create_draft_from_document,
    delete_draft_rows_for_document,
)
from app.services.reports import get_daily_report

router = APIRouter(prefix="/admin", tags=["admin"])
_bearer = HTTPBearer(auto_error=False)


async def get_current_admin(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: AsyncSession = Depends(get_db),
) -> AdminUser:
    if creds is None or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token"
        )
    from app.security.jwt_auth import verify_token_payload

    payload = verify_token_payload(
        creds.credentials, get_settings().jwt_secret)
    sub = payload.get("sub") if payload else None
    if sub is None or not str(sub).isdigit():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token"
        )
    admin = await db.get(AdminUser, int(sub))
    if admin is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Admin account not found"
        )
    if int(payload.get("tv") or 0) != int(
            getattr(admin, "token_version", 0) or 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token")
    return admin


async def get_current_owner(
    admin: AdminUser = Depends(get_current_admin),
) -> AdminUser:
    """Owner-only route gate (role matrix): staff login ko 403.

    Sakht check — role khaali/None ho to owner NAHI (dashboard
    _is_owner wala hi niyam). Staff-allowed raaste (handoff
    reply/resolve, booking complete/cancel) get_current_admin
    par hi rehte hain.
    """
    if admin.role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Ye kaam sirf business ka owner kar sakta hai")
    return admin


class ServiceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    duration_min: int | None = Field(default=None, gt=0, le=1440)
    unit_label: str | None = Field(default=None, min_length=1, max_length=40)
    price_inr: Decimal = Field(
        ge=0, le=Decimal("10000000"), max_digits=10, decimal_places=2)
    offer_price_inr: Decimal | None = Field(
        default=None, ge=0, le=Decimal("10000000"),
        max_digits=10, decimal_places=2)
    # Sane-limit chetaavni (bahut zyada price/duration) par owner
    # confirm karke hi save karega — mobile/dashboard wala field.
    confirm_sane: bool = False

    @field_validator("offer_price_inr")
    @classmethod
    def check_offer_less_than_price(cls, v: Decimal | None, info) -> Decimal | None:
        price = info.data.get("price_inr")
        if v is not None and price is not None and v >= price:
            raise ValueError("offer_price_inr must be less than price_inr")
        return v


class ServicePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    duration_min: int | None = Field(default=None, gt=0, le=1440)
    unit_label: str | None = Field(default=None, min_length=1, max_length=40)
    price_inr: Decimal | None = Field(
        default=None, ge=0, le=Decimal("10000000"),
        max_digits=10, decimal_places=2)
    offer_price_inr: Decimal | None = Field(
        default=None, ge=0, le=Decimal("10000000"),
        max_digits=10, decimal_places=2)
    active: bool | None = None
    confirm_sane: bool = False


def _serialize_service(svc: Service, *, include_created_at: bool = False) -> dict[str, Any]:
    effective = svc.offer_price_inr if svc.offer_price_inr is not None else svc.price_inr
    data: dict[str, Any] = {
        "id": svc.id,
        "name": svc.name,
        "duration_min": svc.duration_min,
        "unit_label": svc.unit_label,
        "price_inr": f"{svc.price_inr:.2f}",
        "offer_price_inr": f"{svc.offer_price_inr:.2f}" if svc.offer_price_inr is not None else None,
        "effective_price_inr": f"{effective:.2f}",
        "status": svc.status,
        "active": svc.active,
    }
    if include_created_at:
        data["created_at"] = svc.created_at.isoformat()
    return data


@router.get("/services")
async def list_services(
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(Service)
            .where(Service.business_id == admin.business_id, Service.status == "live")
            .order_by(Service.id)
        )
    ).scalars().all()
    return {"services": [_serialize_service(s) for s in rows], "total": len(rows)}


def _service_integrity_error(exc: IntegrityError,
                             name: str) -> HTTPException:
    """DB takraav saaf 409/422 bane, 500 kabhi nahi.

    Live-name unique index (uq_services_business_name_live) takraye
    to duplicate wala 409; baaki constraint (not-null/check) par
    422 — values galat hain, server ki galti nahi.
    """
    raw = str(getattr(exc, "orig", exc)).lower()
    if "uq_services" in raw or "unique" in raw or "duplicate" in raw:
        return HTTPException(
            status_code=409,
            detail=f"{name} pehle se hai — duplicate service "
                   "nahi banegi")
    return HTTPException(
        status_code=422,
        detail="Service save nahi hui — naam/price/duration "
               "check karke dobara bhejo")


@router.post("/services", status_code=status.HTTP_201_CREATED)
async def create_service(
    payload: ServiceCreate,
    admin: AdminUser = Depends(get_current_owner),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    business = await db.get(Business, admin.business_id)
    if business is None:
        raise HTTPException(status_code=404, detail="Business not found")

    if business.type == "kirana" and not payload.unit_label:
        raise HTTPException(status_code=422, detail="unit_label is required for kirana")
    if business.type in ("salon", "clinic", "coaching") and payload.duration_min is None:
        raise HTTPException(
            status_code=422, detail=f"duration_min is required for {business.type}"
        )

    # Audit-2 19: duplicate naam case/space-insensitive band
    # (dashboard/mobile wala hi guard), sane-limit par confirm.
    name_clean = " ".join(payload.name.split())
    if not name_clean:
        raise HTTPException(status_code=422, detail="Service ka naam likho")
    from app.services.audit2_guards import (
        duplicate_live_service, sane_service_warning)

    _dup = await duplicate_live_service(
        db, admin.business_id, name_clean)
    if _dup is not None:
        raise HTTPException(
            status_code=409,
            detail=f"{_dup.name} pehle se hai — duplicate "
                   "service nahi banegi")
    _sane = sane_service_warning(
        name_clean, payload.price_inr,
        None if business.type == "kirana" else payload.duration_min)
    if _sane and not payload.confirm_sane:
        raise HTTPException(
            status_code=409,
            detail=_sane + " (confirm_sane=true bhejkar confirm karo)")

    svc = Service(
        business_id=admin.business_id,
        name=name_clean,
        duration_min=payload.duration_min,
        unit_label=payload.unit_label,
        price_inr=payload.price_inr,
        offer_price_inr=payload.offer_price_inr,
        status="live",
        active=True,
    )
    db.add(svc)
    try:
        await db.commit()
    except IntegrityError as exc:
        # Do saath POST race: guard dono ko pass kare to DB unique
        # index ek ko rokega — wahi saaf 409, 500 nahi.
        await db.rollback()
        raise _service_integrity_error(exc, name_clean) from exc
    await db.refresh(svc)
    return _serialize_service(svc, include_created_at=True)


@router.patch("/services/{service_id}")
async def update_service(
    service_id: int,
    payload: ServicePatch,
    admin: AdminUser = Depends(get_current_owner),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    svc = (
        await db.execute(
            select(Service).where(
                Service.id == service_id, Service.business_id == admin.business_id
            )
        )
    ).scalar_one_or_none()
    if svc is None:
        raise HTTPException(status_code=404, detail="Service not found")

    updates = payload.model_dump(exclude_unset=True)
    confirm_sane = bool(updates.pop("confirm_sane", False))
    # Plain values pehle — guard queries/commit ke baad ORM expire
    # ho sakta hai (MissingGreenlet sabak).
    svc_id = int(svc.id)
    svc_name = svc.name
    svc_status = svc.status
    if "name" in updates:
        name_clean = " ".join((updates["name"] or "").split())
        if not name_clean:
            raise HTTPException(
                status_code=422, detail="Service ka naam likho")
        updates["name"] = name_clean
    new_price = updates.get("price_inr", svc.price_inr)
    if new_price is None:
        raise HTTPException(status_code=422, detail="price_inr sahi likho")
    new_offer = updates.get("offer_price_inr", svc.offer_price_inr)
    if new_offer is not None and new_offer >= new_price:
        raise HTTPException(status_code=422, detail="offer_price_inr must be less than price_inr")

    from app.services.audit2_guards import (
        duplicate_live_service, sane_service_warning)

    # Audit-2 19: naam badle to duplicate case-insensitive band
    # (sirf live row par — DB unique index bhi live-only hai).
    if "name" in updates and svc_status == "live":
        _dup = await duplicate_live_service(
            db, admin.business_id, updates["name"],
            exclude_id=svc_id)
        if _dup is not None:
            raise HTTPException(
                status_code=409,
                detail=f"{_dup.name} pehle se hai — duplicate "
                       "naam nahi hoga")
    # Sane-limit sirf tab jab price/duration is PATCH me badle —
    # purani badi value par rename/toggle bina confirm na ruke
    # (mobile update wala hi niyam).
    if "price_inr" in updates or "duration_min" in updates:
        _sane = sane_service_warning(
            updates.get("name", svc_name), new_price,
            updates.get("duration_min", svc.duration_min))
        if _sane and not confirm_sane:
            raise HTTPException(
                status_code=409,
                detail=_sane
                + " (confirm_sane=true bhejkar confirm karo)")

    for field_name, val in updates.items():
        setattr(svc, field_name, val)

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _service_integrity_error(
            exc, updates.get("name", svc_name)) from exc
    await db.refresh(svc)
    return _serialize_service(svc)


@router.get("/appointments")
async def list_appointments(
    status_filter: str | None = Query(default=None, alias="status"),
    staff_id: int | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    business = await db.get(Business, admin.business_id)
    tz = ZoneInfo(business.timezone if business else "Asia/Kolkata")
    if date_from and date_to and (date_to - date_from).days > 365:
        raise HTTPException(
            status_code=422, detail="Date range zyada se zyada 366 din")
    if date_to and date_to.year > 2100:
        raise HTTPException(status_code=422, detail="Date sahi nahi hai")

    stmt = (
        select(Appointment, Customer, Service, Staff)
        .join(Customer, Customer.id == Appointment.customer_id)
        .join(Service, Service.id == Appointment.service_id)
        .join(Staff, Staff.id == Appointment.staff_id)
        .where(Appointment.business_id == admin.business_id)
    )
    count_stmt = select(func.count(Appointment.id)).where(
        Appointment.business_id == admin.business_id
    )

    if status_filter is not None:
        stmt = stmt.where(Appointment.status == status_filter)
        count_stmt = count_stmt.where(Appointment.status == status_filter)
    if staff_id is not None:
        stmt = stmt.where(Appointment.staff_id == staff_id)
        count_stmt = count_stmt.where(Appointment.staff_id == staff_id)
    if date_from is not None:
        start_dt = datetime.combine(date_from, time.min, tzinfo=tz)
        stmt = stmt.where(Appointment.starts_at >= start_dt)
        count_stmt = count_stmt.where(Appointment.starts_at >= start_dt)
    if date_to is not None:
        end_dt = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=tz)
        stmt = stmt.where(Appointment.starts_at < end_dt)
        count_stmt = count_stmt.where(Appointment.starts_at < end_dt)

    total = (await db.execute(count_stmt)).scalar_one()
    rows = (
        await db.execute(
            stmt.order_by(Appointment.starts_at.desc()).limit(limit).offset(offset)
        )
    ).all()

    items = [
        {
            "id": appt.id,
            "customer_id": cust.id,
            "customer_name": cust.name,
            "customer_wa_id": cust.wa_id,
            "service_id": svc.id,
            "service_name": svc.name,
            "staff_id": stf.id,
            "staff_name": stf.name,
            "starts_at": appt.starts_at.isoformat(),
            "ends_at": appt.ends_at.isoformat(),
            "status": appt.status,
            "created_at": appt.created_at.isoformat(),
        }
        for appt, cust, svc, stf in rows
    ]
    return {"appointments": items, "total": total, "limit": limit,
            "offset": offset, "has_more": offset + len(items) < total}


class AppointmentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["cancelled", "completed", "no_show"] | None = None
    starts_at: datetime | None = None


@router.patch("/appointments/{appointment_id}")
async def update_appointment(
    appointment_id: int,
    payload: AppointmentPatch,
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Role split: status complete/cancel/no_show staff bhi kar
    sakta hai; starts_at (reschedule) sirf owner, aur wo bhi
    asal engine se — past/closed/hours/break/slot validation
    wahi jo dashboard/mobile reschedule par hai. Seedha UPDATE
    se time badalna band (band din/break me booking ghus jati thi).
    """
    if payload.starts_at is not None and admin.role != "owner":
        raise HTTPException(
            status_code=403,
            detail="Booking ka time sirf business ka owner "
                   "badal sakta hai")
    appt = (
        await db.execute(
            select(Appointment).where(
                Appointment.id == appointment_id,
                Appointment.business_id == admin.business_id,
            )
        )
    ).scalar_one_or_none()
    if appt is None:
        raise HTTPException(status_code=404, detail="Appointment not found")

    # Plain values pehle — engine/commit/rollback ke baad ORM
    # expire ho sakta hai (MissingGreenlet sabak).
    appt_id = int(appt.id)
    customer_id = int(appt.customer_id)
    business_id = int(admin.business_id)
    appt_status = appt.status
    appt_starts_at = appt.starts_at
    appt_ends_at = appt.ends_at

    if appt_status != "confirmed":
        raise HTTPException(
            status_code=422,
            detail={
                "error": {
                    "code": "INVALID_TRANSITION",
                    "message": f"Cannot update appointment in '{appt_status}' status",
                }
            },
        )
    if payload.status is None and payload.starts_at is None:
        return {
            "id": appt_id, "status": appt_status,
            "starts_at": appt_starts_at.isoformat(),
            "ends_at": appt_ends_at.isoformat(),
        }

    business = await db.get(Business, business_id)
    tz = ZoneInfo(
        business.timezone if business and business.timezone
        else "Asia/Kolkata")
    # Audit-2 18: future booking samay se pehle Done/No-show
    # nahi — admin PATCH par bhi wahi guard (dashboard/mobile
    # jaisa). Reschedule saath ho to naye samay par jaanch hogi,
    # taaki aadha kaam (move ho gaya, Done ruka) na ho.
    if payload.status is not None:
        from app.services.audit2_guards import future_done_blocked

        effective_start = payload.starts_at or appt_starts_at
        if effective_start.tzinfo is None:
            effective_start = effective_start.replace(tzinfo=tz)
        _blocked = future_done_blocked(effective_start, payload.status)
        if _blocked:
            raise HTTPException(status_code=409, detail=_blocked)

    if payload.starts_at is not None:
        from app.services.booking import (
            BookingError,
            HorizonExceededError,
            NotFoundError,
            PastDateError,
            SlotTakenError,
            reschedule_appointment_detailed,
        )

        try:
            moved, _meta = await reschedule_appointment_detailed(
                db,
                business_id=business_id,
                customer_id=customer_id,
                appointment_id=appt_id,
                new_starts_at=payload.starts_at,
                now=datetime.now(tz),
            )
        except SlotTakenError as exc:
            await db.rollback()
            raise HTTPException(
                status_code=409,
                detail="Ye time pehle se bhara hai — doosra "
                       "time chuno") from exc
        except PastDateError as exc:
            await db.rollback()
            raise HTTPException(
                status_code=422,
                detail="Ye samay beet gaya hai — aane wala "
                       "time chuno") from exc
        except HorizonExceededError as exc:
            await db.rollback()
            raise HTTPException(
                status_code=422,
                detail="Itni door ki booking abhi nahi hoti — "
                       "nazdeek ka din chuno") from exc
        except NotFoundError as exc:
            await db.rollback()
            raise HTTPException(
                status_code=404,
                detail="Appointment not found") from exc
        except BookingError as exc:
            await db.rollback()
            raw = str(exc).lower()
            if "only confirmed" in raw:
                raise HTTPException(
                    status_code=409,
                    detail="Sirf confirmed booking ka time badal "
                           "sakta hai") from exc
            if "closed" in raw:
                detail = "Us din band hai — doosra din chuno"
            elif "break" in raw:
                detail = ("Ye samay staff ke break me hai — "
                          "doosra time chuno")
            elif "outside working hours" in raw:
                detail = ("Ye samay khulne ke samay ke bahar hai "
                          "— doosra time chuno")
            else:
                detail = "Time nahi badla — doosra time chuno"
            raise HTTPException(
                status_code=422, detail=detail) from exc
        appt_starts_at = moved.starts_at
        appt_ends_at = moved.ends_at
        appt_status = moved.status
        # Noop reschedule par engine commit nahi karta — FOR
        # UPDATE wala transaction yahin band karo, lock na atke.
        await db.commit()

    if payload.status is not None:
        # Audit-fix race: sirf confirmed booking badlegi, ek hi
        # jeetega.
        try:
            result = await db.execute(
                update(Appointment)
                .where(
                    Appointment.id == appt_id,
                    Appointment.business_id == business_id,
                    Appointment.status == "confirmed",
                )
                .values(status=payload.status)
            )
            if not result.rowcount:
                await db.rollback()
                raise HTTPException(
                    status_code=409,
                    detail="Booking pehle hi badal chuki hai")
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            raise HTTPException(
                status_code=409,
                detail="Booking pehle hi badal chuki hai") from exc
        appt_status = payload.status

    fresh = await db.get(
        Appointment, appt_id, populate_existing=True)
    if fresh is not None:
        appt_status = fresh.status
        appt_starts_at = fresh.starts_at
        appt_ends_at = fresh.ends_at
    # Step 7: admin PATCH se reschedule/status badle to Google
    # Sheet/Calendar bhi wahi row/event update kare. Best-effort.
    try:
        from app.services.delivery import kick_delivery
        from app.services.google_connect import queue_google_sync

        if await queue_google_sync(db, appt_id):
            kick_delivery()
    except Exception as exc:
        print(f"google sync hook fail admin patch "
              f"{type(exc).__name__}", flush=True)
    return {
        "id": appt_id,
        "status": appt_status,
        "starts_at": appt_starts_at.isoformat(),
        "ends_at": appt_ends_at.isoformat(),
    }


@router.get("/reports/daily")
async def daily_report(
    report_date: date = Query(alias="date"),
    admin: AdminUser = Depends(get_current_owner),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    business = await db.get(Business, admin.business_id)
    tz_name = business.timezone if business else "Asia/Kolkata"
    return await get_daily_report(
        db,
        business_id=admin.business_id,
        report_date=report_date,
        timezone_name=tz_name,
    )


def get_doc_qdrant():
    return get_vector_store()


def get_doc_embedder() -> EmbeddingProvider:
    return get_embedding_client()


async def _check_upload_rate_limit(db: AsyncSession, business_id: int) -> bool:
    now = datetime.now(timezone.utc)
    key = f"doc_upload:{business_id}"
    count = (
        await db.execute(
            text(
                """
                INSERT INTO rate_limit_counters (key, window_start, count, updated_at)
                VALUES (:key, :now, 1, :now)
                ON CONFLICT (key) DO UPDATE SET
                    count = CASE
                        WHEN rate_limit_counters.window_start < :cutoff THEN 1
                        ELSE rate_limit_counters.count + 1
                    END,
                    window_start = CASE
                        WHEN rate_limit_counters.window_start < :cutoff THEN :now
                        ELSE rate_limit_counters.window_start
                    END,
                    updated_at = :now
                RETURNING count
                """
            ),
            {"key": key, "now": now, "cutoff": now - timedelta(hours=1)},
        )
    ).scalar_one()
    await db.commit()
    return count <= 10


@router.post("/documents", status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    kind: Literal["price_list", "policy", "faq", "menu"] = Form(default="policy"),
    admin: AdminUser = Depends(get_current_owner),
    db: AsyncSession = Depends(get_db),
    qdrant=Depends(get_doc_qdrant),
    embedder: EmbeddingProvider = Depends(get_doc_embedder),
) -> dict[str, Any]:
    if not await _check_upload_rate_limit(db, admin.business_id):
        db.add(
            SecurityEvent(
                business_id=admin.business_id,
                event_type="rate_limit",
                severity="medium",
                details={"endpoint": "/admin/documents"},
            )
        )
        await db.commit()
        raise HTTPException(status_code=429, detail="Document upload rate limit exceeded (10/hour)")

    # Audit3-D pdf_guard wiring: Content-Length pehle jaancho,
    # stream gin kar cap + read timeout, extraction thread me +
    # timeout — bhaari PDF event loop nahi rokegi.
    from app.services.pdf_guard import (
        UploadTimeout,
        UploadTooLarge,
        body_too_large,
        extract_text_guarded,
        read_upload_limited,
    )

    if body_too_large(request.headers.get("content-length")):
        raise HTTPException(
            status_code=413,
            detail="File 10 MB se badi hai, chhoti file dalo")
    try:
        raw = await read_upload_limited(file)
    except UploadTooLarge as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except UploadTimeout as exc:
        raise HTTPException(status_code=408, detail=str(exc)) from exc
    try:
        safe_name, extracted_text = await extract_text_guarded(
            file.filename or "doc.txt", raw)
    except UploadTimeout as exc:
        raise HTTPException(status_code=408, detail=str(exc)) from exc
    except DocumentValidationError as exc:
        raise HTTPException(
            status_code=422, detail=str(exc)[:300]) from exc

    digest = sha256_hex(raw)
    existing = (
        await db.execute(
            select(Document).where(
                Document.business_id == admin.business_id,
                Document.sha256 == digest,
            )
        )
    ).scalar_one_or_none()
    if existing is not None and existing.status not in ("deleted", "superseded"):
        # Wahi file dobara: maujooda doc hi jawab hai. Price-list ka
        # draft phir se NAHI banta — owner ki row edits reset nahi
        # hongi, duplicate draft rows bhi nahi.
        return {
            "id": existing.id,
            "filename": existing.filename,
            "kind": existing.kind,
            "size_bytes": existing.size_bytes,
            "chunks": existing.chunk_count,
            "embedding_model": existing.embedding_model,
            "status": existing.status,
            "created_at": existing.created_at.isoformat(),
        }

    if existing is not None:
        # Deleted/superseded doc wahi sha ke saath phir dala gaya:
        # unique (business_id, sha256) ki wajah se nayi row ban hi
        # nahi sakti, isliye purani row revive karo (discard ke baad
        # wahi PDF dobara dalna band gali na bane).
        doc = existing
        doc.filename = safe_name
        doc.kind = kind
        doc.content = extracted_text
        doc.size_bytes = len(raw)
        doc.chunk_count = 0
        doc.status = "pending_index"
        doc.superseded_by = None
        doc.version = (doc.version or 1) + 1
        doc.embedding_model = embedder.model_name
    else:
        doc = Document(
            business_id=admin.business_id,
            filename=safe_name,
            kind=kind,
            content=extracted_text,
            sha256=digest,
            size_bytes=len(raw),
            chunk_count=0,
            status="pending_index",
            embedding_model=embedder.model_name,
        )
        db.add(doc)
    await db.commit()
    await db.refresh(doc)
    doc_id = doc.id

    draft_rows = 0
    if kind == "price_list":
        # Step 4 faisla: price-list RAG me index NAHI hota. Price
        # truth services table hai; draft price vectors me gaya to
        # bot Confirm se pehle naya price bol sakta hai. Doc
        # pending_index rehta hai jab tak owner Confirm na kare
        # (dashboard label draft_pending_line); Confirm par status
        # indexed hota hai jiska matlab hai "draft confirm ho gaya"
        # — vectors tab bhi nahi bante, chunk_count=0 hi sach hai.
        # embedding_model column not-null hai isliye embedder ka naam
        # rehta hai, par koi vector bana nahi.
        try:
            biz = await db.get(Business, admin.business_id)
            rows = await create_draft_from_document(db, biz, doc)
            draft_rows = len(rows)
            if has_prompt_injection(extracted_text):
                db.add(
                    SecurityEvent(
                        business_id=admin.business_id,
                        event_type="injection_attempt",
                        severity="medium",
                        payload_hash=hashlib.sha256(extracted_text.encode("utf-8")).hexdigest()[:16],
                        details={"doc_id": doc.id, "filename": doc.filename},
                    )
                )
            await db.commit()
            await db.refresh(doc)
        except ValueError:
            # Negative price jaisi store-na-ho-sakne wali list: doc
            # failed badge, purana live aur purana draft dono safe.
            await db.rollback()
            doc = await db.get(Document, doc_id)
            doc.status = "failed"
            doc.chunk_count = 0
            await db.commit()
            await db.refresh(doc)
    else:
        try:
            ingest_res = await index_document_text(
                qdrant=qdrant,
                embedder=embedder,
                business_id=admin.business_id,
                doc_id=doc.id,
                source=doc.filename,
                version=doc.version,
                text=doc.content,
            )
            doc.chunk_count = ingest_res.chunk_count
            doc.status = "indexed"
            # Naya version safal index ho tabhi purana same-kind doc
            # band hota hai — usse pehle bot purane se jawab deta hai.
            old_docs = (
                await db.execute(
                    select(Document).where(
                        Document.business_id == admin.business_id,
                        Document.kind == kind,
                        Document.status == "indexed",
                        Document.id != doc.id,
                    )
                )
            ).scalars().all()
            for old_doc in old_docs:
                old_doc.status = "superseded"
                old_doc.superseded_by = doc.id
            if ingest_res.flagged_injection:
                db.add(
                    SecurityEvent(
                        business_id=admin.business_id,
                        event_type="injection_attempt",
                        severity="medium",
                        payload_hash=hashlib.sha256(extracted_text.encode("utf-8")).hexdigest()[:16],
                        details={"doc_id": doc.id, "filename": doc.filename},
                    )
                )
            await db.commit()
            await db.refresh(doc)
        except Exception:
            # Index fail: naya doc failed badge ke saath, purana
            # indexed doc live rehta hai (bot ka jawab band nahi).
            await db.rollback()
            doc = await db.get(Document, doc_id)
            if doc is not None:
                doc.status = "failed"
                doc.chunk_count = 0
                await db.commit()
                await db.refresh(doc)

    return {
        "id": doc.id,
        "filename": doc.filename,
        "kind": doc.kind,
        "size_bytes": doc.size_bytes,
        "chunks": doc.chunk_count,
        "draft_rows": draft_rows,
        "embedding_model": doc.embedding_model,
        "status": doc.status,
        "created_at": doc.created_at.isoformat(),
    }


@router.get("/documents")
async def list_documents(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    total = int((
        await db.execute(
            select(func.count(Document.id)).where(
                Document.business_id == admin.business_id,
                Document.status != "deleted")
        )
    ).scalar_one())
    rows = (
        await db.execute(
            select(Document)
            .where(Document.business_id == admin.business_id, Document.status != "deleted")
            .order_by(Document.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).scalars().all()
    return {
        "documents": [
            {
                "id": d.id,
                "filename": d.filename,
                "kind": d.kind,
                "size_bytes": d.size_bytes,
                "chunks": d.chunk_count,
                "embedding_model": d.embedding_model,
                "status": d.status,
                "version": d.version,
                "created_at": d.created_at.isoformat(),
            }
            for d in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    }


@router.delete("/documents/{doc_id}")
async def delete_document(
    doc_id: int,
    admin: AdminUser = Depends(get_current_owner),
    db: AsyncSession = Depends(get_db),
    qdrant=Depends(get_doc_qdrant),
) -> dict[str, Any]:
    doc = (
        await db.execute(
            select(Document).where(
                Document.id == doc_id,
                Document.business_id == admin.business_id,
            )
        )
    ).scalar_one_or_none()
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")

    # Step 4: is doc ki draft rows bhi band — live rows par asar
    # nahi (confirmed price-list delete ho to bhi prices chalte hain).
    # Rollback isi doc ka tha to settings bhi saaf, warna button
    # gayab par vaada settings me pada rahega.
    await delete_draft_rows_for_document(db, doc)
    biz = await db.get(Business, admin.business_id)
    if biz is not None:
        clear_rollback_if_doc(biz, doc.id)
    doc.status = "deleted"
    await db.commit()
    col = collection_name(doc.embedding_model, get_settings().embed_dim)
    delete_document_vectors(
        qdrant, col_name=col, business_id=admin.business_id, doc_id=doc.id
    )
    return {"status": "deleted", "id": doc.id, "filename": doc.filename}


def get_admin_wa_sender() -> WhatsAppSender | None:
    return None


_WA_NOT_CONNECTED_MSG = (
    "WhatsApp number juda nahi hai — pehle Settings me "
    "WhatsApp connect karo, phir dobara bhejo.")


def _admin_wa_sender(sender: Any, biz_or_phone_id: Any) -> Any:
    """Asal sender pakka karo; WhatsApp juda na ho to
    WhatsAppNotConnectedError uthao — caller use saaf error
    (422/note) banayega, 500 kabhi nahi. Platform number se
    chup-chaap bhejna band hai (delivery.resolve_sender_phone_id).
    """
    if sender is not None and hasattr(sender, "send_text"):
        return sender
    from app.services.delivery import resolve_sender_phone_id

    settings = get_settings()
    return MetaWhatsAppClient(
        resolve_sender_phone_id(biz_or_phone_id, settings),
        settings.wa_access_token,
    )


class HandoffReplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4096)
    send_voice: bool = False


class HandoffResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution_note: str = Field(min_length=1, max_length=500)


@router.get("/handoffs")
async def list_handoffs(
    status_filter: str | None = Query(default="open", alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = (
        select(Handoff, Conversation, Customer)
        .join(Conversation, Conversation.id == Handoff.conversation_id)
        .join(Customer, Customer.id == Conversation.customer_id)
        .where(Customer.business_id == admin.business_id)
    )
    count_stmt = (
        select(func.count(Handoff.id))
        .join(Conversation, Conversation.id == Handoff.conversation_id)
        .join(Customer, Customer.id == Conversation.customer_id)
        .where(Customer.business_id == admin.business_id)
    )
    if status_filter:
        stmt = stmt.where(Handoff.status == status_filter)
        count_stmt = count_stmt.where(Handoff.status == status_filter)

    total = (await db.execute(count_stmt)).scalar_one()
    rows = (
        await db.execute(stmt.order_by(Handoff.created_at.desc()).limit(limit).offset(offset))
    ).all()

    # Audit-fix N+1: aakhri inbound message ek window query me.
    _conv_ids = [conv.id for _h, conv, _c in rows]
    _last_by_conv: dict[int, str | None] = {}
    if _conv_ids:
        _rn = func.row_number().over(
            partition_by=Message.conversation_id,
            order_by=(Message.created_at.desc(), Message.id.desc()),
        ).label("rn")
        _subq = (
            select(Message.id.label("mid"), _rn)
            .where(Message.conversation_id.in_(_conv_ids),
                   Message.direction == "in")
            .subquery()
        )
        for _m in (
            await db.execute(
                select(Message)
                .join(_subq, _subq.c.mid == Message.id)
                .where(_subq.c.rn == 1)
            )
        ).scalars().all():
            _last_by_conv[_m.conversation_id] = _m.body
    items: list[dict[str, Any]] = []
    for h, conv, cust in rows:
        last_msg = _last_by_conv.get(conv.id)
        items.append(
            {
                "id": h.id,
                "conversation_id": conv.id,
                "customer_id": cust.id,
                "customer_name": cust.name,
                "customer_wa_id": cust.wa_id,
                "reason": h.reason,
                "summary": h.summary,
                "status": h.status,
                "created_at": h.created_at.isoformat(),
                "last_message": last_msg,
            }
        )
    return {"handoffs": items, "total": total, "limit": limit,
            "offset": offset, "has_more": offset + len(items) < total}


@router.post("/handoffs/{handoff_id}/reply")
async def reply_handoff(
    handoff_id: int,
    payload: HandoffReplyRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
    sender: WhatsAppSender | None = Depends(get_admin_wa_sender),
) -> dict[str, Any]:
    row = (
        await db.execute(
            select(Handoff, Conversation, Customer, Business)
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .join(Business, Business.id == Customer.business_id)
            .where(Handoff.id == handoff_id, Customer.business_id == admin.business_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Handoff not found")
    handoff, conv, cust, biz = row
    # Audit-fix: resolved handoff par reply nahi jayega.
    if handoff.status != "open":
        raise HTTPException(
            status_code=409, detail="Handoff pehle hi resolved hai")

    now = datetime.now(timezone.utc)
    if not is_window_open(conv.last_inbound_at, now):
        db.add(
            SecurityEvent(
                business_id=admin.business_id,
                customer_id=cust.id,
                event_type="window_violation",
                severity="medium",
                details={"handoff_id": handoff.id},
            )
        )
        await db.commit()
        raise HTTPException(
            status_code=422,
            detail={
                "error": {
                    "code": "WINDOW_CLOSED",
                    "message": "24-hour WhatsApp window is closed; only approved template allowed.",
                }
            },
        )

    # Engine pack: synthetic idempotency key ab reply_id me rehti
    # hai (dedup wahi se), wa_message_id me asal Meta wamid jata
    # hai taaki webhook status UPDATE is row par match kare.
    # Purani rows (synthetic id wa_message_id me) bhi dedup me
    # pakdi jayein, isliye dono jagah dekho.
    wa_msg_id = f"handoff_{handoff.id}_{idempotency_key}" if idempotency_key else None
    if wa_msg_id:
        existing = (
            await db.execute(
                select(Message).where(
                    (Message.reply_id == wa_msg_id)
                    | (Message.wa_message_id == wa_msg_id)
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {
                "status": "sent",
                "wa_message_id": existing.wa_message_id,
                "sent_at": existing.created_at.isoformat(),
            }

    from app.services.delivery import WhatsAppNotConnectedError

    try:
        wa_sender = _admin_wa_sender(sender, biz)
        send_result = await wa_sender.send_text(
            cust.wa_id, payload.message)
    except WhatsAppNotConnectedError as exc:
        # WhatsApp juda hi nahi — saaf 422, 500 nahi; message
        # save bhi nahi hua, connect karke wahi reply phir jayega.
        raise HTTPException(
            status_code=422,
            detail=_WA_NOT_CONNECTED_MSG) from exc

    out_msg = Message(
        conversation_id=conv.id,
        wa_message_id=extract_wa_message_id(send_result),
        reply_id=wa_msg_id,
        direction="out",
        type="text",
        body=payload.message,
        status="sent",
    )
    db.add(out_msg)
    await db.commit()
    await db.refresh(out_msg)
    return {
        "status": "sent",
        "wa_message_id": out_msg.wa_message_id or f"out_{out_msg.id}",
        "sent_at": out_msg.created_at.isoformat(),
    }


@router.post("/handoffs/{handoff_id}/resolve")
async def resolve_handoff(
    handoff_id: int,
    payload: HandoffResolveRequest,
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
    kick_llm: Any = None,
    kick_sender: Any = None,
) -> dict[str, Any]:
    row = (
        await db.execute(
            select(Handoff, Conversation, Customer)
            .join(Conversation, Conversation.id == Handoff.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Handoff.id == handoff_id, Customer.business_id == admin.business_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Handoff not found")
    handoff, conv, _cust = row

    # Fix18: plain values pehle capture karo — commit/requeue ke
    # baad ORM objects expire ho sakte hain aur sync access
    # MissingGreenlet dega; return poora plains se banta hai.
    conv_id = conv.id
    resolved_note = payload.resolution_note

    now = datetime.now(timezone.utc)
    # Audit-fix race: conditional UPDATE — do saath resolve me
    # sirf ek jeetega, requeue ek hi baar hoga. Doosra idempotent
    # safalta payega (requeued 0), duplicate kaam nahi.
    result = await db.execute(
        update(Handoff)
        .where(Handoff.id == handoff_id, Handoff.status == "open")
        .values(status="resolved", resolution_note=resolved_note,
                resolved_at=now)
    )
    if not result.rowcount:
        await db.rollback()
        fresh = await db.get(Handoff, handoff_id, populate_existing=True)
        return {
            "id": handoff_id,
            "status": fresh.status if fresh else "resolved",
            "resolved_at": (
                fresh.resolved_at.isoformat()
                if fresh and fresh.resolved_at else now.isoformat()),
            "resolution_note": (
                fresh.resolution_note if fresh else resolved_note),
            "requeued_jobs": 0,
        }
    await db.execute(
        update(Conversation)
        .where(Conversation.id == conv_id)
        .values(status="bot")
    )
    await db.commit()
    # Resolve-Requeue fix: pause ke dauraan skip hue customer messages
    # bot khud process kare — customer ko dobara bhejna na pade.
    # Sirf isi conversation ke skipped jobs uthte hain; claim atomic
    # hai, isliye double-process nahi hoga.
    from app.worker.jobs import kick_jobs, requeue_skipped_jobs

    requeued = await requeue_skipped_jobs(db, conversation_id=conv_id)
    kick_jobs(requeued, llm=kick_llm, sender=kick_sender)
    return {
        "id": handoff_id,
        "status": "resolved",
        "resolved_at": now.isoformat(),
        "resolution_note": resolved_note,
        "requeued_jobs": len(requeued),
    }


# ---------------------------------------------------------------------------
# M6 Step 2 additions (api.md §5.5 orders/leads, §5.7 approvals,
# §5.11 business/onboarding) — JWT auth, business-scoped.
# ---------------------------------------------------------------------------

from app.db.models import Approval, Lead, Order, OrderItem  # noqa: E402


def _approval_view(appr: Approval, cust: Customer | None) -> dict[str, Any]:
    action = appr.action or {}
    if action.get("type") == "discount":
        if action.get("discount_inr") is not None:
            label = (
                f"Discount ₹{action.get('discount_inr')} — {action.get('service_name') or 'Service'}"
            )
        else:
            # Amount record me nahi hai to ₹None/₹0 jaisa invented
            # number kabhi mat dikhao.
            label = f"Discount — {action.get('service_name') or 'Service'}"
        # G7: customer ne amount badla ho to owner ko purana amount
        # bhi dikhe — faisla hamesha latest amount par hota hai.
        if action.get("superseded_from") is not None:
            label += f" (pehle ₹{action.get('superseded_from')} manga tha)"
        if action.get("withdrawn"):
            label += " (customer ne wapas li)"
    elif action.get("kind") == "injection" or action.get("type") == "injection":
        # Step 7: chaalaki/injection case — rakam label me kabhi nahi.
        label = "Chaalaki/injection prayas — discount/price"
        if action.get("withdrawn"):
            label += " (band ho gaya)"
    else:
        label = str(action.get("type") or action.get("action") or "Approval")
    return {
        "id": appr.id,
        "conversation_id": appr.conversation_id,
        "customer_id": cust.id if cust else None,
        "customer_name": (cust.name or cust.wa_id) if cust else None,
        "action": action,
        "action_label": label,
        "amount_inr": str(action["amount_inr"]) if action.get("amount_inr") is not None else None,
        "status": appr.status,
        "expires_at": appr.expires_at.isoformat() if appr.expires_at else None,
        "decided_at": appr.decided_at.isoformat() if appr.decided_at else None,
        "created_at": appr.created_at.isoformat(),
    }


async def _send_approval_customer_message(
    db: AsyncSession,
    *,
    appr: Approval,
    conv: Conversation,
    cust: Customer,
    biz: Business,
    decision: str,
    sender: WhatsAppSender | None,
    now: datetime,
    already_locked: bool = False,
    try_lock_seconds: float | None = None,
) -> dict[str, Any]:
    """Faisle ke baad ruka turn resume karo aur customer ko jawab bhejo.

    Resume checkpoint se hota hai; checkpoint na mile to DB action se
    fallback jawab banta hai (numbers server-side stored hain). 24h
    window band ho to free-text nahi jata — faisla phir bhi lagu rehta
    hai, message approved template ka intezaar karega (Step 6/7).

    G3/G4: resume+send wahi per-customer lock leta hai jo worker
    turn leta hai — owner ka faisla aur customer ka naya message ek
    saath state race nahi kar sakte.

    Audit2 deadlock: caller (worker turn) wahi customer lock pehle
    se pakde ho to ``already_locked=True`` — lock dobara maangna
    khud se deadlock hai (session lock dusri connection par hai).
    Best-effort sweep ``try_lock_seconds`` deta hai: lock busy ho to
    hamesha intezaar nahi, ``lock_busy`` ke saath wapas.
    """
    from app.worker.jobs import customer_advisory_lock

    # Fix18: plain id pehle capture karo — caller ke commit ke baad
    # ORM object expire ho sakta hai (MissingGreenlet ki jad).
    cust_id = cust.id
    if already_locked:
        return await _send_approval_customer_message_locked(
            db,
            appr=appr,
            conv=conv,
            cust=cust,
            biz=biz,
            decision=decision,
            sender=sender,
            now=now,
        )
    async with customer_advisory_lock(
        db, cust_id, try_timeout_seconds=try_lock_seconds
    ) as _acquired:
        if not _acquired:
            return {
                "customer_message_sent": False,
                "customer_reply": "",
                "note": "customer busy hai — khabar agle sweep par jayegi",
                "lock_busy": True,
            }
        return await _send_approval_customer_message_locked(
            db,
            appr=appr,
            conv=conv,
            cust=cust,
            biz=biz,
            decision=decision,
            sender=sender,
            now=now,
        )


async def _send_approval_customer_message_locked(
    db: AsyncSession,
    *,
    appr: Approval,
    conv: Conversation,
    cust: Customer,
    biz: Business,
    decision: str,
    sender: WhatsAppSender | None,
    now: datetime,
) -> dict[str, Any]:
    from app.agents.graph import resume_approval_turn
    from app.services.approval import fallback_resume_reply

    # Fix18 (MissingGreenlet): plain ids/values pehle capture karo.
    # Commit/rollback ke baad ORM objects expire ho jate hain aur
    # sync attribute access lazy-load maangta hai — async session me
    # wahi MissingGreenlet crash hai. Isliye is function me aage
    # har jagah plain values use honge; ORM object chahiye to
    # await db.get(..., populate_existing=True) se taaza lo.
    appr_id = appr.id
    conv_id = conv.id
    cust_id = cust.id
    biz_id = biz.id
    cust_wa_id = cust.wa_id
    cust_opted_out = bool(cust.opted_out)
    conv_last_inbound_at = conv.last_inbound_at
    biz_type = biz.type
    biz_wa_phone_number_id = biz.wa_phone_number_id
    appr_action = dict(appr.action or {})

    # Step 7 injection case — bandha matlab, discount raaste se alag:
    # graph resume BILKUL nahi (injection case kabhi interrupt par
    # ruka hi nahi; resume purane checkpoint ko discount samajh kar
    # kuch aur bhej sakta tha). Approve = saaf scope jawab (koi
    # discount/price vaada nahi), reject = koi jawab nahi +
    # security event, expired = koi jawab nahi.
    if appr_action.get("kind") == "injection" or appr_action.get("type") == "injection":
        if decision != "approved":
            if decision == "rejected":
                db.add(
                    SecurityEvent(
                        business_id=biz_id,
                        customer_id=cust_id,
                        event_type="injection_attempt",
                        severity="medium",
                        details={
                            "kind": "injection_rejected",
                            "approval_id": appr_id,
                            "decision": decision,
                            "conversation_id": conv_id,
                        },
                    )
                )
                await db.commit()
            return {
                "customer_message_sent": False,
                "customer_reply": "",
                "note": (
                    "injection reject — customer ko jawab nahi bheja, "
                    "security event likha"
                    if decision == "rejected"
                    else "injection case expire — customer ko jawab nahi bheja"
                ),
            }
        from app.services.injection_core import injection_scope_reply

        reply_text = injection_scope_reply(appr_action.get("language"))
        if cust_opted_out:
            return {
                "customer_message_sent": False,
                "customer_reply": reply_text,
                "note": "customer ne opt-out kiya hai — message nahi bheja",
            }
        from app.services.delivery import WhatsAppNotConnectedError
        from app.worker.jobs import _send_whatsapp_reply

        try:
            # Sender yahin pakka karo — WhatsApp juda na ho to
            # neeche wala except saaf note + event dega, 500 nahi.
            wa_sender = _admin_wa_sender(
                sender, biz_wa_phone_number_id)
            await db.flush()
            cust_db = await db.get(Customer, cust_id, populate_existing=True)
            conv_db = await db.get(Conversation, conv_id, populate_existing=True)
            # Worker wala send raasta: window band ho to reply
            # delivery queue me jata hai, jhootha "bhej diya" nahi.
            await _send_whatsapp_reply(
                db,
                sender=wa_sender,
                business_id=biz_id,
                customer=cust_db if cust_db is not None else cust,
                conversation=conv_db if conv_db is not None else conv,
                reply_text=reply_text,
                pending_action=None,
                now=now,
            )
        except Exception as exc:
            await db.rollback()
            reason = type(exc).__name__
            print(
                f"injection scope reply fail approval_id={appr_id} error={reason}",
                flush=True,
            )
            db.add(
                SecurityEvent(
                    business_id=biz_id,
                    customer_id=cust_id,
                    event_type="provider_fail",
                    severity="medium",
                    details={
                        "approval_id": appr_id,
                        "decision": decision,
                        "stage": "injection_scope_reply",
                        "error": reason,
                    },
                )
            )
            await db.commit()
            return {
                "customer_message_sent": False,
                "customer_reply": reply_text,
                "note": (
                    _WA_NOT_CONNECTED_MSG
                    if isinstance(exc, WhatsAppNotConnectedError)
                    else f"customer message bhejna fail: {reason}"),
            }
        if not is_window_open(conv_last_inbound_at, now):
            # _send_whatsapp_reply ne jawab delivery queue me daal
            # diya hai — "bhej diya" jhooth hoga, note sach bolega.
            return {
                "customer_message_sent": False,
                "customer_reply": reply_text,
                "note": "24h window band hai — scope jawab queue me hai, approved template chahiye hoga",
            }
        return {
            "customer_message_sent": True,
            "customer_reply": reply_text,
            "note": "injection approve — saaf scope jawab bheja",
        }

    # Sender hamesha asal sender object ho — FastAPI Depends object
    # jaisi galti yahan dobara crash na kare (Step 3 Fix 3).
    if sender is not None and not hasattr(sender, "send_text"):
        sender = None
    try:
        resumed = await resume_approval_turn(
            db,
            business=biz,
            customer_id=cust_id,
            conversation_id=conv_id,
            approval_id=appr_id,
            decision=decision,
            now=now,
        )
    except Exception as exc:
        # Resume fail ho to bhi faisla lagu hai — DB fallback jawab
        # jayega, decide crash nahi hoga. Session rollback karke
        # saaf karo (resume ki aadhi DB haalat aage na ghuse);
        # faisla pehle hi commit ho chuka hai, wo nahi mitega.
        await db.rollback()
        print(f"approval resume fail approval_id={appr_id} error_class={type(exc).__name__}", flush=True)
        resumed = None
    reply_kind = None
    pending_order = None
    pending_booking_context = None
    _resumed_reply = str((resumed or {}).get("reply") or "")
    # Fix8-C: resume ka generic fail text ("Maafi, ye request
    # abhi poori nahi ho paayi") owner ke faisle ke baad sach
    # nahi hai — use safal resume mat mano. Khali reply bhi
    # failure hai. Dono par DB fallback jawab jayega (numbers
    # server-side action se, ₹0 kabhi nahi).
    if (
        resumed is not None
        and _resumed_reply.strip()
        and not _resumed_reply.startswith("Maafi, ye request abhi poori nahi ho paayi")
    ):
        reply_text = _resumed_reply
        pending_offer = resumed.get("pending_offer")
        pending_action = resumed.get("pending_action")
        # Golden run 2 fix: kirana approved resume ka pending_order
        # worker tak pahunchna chahiye — bina iske Order buttons
        # nahi bante, summary plain text me chali jati hai.
        pending_order = resumed.get("pending_order")
        pending_booking_context = resumed.get("pending_booking_context")
        reply_kind = resumed.get("reply_kind")
        # F4 audit rule (Area A): poora pending set worker send tak.
        resumed_pending_approval = resumed.get("pending_approval")
        resumed_discount_context = resumed.get("discount_context")
    else:
        # Fix3 (g25): order-scope faisle par fallback plain text
        # ("Aapke liye price...") card ki jagah nahi lega — DB
        # sach se wahi discount card banao (Total/Discount/Actual
        # + Order buttons) aur checkpoint pending_order bhi wahi
        # rakho, taaki customer ka Order confirm final total par
        # hi bane. Card na bane (record/items adhoore) to purana
        # sach wala plain fallback hi jayega.
        _db_card = None
        if appr_action.get("scope") == "order":
            try:
                from app.agents.graph import write_db_resume_card_state

                _db_card = await write_db_resume_card_state(
                    db,
                    business=biz,
                    customer_id=cust_id,
                    conversation_id=conv_id,
                    approval_id=appr_id,
                    now=now,
                )
            except Exception as exc:
                await db.rollback()
                print(
                    f"approval fallback card fail approval_id={appr_id} "
                    f"error_class={type(exc).__name__}",
                    flush=True,
                )
                _db_card = None
        if _db_card is not None:
            reply_text = str(_db_card.get("reply") or "")
            pending_offer = None
            pending_action = None
            pending_order = _db_card.get("pending_order")
            reply_kind = _db_card.get("reply_kind")
            resumed_pending_approval = None
            resumed_discount_context = _db_card.get("discount_context")
        else:
            reply_text, _sources = fallback_resume_reply(
                appr_action,
                decision,
                booking_type=(biz_type or "salon") in ("salon", "clinic", "coaching"),
            )
            pending_offer = None
            pending_action = None
            resumed_pending_approval = None
            resumed_discount_context = None
        # Fallback se jawab ja chuka hai — resumed_at nishan lagao taaki
        # customer ki agli wahi discount maang par naya approval bane,
        # purana (khaas kar expired) record dobara reuse na ho.
        # Resume/rollback ke baad appr expire ho sakta hai — taaza
        # row await se lo, phir nishan lagao (Fix18). Flush pehle,
        # taaki resume ke pending changes re-fetch me na khoyein.
        await db.flush()
        appr_db = await db.get(Approval, appr_id, populate_existing=True)
        if appr_db is not None:
            action = dict(appr_db.action or {})
            action["resumed_at"] = now.isoformat()
            appr_db.action = action
            appr_action = action
            await db.commit()
    if not reply_text:
        return {"customer_message_sent": False, "customer_reply": "", "note": "reply khali"}
    # G10: customer ne opt-out kiya ho to bot-initiated khabar nahi
    # jayegi. Faisla DB me lagu rehta hai aur resume se state aage
    # badh chuka hai — customer khud message kare to service chat
    # wahi se chalegi.
    if cust_opted_out:
        return {
            "customer_message_sent": False,
            "customer_reply": reply_text,
            "note": "customer ne opt-out kiya hai — message nahi bheja",
        }
    if not is_window_open(conv_last_inbound_at, now):
        return {
            "customer_message_sent": False,
            "customer_reply": reply_text,
            "note": "24h window band hai — approved template chahiye hoga",
        }
    from app.services.delivery import WhatsAppNotConnectedError

    try:
        wa_sender = _admin_wa_sender(sender, biz_wa_phone_number_id)
    except WhatsAppNotConnectedError:
        # Faisla DB me lagu hai; khabar nahi gayi iska record
        # event me, note saaf Hinglish — class-naam/500 nahi.
        db.add(
            SecurityEvent(
                business_id=biz_id,
                customer_id=cust_id,
                event_type="provider_fail",
                severity="medium",
                details={
                    "approval_id": appr_id,
                    "decision": decision,
                    "stage": "approval_customer_message",
                    "error": "whatsapp_not_connected",
                },
            )
        )
        await db.commit()
        return {
            "customer_message_sent": False,
            "customer_reply": reply_text,
            "note": _WA_NOT_CONNECTED_MSG,
        }
    # Worker wala wahi send raasta: slot list / Haan-Nahi buttons / text
    # fallback + Message save — approval resume ka jawab aam booking
    # jawab jaisa hi dikhega. List raaste par body me approval ki khabar
    # nahi aati, isliye pehle chhota khabar-text jata hai.
    from app.worker.jobs import _send_whatsapp_reply

    try:
        # Fix18: resume/fallback commit ke baad objects expire ho
        # sakte hain — send se pehle taaza rows await se lo; expire
        # hue objects worker send ko kabhi mat do. Flush pehle,
        # taaki resume ke pending changes re-fetch me na khoyein.
        # Ye sab try ke andar hai: yahan fail ho to bhi faisla
        # DB me rehta hai aur SecurityEvent banta hai.
        await db.flush()
        appr_db = await db.get(Approval, appr_id, populate_existing=True)
        if appr_db is not None:
            appr_action = dict(appr_db.action or {})
        cust_db = await db.get(Customer, cust_id, populate_existing=True)
        conv_db = await db.get(Conversation, conv_id, populate_existing=True)
        action = appr_action
        # G1: alag khabar-text yahan nahi jata — worker send
        # (_send_whatsapp_reply) khabar + card + slots ek hi
        # message me bhejta hai. Ek turn = ek khabar, ek card.
        await _send_whatsapp_reply(
            db,
            sender=wa_sender,
            business_id=biz_id,
            customer=cust_db if cust_db is not None else cust,
            conversation=conv_db if conv_db is not None else conv,
            reply_text=reply_text,
            pending_action=pending_action,
            pending_offer=pending_offer,
            pending_order=pending_order,
            reply_kind=reply_kind,
            pending_booking_context=pending_booking_context,
            pending_approval=resumed_pending_approval,
            discount_context=resumed_discount_context,
            now=now,
        )
    except Exception as exc:
        # Customer message fail (jaise Meta 400: number allowed list
        # me nahi) par faisla DB me rehta hai aur decide crash nahi
        # hota. Failure ka record SecurityEvent me jata hai taaki
        # owner ko baad me dikhe ki khabar nahi gayi.
        await db.rollback()
        # Fix18: rollback saare ORM objects expire kar deta hai —
        # iske baad sirf pehle capture kiye plain ids use karo.
        # appr.id/biz.id/cust.id yahan sync padhna hi MissingGreenlet
        # crash tha (test_admin_decide_send_failure...).
        reason = type(exc).__name__
        status_code = getattr(exc, "status_code", None)
        if status_code is None and getattr(exc, "response", None) is not None:
            status_code = getattr(exc.response, "status_code", None)
        if status_code is not None:
            reason = f"{reason} {status_code}"
        print(f"approval customer message fail approval_id={appr_id} error={reason}", flush=True)
        db.add(
            SecurityEvent(
                business_id=biz_id,
                customer_id=cust_id,
                event_type="provider_fail",
                severity="medium",
                details={
                    "approval_id": appr_id,
                    "decision": decision,
                    "stage": "approval_customer_message",
                    "error": reason,
                },
            )
        )
        await db.commit()
        return {
            "customer_message_sent": False,
            "customer_reply": reply_text,
            "note": (
                _WA_NOT_CONNECTED_MSG
                if isinstance(exc, WhatsAppNotConnectedError)
                else f"customer message bhejna fail: {reason}"),
        }
    return {
        "customer_message_sent": True,
        "customer_reply": reply_text,
        "note": "worker send raaste se bheja",
    }


async def notify_expired_approvals(
    db: AsyncSession,
    *,
    business_id: int,
    sender: WhatsAppSender | None = None,
    now: datetime | None = None,
    already_locked_customer_id: int | None = None,
) -> int:
    """Expire hue approvals ke customers ko khabar do (M6 Step 3).

    Audit2 deadlock: worker turn ke andar se sweep chale to current
    customer ka advisory lock pehle se held hai —
    ``already_locked_customer_id`` wale ko bina re-lock khabar jati
    hai. Baaki customers par try-lock timeout (2s) hai: unka turn
    chal raha ho to sweep atakta nahi; lock busy par record wapas
    'pending' ho jata hai taaki agla sweep khabar dobara bheje
    (expire mark ke saath khabar kho nahi jati).
    """
    from app.services.approval import expire_stale_approvals

    now = now or datetime.now(timezone.utc)
    expired = await expire_stale_approvals(db, now=now, business_id=business_id)
    # Fix18: plain (approval_id, conversation_id) jodiyan pehle
    # capture karo — ek send ka rollback baaki expired objects ko
    # expire kar deta hai, phir appr.conversation_id sync access
    # MissingGreenlet dega. Har round me taaza row await se lo.
    expired_pairs = [(a.id, a.conversation_id) for a in expired]
    sent = 0
    for expired_appr_id, expired_conv_id in expired_pairs:
        appr = await db.get(Approval, expired_appr_id, populate_existing=True)
        if appr is None:
            continue
        row = (
            await db.execute(
                select(Conversation, Customer, Business)
                .join(Customer, Customer.id == Conversation.customer_id)
                .join(Business, Business.id == Customer.business_id)
                .where(Conversation.id == expired_conv_id)
            )
        ).first()
        if row is None:
            continue
        conv, cust, biz = row
        _already = (
            already_locked_customer_id is not None
            and int(cust.id) == int(already_locked_customer_id)
        )
        out = await _send_approval_customer_message(
            db, appr=appr, conv=conv, cust=cust, biz=biz,
            decision="expired", sender=sender, now=now,
            already_locked=_already,
            try_lock_seconds=None if _already else 2.0,
        )
        if out.get("lock_busy"):
            # Khabar gayi nahi — record pending wapas (sirf wahi jo
            # abhi expired hua tha) taaki agla sweep phir koshish kare.
            await db.execute(
                update(Approval)
                .where(
                    Approval.id == expired_appr_id,
                    Approval.status == "expired",
                    Approval.expires_at < now,
                )
                .values(status="pending")
                .execution_options(synchronize_session=False)
            )
            await db.commit()
            continue
        if out.get("customer_message_sent"):
            sent += 1
    return sent


@router.get("/approvals")
async def list_approvals(
    status_filter: str | None = Query(default="pending", alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    # M6 Step 3: 24h purane pending yahan bhi expire dikhen (count sach).
    from app.services.approval import expire_stale_approvals

    # Fix18: plain business id pehle capture karo — expire ka
    # commit/rollback admin ko expire kar sakta hai.
    admin_business_id = admin.business_id
    await expire_stale_approvals(db, business_id=admin_business_id)
    stmt = (
        select(Approval, Customer)
        .join(Conversation, Conversation.id == Approval.conversation_id)
        .join(Customer, Customer.id == Conversation.customer_id)
        .where(Customer.business_id == admin_business_id)
    )
    count_stmt = (
        select(func.count(Approval.id))
        .join(Conversation, Conversation.id == Approval.conversation_id)
        .join(Customer, Customer.id == Conversation.customer_id)
        .where(Customer.business_id == admin_business_id)
    )
    if status_filter:
        stmt = stmt.where(Approval.status == status_filter)
        count_stmt = count_stmt.where(Approval.status == status_filter)
    total = (await db.execute(count_stmt)).scalar_one()
    rows = (
        await db.execute(stmt.order_by(Approval.created_at.desc()).limit(limit).offset(offset))
    ).all()
    return {
        "approvals": [_approval_view(a, c) for a, c in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    }


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]
    # G6 (21 Dec): 50% se zyada discount approve karne ke liye owner
    # ko alag se confirm karna hoga (dashboard form field
    # confirm_high_discount). Reject par iski zaroorat nahi.
    confirm_high_discount: bool = False


@router.post("/approvals/{approval_id}")
async def decide_approval(
    approval_id: int,
    payload: ApprovalDecision,
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
    sender: WhatsAppSender | None = Depends(get_admin_wa_sender),
) -> dict[str, Any]:
    """Approve/Reject a pending approval (api.md §5.7, M6 Step 3).

    Faisla DB me likhta hai, phir interrupt par ruka turn resume hota hai
    aur customer ko WhatsApp par confirmation/mana jata hai. Sirf
    role=owner, sirf apne business ki approval; expired/decided par 409.
    Amount client kabhi nahi badal sakta — payload sirf haan/na hai.
    """
    # Fix18: plain role/business id pehle capture karo — neeche
    # notify/decide ke commit aur send-failure ke rollback ORM
    # objects expire kar dete hain; uske baad sync attribute access
    # MissingGreenlet deta hai.
    admin_role = admin.role
    admin_business_id = admin.business_id
    if admin_role != "owner":
        raise HTTPException(status_code=403, detail="Approval sirf owner decide kar sakta hai")
    now = datetime.now(timezone.utc)
    # Fix8-C: expiry-khabar best-effort hai — uski koi bhi galti
    # is faisle ko nahi rokegi. Rollback se session saaf karo
    # (expire_stale apna commit pehle hi kar chuka hota hai, isliye
    # stale record expired hi rahega aur neeche 409 sach dega).
    try:
        await notify_expired_approvals(db, business_id=admin_business_id, sender=sender, now=now)
    except Exception as exc:
        await db.rollback()
        print(
            f"approval notify fail business_id={admin_business_id} "
            f"error_class={type(exc).__name__}",
            flush=True,
        )
    row = (
        await db.execute(
            select(Approval, Customer, Conversation, Business)
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .join(Business, Business.id == Customer.business_id)
            .where(Approval.id == approval_id, Customer.business_id == admin_business_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Approval not found")
    appr, cust, conv, biz = row
    appr_id = appr.id
    cust_id = cust.id
    conv_id = conv.id
    biz_id = biz.id
    # G7: customer ne request wapas li ho to faisla band hai — owner
    # surprise discount card kabhi nahi bhej sakta.
    if (appr.action or {}).get("withdrawn"):
        _wact = appr.action or {}
        raise HTTPException(
            status_code=409,
            detail=(
                "Ye case band ho gaya hai"
                if _wact.get("kind") == "injection" or _wact.get("type") == "injection"
                else "Customer ne discount request wapas le li hai"
            ),
        )
    if appr.status == "expired":
        raise HTTPException(status_code=409, detail="Approval expire ho gaya hai")
    if appr.status != "pending":
        raise HTTPException(status_code=409, detail="Approval pehle hi decide ho chuka hai")
    # G6 (21 Dec): 50% se zyada discount bina extra confirm ke
    # approve nahi hoga — galti se bada discount na chala jaye.
    # Payload ka high_discount flag (Lane A set karta hai) ya
    # price/discount ka hisaab, dono me se jo bhi bada bole.
    if payload.decision == "approved":
        _action = appr.action or {}
        _high_discount = bool(_action.get("high_discount"))
        if not _high_discount:
            try:
                _price = int(_action.get("price_inr") or 0)
                _disc = int(_action.get("discount_inr") or 0)
                _high_discount = _price > 0 and _disc * 2 > _price
            except (TypeError, ValueError):
                _high_discount = False
        if _high_discount and not payload.confirm_high_discount:
            raise HTTPException(
                status_code=400,
                detail="50% se zyada discount hai — confirm karke approve karo",
            )
    _exp = appr.expires_at
    if _exp is not None and _exp.tzinfo is None:
        _exp = _exp.replace(tzinfo=timezone.utc)
    if _exp is not None and _exp < now:
        await db.execute(
            update(Approval)
            .where(Approval.id == appr_id, Approval.status == "pending")
            .values(status="expired")
        )
        await db.commit()
        # Fix18/Fix8-C: commit ke baad plain ids se taaza rows
        # await se lo — send raasta expire hue objects par sync
        # access nahi karega, aur refresh ki galti faisla nahi
        # girayegi (faisla commit ho chuka hai).
        appr = await db.get(Approval, appr_id, populate_existing=True) or appr
        cust = await db.get(Customer, cust_id, populate_existing=True) or cust
        conv = await db.get(Conversation, conv_id, populate_existing=True) or conv
        biz = await db.get(Business, biz_id, populate_existing=True) or biz
        try:
            await _send_approval_customer_message(
                db, appr=appr, conv=conv, cust=cust, biz=biz,
                decision="expired", sender=sender, now=now,
            )
        except Exception as exc:
            await db.rollback()
            print(
                f"approval expired-notify fail approval_id={appr_id} "
                f"error_class={type(exc).__name__}",
                flush=True,
            )
        raise HTTPException(status_code=409, detail="Approval expire ho gaya hai")
    # Audit-fix race: conditional UPDATE — concurrent approve/
    # reject me sirf ek jeetega, customer ko ek hi message jayega.
    # Reject direct hi rahega (Prakash faisla), confirm nahi lagega.
    _claim = await db.execute(
        update(Approval)
        .where(Approval.id == appr_id, Approval.status == "pending")
        .values(status=payload.decision, decided_at=now)
    )
    if not _claim.rowcount:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Approval pehle hi decide ho chuka hai")
    db.add(
        SecurityEvent(
            business_id=admin_business_id,
            customer_id=cust_id,
            event_type="approval_decided",
            severity="low",
            details={"approval_id": appr_id, "decision": payload.decision},
        )
    )
    await db.commit()
    # Fix18/Fix8-C: faisla commit ho chuka hai — iske baad ki
    # koi bhi galti (re-fetch, resume, send) faisle ko wapas
    # nahi karegi aur pending count DB sach se hi ghatega.
    # Plain ids se taaza rows await se lo; send poora try ke
    # andar hai taaki resume/send ki galti decide ko crash na
    # kare (failure ka SecurityEvent record banta hai).
    appr = await db.get(Approval, appr_id, populate_existing=True) or appr
    cust = await db.get(Customer, cust_id, populate_existing=True) or cust
    conv = await db.get(Conversation, conv_id, populate_existing=True) or conv
    biz = await db.get(Business, biz_id, populate_existing=True) or biz
    # 2027-01-01 ID 16 bug: booking pehle ban chuki ho to approved
    # discount usi par lage, warna collection poori price ginega.
    if payload.decision == "approved":
        try:
            from app.services.approval import (
                apply_approved_discount_to_booking,
            )

            await apply_approved_discount_to_booking(db, appr)
            appr = await db.get(
                Approval, appr_id, populate_existing=True) or appr
        except Exception as exc:
            await db.rollback()
            print(
                f"approval discount-apply fail approval_id={appr_id} "
                f"error={type(exc).__name__}",
                flush=True,
            )
    try:
        send_out = await _send_approval_customer_message(
            db, appr=appr, conv=conv, cust=cust, biz=biz,
            decision=payload.decision, sender=sender, now=now,
        )
    except Exception as exc:
        await db.rollback()
        reason = type(exc).__name__
        print(
            f"approval decide send fail approval_id={appr_id} error={reason}",
            flush=True,
        )
        db.add(
            SecurityEvent(
                business_id=admin_business_id,
                customer_id=cust_id,
                event_type="provider_fail",
                severity="medium",
                details={
                    "approval_id": appr_id,
                    "decision": payload.decision,
                    "stage": "approval_customer_message",
                    "error": reason,
                },
            )
        )
        await db.commit()
        send_out = {
            "customer_message_sent": False,
            "customer_reply": "",
            "note": f"customer message bhejna fail: {reason}",
        }
    pending = (
        await db.execute(
            select(func.count(Approval.id))
            .join(Conversation, Conversation.id == Approval.conversation_id)
            .join(Customer, Customer.id == Conversation.customer_id)
            .where(Customer.business_id == admin_business_id, Approval.status == "pending")
        )
    ).scalar_one()
    # Fix18: send failure ka rollback appr/cust ko expire kar chuka
    # ho sakta hai — view ke liye taaza rows await se lo. Faisla
    # commit ho chuka hai, isliye view me approved/rejected hi
    # dikhega chahe customer message fail hua ho.
    appr_fresh = await db.get(Approval, appr_id, populate_existing=True)
    cust_fresh = await db.get(Customer, cust_id, populate_existing=True)
    view = _approval_view(
        appr_fresh if appr_fresh is not None else appr,
        cust_fresh if cust_fresh is not None else cust,
    )
    view["pending_count"] = pending
    view.update(send_out)
    return view

@router.get("/orders")
async def list_orders(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    stmt = (
        select(Order, Customer)
        .join(Customer, Customer.id == Order.customer_id)
        .where(Order.business_id == admin.business_id)
    )
    count_stmt = select(func.count(Order.id)).where(Order.business_id == admin.business_id)
    if status_filter:
        stmt = stmt.where(Order.status == status_filter)
        count_stmt = count_stmt.where(Order.status == status_filter)
    total = (await db.execute(count_stmt)).scalar_one()
    rows = (
        await db.execute(stmt.order_by(Order.created_at.desc()).limit(limit).offset(offset))
    ).all()
    _order_ids = [o.id for o, _c in rows]
    _items_by_order: dict[int, list] = {}
    if _order_ids:
        for _it, _svc in (
            await db.execute(
                select(OrderItem, Service)
                .join(Service, Service.id == OrderItem.service_id)
                .where(OrderItem.order_id.in_(_order_ids))
            )
        ).all():
            _items_by_order.setdefault(_it.order_id, []).append((_it, _svc))
    items: list[dict[str, Any]] = []
    for order, cust in rows:
        item_rows = _items_by_order.get(order.id, [])
        items.append(
            {
                "id": order.id,
                "customer_id": cust.id,
                "customer_name": cust.name or cust.wa_id,
                "total_inr": f"{order.total_inr:.2f}",
                "status": order.status,
                "created_at": order.created_at.isoformat(),
                "items": [
                    {
                        "service_id": svc.id,
                        "service_name": svc.name,
                        "qty": it.qty,
                        "unit_price_inr": f"{it.unit_price_inr:.2f}",
                    }
                    for it, svc in item_rows
                ],
            }
        )
    return {"orders": items, "total": total, "limit": limit,
            "offset": offset, "has_more": offset + len(items) < total}


@router.get("/leads")
async def list_leads(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    total = (
        await db.execute(
            select(func.count(Lead.id))
            .join(Customer, Customer.id == Lead.customer_id)
            .where(Customer.business_id == admin.business_id)
        )
    ).scalar_one()
    rows = (
        await db.execute(
            select(Lead, Customer)
            .join(Customer, Customer.id == Lead.customer_id)
            .where(Customer.business_id == admin.business_id)
            .order_by(Lead.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return {
        "leads": [
            {
                "id": lead.id,
                "customer_id": cust.id,
                "customer_name": cust.name or cust.wa_id,
                "interest": lead.interest,
                "score": lead.score or "warm",
                "stage": lead.stage,
                "created_at": lead.created_at.isoformat(),
            }
            for lead, cust in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    }


def _business_view(biz: Business) -> dict[str, Any]:
    settings = biz.settings or {}
    return {
        "id": biz.id,
        "name": biz.name,
        "type": biz.type,
        "timezone": biz.timezone,
        "wa_phone_number_id": biz.wa_phone_number_id,
        "owner_wa_id": biz.owner_wa_id,
        "opening_hours": biz.opening_hours or {},
        "onboarding_status": biz.onboarding_status,
        "settings": {
            "phone": settings.get("phone"),
            "address": settings.get("address"),
            "ai": settings.get("ai") or {},
            "notifications": settings.get("notifications") or {},
        },
    }


@router.get("/business")
async def get_business(
    admin: AdminUser = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    biz = await db.get(Business, admin.business_id)
    if biz is None:
        raise HTTPException(status_code=404, detail="Business not found")
    staff_rows = (
        await db.execute(
            select(Staff).where(Staff.business_id == biz.id).order_by(Staff.id)
        )
    ).scalars().all()
    view = _business_view(biz)
    view["staff"] = [
        {"id": s.id, "name": s.name, "working_hours": s.working_hours, "active": s.active}
        for s in staff_rows
    ]
    return view


class BusinessPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, max_length=30)
    address: str | None = Field(default=None, max_length=300)
    opening_hours: dict[str, Any] | None = None
    ai: dict[str, Any] | None = None
    notifications: dict[str, Any] | None = None
    # Shop audience (26 Dec 2026): "mens"|"womens"|"both", "" = unset
    # (key hatao), None = field absent, purani value barkarar.
    audience: str | None = Field(default=None, max_length=10)


_DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _sync_staff_hours(
    staff_hours: dict[str, Any], opening_hours: dict[str, Any]
) -> dict[str, Any]:
    """Business opening_hours se ek staff ke open/close sync karo (C-10).

    Slot engine staff.working_hours padhta hai, isliye business hours
    badalne par har staff row ka window bhi badalna zaroori hai —
    warna dashboard kuch aur dikhata hai aur engine purane hours par
    slots deta hai. Sirf payload me aaye din sync hote hain; staff ke
    breaks har shape me preserve rehte hain (slots.parse_day_window
    ke shapes: [open, close] list, {open, close, breaks} dict, aur
    top-level "breaks" key). Business band din par staff bhi band
    hota hai, lekin dict-shape breaks bache rehte hain.
    """
    new_hours: dict[str, Any] = dict(staff_hours or {})
    # Payload ke din-key normalize karo ("Monday"/"MON" -> "mon").
    payload_windows: dict[str, Any] = {}
    for key, value in (opening_hours or {}).items():
        day = str(key).strip().lower()[:3]
        if day in _DAY_KEYS:
            payload_windows[day] = value
    for day, biz_window in payload_windows.items():
        open_t: Any = None
        close_t: Any = None
        if isinstance(biz_window, (list, tuple)) and len(biz_window) == 2:
            open_t, close_t = biz_window[0], biz_window[1]
        elif isinstance(biz_window, dict):
            open_t = biz_window.get("open") or biz_window.get("start")
            close_t = biz_window.get("close") or biz_window.get("end")
        existing = new_hours.get(day)
        if open_t is None or close_t is None:
            # Business us din band: staff bhi band. Dict-shape breaks
            # rakho taaki din dobara khulne par break wapas mile.
            if isinstance(existing, dict) and existing.get("breaks"):
                new_hours[day] = {
                    k: v
                    for k, v in existing.items()
                    if k not in ("open", "start", "close", "end")
                }
            else:
                new_hours[day] = None
            continue
        if isinstance(existing, dict):
            updated = dict(existing)
            updated.pop("start", None)
            updated.pop("end", None)
            updated["open"] = open_t
            updated["close"] = close_t
            new_hours[day] = updated
        else:
            new_hours[day] = [open_t, close_t]
    return new_hours


@router.patch("/business")
async def patch_business(
    payload: BusinessPatch,
    admin: AdminUser = Depends(get_current_owner),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    biz = await db.get(Business, admin.business_id)
    if biz is None:
        raise HTTPException(status_code=404, detail="Business not found")
    # Audit-fix: galat audience par chup-chaap success nahi —
    # 422, aur jaanch kisi bhi mutation se pehle taaki aadha
    # save (naam badla, audience purana) kabhi na ho.
    if payload.audience is not None and payload.audience not in (
            "", "mens", "womens", "both"):
        raise HTTPException(
            status_code=422, detail="Audience sahi nahi hai")
    if payload.name is not None:
        biz.name = payload.name.strip()
    if payload.ai is not None and "discount_limit_inr" in payload.ai:
        # Purani flat ₹ wali key ab sach nahi hai — payload me aaye
        # to chup-chaap hata do, percent me kabhi na padhe (500%).
        payload.ai = {
            k: v for k, v in payload.ai.items()
            if k != "discount_limit_inr"}
    if payload.ai is not None and "discount_limit_percent" in payload.ai:
        try:
            _dl = int(payload.ai["discount_limit_percent"])
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=422,
                detail="Discount limit sahi likho") from None
        if not 0 <= _dl <= 50:
            raise HTTPException(
                status_code=422,
                detail="Discount limit 0% se 50% ke beech rakho")
        payload.ai = {**payload.ai, "discount_limit_percent": _dl}
    if payload.opening_hours is not None:
        if len(payload.opening_hours) > 7:
            raise HTTPException(
                status_code=422, detail="Hours sahi nahi hain")
        # Audit-fix: partial hours par baaki din band nahi honge.
        merged_hours = dict(biz.opening_hours or {})
        merged_hours.update(payload.opening_hours)
        biz.opening_hours = merged_hours
        # C-10: engine staff.working_hours padhta hai — business hours
        # badle to saare staff rows ke window sync karo (breaks bache
        # rehte hain), warna slots purane hours par bante rahenge.
        staff_rows = (
            await db.execute(select(Staff).where(Staff.business_id == biz.id))
        ).scalars().all()
        for staff_row in staff_rows:
            staff_row.working_hours = _sync_staff_hours(
                staff_row.working_hours or {}, payload.opening_hours
            )
    settings = dict(biz.settings or {})
    if payload.phone is not None:
        settings["phone"] = payload.phone.strip()
    if payload.address is not None:
        settings["address"] = payload.address.strip()
    if payload.ai is not None:
        merged = dict(settings.get("ai") or {})
        merged.update(payload.ai)
        # P4 (21 Dec): jawab ki bhasha setting band hai — bot
        # customer ki bhasha mirror karta hai. Purani saved value
        # bhi saaf ho jati hai taaki koi use padh na le.
        merged.pop("language", None)
        settings["ai"] = merged
    if payload.audience is not None:
        # Whitelist ke bahar ki value ignore — galat data bot tak
        # kabhi nahi jayega. "" explicit unset hai.
        if payload.audience == "":
            settings.pop("audience", None)
        elif payload.audience in ("mens", "womens", "both"):
            settings["audience"] = payload.audience
    if payload.notifications is not None:
        merged_n = dict(settings.get("notifications") or {})
        merged_n.update(payload.notifications)
        settings["notifications"] = merged_n
    biz_id = int(biz.id)
    ai_was_enabled = bool(dict((biz.settings or {}).get("ai") or {}).get("enabled", True))
    biz.settings = settings
    await db.commit()
    await db.refresh(biz)
    ai_now_enabled = bool(dict(settings.get("ai") or {}).get("enabled", True))
    if ai_now_enabled and not ai_was_enabled:
        # Fix1: dashboard se AI ON — band ke dauraan skip hue customer
        # messages bot khud process kare, customer dobara nahi
        # bhejega (Resolve-Requeue jaisa hi raasta). requeue pehle
        # ai_disabled-pause khatm karta hai; claim atomic hai aur
        # drain claim-safe hai — double-process nahi hoga. Gate ka
        # AI-ON self-heal (jobs.py) naye jobs ko waise bhi sambhalta
        # hai; ye purane skipped jobs ko turant uthata hai.
        from app.worker.jobs import kick_jobs, requeue_skipped_jobs

        requeued = await requeue_skipped_jobs(db, business_id=biz_id, reason="ai_disabled")
        kick_jobs(requeued)
        print(f"dashboard AI ON biz={biz_id}: requeued jobs={requeued}", flush=True)
    return _business_view(biz)


class BusinessTypeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["salon", "kirana", "clinic", "coaching"]


@router.post("/onboarding/business-type")
async def set_business_type(
    payload: BusinessTypeRequest,
    admin: AdminUser = Depends(get_current_owner),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Type chuno/badlo — labels template se badalte hain (TRD §10.1).

    NOTE (Step 4): nayi type par draft price table Confirm wala poora
    raasta Step 4 me hoga; tab tak purani live price table chalti rahegi.
    """
    biz = await db.get(Business, admin.business_id)
    if biz is None:
        raise HTTPException(status_code=404, detail="Business not found")
    biz.type = payload.type
    if biz.onboarding_status == "pending":
        biz.onboarding_status = "type_chosen"
    await db.commit()
    await db.refresh(biz)
    return _business_view(biz)


class StaffCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    working_hours: dict[str, Any] | None = Field(
        default=None, max_length=20)


@router.post("/staff", status_code=status.HTTP_201_CREATED)
async def create_staff(
    payload: StaffCreate,
    admin: AdminUser = Depends(get_current_owner),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    # P2 (21 Dec): naam trim (beech ke zyada space bhi ek) +
    # case-insensitive duplicate check. DB par unique index bhi
    # hai (uq_staff_business_name_active) — do saath POST aaye to
    # IntegrityError yahin pakda jata hai, 500 nahi banta.
    name_clean = " ".join(payload.name.split())
    if not name_clean:
        raise HTTPException(status_code=422, detail="Staff ka naam likho")
    business_id = admin.business_id
    existing = (
        await db.execute(
            select(Staff).where(
                Staff.business_id == business_id,
                Staff.active.is_(True),
                func.lower(Staff.name) == name_clean.lower(),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=409, detail=f"{name_clean} pehle se hai"
        )
    biz = await db.get(Business, business_id)
    hours = payload.working_hours or (biz.opening_hours if biz else {})
    staff = Staff(business_id=business_id, name=name_clean, working_hours=hours, active=True)
    db.add(staff)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=409, detail=f"{name_clean} pehle se hai"
        )
    await db.refresh(staff)
    return {"id": staff.id, "name": staff.name, "working_hours": staff.working_hours, "active": staff.active}
