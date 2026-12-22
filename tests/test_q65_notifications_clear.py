"""Q65 (22 Dec 2026): Notifications — click = padha, Clear = saaf.

Sudhaar (02:25 IST): "Sab padha" button gaya, uski jagah sirf
"Clear karo". Badge bina-padhi ginati hai: notification par
click karte hi count ek kam (ek hi thi to 0), list khulne se
count nahi ghatega. Clear = is admin ki, is business ki rows
DELETE (soft-delete field nahi hai, migration nahi). Doosre
business/admin ki rows kabhi na udein, na badlein.
"""
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    MetaData,
    Table,
    Text,
    create_engine,
    delete,
    func,
    insert,
    select,
    update,
)

ROOT = Path(__file__).resolve().parents[1]

# notifications table ka aaina (app/db/models.py Notification) —
# sqlite par scope semantics test karne ke liye.
_md = MetaData()
_notif = Table(
    "notifications",
    _md,
    Column("id", BigInteger, primary_key=True),
    Column("business_id", BigInteger, nullable=False),
    Column("admin_user_id", BigInteger, nullable=False),
    Column("type", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("body", Text, nullable=False, server_default=""),
    Column("link", Text, nullable=False, server_default=""),
    Column("seen_at", DateTime(timezone=True)),
    Column("read_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


def _seed():
    engine = create_engine("sqlite://")
    _md.create_all(engine)
    rows = [
        # id, business, admin
        (1, 10, 100),  # apna business, apna admin — udega
        (2, 10, 100),  # apna business, apna admin — udega
        (3, 20, 100),  # doosra business — bachega
        (4, 10, 200),  # doosra admin — bachega
    ]
    with engine.begin() as conn:
        for rid, biz, admin in rows:
            conn.execute(
                insert(_notif).values(
                    id=rid,
                    business_id=biz,
                    admin_user_id=admin,
                    type="booking",
                    title=f"N{rid}",
                    body="",
                    link="/dashboard",
                    seen_at=None,
                    read_at=None,
                    created_at=datetime(2026, 12, 22, 1, 0, tzinfo=timezone.utc),
                )
            )
    return engine


def _clear(engine, admin_id, business_id):
    with engine.begin() as conn:
        result = conn.execute(
            delete(_notif).where(
                _notif.c.admin_user_id == admin_id,
                _notif.c.business_id == business_id,
            )
        )
        return result.rowcount


def _unread(engine, admin_id, business_id=None):
    where = [_notif.c.admin_user_id == admin_id, _notif.c.read_at.is_(None)]
    if business_id is not None:
        where.append(_notif.c.business_id == business_id)
    with engine.connect() as conn:
        return conn.execute(select(func.count(_notif.c.id)).where(*where)).scalar_one()


def _click_read(engine, notif_id, admin_id, business_id):
    """Route jaisa click: sirf wahi row padhi (id + admin + business)."""
    with engine.begin() as conn:
        result = conn.execute(
            update(_notif)
            .where(
                _notif.c.id == notif_id,
                _notif.c.admin_user_id == admin_id,
                _notif.c.business_id == business_id,
                _notif.c.read_at.is_(None),
            )
            .values(read_at=datetime(2026, 12, 22, 2, 30, tzinfo=timezone.utc))
        )
        return result.rowcount


def test_clear_deletes_only_own_business_rows():
    engine = _seed()
    assert _clear(engine, admin_id=100, business_id=10) == 2
    with engine.connect() as conn:
        left = conn.execute(select(_notif.c.id).order_by(_notif.c.id)).scalars().all()
    assert left == [3, 4]  # doosra business + doosra admin bache


def test_clear_badge_zero_and_new_notification_shows_again():
    engine = _seed()
    _clear(engine, admin_id=100, business_id=10)
    assert _unread(engine, 100, business_id=10) == 0  # badge 0
    assert _unread(engine, 100) == 1  # doosre business wali row bachi
    with engine.begin() as conn:
        conn.execute(
            insert(_notif).values(
                id=5,
                business_id=10,
                admin_user_id=100,
                type="booking",
                title="Nayi booking",
                body="",
                link="/dashboard/bookings",
                seen_at=None,
                read_at=None,
                created_at=datetime(2026, 12, 22, 2, 0, tzinfo=timezone.utc),
            )
        )
    assert _unread(engine, 100, business_id=10) == 1  # clear ke baad nayi aati hai


def test_click_read_reduces_count_by_one():
    engine = _seed()
    assert _unread(engine, 100, business_id=10) == 2
    assert _click_read(engine, 1, admin_id=100, business_id=10) == 1
    assert _unread(engine, 100, business_id=10) == 1  # 2 -> 1
    assert _click_read(engine, 2, admin_id=100, business_id=10) == 1
    assert _unread(engine, 100, business_id=10) == 0  # ek hi bachi thi -> 0


def test_click_read_wrong_business_changes_nothing():
    engine = _seed()
    assert _click_read(engine, 1, admin_id=100, business_id=20) == 0
    assert _click_read(engine, 3, admin_id=100, business_id=10) == 0
    assert _unread(engine, 100, business_id=10) == 2
    assert _unread(engine, 100, business_id=20) == 1


def test_sab_padha_gone_badge_is_unread_count():
    src = (ROOT / "app/api/dashboard.py").read_text(encoding="utf-8")
    assert "/notifications/read-all" not in src
    badge_fn = src.split("async def _notif_unseen_count", 1)[1].split("async def", 1)[0]
    assert "Notification.read_at.is_(None)" in badge_fn
    assert "Notification.seen_at.is_(None)" not in badge_fn
    page = src.split('@router.get("/notifications"', 1)[1].split(
        '@router.post("/notifications/{notification_id}/read")', 1
    )[0]
    assert ".values(seen_at=now)" not in page  # list khulne se badge saaf nahi
    tpl = (ROOT / "app/templates/notifications.html").read_text(encoding="utf-8")
    assert "read-all" not in tpl
    assert "mark_all_read" not in tpl
    from app.i18n import TRANSLATIONS

    assert "notifications.mark_all_read" not in TRANSLATIONS
    assert "msg.all_read" not in TRANSLATIONS


def test_click_js_marks_read_then_navigates():
    js = (ROOT / "app/static/dashboard-js.txt").read_text(encoding="utf-8")
    block = js.split("function initNotifRead()", 1)[1].split("function init", 1)[0]
    assert "ev.preventDefault()" in block
    assert "/read" in block
    assert "updateNotifBadge" in block
    assert "window.location.href = href" in block


def test_clear_route_scope_and_auth():
    src = (ROOT / "app/api/dashboard.py").read_text(encoding="utf-8")
    assert '@router.post("/notifications/clear-all")' in src
    route = src.split('@router.post("/notifications/clear-all")', 1)[1].split(
        "@router.get(\"/more\"", 1
    )[0]
    assert "delete(Notification)" in route
    assert "Notification.admin_user_id == admin.id" in route
    assert "Notification.business_id == biz.id" in route
    assert "_get_dashboard_admin" in route  # bina login route band
    assert "status_code=401" in route
    assert "msg.notifications_cleared" in route
    assert '"notif_unseen": 0' in route


def test_clear_template_button_confirm_empty():
    tpl = (ROOT / "app/templates/notifications.html").read_text(encoding="utf-8")
    assert 'action="/dashboard/notifications/clear-all"' in tpl
    assert "notifications.clear_all" in tpl
    assert "notifications.clear_confirm" in tpl
    assert "notifications_total" in tpl  # confirm me asal ginati
    assert "data-confirm" in tpl
    assert "notifications.empty" in tpl  # khaali haal


def test_clear_i18n_three_languages():
    from app.i18n import TRANSLATIONS

    for key in ("notifications.clear_all", "notifications.clear_confirm", "msg.notifications_cleared"):
        assert set(TRANSLATIONS[key]) == {"hinglish", "english", "hindi"}, key
        assert all(TRANSLATIONS[key].values()), key
    assert "{n}" in TRANSLATIONS["notifications.clear_confirm"]["hinglish"]
    assert "wapas nahi aayengi" in TRANSLATIONS["notifications.clear_confirm"]["hinglish"]
    assert TRANSLATIONS["notifications.clear_all"]["english"] == "Clear all"
    assert TRANSLATIONS["notifications.empty"]["hinglish"] == "Koi notification nahi hai"
