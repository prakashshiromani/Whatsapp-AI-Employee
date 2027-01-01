"""M7 Step 7 Google Sheet + Calendar connect tests.

    python -m pytest tests/test_google_connect.py -q

Pure tests (state/encryption/payload) bina DB chalte hain. DB
tests sirf local DB par — Cloud/Neon URL dikhe to skip (locked
niyam). Google HTTP hamesha httpx.MockTransport se mock hai,
asal Google call test me kabhi nahi. Pattern
test_m7_step0_mobile_db.py wala: NullPool, apna data, saaf karke jao.
Pehle: pip install -r requirements.txt (cryptography naya hai)
aur local DB par: python -m alembic upgrade head
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

LOCAL_DB = urlparse(os.environ.get("DATABASE_URL", "")).hostname in (
    None, "localhost", "127.0.0.1")
db_only = pytest.mark.skipif(
    not LOCAL_DB, reason="DB tests sirf local DB par")

BIZ_PREFIX = "Google Test "


def _settings(**over):
    base = dict(
        jwt_secret="test-secret-" + "x" * 40,
        google_client_id="test-client-id",
        google_client_secret="test-client-secret",
        google_redirect_uri=(
            "https://whatsapp-ai-employee.onrender.com/api/google/callback"),
        google_token_encryption_key="",
    )
    base.update(over)
    return SimpleNamespace(**base)


# ---------------------------------------------------------------- pure

def test_oauth_state_sign_verify_roundtrip():
    from app.services.google_connect import (
        make_oauth_state, verify_oauth_state)

    state = make_oauth_state(
        business_id=7, admin_id=3, return_to="mobile",
        service="sheet", settings=_settings())
    payload = verify_oauth_state(state, settings=_settings())
    assert payload["business_id"] == 7
    assert payload["admin_id"] == 3
    assert payload["return_to"] == "mobile"
    assert payload["service"] == "sheet"


def test_oauth_state_tamper_rejected():
    from app.services.google_connect import (
        GoogleError, make_oauth_state, verify_oauth_state)

    state = make_oauth_state(
        business_id=7, admin_id=3, return_to="web",
        service="calendar", settings=_settings())
    body, sig = state.split(".", 1)
    # Doosre business ka daava: body badlo, signature purani.
    import base64
    import json

    payload = json.loads(base64.urlsafe_b64decode(body + "=="))
    payload["business_id"] = 999
    forged_body = base64.urlsafe_b64encode(
        json.dumps(payload).encode()).rstrip(b"=").decode()
    with pytest.raises(GoogleError):
        verify_oauth_state(f"{forged_body}.{sig}", settings=_settings())
    with pytest.raises(GoogleError):
        verify_oauth_state(state, settings=_settings(
            jwt_secret="doosra-secret-" + "y" * 40))
    with pytest.raises(GoogleError):
        verify_oauth_state("garbage", settings=_settings())


def test_oauth_state_expired_rejected():
    from app.services.google_connect import (
        GoogleError, make_oauth_state, verify_oauth_state)

    past = datetime.now(timezone.utc) - timedelta(hours=1)
    state = make_oauth_state(
        business_id=7, admin_id=3, return_to="web",
        service="sheet", settings=_settings(), now=past)
    with pytest.raises(GoogleError):
        verify_oauth_state(state, settings=_settings())


def test_refresh_token_encryption_roundtrip():
    from app.services.google_connect import (
        decrypt_refresh_token, encrypt_refresh_token)

    cipher = encrypt_refresh_token("refresh-abc-123", settings=_settings())
    assert "refresh-abc-123" not in cipher
    assert decrypt_refresh_token(cipher, settings=_settings()) == (
        "refresh-abc-123")
    # Doosri key se khulna nahi chahiye.
    from app.services.google_connect import GoogleError

    with pytest.raises(GoogleError):
        decrypt_refresh_token(cipher, settings=_settings(
            jwt_secret="alag-secret-" + "z" * 40))


def test_connection_payload_never_leaks_token():
    from app.db.models import GoogleConnection
    from app.services.google_connect import connection_payload

    conn = GoogleConnection(
        business_id=1, google_email="owner@gmail.com",
        refresh_token_encrypted="CIPHER-SECRET",
        spreadsheet_id="sheet-id-1", calendar_id="primary",
        sheet_enabled=True, calendar_enabled=True, status="connected")
    payload = connection_payload(conn, configured=True, failed_syncs=2)
    text = str(payload)
    assert "CIPHER-SECRET" not in text
    assert "sheet-id-1" not in text
    assert payload["email"] == "owner@gmail.com"
    assert payload["connected"] is True
    assert payload["failed_syncs"] == 2


def test_google_payload_db_fail_settings_not_stopped():
    """Google table/setup fail ho to Settings ka Google hissa honest
    unavailable de, exception upar na jaye (poori Settings retry par
    atakti thi)."""
    from app.services.google_connect import google_settings_payload

    class _BrokenDb:
        def __init__(self):
            self.rolled_back = False

        async def execute(self, *args, **kwargs):
            raise RuntimeError(
                'relation "google_connections" does not exist')

        async def rollback(self):
            self.rolled_back = True

    db = _BrokenDb()
    payload = asyncio.run(
        google_settings_payload(db, 1, settings=_settings()))
    assert payload["connected"] is False
    assert payload["status"] == "unavailable"
    assert payload["unavailable"] is True
    assert db.rolled_back is True


def test_auth_url_has_scopes_and_offline():
    from app.services.google_connect import GoogleClient

    url = GoogleClient(_settings()).auth_url("STATE123")
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "access_type=offline" in url
    assert "prompt=consent" in url
    # Kam se kam scope: poori Drive ki spreadsheets nahi,
    # sirf app ki banayi Sheet (drive.file) + calendar events.
    assert "drive.file" in url
    assert "auth%2Fspreadsheets" not in url
    assert "auth/spreadsheets" not in url
    assert "calendar.events" in url
    assert "state=STATE123" in url
    assert "test-client-secret" not in url


# ------------------------------------------------------------------ DB

def _db():
    from sqlalchemy.ext.asyncio import (
        AsyncSession, async_sessionmaker, create_async_engine)
    from sqlalchemy.pool import NullPool

    from app.config import get_settings

    engine = create_async_engine(
        get_settings().database_url, poolclass=NullPool)
    Session = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False)
    return engine, Session


def _reset_state():
    async def _main():
        from sqlalchemy import delete, select

        engine, Session = _db()
        from app.db.models import Business, SecurityEvent

        async with Session() as s:
            old = (await s.execute(select(Business).where(
                Business.name.like(BIZ_PREFIX + "%")))).scalars().all()
            for biz in old:
                await s.execute(delete(SecurityEvent).where(
                    SecurityEvent.business_id == biz.id))
                await s.delete(biz)
            await s.commit()
        await engine.dispose()

    asyncio.run(_main())


async def _seed(s, tag, *, connected=True):
    """Ek business + booking; connected ho to Google connection bhi."""
    from decimal import Decimal

    from app.db.models import (
        Appointment, Business, Customer, GoogleConnection, Service, Staff)
    from app.services.google_connect import encrypt_refresh_token

    biz = Business(name=f"{BIZ_PREFIX}{tag}", type="salon",
                   timezone="Asia/Kolkata", owner_wa_id="919999999999")
    s.add(biz)
    await s.flush()
    svc = Service(business_id=biz.id, name="Haircut",
                  duration_min=30, price_inr=Decimal("300"))
    staff = Staff(business_id=biz.id, name="Ravi", working_hours={})
    cust = Customer(business_id=biz.id, wa_id="918888888888",
                    name="Test Customer")
    s.add_all([svc, staff, cust])
    await s.flush()
    start = datetime.now(timezone.utc) + timedelta(days=2)
    appt = Appointment(
        business_id=biz.id, customer_id=cust.id, service_id=svc.id,
        staff_id=staff.id, starts_at=start,
        ends_at=start + timedelta(minutes=30), status="confirmed",
        price_inr=300, idempotency_key=f"google-test-{tag}")
    s.add(appt)
    await s.flush()
    conn = None
    if connected:
        conn = GoogleConnection(
            business_id=biz.id, google_email="owner@gmail.com",
            refresh_token_encrypted=encrypt_refresh_token(
                "refresh-test", settings=_settings()),
            spreadsheet_id="sheet-123", calendar_id="primary",
            sheet_enabled=True, calendar_enabled=True,
            status="connected")
        s.add(conn)
        await s.flush()
    await s.commit()
    return {"biz": biz.id, "appt": appt.id,
            "conn": conn.id if conn else None}


def _mock_google(seen, *, fail=False, invalid_grant=False,
                 calendar_fail=False,
                 sheet_rows=None, sheet_header=None):
    """Google ka nakli server: token, sheet, calendar sab yahin.

    sheet_rows asal Sheet jaisa state hai (row 2 se aage ki rows);
    ek hi list do calls me doge to dusri call ko pehli wali row
    milegi — verify/find/PUT wala asal raasta chalega, duplicate
    append chhupa nahi rahega. Row 1 ka header sheet_header list
    me alag rehta hai (Sheet bante hi create_spreadsheet use
    likhta hai); khaali list doge to bharkar milega.
    """
    import json
    import re

    import httpx

    if sheet_rows is None:
        sheet_rows = []
    if sheet_header is None:
        sheet_header = []

    from app.services.google_connect import GoogleClient

    def handler(request):
        seen.append((request.method, str(request.url)))
        # httpx path encoded rakhta hai (Bookings%21A2%3AA) —
        # range pehchanne ke liye decode karo.
        from urllib.parse import unquote

        path = unquote(request.url.path)
        if fail:
            return httpx.Response(500, json={"error": {"status": "x"}})
        if "oauth2.googleapis.com" in str(request.url) or \
                path.endswith("/token"):
            if invalid_grant:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={
                "access_token": "access-test",
                "refresh_token": "refresh-test"})
        if "userinfo" in path:
            return httpx.Response(200, json={"email": "owner@gmail.com"})
        if request.method == "POST" and path.endswith("/spreadsheets"):
            return httpx.Response(200, json={"spreadsheetId": "sheet-new"})
        if ":append" in path:
            body = json.loads(request.content or b"{}")
            sheet_rows.append(list((body.get("values") or [[]])[0]))
            row_no = len(sheet_rows) + 1
            return httpx.Response(200, json={
                "updates": {
                    "updatedRange": f"Bookings!A{row_no}:I{row_no}"}})
        if "/values/" in path and request.method == "GET":
            if "A2:A" in path:
                return httpx.Response(200, json={
                    "values": [[r[0]] for r in sheet_rows if r]})
            m = re.search(r"!A(\d+)(:I\d+)?$", path)
            if m:
                row_no = int(m.group(1))
                # Row 1 header hai, data rows (sheet_rows) se alag.
                row = sheet_header if row_no == 1 else (
                    sheet_rows[row_no - 2]
                    if 0 <= row_no - 2 < len(sheet_rows) else [])
                if row:
                    if m.group(2):  # poori row maangi (jaise A1:I1)
                        return httpx.Response(200, json={
                            "values": [list(row)]})
                    return httpx.Response(200, json={
                        "values": [[row[0]]]})
            return httpx.Response(200, json={"values": []})
        if "/values/" in path and request.method == "PUT":
            m = re.search(r"!A(\d+):I\d+$", path)
            body = json.loads(request.content or b"{}")
            if m:
                row_no = int(m.group(1))
                values = list((body.get("values") or [[]])[0])
                if row_no == 1:
                    # Header row alag rakho: idx -1 par khaali
                    # sheet_rows me assignment IndexError deta tha.
                    sheet_header[:] = values
                else:
                    idx = row_no - 2
                    while len(sheet_rows) <= idx:
                        sheet_rows.append([])
                    sheet_rows[idx] = values
            return httpx.Response(200, json={})
        if "/values/" in path:
            return httpx.Response(200, json={})
        if calendar_fail and "/events" in path:
            return httpx.Response(500, json={"error": {"status": "x"}})
        if "/events" in path and request.method == "POST":
            return httpx.Response(200, json={"id": "waai-event"})
        if "/events/" in path:
            return httpx.Response(200, json={"id": "waai-event"})
        return httpx.Response(404, json={})

    return GoogleClient(_settings(),
                        transport=httpx.MockTransport(handler))


@db_only
def test_sync_upsert_no_duplicate_and_cancel_updates():
    _reset_state()
    tag = uuid.uuid4().hex[:8]
    try:
        async def _main():
            from sqlalchemy import select

            from app.db.models import Appointment, GoogleBookingSync
            from app.services.google_connect import (
                process_google_syncs, queue_google_sync)

            engine, Session = _db()
            async with Session() as s:
                ids = await _seed(s, tag)
                assert await queue_google_sync(s, ids["appt"])
                seen = []
                sheet_rows = []
                counts = await process_google_syncs(
                    s, settings=_settings(),
                    client=_mock_google(seen, sheet_rows=sheet_rows))
                assert counts.get("synced") == 1, counts
                assert len(sheet_rows) == 1
                mapping = (await s.execute(select(GoogleBookingSync)
                    .where(GoogleBookingSync.appointment_id
                           == ids["appt"]))).scalar_one()
                assert mapping.sheet_row == 2
                assert mapping.calendar_event_id
                # Backstop dobara bulaye to duplicate kaam nahi.
                assert not await queue_google_sync(s, ids["appt"])
                # Cancel: wahi row update + calendar delete.
                appt = await s.get(Appointment, ids["appt"])
                appt.status = "cancelled"
                await s.commit()
                assert await queue_google_sync(
                    s, ids["appt"], event="booking_cancelled")
                seen2 = []
                counts = await process_google_syncs(
                    s, settings=_settings(),
                    client=_mock_google(seen2, sheet_rows=sheet_rows))
                assert counts.get("synced") == 1, counts
                methods = [m for m, _u in seen2]
                assert "DELETE" in methods  # calendar event hata
                assert "PUT" in methods  # sheet row update, append nahi
                assert not any(":append" in u for _m, u in seen2)
                # Duplicate row nahi bani; wahi row cancelled hui.
                assert len(sheet_rows) == 1
                assert sheet_rows[0][7] == "cancelled"
                await s.refresh(mapping)
                assert mapping.sheet_status == "cancelled"
            await engine.dispose()

        asyncio.run(_main())
    finally:
        _reset_state()


@db_only
def test_google_fail_booking_not_stopped_and_retry_queued():
    _reset_state()
    tag = uuid.uuid4().hex[:8]
    try:
        async def _main():
            from sqlalchemy import select

            from app.db.models import Appointment, GoogleBookingSync
            from app.services.google_connect import (
                process_google_syncs, queue_google_sync)

            engine, Session = _db()
            async with Session() as s:
                ids = await _seed(s, tag)
                assert await queue_google_sync(s, ids["appt"])
                counts = await process_google_syncs(
                    s, settings=_settings(),
                    client=_mock_google([], fail=True))
                assert counts.get("failed") == 1, counts
                # Booking pakki hai, sync peeche retry par hai.
                appt = await s.get(Appointment, ids["appt"])
                assert appt.status == "confirmed"
                mapping = (await s.execute(select(GoogleBookingSync)
                    .where(GoogleBookingSync.appointment_id
                           == ids["appt"]))).scalar_one()
                assert mapping.status == "pending"
                assert mapping.next_retry_at is not None
                assert mapping.attempts >= 1
            await engine.dispose()

        asyncio.run(_main())
    finally:
        _reset_state()


@db_only
def test_invalid_grant_needs_reconnect_state():
    _reset_state()
    tag = uuid.uuid4().hex[:8]
    try:
        async def _main():
            from app.db.models import GoogleConnection
            from app.services.google_connect import (
                google_settings_payload, process_google_syncs,
                queue_google_sync)

            engine, Session = _db()
            async with Session() as s:
                ids = await _seed(s, tag)
                assert await queue_google_sync(s, ids["appt"])
                await process_google_syncs(
                    s, settings=_settings(),
                    client=_mock_google([], invalid_grant=True))
                conn = await s.get(GoogleConnection, ids["conn"])
                await s.refresh(conn)
                assert conn.status == "needs_reconnect"
                payload = await google_settings_payload(
                    s, ids["biz"], _settings())
                assert payload["needs_reconnect"] is True
                assert "refresh-test" not in str(payload)
            await engine.dispose()

        asyncio.run(_main())
    finally:
        _reset_state()


@db_only
def test_disconnect_stops_sync_and_other_business_isolated():
    _reset_state()
    tag = uuid.uuid4().hex[:8]
    try:
        async def _main():
            from app.services.google_connect import (
                disconnect_service, google_settings_payload,
                queue_google_sync)

            engine, Session = _db()
            async with Session() as s:
                a = await _seed(s, tag + "a")
                b = await _seed(s, tag + "b", connected=False)
                # Doosre business ka connection nahi hai — uski
                # booking queue hi nahi hogi, A ka data nahi milega.
                assert not await queue_google_sync(s, b["appt"])
                payload_b = await google_settings_payload(
                    s, b["biz"], _settings())
                assert payload_b["connected"] is False
                assert payload_b["email"] == ""
                # Disconnect ke baad A ka sync band.
                await disconnect_service(
                    s, business_id=a["biz"], service="sheet",
                    settings=_settings())
                await disconnect_service(
                    s, business_id=a["biz"], service="calendar",
                    settings=_settings())
                assert not await queue_google_sync(s, a["appt"])
                payload_a = await google_settings_payload(
                    s, a["biz"], _settings())
                assert payload_a["connected"] is False
            await engine.dispose()

        asyncio.run(_main())
    finally:
        _reset_state()


@db_only
def test_complete_connect_creates_sheet_once():
    _reset_state()
    tag = uuid.uuid4().hex[:8]
    try:
        async def _main():
            from sqlalchemy import select

            from app.db.models import AdminUser, GoogleConnection
            from app.services.google_connect import (
                complete_google_connect, make_oauth_state,
                verify_oauth_state)

            engine, Session = _db()
            async with Session() as s:
                ids = await _seed(s, tag, connected=False)
                admin = AdminUser(
                    business_id=ids["biz"], username=f"g{tag}",
                    password_hash="x", role="owner")
                s.add(admin)
                await s.commit()
                await s.refresh(admin)
                state = make_oauth_state(
                    business_id=ids["biz"], admin_id=admin.id,
                    return_to="mobile", service="sheet",
                    settings=_settings())
                payload = verify_oauth_state(state, settings=_settings())
                seen = []
                sheet_header = []
                result = await complete_google_connect(
                    s, code="code-123", state_payload=payload,
                    settings=_settings(),
                    client=_mock_google(seen,
                                        sheet_header=sheet_header))
                assert result["sheet_enabled"] is True
                # Sheet bante hi row 1 par header likha gaya.
                assert sheet_header == [
                    "Booking ID", "Customer", "Phone", "Service",
                    "Staff", "Date", "Time", "Status", "Price"]
                assert result["email"] == "owner@gmail.com"
                assert "refresh-test" not in str(result)
                conn = (await s.execute(select(GoogleConnection).where(
                    GoogleConnection.business_id == ids["biz"])
                )).scalar_one()
                assert conn.spreadsheet_id == "sheet-new"
                assert "refresh-test" not in (
                    conn.refresh_token_encrypted or "")
                creates = [u for m, u in seen
                           if m == "POST" and u.endswith("/spreadsheets")]
                assert len(creates) == 1
                # Dobara connect: duplicate Sheet nahi banti.
                seen2 = []
                await complete_google_connect(
                    s, code="code-456", state_payload=payload,
                    settings=_settings(), client=_mock_google(seen2))
                creates2 = [u for m, u in seen2
                            if m == "POST" and u.endswith("/spreadsheets")]
                assert creates2 == []
            await engine.dispose()

        asyncio.run(_main())
    finally:
        _reset_state()


@db_only
def test_backstop_queue_does_not_reset_attempts_or_retry():
    """Har minute wala backstop pending/failed mapping ke attempts
    aur next_retry_at reset na kare, warna failed kabhi dikhega
    hi nahi aur asal error chhupa rahega."""
    _reset_state()
    tag = uuid.uuid4().hex[:8]
    try:
        async def _main():
            from sqlalchemy import select

            from app.db.models import GoogleBookingSync
            from app.services.google_connect import queue_google_sync

            engine, Session = _db()
            async with Session() as s:
                ids = await _seed(s, tag)
                assert await queue_google_sync(s, ids["appt"])
                mapping = (await s.execute(select(GoogleBookingSync)
                    .where(GoogleBookingSync.appointment_id
                           == ids["appt"]))).scalar_one()
                retry_at = datetime.now(timezone.utc) + timedelta(
                    hours=2)
                mapping.status = "pending"
                mapping.attempts = 3
                mapping.next_retry_at = retry_at
                mapping.last_error = "sheet_500"
                await s.commit()

                assert await queue_google_sync(
                    s, ids["appt"], event="booking_created",
                    force=False)
                await s.refresh(mapping)
                assert mapping.status == "pending"
                assert mapping.attempts == 3
                assert mapping.next_retry_at == retry_at
                assert mapping.last_error == "sheet_500"

                mapping.status = "failed"
                mapping.attempts = 8
                await s.commit()
                assert await queue_google_sync(
                    s, ids["appt"], event="booking_created",
                    force=False)
                await s.refresh(mapping)
                assert mapping.status == "failed"
                assert mapping.attempts == 8
                assert mapping.next_retry_at == retry_at
                assert mapping.last_error == "sheet_500"
            await engine.dispose()

        asyncio.run(_main())
    finally:
        _reset_state()


@db_only
def test_status_change_requeues_pending_sync_immediately():
    """Asal status change par pending/failed mapping turant due
    ho: attempts reset, next_retry abhi, purana error saaf."""
    _reset_state()
    tag = uuid.uuid4().hex[:8]
    try:
        async def _main():
            from sqlalchemy import select

            from app.db.models import Appointment, GoogleBookingSync
            from app.services.google_connect import queue_google_sync

            engine, Session = _db()
            async with Session() as s:
                ids = await _seed(s, tag)
                assert await queue_google_sync(s, ids["appt"])
                mapping = (await s.execute(select(GoogleBookingSync)
                    .where(GoogleBookingSync.appointment_id
                           == ids["appt"]))).scalar_one()
                mapping.status = "failed"
                mapping.attempts = 8
                mapping.next_retry_at = (
                    datetime.now(timezone.utc) + timedelta(hours=6))
                mapping.last_error = "sheet_500"
                appt = await s.get(Appointment, ids["appt"])
                appt.status = "cancelled"
                await s.commit()

                before = datetime.now(timezone.utc)
                assert await queue_google_sync(
                    s, ids["appt"], event="booking_cancelled")
                await s.refresh(mapping)
                assert mapping.status == "pending"
                assert mapping.attempts == 0
                assert mapping.next_retry_at is not None
                assert mapping.next_retry_at <= (
                    datetime.now(timezone.utc) + timedelta(minutes=1))
                assert mapping.next_retry_at >= (
                    before - timedelta(minutes=1))
                assert mapping.last_error is None
            await engine.dispose()

        asyncio.run(_main())
    finally:
        _reset_state()


@db_only
def test_calendar_fail_keeps_sheet_progress_no_duplicate():
    """Sheet row likh jaye aur Calendar fail ho jaye to
    sheet_row/sheet_status DB me bacha rahe; retry wahi row
    update kare, duplicate row na bane."""
    _reset_state()
    tag = uuid.uuid4().hex[:8]
    try:
        async def _main():
            from sqlalchemy import select

            from app.db.models import GoogleBookingSync
            from app.services.google_connect import (
                process_google_syncs, queue_google_sync)

            engine, Session = _db()
            async with Session() as s:
                ids = await _seed(s, tag)
                assert await queue_google_sync(s, ids["appt"])
                sheet_rows = []
                counts = await process_google_syncs(
                    s, settings=_settings(),
                    client=_mock_google(
                        [], calendar_fail=True,
                        sheet_rows=sheet_rows))
                assert counts.get("failed") == 1, counts
                assert len(sheet_rows) == 1
                mapping = (await s.execute(select(GoogleBookingSync)
                    .where(GoogleBookingSync.appointment_id
                           == ids["appt"]))).scalar_one()
                assert mapping.status == "pending"
                assert mapping.sheet_row == 2
                assert mapping.sheet_status == "confirmed"
                assert mapping.attempts >= 1

                mapping.next_retry_at = (
                    datetime.now(timezone.utc) - timedelta(minutes=1))
                await s.commit()
                counts = await process_google_syncs(
                    s, settings=_settings(),
                    client=_mock_google([], sheet_rows=sheet_rows))
                assert counts.get("synced") == 1, counts
                assert len(sheet_rows) == 1
                await s.refresh(mapping)
                assert mapping.status == "synced"
                assert mapping.sheet_row == 2
            await engine.dispose()

        asyncio.run(_main())
    finally:
        _reset_state()


def test_sweep_early_failure_still_runs_google_sync(monkeypatch):
    """Sweep ke pehle hisse (reminder/backstop/report/delivery)
    me galti aaye to bhi Google sync wala hissa chale."""
    from app.services import delivery

    class _FakeDb:
        async def execute(self, *args, **kwargs):
            return None

        async def commit(self):
            return None

        async def rollback(self):
            return None

    class _FakeCtx:
        async def __aenter__(self):
            return _FakeDb()

        async def __aexit__(self, *args):
            return False

    async def _boom(*args, **kwargs):
        raise RuntimeError("reminder sweep toota")

    async def _google_ok(*args, **kwargs):
        return {"synced": 1}

    monkeypatch.setattr(delivery, "sweep_reminders", _boom)
    monkeypatch.setattr(delivery, "process_google_syncs", _google_ok)
    summary = asyncio.run(delivery.run_sweep_once(
        session_factory=lambda: _FakeCtx(),
        settings=_settings(),
        sender_for=lambda cfg: None,
        http_post=lambda *args, **kwargs: None))
    assert summary["error"] == "RuntimeError"
    assert summary["google_processed"] == {"synced": 1}


def test_sheet_phone_plus91_format():
    """Sheet me phone +91 ke saath padhne layak text jaye,
    bina + ke 12-ank wala chipka number kabhi nahi."""
    from app.services.google_connect import _format_phone, _sheet_values

    assert _format_phone("917309772423") == "+91 7309772423"
    assert _format_phone("+91 7309772423") == "+91 7309772423"
    assert _format_phone("7309772423") == "+91 7309772423"
    assert _format_phone("07309772423") == "+91 7309772423"
    assert _format_phone("9.17309772423E+11") == "+91 7309772423"
    assert _format_phone("") == ""
    assert _format_phone(None) == ""
    # Dobara chalana surakshit hai (purani row sudhar).
    assert _format_phone(_format_phone("917309772423")) == (
        "+91 7309772423")
    appt = SimpleNamespace(
        id=16, starts_at=datetime(2027, 1, 2, 5, 30,
                                  tzinfo=timezone.utc),
        status="confirmed", price_inr=500)
    cust = SimpleNamespace(name="prakash", wa_id="917309772423")
    svc = SimpleNamespace(name="Haircut", offer_price_inr=None,
                          price_inr=500)
    staff = SimpleNamespace(name="Ravi")
    biz = SimpleNamespace(timezone="Asia/Kolkata")
    values = _sheet_values(appt, cust, svc, staff, biz)
    assert values[2] == "+91 7309772423"
    assert isinstance(values[2], str)


def test_format_sheet_phone_text_and_old_rows_fixed():
    """Phone column TEXT format lage aur purani chipki rows
    ek baar +91 roop me dobara likhi jayein."""
    import json
    from urllib.parse import unquote

    import httpx

    from app.services import google_connect as gc

    seen = {}

    def handler(request):
        path = unquote(request.url.path)
        if request.method == "GET" and path.endswith(
                "/sheet-phone-test"):
            return httpx.Response(200, json={"sheets": [{
                "properties": {"title": "Bookings", "sheetId": 0},
                "bandedRanges": [{}], "conditionalFormats": [{}]}]})
        if path.endswith(":batchUpdate"):
            seen["batch"] = json.loads(request.content)
            return httpx.Response(200, json={})
        if request.method == "GET" and "!C2:C1000" in path:
            return httpx.Response(200, json={"values": [
                ["917309772423"], ["+91 8888888888"], [],
                ["07309772423"]]})
        if request.method == "PUT" and "!C2:C5" in path:
            seen["put"] = json.loads(request.content)
            seen["put_url"] = str(request.url)
            return httpx.Response(200, json={})
        return httpx.Response(404, json={})

    gc._FORMATTED_SHEETS.discard("sheet-phone-test")
    try:
        client = gc.GoogleClient(
            _settings(), transport=httpx.MockTransport(handler))
        asyncio.run(client.format_spreadsheet(
            "access-test", "sheet-phone-test"))
    finally:
        gc._FORMATTED_SHEETS.discard("sheet-phone-test")
    requests = seen["batch"]["requests"]
    phone_fmt = [
        r["repeatCell"] for r in requests
        if r.get("repeatCell", {}).get("range", {}).get(
            "startColumnIndex") == 2]
    assert phone_fmt, requests
    assert phone_fmt[0]["range"]["endColumnIndex"] == 3
    assert phone_fmt[0]["cell"]["userEnteredFormat"][
        "numberFormat"] == {"type": "TEXT", "pattern": "@"}
    assert seen["put"]["values"] == [
        ["+91 7309772423"], ["+91 8888888888"], [""],
        ["+91 7309772423"]]
    assert "valueInputOption=RAW" in seen["put_url"]
