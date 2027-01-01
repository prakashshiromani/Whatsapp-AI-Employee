"""SQLAlchemy 2.x ORM models matching docs/database.md §4 (source of truth)."""
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Engine,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    Text,
    UniqueConstraint,
    column,
    event,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class PasswordResetToken(Base):
    """Audit3-D: password reset token — sirf hash, 30 min, ek baar.

    Migration audit3d_20261230 yahi table banati hai; raw token
    DB/log me kabhi nahi rehta.
    """

    __tablename__ = "password_reset_tokens"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    admin_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        Index("idx_password_reset_admin", "admin_user_id"),
    )


class MobileIdempotencyKey(Base):
    """Audit3-D offline queue: mobile write dobara bhejne par wahi
    jawab, kaam do baar nahi.

    scope_hash = sha256(authorization + key + method + path) —
    asal token/key DB me nahi rehta. Jawab body waisa hi replay
    hota hai. Purani rows safai alag kaam hai (7 din se purani
    key dobara aaye to naya kaam mana jayega — queue cap 100 aur
    flush roz hota hai, isliye ye seema chalegi; FINAL-CHANGES
    me likhi hai).
    """

    __tablename__ = "mobile_idempotency_keys"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    scope_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        Index("idx_mobile_idempotency_created", "created_at"),
    )


class Business(Base):
    __tablename__ = "businesses"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False, server_default="salon")
    timezone: Mapped[str] = mapped_column(Text, nullable=False, server_default="Asia/Kolkata")
    wa_phone_number_id: Mapped[str | None] = mapped_column(Text, unique=True)
    # Audit-fix (28 Dec): naya Number ID claim bina ownership proof
    # ke live nahi hota. Claim yahan pending rehta hai; approval/
    # proof ke baad hi wa_phone_number_id me jayega (faisla baki:
    # approval ka raasta). Maujooda connected business untouched.
    wa_pending_phone_number_id: Mapped[str | None] = mapped_column(Text)
    wa_claim_status: Mapped[str | None] = mapped_column(Text)
    # Audit-2: ownership proof code (hash) + expiry. Owner code
    # business number par WhatsApp se bhejta hai, tabhi approve.
    wa_claim_code_hash: Mapped[str | None] = mapped_column(Text)
    wa_claim_code_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    # Q59: business logo DB me rehta hai (Render disk redeploy par saaf
    # ho jata hai); 1 MB cap route par hai.
    logo_data: Mapped[bytes | None] = mapped_column(LargeBinary)
    logo_mime: Mapped[str | None] = mapped_column(Text)
    owner_wa_id: Mapped[str] = mapped_column(Text, nullable=False)
    opening_hours: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    onboarding_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("type IN ('salon','kirana','clinic','coaching')", name="ck_businesses_type"),
        CheckConstraint(
            "onboarding_status IN ('pending','type_chosen','price_list_uploaded','draft_confirmed','completed')",
            name="ck_businesses_onboarding_status",
        ),
        CheckConstraint(
            "wa_claim_status IS NULL OR wa_claim_status IN ('pending_approval','approved','rejected')",
            name="ck_businesses_wa_claim_status",
        ),
        # Audit-2: ek Number ID ka pending claim ek hi business
        # ke paas — parallel claim race DB par rukega, webhook
        # proof lookup par duplicate bhi nahi milega.
        Index(
            "uq_businesses_wa_pending_phone_number_id",
            "wa_pending_phone_number_id",
            unique=True,
            postgresql_where=text(
                "wa_pending_phone_number_id IS NOT NULL"),
        ),
    )


class AdminUser(Base):
    __tablename__ = "admin_users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    username: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    # Audit-2 part3: password badle to version badhe, purana
    # web/mobile JWT har request par mismatch se marega.
    token_version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0"))
    role: Mapped[str] = mapped_column(Text, nullable=False, server_default="owner")
    # P14 (21 Dec): dashboard screen ki bhasha — har admin ki apni
    # pasand. Bot ke jawab ki bhasha (P4) isse alag hai; wo customer
    # ki bhasha mirror karti hai, ye sirf dashboard UI ki hai.
    ui_language: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="hinglish"
    )
    # Audit3-D: recovery email (self-reset ke liye). NULL matlab
    # email set nahi — reset link nahi jayega, jhootha vaada nahi.
    email: Mapped[str | None] = mapped_column(Text)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # Audit-fix: username case-insensitive unique DB par bhi —
        # "Owner2"/"owner2" dono ban hi nahi sakte (login 500 band).
        Index(
            "uq_admin_users_username_lower",
            func.lower(column("username")),
            unique=True,
        ),
        Index(
            "uq_admin_users_email_lower",
            func.lower(column("email")),
            unique=True,
            postgresql_where=text("email IS NOT NULL"),
        ),
        CheckConstraint("role IN ('owner','staff')", name="ck_admin_users_role"),
        CheckConstraint(
            "ui_language IN ('hinglish','english','hindi')",
            name="ck_admin_users_ui_language",
        ),
    )


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    wa_id: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str | None] = mapped_column(Text)
    preferences: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    opted_out: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("business_id", "wa_id", name="uq_customers_business_wa"),)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="bot")
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    last_inbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("status IN ('bot','human','closed')", name="ck_conversations_status"),
        Index("idx_conversations_customer", "customer_id"),
        Index(
            "idx_conversations_status",
            "status",
            postgresql_where=text("status != 'closed'"),
        ),
        # Audit-2 (30 Dec): ek customer ki ek hi khuli asal
        # conversation — parallel webhook par duplicate band.
        Index(
            "uq_conversations_open_customer",
            "customer_id",
            unique=True,
            postgresql_where=text(
                "is_test = false AND status <> 'closed'"),
        ),
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    wa_message_id: Mapped[str | None] = mapped_column(Text, unique=True)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    media_id: Mapped[str | None] = mapped_column(Text)
    # M6 Step 1: tapped interactive button/list id on inbound rows
    # (slot rows carry slot_YYYYMMDD_HHMM_staffId). body keeps the title.
    reply_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("direction IN ('in','out')", name="ck_messages_direction"),
        CheckConstraint(
            "status IN ('sent','delivered','read','failed','superseded','resent')",
            name="ck_messages_status",
        ),
        Index("idx_messages_conversation", "conversation_id", text("created_at DESC")),
    )


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','processing','done','failed','skipped')", name="ck_jobs_status"
        ),
        CheckConstraint("attempts >= 0", name="ck_jobs_attempts"),
        Index("idx_jobs_pending", "available_at", postgresql_where=text("status = 'pending'")),
        Index("idx_jobs_stuck", "locked_at", postgresql_where=text("status = 'processing'")),
    )


