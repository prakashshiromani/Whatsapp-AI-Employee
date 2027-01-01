"""M7 Step 5: Expo push notifications bhejna.

Notification row bante hi (models.py ke producers) commit ke baad
yahan se push jata hai. Push best-effort hai: fail ho to sirf log,
asal kaam (booking/approval) kabhi nahi rukta.

Expo Push API: POST https://exp.host/--/api/v2/push/send
Ek request me zyada se zyada 100 messages. Ticket me
DeviceNotRegistered aaye to wo token DB se saaf kar do — device
ab push nahi le sakta (app uninstall / permission band).
"""
from __future__ import annotations

import os
import threading
from typing import Any, Callable

import httpx
from sqlalchemy import text

EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"
EXPO_RECEIPTS_URL = "https://exp.host/--/api/v2/push/getReceipts"
MAX_MESSAGES_PER_REQUEST = 100


def push_enabled() -> bool:
    """EXPO_PUSH_ENABLED=0 par push band (tests/local ke liye)."""
    return os.environ.get("EXPO_PUSH_ENABLED", "1").strip() not in (
        "0", "false", "False", "",
    )


def _headers() -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
        "Content-Type": "application/json",
    }
    # Expo dashboard me enhanced push security on ho to access
    # token env se aayega; bina uske bhi API chalti hai.
    access_token = os.environ.get("EXPO_ACCESS_TOKEN", "").strip()
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    return headers


def build_messages(
    tokens: list[str], *, title: str, body: str, data: dict[str, Any]
) -> list[dict[str, Any]]:
    return [
        {
            "to": token,
            "title": title,
            "body": body or "",
            "data": data,
            "channelId": "default",
            "priority": "high",
            "sound": "default",
        }
        for token in tokens
    ]


def send_expo_push(
    messages: list[dict[str, Any]],
    *,
    client_factory: Callable[..., Any] | None = None,
) -> list[str]:
    """Messages bhejo; DeviceNotRegistered wale tokens wapas karo.

    Network/HTTP fail par exception upar nahi jayega — khaali list
    aur log. Ticket ok ka matlab sirf Expo ne le liya, delivery
    ki guarantee nahi (receipts 15 min baad check hote hain).
    """
    if not messages:
        return []
    factory = client_factory or (lambda: httpx.Client(timeout=10.0))
    invalid: list[str] = []
    ticket_ids: list[str] = []
    try:
        with factory() as client:
            for start in range(0, len(messages), MAX_MESSAGES_PER_REQUEST):
                chunk = messages[start:start + MAX_MESSAGES_PER_REQUEST]
                response = client.post(
                    EXPO_PUSH_URL, json=chunk, headers=_headers()
                )
                if response.status_code >= 400:
                    print(
                        f"expo push HTTP {response.status_code} "
                        f"messages={len(chunk)}",
                        flush=True,
                    )
                    continue
                tickets = (response.json() or {}).get("data") or []
                for message, ticket in zip(chunk, tickets):
                    if not isinstance(ticket, dict):
                        continue
                    if ticket.get("status") == "ok" and ticket.get("id"):
                        ticket_ids.append(str(ticket["id"]))
                    if ticket.get("status") == "error":
                        error = (ticket.get("details") or {}).get("error")
                        if error == "DeviceNotRegistered":
                            invalid.append(str(message["to"]))
                        else:
                            print(
                                f"expo push ticket error={error}",
                                flush=True,
                            )
    except Exception as exc:  # push best-effort hai
        print(
            f"expo push fail error_class={type(exc).__name__}",
            flush=True,
        )
    if ticket_ids:
        # Ticket ok = Expo ne le liya, delivery nahi. Asal error
        # receipt me aata hai (~15 min) — bina iske band-app push
        # fail hone ki wajah kabhi dikhegi hi nahi. Sirf error
        # code log hoga, token kabhi nahi.
        print(f"expo push tickets_ok={len(ticket_ids)}", flush=True)
        timer = threading.Timer(
            900.0, check_push_receipts, args=(ticket_ids,)
        )
        timer.daemon = True
        timer.start()
    return invalid


def check_push_receipts(
    ticket_ids: list[str],
    *,
    client_factory: Callable[..., Any] | None = None,
) -> None:
    """Receipt error log karo (InvalidCredentials /
    MismatchSenderId / DeviceNotRegistered). Token log nahi."""
    if not ticket_ids:
        return
    factory = client_factory or (lambda: httpx.Client(timeout=10.0))
    try:
        with factory() as client:
            response = client.post(
                EXPO_RECEIPTS_URL,
                json={"ids": ticket_ids},
                headers=_headers(),
            )
            if response.status_code >= 400:
                print(
                    f"expo receipts HTTP {response.status_code}",
                    flush=True,
                )
                return
            receipts = (response.json() or {}).get("data") or {}
            for receipt in receipts.values():
                if not isinstance(receipt, dict):
                    continue
                if receipt.get("status") == "error":
                    error = (receipt.get("details") or {}).get("error")
                    print(
                        f"expo push receipt error={error}", flush=True
                    )
            print(
                f"expo push receipts_checked={len(receipts)}",
                flush=True,
            )
    except Exception as exc:  # best-effort, kabhi crash nahi
        print(
            f"expo receipts fail error_class={type(exc).__name__}",
            flush=True,
        )


def _tokens_for_business(connection: Any, business_id: int) -> list[str]:
    rows = connection.execute(
        text(
            "SELECT ms.expo_push_token FROM mobile_sessions ms "
            "JOIN admin_users au ON au.id = ms.admin_user_id "
            "WHERE ms.business_id = :bid AND au.role = 'owner' "
            "AND ms.expo_push_token IS NOT NULL "
            "AND ms.revoked_at IS NULL AND ms.expires_at > now()"
        ),
        {"bid": int(business_id)},
    ).scalars().all()
    # Ek hi device do session me ho to ek hi push jaye.
    return list(dict.fromkeys(str(t) for t in rows if t))


def _clear_invalid_tokens(connection: Any, tokens: list[str]) -> None:
    if not tokens:
        return
    connection.execute(
        text(
            "UPDATE mobile_sessions SET expo_push_token = NULL, "
            "push_platform = NULL, push_updated_at = NULL "
            "WHERE expo_push_token = ANY(:tokens)"
        ),
        {"tokens": tokens},
    )
    connection.commit()


def dispatch_push_notifications(engine: Any, pending: list[dict[str, Any]]) -> None:
    """Commit ke baad thread me chalta hai (models.py bulata hai).

    pending: [{business_id, type, title, body, link}, ...]
    """
    if not pending or not push_enabled():
        return
    try:
        with engine.connect() as connection:
            for item in pending:
                tokens = _tokens_for_business(
                    connection, int(item["business_id"])
                )
                connection.rollback()  # select wala transaction band
                if not tokens:
                    # Token hi nahi gaya to push chup-chaap gayab
                    # hota tha — ab log me saaf dikhega.
                    print(
                        "expo push no_token "
                        f"business_id={int(item['business_id'])}",
                        flush=True,
                    )
                    continue
                messages = build_messages(
                    tokens,
                    title=str(item.get("title") or ""),
                    body=str(item.get("body") or ""),
                    data={
                        "type": str(item.get("type") or ""),
                        "link": str(item.get("link") or ""),
                        "business_id": int(item["business_id"]),
                    },
                )
                invalid = send_expo_push(messages)
                if invalid:
                    _clear_invalid_tokens(connection, invalid)
    except Exception as exc:  # push kabhi asal kaam nahi rokega
        print(
            f"push dispatch fail error_class={type(exc).__name__}",
            flush=True,
        )
