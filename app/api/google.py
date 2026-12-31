"""M7 Step 7: Google OAuth callback — web aur mobile ka ek hi raasta.

State signed hai (business/admin/return/service bandhe), isliye
callback par login session ki zaroorat nahi aur doosre business
ka connection koi apne naam nahi kar sakta. Token is jawab me
kabhi nahi jata — web par Settings redirect, mobile par app me
wapas jane wala saaf page.
"""
from __future__ import annotations

import html
import logging
from urllib.parse import quote_plus

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.connection import get_db
from app.services.google_connect import (
    GoogleError,
    complete_google_connect,
    verify_oauth_state,
)

router = APIRouter(prefix="/api/google", tags=["google"])
log = logging.getLogger(__name__)


def _mobile_page(ok: bool, message: str) -> HTMLResponse:
    # Simple English page. Deep link scheme app.json se hai
    # ("scheme": "whatsappaiemployee") — installed APK/dev build me
    # khulega. Expo Go custom scheme register nahi karta, isliye
    # neeche saaf fallback note hai: app khud khol lo.
    if ok:
        title = "Google connected"
        body = "Your Sheet and Calendar will now update with every booking."
        icon_bg, icon = "#E6F4EA", "&#10003;"
        icon_color = "#137333"
    else:
        title = "Google not connected"
        body = ("Something went wrong. Please go back to the app "
                "and try again from Settings.")
        icon_bg, icon = "#FCE8E6", "&#33;"
        icon_color = "#A50E0E"
    return HTMLResponse(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{html.escape(title)}</title></head>"
        "<body style=\"margin:0;font-family:-apple-system,'Segoe UI',Roboto,"
        "sans-serif;background:#F5FAFF;color:#0F2A50\">"
        "<main style=\"min-height:100vh;display:flex;align-items:center;"
        "justify-content:center;padding:20px;box-sizing:border-box\">"
        "<section style=\"width:100%;max-width:400px;background:#fff;"
        "border:1px solid #DCEBF8;border-radius:20px;padding:28px 24px;"
        "text-align:center;box-shadow:0 8px 28px rgba(15,42,80,.08);"
        "box-sizing:border-box\">"
        f"<div style=\"width:64px;height:64px;margin:0 auto 16px;"
        f"border-radius:50%;background:{icon_bg};color:{icon_color};"
        "font-size:32px;line-height:64px;font-weight:700\">"
        f"{icon}</div>"
        f"<h1 style=\"margin:0 0 8px;font-size:24px;line-height:1.25\">"
        f"{html.escape(title)}</h1>"
        f"<p style=\"margin:0 0 22px;font-size:15px;line-height:1.55;"
        f"color:#3D5A80\">{html.escape(body)}</p>"
        "<a href=\"whatsappaiemployee://google-connected\" "
        "style=\"display:block;padding:14px 20px;background:#1D7FE0;"
        "color:#fff;border-radius:12px;text-decoration:none;"
        "font-size:16px;font-weight:600\">Back to app</a>"
        "<p style=\"margin:16px 0 0;font-size:13px;line-height:1.5;"
        "color:#6B87A8\">If the app does not open, open WhatsApp AI OS "
        "yourself and check Settings. It will show Connected.</p>"
        "</section></main></body></html>"
    )


@router.get("/callback")
async def google_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    settings = get_settings()
    try:
        # State session se bandha ho to wahi cookie session
        # callback par bhi chahiye; nonce single-use hai, wahi
        # link dobara nahi chalega.
        payload = verify_oauth_state(
            state or "", settings=settings,
            session_fingerprint=request.cookies.get(
                "access_token"))
    except GoogleError as exc:
        return _mobile_page(False, exc.message)
    return_to = payload.get("return_to")
    if error or not code:
        message = "Google par Allow nahi hua. Settings se dobara try karo."
        if return_to == "web":
            return RedirectResponse(
                url=f"/dashboard/settings?err={quote_plus(message)}"
                    "#google-connect",
                status_code=303)
        return _mobile_page(False, message)
    try:
        await complete_google_connect(
            db, code=code, state_payload=payload, settings=settings)
    except GoogleError as exc:
        if return_to == "web":
            return RedirectResponse(
                url=f"/dashboard/settings?err={quote_plus(exc.message)}"
                    "#google-connect",
                status_code=303)
        return _mobile_page(False, exc.message)
    except Exception:
        log.exception("google callback fail")
        message = "Google connect me dikkat aayi. Settings se dobara try karo."
        if return_to == "web":
            return RedirectResponse(
                url=f"/dashboard/settings?err={quote_plus(message)}"
                    "#google-connect",
                status_code=303)
        return _mobile_page(False, message)
    if return_to == "web":
        return RedirectResponse(
            url="/dashboard/settings?msg="
                + quote_plus("Google connected")
                + "#google-connect",
            status_code=303)
    return _mobile_page(
        True, "Your Sheet and Calendar will now update with every booking.")