class DeliveryQueue(Base):
    """M6 Step 6: bahar jane wale kaam ki durable queue.

    Chaar prakar: booking_reminder (customer ko WhatsApp),
    template_message (24h window band hone par gira hua reply —
    pehle jobs.py window_violation log karke message gira deta
    tha, ab asal queue me intezaar karta hai), n8n_webhook
    (nayi booking par owner alert, retry ke saath),
    owner_whatsapp (subah report + lead alert owner ko WhatsApp).

    dedupe_key unique hai — ek booking = ek reminder, ek lead =
    ek alert, ek din = ek report; sweep dobara chale to duplicate
    nahi banta. Payload me customer phone masked hai, sirf Sheets
    sync route ke sheet_row me poora number jata hai (owner ka
    faisla 25 Dec 2026, spec-step6-part2.md §8).
    Dashboard reminder ki haalat yahin se padhta hai (DB read).
    """

    __tablename__ = "delivery_queue"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="pending"
    )
    appointment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("appointments.id", ondelete="CASCADE")
    )
    customer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("customers.id", ondelete="SET NULL")
    )
    conversation_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="SET NULL")
    )
    body: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    wa_message_id: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "kind IN ('booking_reminder','template_message','n8n_webhook',"
            "'owner_whatsapp')",
            name="ck_delivery_queue_kind",
        ),
        CheckConstraint(
            "status IN ('pending','processing','awaiting_template',"
            "'sent','failed','skipped')",
            name="ck_delivery_queue_status",
        ),
        CheckConstraint("attempts >= 0", name="ck_delivery_queue_attempts"),
        Index(
            "idx_delivery_queue_due",
            "available_at",
            postgresql_where=text(
                "status IN ('pending','awaiting_template')"
            ),
        ),
        Index("idx_delivery_queue_appointment", "appointment_id", "kind"),
        Index(
            "idx_delivery_queue_business",
            "business_id",
            text("created_at DESC"),
        ),
    )


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default="policy")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending_index")
    superseded_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("documents.id", ondelete="SET NULL")
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    embedding_model: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("kind IN ('price_list','policy','faq','menu')", name="ck_documents_kind"),
        CheckConstraint("size_bytes > 0", name="ck_documents_size_bytes"),
        CheckConstraint(
            "status IN ('pending_index','indexed','deleted','failed','superseded')",
            name="ck_documents_status",
        ),
        UniqueConstraint("business_id", "sha256", name="uq_documents_business_sha256"),
        Index("idx_documents_business", "business_id", "status"),
        # Audit3-D: stuck-doc sweep (status + umar).
        Index("idx_documents_status_created", "status", "created_at"),
    )


class Service(Base):
    __tablename__ = "services"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    duration_min: Mapped[int | None] = mapped_column(Integer)
    unit_label: Mapped[str | None] = mapped_column(Text)
    price_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    offer_price_inr: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="live")
    source_document_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("documents.id", ondelete="SET NULL", name="fk_services_source_document"),
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # Audit2-19 + audit3-C: ek business, ek live service
        # naam. "Hair-Spa"/"Hair Spa", "Massage."/"Massage" aur
        # zero-width character wala naam bhi ek hi hai — app
        # guard (audit2_core.norm_service_name) pehla sach hai,
        # ye index race par backstop hai. Expression migration
        # audit3c_20261230 jaisa hi hai, drift na ho. Hindi
        # akshar expression me bache rehte hain (sirf aam
        # punctuation space banta hai).
        Index(
            "uq_services_business_name_live",
            "business_id",
            text(
                r"trim(regexp_replace(regexp_replace("
                r"regexp_replace(lower(name), "
                r"E'[\u200b\u200c\u200d\u2060\ufeff\u00ad]', '', 'g'), "
                r"E'[-_/\\\\.,;:!?()\\[\\]{}''\"`~@#$%^&*+=|<>\u2013\u2014\u2018\u2019\u201c\u201d\u2022\u00b7\u00a0]+', "
                r"' ', 'g'), '\s+', ' ', 'g'))"
            ),
            unique=True,
            postgresql_where=text("status = 'live'"),
        ),
        CheckConstraint(
            "duration_min IS NULL OR (duration_min > 0 AND duration_min <= 1440)",
            name="ck_services_duration",
        ),
        CheckConstraint(
            "price_inr >= 0 AND price_inr <= 10000000",
            name="ck_services_price",
        ),
        CheckConstraint(
            "offer_price_inr IS NULL OR (offer_price_inr >= 0 AND offer_price_inr < price_inr)",
            name="ck_services_offer_price",
        ),
        CheckConstraint("status IN ('draft','live','superseded')", name="ck_services_status"),
        Index("idx_services_business", "business_id", "status", "active"),
    )


