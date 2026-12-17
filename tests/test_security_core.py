"""11 core security & slot tests (TRD §11.1)."""
import hashlib
import hmac
from datetime import date, datetime, timedelta, timezone

import pytest

from app.channels.window import is_window_open
from app.security.grounding import grounding_check
from app.security.hmac_verify import verify_signature
from app.security.jwt_auth import create_token, verify_token
from app.security.pii import mask_phone, mask_text
from app.security.rate_limit import DailyCap
from app.services.slots import generate_slots

SECRET = "test-webhook-secret-key"
JWT_SECRET = "a-very-secure-jwt-secret-with-32-plus-chars"


def sign_body(body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


# 1. HMAC valid
def test_hmac_valid_signature_accepted():
    body = b'{"entry":[]}'
    header = sign_body(body, SECRET)
    assert verify_signature(body, header, SECRET)


# 2. HMAC tampered
def test_hmac_tampered_body_rejected():
    body = b'{"entry":[]}'
    header = sign_body(body, SECRET)
    assert not verify_signature(b'{"entry":[1]}', header, SECRET)


# 3. HMAC missing / malformed
def test_hmac_missing_or_malformed_rejected():
    body = b'{"entry":[]}'
    assert not verify_signature(body, None, SECRET)
    assert not verify_signature(body, "invalid-prefix", SECRET)
    assert not verify_signature(body, sign_body(body, SECRET), "")


# 4. Grounding block
def test_grounding_blocks_invented_price():
    result = grounding_check("Haircut ₹999 hai", ["Haircut price 499"])
    assert not result.ok
    assert result.invented == {"999"}


# 5. Grounding allow
def test_grounding_allows_grounded_price():
    result = grounding_check("Haircut ₹499 hai", ["Haircut price 499"])
    assert result.ok
    assert result.invented == set()


# 6. Window guard
def test_window_guard():
    now = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
    assert is_window_open(now - timedelta(hours=23), now)
    assert not is_window_open(now - timedelta(hours=25), now)
    assert not is_window_open(None, now)


# 7. PII masking
def test_pii_masking():
    assert mask_phone("+91 98765 43210") == "***3210"
    assert mask_text("Call +91 98765-43210 now") == "Call ***3210 now"


# 8. Daily cap
def test_daily_cap_enforces_limit_and_resets_next_day():
    cap = DailyCap(limit=2)
    day1 = date(2026, 12, 17)
    day2 = date(2026, 12, 18)
    assert cap.allow("cust-1", day1)
    assert cap.allow("cust-1", day1)
    assert not cap.allow("cust-1", day1)
    assert cap.allow("cust-1", day2)


# 9. JWT roundtrip + tamper
def test_jwt_roundtrip_and_tamper_rejected():
    token = create_token("admin-1", JWT_SECRET, ttl_minutes=15)
    assert verify_token(token, JWT_SECRET) == "admin-1"
    assert verify_token(token + "x", JWT_SECRET) is None
    assert verify_token(token, "wrong-secret-key-with-at-least-32-chars") is None
    with pytest.raises(ValueError):
        create_token("admin-1", "short-secret")


# 10. Slots skip booked & past
def test_slots_skip_booked_and_past():
    now = datetime(2026, 12, 17, 9, 30, tzinfo=timezone.utc)
    day_start = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
    day_end = datetime(2026, 12, 17, 11, 0, tzinfo=timezone.utc)
    booked = [(datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc), datetime(2026, 12, 17, 10, 30, tzinfo=timezone.utc))]
    slots = generate_slots(day_start, day_end, 30, booked, now)
    assert slots == [datetime(2026, 12, 17, 10, 30, tzinfo=timezone.utc)]


# 11. Back-to-back overlap allowed
def test_slots_back_to_back_allowed():
    now = datetime(2026, 12, 17, 8, 0, tzinfo=timezone.utc)
    day_start = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
    day_end = datetime(2026, 12, 17, 11, 0, tzinfo=timezone.utc)
    booked = [(datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc), datetime(2026, 12, 17, 10, 30, tzinfo=timezone.utc))]
    slots = generate_slots(day_start, day_end, 30, booked, now)
    assert slots == [datetime(2026, 12, 17, 10, 30, tzinfo=timezone.utc)]
