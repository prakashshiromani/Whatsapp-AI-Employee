"""Home strip vs Test Chat failed count ek hi sach (2026-12-31).

Bug: Home failed Job gin raha tha, Test Chat failed Message —
Home par "2 messages failed" aur Test Chat me "0 failed" ek saath
dikha. Strip resend ki baat karti hai, isliye count failed
outbound Message ka hoga, teeno jagah (Home/Test Chat/Settings)
ek hi helper se.
"""
from pathlib import Path

SRC = (Path(__file__).resolve().parents[1] / "app" / "api"
       / "mobile.py").read_text(encoding="utf-8")


def test_home_failed_job_nahi_message_ginta_hai():
    assert "Job.status == \"failed\"" not in SRC
    assert "failed_jobs = await _failed_messages_count(db, ctx.biz.id)" in SRC


def test_helper_wahi_shartein_jo_failed_list_ki():
    helper = SRC.split("async def _failed_messages_count")[1].split(
        "async def _failed_messages_payload")[0]
    assert 'Message.direction == "out"' in helper
    assert 'Message.status == "failed"' in helper
    assert "Conversation.is_test.is_not(True)" in helper
    assert "Customer.business_id == biz_id" in helper
    assert ".limit(" not in helper  # 20 se zyada par bhi asal count


def test_teeno_jagah_ek_helper():
    # Home + Test Chat + resend (2) + Settings (2 field) >= 5 call
    assert SRC.count("await _failed_messages_count(db,") >= 5
    assert '"failed_count": len(failed)' not in SRC
    assert '"failed_count": len(failed_after)' not in SRC