class Staff(Base):
    __tablename__ = "staff"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    working_hours: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # P2 (21 Dec): ek business me ek hi active staff ek naam ka —
        # "Mohan"/"mohan" duplicate DB par hi rukta hai. Naam server
        # par strip hokar jata hai, isliye lower(name) kaafi hai.
        # Band (active=false) staff par index nahi lagta: purana
        # Mohan band karke naya Mohan jud sakta hai. Migration
        # g7a8b9c0d1e2 yahi index banati hai.
        Index(
            "uq_staff_business_name_active",
            "business_id",
            func.lower(column("name")),
            unique=True,
            postgresql_where=text("active = true"),
        ),
    )


class StaffService(Base):
    """P7 (21 Dec): kaun sa staff kaun si service karta hai.

    Mapping khaali ho to engine purane behaviour par hai (saare
    active staff eligible — Lane A slots/booking filter yahi
    padhta hai). Dashboard chips sirf mapping wale staff dikhate
    hain; khaali mapping par chips khaali rehte hain.
    """

    __tablename__ = "staff_services"

    staff_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("staff.id", ondelete="CASCADE"), primary_key=True
    )
    service_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("services.id", ondelete="CASCADE"), primary_key=True
    )

    __table_args__ = (Index("idx_staff_services_service", "service_id"),)


class Notification(Base):
    """P10 (21 Dec): notification center ki row — har owner admin
    ke liye alag row (seen/read har admin ka apna).

    seen_at = bell badge saaf (list khuli); read_at = item padha.
    Producers neeche event listeners + notify_owners helper me
    hain; dashboard routes app/api/dashboard.py me.
    """

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    admin_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("admin_users.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    link: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # Type ke naam Lane C ke icon contract wale hain:
        # approval/handoff/lead/booking/job/delivery.
        CheckConstraint(
            "type IN ('approval','handoff','lead','booking','job','delivery')",
            name="ck_notifications_type",
        ),
        Index(
            "idx_notifications_admin_unseen",
            "admin_user_id",
            postgresql_where=text("seen_at IS NULL"),
        ),
        Index(
            "idx_notifications_admin_created",
            "admin_user_id",
            text("created_at DESC"),
        ),
    )


class Appointment(Base):
    __tablename__ = "appointments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    customer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    service_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("services.id"), nullable=False
    )
    staff_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("staff.id"), nullable=False
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="confirmed")
    # Q49: booking ke samay asal charged price ka snapshot —
    # service price baad me badle ya discount lage, dashboard/
    # report yahi sach dikhayenge. Purani rows migration se
    # backfill hongi; NULL matlab snapshot nahi (live price).
    price_inr: Mapped[int | None] = mapped_column(BigInteger)
    discount_inr: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default="0"
    )
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="ck_appointments_ends_after_starts"),
        CheckConstraint(
            "status IN ('confirmed','cancelled','completed','no_show')",
            name="ck_appointments_status",
        ),
        CheckConstraint(
            "price_inr IS NULL OR price_inr >= 0",
            name="ck_appointments_price_nonneg",
        ),
        CheckConstraint(
            "discount_inr >= 0",
            name="ck_appointments_discount_nonneg",
        ),
        ExcludeConstraint(
            (column("staff_id"), "="),
            (func.tstzrange(column("starts_at"), column("ends_at")), "&&"),
            where="status = 'confirmed'",
            using="gist",
            name="excl_no_double_booking",
        ),
        # Engine pack #1: ek customer ke do confirmed appointments
        # ek hi business me overlap nahi kar sakte (half-open range:
        # ek ke ends_at par dusra shuru ho sakta hai). Migration
        # f6a7b8c9d0e1 yahi constraint DB me jodti hai.
        ExcludeConstraint(
            (column("customer_id"), "="),
            (func.tstzrange(column("starts_at"), column("ends_at")), "&&"),
            where="status = 'confirmed'",
            using="gist",
            name="excl_no_customer_overlap",
        ),
        Index("idx_appointments_customer", "customer_id", text("starts_at DESC")),
        Index(
            "idx_appointments_staff_time",
            "staff_id",
            "starts_at",
            postgresql_where=text("status = 'confirmed'"),
        ),
        Index("idx_appointments_business_day", "business_id", "starts_at"),
        # Audit3-D: report/list (business + status + samay).
        Index(
            "idx_appointments_business_status_starts",
            "business_id", "status", "starts_at"),
    )


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    customer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    total_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="draft")
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("total_inr >= 0", name="ck_orders_total"),
        CheckConstraint(
            "status IN ('draft','confirmed','cancelled','completed')", name="ck_orders_status"
        ),
    )


