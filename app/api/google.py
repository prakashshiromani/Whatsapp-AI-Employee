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
    title = "Google connect ho gaya" if ok else "Google connect nahi hua"
    return HTMLResponse(
        "<!doctype html><html lang=\"hi\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{html.escape(title)}</title></head>"
        "<body style=\"font-family:sans-serif;padding:32px;text-align:center\">"
        f"<h1>{html.escape(title)}</h1>"
        f"<p>{html.escape(message)}</p>"
        "<p><a href=\"whatsappaiemployee://google-connected\" "
        "style=\"display:inline-block;padding:12px 20px;background:#1D7FE0;"
        "color:#fff;border-radius:12px;text-decoration:none\">"
        "App me wapas jao</a></p>"
        "<p>App khulkar Settings me Connected dikhega.</p>"
        "</body></html>"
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
                + quote_plus("Google connect ho gaya")
                + "#google-connect",
            status_code=303)
    return _mobile_page(
        True, "Sheet aur Calendar ab booking ke saath apne aap update honge.")
