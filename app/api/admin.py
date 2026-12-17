"""Admin APIs: services CRUD, appointments list/patch, daily report (api.md §5.3, §5.4, §5.9)."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.connection import get_db
from app.db.models import AdminUser, Appointment, Business, Customer, Service, Staff
from app.security.jwt_auth import verify_token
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
    sub = verify_token(creds.credentials, get_settings().jwt_secret)
    if sub is None or not sub.isdigit():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token"
        )
    admin = await db.get(AdminUser, int(sub))
    if admin is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Admin account not found"
        )
    return admin


class ServiceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    duration_min: int | None = Field(default=None, gt=0)
    unit_label: str | None = Field(default=None, min_length=1, max_length=40)
    price_inr: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    offer_price_inr: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)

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
    duration_min: int | None = Field(default=None, gt=0)
    unit_label: str | None = Field(default=None, min_length=1, max_length=40)
    price_inr: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    offer_price_inr: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    active: bool | None = None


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


@router.post("/services", status_code=status.HTTP_201_CREATED)
async def create_service(
    payload: ServiceCreate,
    admin: AdminUser = Depends(get_current_admin),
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

    svc = Service(
        business_id=admin.business_id,
        name=payload.name,
        duration_min=payload.duration_min,
        unit_label=payload.unit_label,
        price_inr=payload.price_inr,
        offer_price_inr=payload.offer_price_inr,
        status="live",
        active=True,
    )
    db.add(svc)
    await db.commit()
    await db.refresh(svc)
    return _serialize_service(svc, include_created_at=True)


@router.patch("/services/{service_id}")
async def update_service(
    service_id: int,
    payload: ServicePatch,
    admin: AdminUser = Depends(get_current_admin),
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
    new_price = updates.get("price_inr", svc.price_inr)
    new_offer = updates.get("offer_price_inr", svc.offer_price_inr)
    if new_offer is not None and new_offer >= new_price:
        raise HTTPException(status_code=422, detail="offer_price_inr must be less than price_inr")

    for field_name, val in updates.items():
        setattr(svc, field_name, val)

    await db.commit()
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
    return {"appointments": items, "total": total, "limit": limit, "offset": offset}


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

    if appt.status != "confirmed":
        raise HTTPException(
            status_code=422,
            detail={
                "error": {
                    "code": "INVALID_TRANSITION",
                    "message": f"Cannot update appointment in '{appt.status}' status",
                }
            },
        )

    if payload.starts_at is not None:
        svc = await db.get(Service, appt.service_id)
        duration = timedelta(minutes=svc.duration_min) if svc and svc.duration_min else (appt.ends_at - appt.starts_at)
        appt.starts_at = payload.starts_at
        appt.ends_at = payload.starts_at + duration

    if payload.status is not None:
        appt.status = payload.status

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if "excl_no_double_booking" in str(exc.orig).lower():
            raise HTTPException(status_code=409, detail="Requested slot is already booked") from exc
        raise
    await db.refresh(appt)
    return {
        "id": appt.id,
        "status": appt.status,
        "starts_at": appt.starts_at.isoformat(),
        "ends_at": appt.ends_at.isoformat(),
    }


@router.get("/reports/daily")
async def daily_report(
    report_date: date = Query(alias="date"),
    admin: AdminUser = Depends(get_current_admin),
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