class OrderItem(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    service_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("services.id"), nullable=False
    )
    qty: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_order_items_qty"),
        CheckConstraint("unit_price_inr >= 0", name="ck_order_items_unit_price"),
    )


class Lead(Base):
    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    customer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("customers.id", ondelete="CASCADE"), nullable=False
    )
    interest: Mapped[str | None] = mapped_column(Text)
    score: Mapped[str | None] = mapped_column(Text)
    stage: Mapped[str] = mapped_column(Text, nullable=False, server_default="new")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("score IN ('hot','warm','cold')", name="ck_leads_score"),
        CheckConstraint(
            "stage IN ('new','contacted','converted','lost')", name="ck_leads_stage"
        ),
        Index("idx_leads_stage", "stage", "score"),
    )


class Handoff(Base):
    __tablename__ = "handoffs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="open")
    resolution_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "reason IN ('rag_miss','grounding_fail','complaint','unclear','provider_fail','rate_limit','customer_request','unknown_price','ai_disabled')",
            name="ck_handoffs_reason",
        ),
        CheckConstraint("status IN ('open','resolved')", name="ck_handoffs_status"),
        Index("idx_handoffs_open", "created_at", postgresql_where=text("status = 'open'")),
    )


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    action: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','approved','rejected','expired')", name="ck_approvals_status"
        ),
        # Audit3-D: pending list par pehle koi index hi nahi tha.
        Index(
            "idx_approvals_status_created",
            "status", text("created_at DESC")),
    )


class UsageLog(Base):
    __tablename__ = "usage_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    conversation_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    audio_seconds: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    est_cost_inr: Mapped[Decimal] = mapped_column(
        Numeric(10, 4), nullable=False, server_default=text("0")
    )
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "operation IN ('llm','stt','tts','embedding','whatsapp')", name="ck_usage_log_operation"
        ),
        CheckConstraint("input_tokens >= 0", name="ck_usage_log_input_tokens"),
        CheckConstraint("output_tokens >= 0", name="ck_usage_log_output_tokens"),
        CheckConstraint("audio_seconds >= 0", name="ck_usage_log_audio_seconds"),
        CheckConstraint("est_cost_inr >= 0", name="ck_usage_log_est_cost"),
        CheckConstraint("latency_ms >= 0", name="ck_usage_log_latency"),
        Index("idx_usage_business_day", "business_id", text("created_at DESC")),
    )


class SecurityEvent(Base):
    __tablename__ = "security_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="SET NULL")
    )
    customer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("customers.id", ondelete="SET NULL")
    )
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False, server_default="medium")
    payload_hash: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            # j0k1l2m3n4o5 migration ne mcp_* DB me jode the, model
            # peeche reh gaya tha — Step 6 me dono ek saath sach:
            # mcp_* + reminder_sent/n8n_alert (migration k1l2m3n4o5p6).
            "event_type IN ('auth_failure','rate_limit','injection_attempt','grounding_fail','window_violation','idempotency_collision','provider_fail','price_draft_confirmed','business_type_changed','approval_decided','owner_alert','mcp_auth_failure','mcp_tool_call','mcp_write','reminder_sent','n8n_alert')",
            name="ck_security_events_type",
        ),
        CheckConstraint("severity IN ('low','medium','high')", name="ck_security_events_severity"),
        Index("idx_security_events_type", "event_type", text("created_at DESC")),
        Index("idx_security_events_customer", "customer_id", text("created_at DESC")),
    )


class ToolCall(Base):
    __tablename__ = "tool_calls"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(Text, nullable=False)
    step_no: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_name: Mapped[str] = mapped_column(Text, nullable=False)
    input: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    output_summary: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error_class: Mapped[str | None] = mapped_column(Text)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    expected_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    actual_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    verified: Mapped[bool | None] = mapped_column(Boolean)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("step_no >= 1", name="ck_tool_calls_step_no"),
        CheckConstraint("status IN ('ok','error','blocked')", name="ck_tool_calls_status"),
        CheckConstraint(
            "error_class IN ('timeout','provider_5xx','validation','slot_taken','grounding_block','rate_limited','unknown')",
            name="ck_tool_calls_error_class",
        ),
        CheckConstraint("retry_count >= 0", name="ck_tool_calls_retry_count"),
        CheckConstraint("latency_ms >= 0", name="ck_tool_calls_latency"),
        CheckConstraint(
            "status = 'ok' OR error_class IS NOT NULL",
            name="ck_tool_calls_error_class_required",
        ),
        Index("idx_tool_calls_conversation", "conversation_id", "created_at"),
        Index("uq_tool_calls_run_step", "run_id", "step_no", unique=True),
        Index(
            "idx_tool_calls_error_class",
            "error_class",
            text("created_at DESC"),
            postgresql_where=text("error_class IS NOT NULL"),
        ),
    )


