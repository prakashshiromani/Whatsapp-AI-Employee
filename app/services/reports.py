"""Daily report explicit SQL aggregations (database.md §5 query 6.2, api.md §5.9)."""
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.testchat import TEST_WA_PREFIX

# F-5 (C-23): test-chat ke synthetic customer (wa_id test_admin_*) ki
# bookings/leads daily report me nahi ginni chahiye — dashboard ke
# numbers se ek hi sach rahe. Kharcha (usage_log) jaan-bujh kar filter
# nahi hota: test ka LLM kharcha asli kharcha hai.
_TEST_PREFIX = f"{TEST_WA_PREFIX}%"


def _fmt_inr(val: Decimal | int | float | None) -> str:
    if val is None:
        return "0.00"
    return f"{Decimal(val):.2f}"


async def get_daily_report(
    db: AsyncSession,
    *,
    business_id: int,
    report_date: date,
    timezone_name: str,
) -> dict[str, Any]:
    """Run explicit parameterized JOIN + GROUP BY SQL for daily admin report."""
    booking_rows = (
        await db.execute(
            text(
                """
                SELECT a.status,
                       COUNT(*) AS total,
                       COALESCE(SUM(COALESCE(s.offer_price_inr, s.price_inr)), 0) AS revenue_inr
                FROM appointments a
                JOIN services s ON s.id = a.service_id
                WHERE a.business_id = :business_id
                  AND (a.starts_at AT TIME ZONE :tz)::date = :report_date
                  AND a.customer_id NOT IN (
                      SELECT id FROM customers WHERE wa_id LIKE :test_prefix
                  )
                GROUP BY a.status
                """
            ),
            {
                "business_id": business_id,
                "tz": timezone_name,
                "report_date": report_date,
                "test_prefix": _TEST_PREFIX,
            },
        )
    ).all()

    bookings: dict[str, Any] = {
        "total": 0,
        "confirmed": 0,
        "cancelled": 0,
        "no_show": 0,
        "revenue_inr": "0.00",
    }
    revenue = Decimal("0.00")
    for status_val, cnt, rev in booking_rows:
        bookings["total"] += cnt
        if status_val in ("confirmed", "cancelled", "no_show"):
            bookings[status_val] = cnt
        if status_val in ("confirmed", "completed"):
            revenue += Decimal(rev or 0)
    bookings["revenue_inr"] = _fmt_inr(revenue)

    lead_rows = (
        await db.execute(
            text(
                """
                SELECT COALESCE(l.score, 'warm') AS score, COUNT(*) AS total
                FROM leads l
                JOIN customers c ON c.id = l.customer_id
                WHERE c.business_id = :business_id
                  AND (l.created_at AT TIME ZONE :tz)::date = :report_date
                  AND c.wa_id NOT LIKE :test_prefix
                GROUP BY COALESCE(l.score, 'warm')
                """
            ),
            {
                "business_id": business_id,
                "tz": timezone_name,
                "report_date": report_date,
                "test_prefix": _TEST_PREFIX,
            },
        )
    ).all()
    leads = {"total": 0, "hot": 0, "warm": 0, "cold": 0}
    for score_val, cnt in lead_rows:
        leads["total"] += cnt
        if score_val in ("hot", "warm", "cold"):
            leads[score_val] = cnt

    handoff_rows = (
        await db.execute(
            text(
                """
                SELECT h.status, COUNT(*) AS total
                FROM handoffs h
                JOIN conversations cv ON cv.id = h.conversation_id
                JOIN customers c ON c.id = cv.customer_id
                WHERE c.business_id = :business_id
                  AND (h.created_at AT TIME ZONE :tz)::date = :report_date
                  AND cv.is_test = FALSE
                GROUP BY h.status
                """
            ),
            {"business_id": business_id, "tz": timezone_name, "report_date": report_date},
        )
    ).all()
    handoffs = {"total": 0, "resolved": 0, "pending": 0}
    for h_status, cnt in handoff_rows:
        handoffs["total"] += cnt
        if h_status == "resolved":
            handoffs["resolved"] = cnt
        elif h_status == "open":
            handoffs["pending"] = cnt

    conv_row = (
        await db.execute(
            text(
                """
                SELECT COUNT(DISTINCT cv.id) AS total_convs,
                       COUNT(DISTINCT cv.customer_id) AS unique_customers
                FROM conversations cv
                JOIN customers c ON c.id = cv.customer_id
                WHERE c.business_id = :business_id
                  AND cv.is_test = FALSE
                  AND (cv.created_at AT TIME ZONE :tz)::date = :report_date
                """
            ),
            {"business_id": business_id, "tz": timezone_name, "report_date": report_date},
        )
    ).one()

    cost_rows = (
        await db.execute(
            text(
                """
                SELECT operation, COALESCE(SUM(est_cost_inr), 0) AS cost_inr
                FROM usage_log
                WHERE business_id = :business_id
                  AND (created_at AT TIME ZONE :tz)::date = :report_date
                GROUP BY operation
                """
            ),
            {"business_id": business_id, "tz": timezone_name, "report_date": report_date},
        )
    ).all()
    llm_cost = Decimal("0.00")
    voice_cost = Decimal("0.00")
    wa_cost = Decimal("0.00")
    for op, val in cost_rows:
        d = Decimal(val or 0)
        if op in ("llm", "embedding"):
            llm_cost += d
        elif op in ("stt", "tts"):
            voice_cost += d
        elif op == "whatsapp":
            wa_cost += d

    return {
        "date": report_date.isoformat(),
        "bookings": bookings,
        "leads": leads,
        "handoffs": handoffs,
        "conversations": {
            "total": conv_row[0],
            "unique_customers": conv_row[1],
            "avg_response_time_sec": 0.0,
        },
        "cost": {
            "llm_inr": _fmt_inr(llm_cost),
            "voice_inr": _fmt_inr(voice_cost),
            "whatsapp_inr": _fmt_inr(wa_cost),
            "total_inr": _fmt_inr(llm_cost + voice_cost + wa_cost),
        },
    }
