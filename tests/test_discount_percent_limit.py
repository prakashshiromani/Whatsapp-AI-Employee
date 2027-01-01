"""Discount limit percent niyam (Shivam ka faisla, 1 Jan 2027).

Purani flat ₹500 limit khatarnak thi: Haircut ₹500 ka hai, koi
₹200-300 discount maange to bot limit ke andar samajhkar khud
approve kar deta — seedha loss. Ab limit percent me hai (default
10%, hadd 50%, stepper 5-5%): maanga gaya discount total ke
percent me badalkar code compare karta hai, LLM nahi. Customer
ko percent kabhi nahi dikhta, sirf rupaye.

Pure pytest functions — DB nahi, import par koi stub nahi.
"""
from types import SimpleNamespace

from app.services.approval import (
    DEFAULT_DISCOUNT_LIMIT_PERCENT,
    MAX_DISCOUNT_LIMIT_PERCENT,
    detect_counter_offer,
    detect_discount_request,
    detect_order_discount_request,
    discount_limit_percent,
    discount_needs_approval,
)


def _biz(settings):
    return SimpleNamespace(settings=settings)


class _Haircut:
    id = 1
    name = "Haircut"
    price_inr = 500
    offer_price_inr = None


class _Keratin:
    id = 4
    name = "Keratin"
    price_inr = 2000
    offer_price_inr = None


def test_default_limit_10_percent():
    assert DEFAULT_DISCOUNT_LIMIT_PERCENT == 10
    assert MAX_DISCOUNT_LIMIT_PERCENT == 50
    assert discount_limit_percent(_biz({})) == 10
    assert discount_limit_percent(_biz(None)) == 10
    assert discount_limit_percent(_biz({"ai": {}})) == 10


def test_purani_rupee_key_ignore_500_percent_kabhi_nahi():
    # Purani setting ₹500 bachi ho to bhi limit default 10% hi
    # rahegi — 500 kabhi percent bankar nahi padhega.
    biz = _biz({"ai": {"discount_limit_inr": 500}})
    assert discount_limit_percent(biz) == 10


def test_percent_value_hadd_aur_galat_value():
    assert discount_limit_percent(
        _biz({"ai": {"discount_limit_percent": 15}})) == 15
    assert discount_limit_percent(
        _biz({"ai": {"discount_limit_percent": 0}})) == 0
    # Hadd 50%: isse upar ki value 50 par rukegi.
    assert discount_limit_percent(
        _biz({"ai": {"discount_limit_percent": 500}})) == 50
    assert discount_limit_percent(
        _biz({"ai": {"discount_limit_percent": -5}})) == 0
    assert discount_limit_percent(
        _biz({"ai": {"discount_limit_percent": "galat"}})) == 10


def test_haircut_300_discount_auto_approve_nahi():
    # Asal wajah: Haircut ₹500 par ₹300 discount = 60% — purani
    # ₹500 limit me auto ho jata tha, ab approval jayega.
    req = detect_discount_request(
        "Haircut par 300 discount do", [_Haircut()], limit_percent=10)
    assert req is not None, req
    assert req["discount_inr"] == 300
    assert req["final_price_inr"] == 200
    assert req["needs_approval"] is True


def test_keratin_1800_auto_haan_1500_approval():
    # Keratin ₹2,000: ₹1,800 = ₹200 discount = 10% limit ke andar,
    # bot khud haan. ₹1,500 = ₹500 discount = 25%, approval.
    req = detect_counter_offer(
        "1800 me kar do", service_id=4, service_name="Keratin",
        price_inr=2000, limit_percent=10, allow_bare=True)
    assert req is not None, req
    assert req["discount_inr"] == 200
    assert req["final_price_inr"] == 1800
    assert req["needs_approval"] is False

    req = detect_counter_offer(
        "1500 me kar do", service_id=4, service_name="Keratin",
        price_inr=2000, limit_percent=10, allow_bare=True)
    assert req is not None, req
    assert req["discount_inr"] == 500
    assert req["final_price_inr"] == 1500
    assert req["needs_approval"] is True


def test_order_total_par_percent():
    items = [
        {"service_id": 4, "name": "Keratin", "price_inr": 2000},
        {"service_id": 5, "name": "Hair Spa", "price_inr": 1000},
    ]
    # Total ₹3,000 ka 10% = ₹300: ₹300 andar, ₹400 bahar.
    req = detect_order_discount_request(
        "300 kam kar do", items=items, limit_percent=10)
    assert req is not None and req["needs_approval"] is False, req
    req = detect_order_discount_request(
        "400 kam kar do", items=items, limit_percent=10)
    assert req is not None and req["needs_approval"] is True, req


def test_limit_zero_par_har_discount_approval():
    assert discount_needs_approval(2000, 1, 0) is True
    assert discount_needs_approval(2000, 0, 0) is False


def test_pachaas_percent_se_upar_hamesha_approval():
    # Owner limit 50% rakhe tab bhi 50% se zyada discount aur
    # poori keemat ke barabar (free) approval se hi hoga.
    assert discount_needs_approval(500, 250, 50) is False
    assert discount_needs_approval(500, 300, 50) is True
    assert discount_needs_approval(500, 500, 50) is True


def test_detect_result_me_percent_nahi():
    # Customer ko percent kabhi nahi dikhna chahiye — detect
    # result me percent wala koi field hi nahi hai.
    req = detect_discount_request(
        "Keratin par 200 discount do", [_Keratin()], limit_percent=10)
    assert req is not None, req
    assert req["needs_approval"] is False
    assert not any("percent" in k or "pct" in k for k in req), req