class RateLimitCounter(Base):
    __tablename__ = "rate_limit_counters"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (CheckConstraint("count >= 0", name="ck_rate_limit_count"),)


class EvalCase(Base):
    __tablename__ = "eval_cases"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(Text, nullable=False)
    input: Mapped[str] = mapped_column(Text, nullable=False)
    expected_behavior: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Audit-fix: eval result business-scoped — doosre business ko
    # pehle ka eval nahi dikhega. Purani rows NULL (platform run).
    business_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE")
    )
    run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    model: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_version: Mapped[str] = mapped_column(Text, nullable=False)
    passed: Mapped[int] = mapped_column(Integer, nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    report: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    __table_args__ = (
        CheckConstraint("passed >= 0", name="ck_eval_runs_passed"),
        CheckConstraint("total > 0", name="ck_eval_runs_total"),
    )


# ------------------------------------------------- P10 notification producers
# Notification banna engine ke kaam ke saath bandha hai, isliye
# producers yahin (models) hain: Approval/Handoff/Lead/Appointment/
# Order/failed-Message bante hi har owner admin ke liye row ban
# jati hai — chahe row kisi bhi raaste se bani ho (nodes, booking,
# approval service). Test-chat (is_test / test_admin_ wa_id) par
# notification NAHI banta (F-5). Notification kabhi asal kaam
# nahi rokega: insert savepoint me hai, fail ho to sirf log.
#
# Job 'failed' raw SQL UPDATE se hota hai (worker/jobs.py), ORM
# event wahan nahi chalta — uske liye notify_job_failed helper hai
# (Lane A jobs.py se bulayega). Send fail par failed Message row
# banti hai, us par listener khud notification banata hai; helper
# sirf un job-fail ke liye hai jahan failed Message row nahi bani
# (jaise processing crash), warna do notification banenge.

NOTIFICATION_LINKS = {
    "approval": "/dashboard/approvals",
    "handoff": "/dashboard/handoffs",
    "lead": "/dashboard/leads",
    "booking": "/dashboard/bookings",
    "job": "/dashboard/chat",
    "delivery": "/dashboard/chat",
}


# M7 Step 5: notification bante hi push — lekin commit ke BAAD.
# Producer pending list connection.info me rakhta hai; transaction
# commit ho to thread me Expo push jata hai, rollback ho to list
# saaf. Push fail ho to sirf log, asal kaam kabhi nahi rukta.
_PENDING_PUSH_KEY = "pending_push_notifications"


def _queue_push(connection: Any, business_id: int, ntype: str,
                title: str, body: str, link: str) -> None:
    try:
        pending = connection.info.setdefault(_PENDING_PUSH_KEY, [])
        pending.append({
            "business_id": int(business_id),
            "type": ntype,
            "title": title,
            "body": body or "",
            "link": link,
        })
    except Exception:
        pass  # push best-effort hai


def _dispatch_push_async(engine: Any, pending: list) -> None:
    """Thread me push bhejo; tests isey monkeypatch karte hain."""
    import threading

    def _run() -> None:
        from app.services.push_notifications import (
            dispatch_push_notifications,
        )
        dispatch_push_notifications(engine, pending)

    threading.Thread(target=_run, daemon=True).start()


@event.listens_for(Engine, "commit")
def _push_after_commit(connection: Any) -> None:
    pending = connection.info.pop(_PENDING_PUSH_KEY, None)
    if pending:
        _dispatch_push_async(connection.engine, pending)


@event.listens_for(Engine, "rollback")
def _push_after_rollback(connection: Any) -> None:
    connection.info.pop(_PENDING_PUSH_KEY, None)


async def notify_owners(
    db: Any,
    *,
    business_id: int,
    type: str,
    title: str,
    body: str = "",
    link: str | None = None,
) -> int:
    """Har owner admin ke liye ek notifications row banao.

    Flush karta hai, commit caller ka hai (record_owner_alert wala
    pattern — caller apne kaam ke saath commit karega). Kitni rows
    bani, wo number wapas.
    """
    owner_ids = (
        await db.execute(
            select(AdminUser.id).where(
                AdminUser.business_id == business_id,
                AdminUser.role == "owner",
            )
        )
    ).scalars().all()
    for owner_id in owner_ids:
        db.add(
            Notification(
                business_id=business_id,
                admin_user_id=int(owner_id),
                type=type,
                title=title,
                body=body or "",
                link=link or NOTIFICATION_LINKS.get(type, "/dashboard"),
            )
        )
    await db.flush()
    if owner_ids:
        conn = await db.connection()
        _queue_push(
            conn.sync_connection, business_id, type, title, body or "",
            link or NOTIFICATION_LINKS.get(type, "/dashboard"),
        )
    return len(owner_ids)


async def notify_job_failed(
    db: Any,
    *,
    business_id: int,
    detail: str = "",
) -> int:
    """Lane A (worker/jobs.py) ke liye: job fail ka notification.

    Sirf tab bulao jab job failed hua par koi failed Message row
    nahi bani — send fail par failed Message row ka listener khud
    notification bana deta hai, dobara bulane par do banenge.
    Commit caller ka hai.
    """
    return await notify_owners(
        db,
        business_id=business_id,
        type="job",
        title="Ek message bhejna fail ho gaya",
        body=detail or "WhatsApp par jawab nahi gaya — chat me dekho",
        link=NOTIFICATION_LINKS["job"],
    )


def _title_case_name(name: str | None) -> str:
    """Q68: notification text me customer naam ka wahi roop jo
    dashboard par dikhta hai ("prakash" -> "Prakash"). Sirf display
    text hai — customers.name nahi badalta. Number waisa hi rehta hai."""
    text = (name or "").strip()
    if not text or text[0].isdigit():
        return text
    return " ".join(w[:1].upper() + w[1:] for w in text.split())


def _notify_insert(
    connection: Any,
    business_id: int,
    ntype: str,
    title: str,
    body: str,
    link: str,
) -> None:
    """Sync listener ke andar: har owner ke liye ek row (INSERT..SELECT).

    Savepoint me hai — notification fail ho to asal insert
    (booking/approval/lead) nahi rukega, sirf log jayega.
    """
    try:
        # Duplicate rok (Shivam 2027-01-01): wahi notification
        # 5 minute ke andar dobara bane to skip — Done/Nahi-aaya
        # sweep har appointment par chalta tha, bell me do-do
        # ek jaise dikhte the.
        _dup = connection.execute(
            text(
                "SELECT 1 FROM notifications "
                "WHERE business_id = :bid AND type = :ntype "
                "AND title = :title AND body = :body "
                "AND created_at > now() - interval '5 minutes' "
                "LIMIT 1"
            ),
            {
                "bid": int(business_id), "ntype": ntype,
                "title": title, "body": body or "",
            },
        ).first()
        if _dup is not None:
            return
        with connection.begin_nested():
            connection.execute(
                text(
                    "INSERT INTO notifications "
                    "(business_id, admin_user_id, type, title, body, link) "
                    "SELECT :bid, id, :ntype, :title, :body, :link "
                    "FROM admin_users "
                    "WHERE business_id = :bid AND role = 'owner'"
                ),
                {
                    "bid": int(business_id),
                    "ntype": ntype,
                    "title": title,
                    "body": body or "",
                    "link": link,
                },
            )
    except Exception as exc:  # notification best-effort hai
        print(
            f"notification insert fail business_id={business_id} "
            f"type={ntype} error_class={type(exc).__name__}",
            flush=True,
        )
        return
    _queue_push(connection, business_id, ntype, title, body, link)


def _conv_customer(connection: Any, conversation_id: int) -> Any:
    """Conversation se (business_id, customer_name, is_test) — test
    chat par notification nahi banta (F-5)."""
    return connection.execute(
        text(
            "SELECT cu.business_id, cu.name, conv.is_test "
            "FROM conversations conv "
            "JOIN customers cu ON cu.id = conv.customer_id "
            "WHERE conv.id = :cid"
        ),
        {"cid": int(conversation_id)},
    ).first()


@event.listens_for(Approval, "after_insert")
def _notify_on_approval(mapper: Any, connection: Any, target: Approval) -> None:
    row = _conv_customer(connection, target.conversation_id)
    if row is None or row[2]:
        return
    action = target.action or {}
    name = _title_case_name(row[1]) or "Customer"
    if action.get("type") == "discount":
        title = f"{name} ke liye discount approval chahiye"
        body = str(action.get("detail") or "")
    else:
        title = "Naya approval aaya hai"
        body = f"{name} ke liye faisla chahiye"
    _notify_insert(
        connection, int(row[0]), "approval", title, body, NOTIFICATION_LINKS["approval"]
    )


@event.listens_for(Handoff, "after_insert")
def _notify_on_handoff(mapper: Any, connection: Any, target: Handoff) -> None:
    row = _conv_customer(connection, target.conversation_id)
    if row is None or row[2]:
        return
    name = _title_case_name(row[1]) or "Customer"
    _notify_insert(
        connection,
        int(row[0]),
        "handoff",
        "Handoff aaya hai — customer ko madad chahiye",
        str(target.summary or f"{name} ka case khula hai"),
        NOTIFICATION_LINKS["handoff"],
    )


@event.listens_for(Lead, "after_insert")
def _notify_on_lead(mapper: Any, connection: Any, target: Lead) -> None:
    row = connection.execute(
        text("SELECT business_id, name, wa_id FROM customers WHERE id = :cid"),
        {"cid": int(target.customer_id)},
    ).first()
    if row is None or str(row[2] or "").startswith("test_admin_"):
        return
    name = _title_case_name(row[1]) or "Customer"
    _notify_insert(
        connection,
        int(row[0]),
        "lead",
        "Naya lead aaya hai",
        str(target.interest or f"{name} ne dilchaspi dikhayi"),
        NOTIFICATION_LINKS["lead"],
    )


@event.listens_for(Appointment, "after_insert")
def _notify_on_booking(mapper: Any, connection: Any, target: Appointment) -> None:
    row = connection.execute(
        text(
            "SELECT cu.wa_id, cu.name, s.name, st.name, b.timezone "
            "FROM customers cu, services s, staff st, businesses b "
            "WHERE cu.id = :cid AND s.id = :sid AND st.id = :stid "
            "AND b.id = :bid"
        ),
        {
            "cid": int(target.customer_id),
            "sid": int(target.service_id),
            "stid": int(target.staff_id),
            "bid": int(target.business_id),
        },
    ).first()
    if row is None or str(row[0] or "").startswith("test_admin_"):
        return
    # Combined booking ek notification (Shivam 2027-01-01):
    # Keratin + Hair Spa ek hi booking hai par do appointment
    # bante hain (ID 17, 18) — dusra pehle ke ends_at se shuru
    # hota hai. Chain wala dusra notification skip, pehla hi
    # owner ko khabar dega.
    try:
        _chain = connection.execute(
            text(
                "SELECT 1 FROM appointments "
                "WHERE business_id = :bid AND customer_id = :cid "
                "AND id <> :aid AND status = 'confirmed' "
                "AND ends_at = :starts "
                "AND created_at > now() - interval '5 minutes' "
                "LIMIT 1"
            ),
            {
                "bid": int(target.business_id),
                "cid": int(target.customer_id),
                "aid": int(target.id),
                "starts": target.starts_at,
            },
        ).first()
        if _chain is not None:
            return
    except Exception:
        pass
    # Q60-1: body me date/time aur link seedha usi date par —
    # bell se click karke owner kal ki booking bhi turant dekhe.
    _when = ""
    _date_q = ""
    try:
        from zoneinfo import ZoneInfo as _ZI

        _local = target.starts_at.astimezone(_ZI(str(row[4] or "Asia/Kolkata")))
        _when = _local.strftime("%d %b, %I:%M %p").replace(" 0", " ", 1)
        _date_q = _local.date().isoformat()
    except Exception:
        _when = ""
    body = " · ".join(
        str(x) for x in (_when, _title_case_name(row[1]) or "Customer", row[2], row[3]) if x
    )
    _link = NOTIFICATION_LINKS["booking"]
    if _date_q:
        _link = f"{_link}?date_q={_date_q}&hl={int(target.id)}"
    _notify_insert(
        connection,
        int(target.business_id),
        "booking",
        "Nayi booking ho gayi",
        body,
        _link,
    )


@event.listens_for(Order, "after_insert")
def _notify_on_order(mapper: Any, connection: Any, target: Order) -> None:
    # Kirana ka order salon ki booking jaisa hai — confirm order par
    # wahi 'booking' prakar ka alert (type list band hai, P10).
    if target.status != "confirmed":
        return
    row = connection.execute(
        text("SELECT wa_id, name FROM customers WHERE id = :cid"),
        {"cid": int(target.customer_id)},
    ).first()
    if row is None or str(row[0] or "").startswith("test_admin_"):
        return
    _notify_insert(
        connection,
        int(target.business_id),
        "booking",
        "Naya order confirm ho gaya",
        f"{_title_case_name(row[1]) or 'Customer'} ka order",
        "/dashboard",
    )


@event.listens_for(Message, "after_insert")
def _notify_on_delivery_fail(mapper: Any, connection: Any, target: Message) -> None:
    # Delivery fail: failed outbound Message row (WS-E) bante hi
    # owner ko pata chale ki jawab gaya nahi.
    if target.direction != "out" or target.status != "failed":
        return
    row = _conv_customer(connection, target.conversation_id)
    if row is None or row[2]:
        return
    _notify_insert(
        connection,
        int(row[0]),
        "delivery",
        "Ek message bhejna fail ho gaya",
        "WhatsApp par jawab nahi gaya — chat me dekho",
        NOTIFICATION_LINKS["delivery"],
    )


class MobileSession(Base):
    """M7 Step 0: ek row = ek mobile login = ek device session.

    Refresh token DB me sirf sha256 hash me rehta hai, asal token
    kabhi nahi. prev hash + grace window rotation/reuse detection
    ke liye hai (spec hissa 2). Step 5 me push token isi session
    se judega, isliye device_name pehle se hai.
    """

    __tablename__ = "mobile_sessions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    admin_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False,
    )
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    refresh_token_hash: Mapped[str] = mapped_column(
        Text, nullable=False, unique=True
    )
    prev_refresh_token_hash: Mapped[str | None] = mapped_column(Text)
    prev_valid_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    device_name: Mapped[str | None] = mapped_column(Text)
    # M7 Step 5: Expo push token isi session (device) se juda hai.
    # Logout/session revoke par token saaf ho jata hai, isliye band
    # session par push kabhi nahi jayega.
    expo_push_token: Mapped[str | None] = mapped_column(Text)
    push_platform: Mapped[str | None] = mapped_column(Text)
    push_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    __table_args__ = (
        Index("idx_mobile_sessions_prev_hash", "prev_refresh_token_hash"),
        Index("idx_mobile_sessions_admin", "admin_user_id"),
        Index("idx_mobile_sessions_push_token", "expo_push_token"),
    )


class GoogleConnection(Base):
    """M7 Step 7: ek business = ek Google connection.

    Refresh token sirf Fernet-encrypted rehta hai, asal token DB/
    response/log me kabhi nahi. Sheet aur Calendar alag-alag
    chalu/band ho sakte hain (do button, ek hi OAuth grant).
    status: connected / needs_reconnect / disconnected.
    """

    __tablename__ = "google_connections"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False, unique=True,
    )
    google_email: Mapped[str | None] = mapped_column(Text)
    refresh_token_encrypted: Mapped[str | None] = mapped_column(Text)
    spreadsheet_id: Mapped[str | None] = mapped_column(Text)
    calendar_id: Mapped[str | None] = mapped_column(Text)
    sheet_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false"))
    calendar_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false"))
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="connected")
    last_error: Mapped[str | None] = mapped_column(Text)
    connected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('connected','needs_reconnect','disconnected')",
            name="ck_google_connections_status",
        ),
    )


class GoogleBookingSync(Base):
    """M7 Step 7: ek booking = ek sync mapping + retry queue row.

    Sheet row number aur Calendar event id yahin rehte hain, isliye
    reschedule par wahi row/event update hota hai, duplicate kabhi
    nahi. Sync fail ho to yahi row backoff se dobara chalti hai;
    booking ispar kabhi nahi rukti.
    """

    __tablename__ = "google_booking_syncs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    appointment_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("appointments.id", ondelete="CASCADE"),
        nullable=False, unique=True,
    )
    calendar_event_id: Mapped[str | None] = mapped_column(Text)
    sheet_row: Mapped[int | None] = mapped_column(Integer)
    sheet_status: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="pending")
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0"))
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_synced_status: Mapped[str | None] = mapped_column(Text)
    last_synced_starts_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','processing','synced','failed',"
            "'skipped')",
            name="ck_google_booking_syncs_status",
        ),
        CheckConstraint(
            "attempts >= 0", name="ck_google_booking_syncs_attempts"),
        Index(
            "idx_google_sync_due", "next_retry_at",
            postgresql_where=text("status IN ('pending','failed')"),
        ),
        Index("idx_google_sync_business", "business_id", "status"),
    )



class HelpBotChat(Base):
    """Help Bot chat history: ek baat-cheet (owner ki apni).

    Chat server par rehti hai — app band karke kholo ya web par
    jao, purani baat wapas milti hai. Sirf owner, business +
    admin dono se bandhi (dusre business/admin ko 404).
    """

    __tablename__ = "help_bot_chats"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    admin_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="")
    language: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="english")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "language IN ('hinglish','english','hindi')",
            name="ck_help_bot_chats_language",
        ),
        Index("idx_help_bot_chats_owner", "business_id",
              "admin_user_id", text("updated_at DESC")),
    )


class HelpBotChatMessage(Base):
    """Ek chat ke andar ek message (owner ya bot).

    payload me bot jawab ka poora snapshot (draft card, warnings,
    change_id) rehta hai taaki purani chat kholne par draft card
    waisa hi dikhe. Draft/change ki asal haalat load par DB se
    taaza hoti hai — purana pending card andha Haan nahi dega.
    """

    __tablename__ = "help_bot_chat_messages"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("help_bot_chats.id", ondelete="CASCADE"),
        nullable=False,
    )
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="message")
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    text: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="")
    draft_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("help_bot_drafts.id", ondelete="SET NULL"),
    )
    change_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("help_bot_changes.id", ondelete="SET NULL"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "role IN ('owner','bot')",
            name="ck_help_bot_chat_messages_role",
        ),
        Index("idx_help_bot_chat_messages_chat", "chat_id",
              "id"),
    )


class HelpBotDraft(Base):
    """M7 Step 7 Help Bot: owner ke bole change ka draft card.

    Bot seedha change nahi karta — draft pending rehta hai, owner
    confirm kare tabhi apply. Expiry ke baad confirm 410 deta hai
    (purana draft nayi haalat par andha apply nahi hoga).
    actions whitelist shape me hain (app/services/help_bot.py),
    changes draft card ke purana -> naya rows hain.
    """

    __tablename__ = "help_bot_drafts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    admin_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False,
    )
    chat_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("help_bot_chats.id", ondelete="SET NULL"),
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    actions: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    changes: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    source_text: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="hinglish")
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="pending")
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','applied','expired','discarded')",
            name="ck_help_bot_drafts_status",
        ),
        CheckConstraint(
            "language IN ('hinglish','english','hindi')",
            name="ck_help_bot_drafts_language",
        ),
        Index("idx_help_bot_drafts_business", "business_id",
              text("created_at DESC")),
    )


class HelpBotChange(Base):
    """M7 Step 7 Help Bot: apply hue change ka record + Undo.

    before_snapshot se Undo purani haalat wapas lata hai;
    after_snapshot audit ke liye hai (kisne/kab/kya badla).
    """

    __tablename__ = "help_bot_changes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("businesses.id", ondelete="CASCADE"),
        nullable=False,
    )
    admin_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False,
    )
    chat_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("help_bot_chats.id", ondelete="SET NULL"),
    )
    draft_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("help_bot_drafts.id", ondelete="SET NULL"),
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    actions: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    changes: Mapped[list] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    before_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    after_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default="applied")
    undone_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True))
    undone_by_admin_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("admin_users.id", ondelete="SET NULL"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "status IN ('applied','undone')",
            name="ck_help_bot_changes_status",
        ),
        Index("idx_help_bot_changes_business", "business_id",
              text("created_at DESC")),
    )
