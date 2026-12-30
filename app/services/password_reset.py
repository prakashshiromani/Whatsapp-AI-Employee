"""Password self-reset (email) — Audit3 hissa D.

Pehle owner password bhool jaye to sirf server par script chalana
padta tha. Ab email wala raasta hai, in sharton ke saath:

- Token: 32-byte random, DB me sirf sha256 hash, 30 minute expiry,
  ek baar use (use hote hi saare token band), naya maangne par
  purana token band.
- Reset safal hote hi token_version +1 (purana web cookie/bearer
  marega) aur saare mobile session revoke — purana session band.
- Jawab hamesha ek jaisa ("email bheja gaya hai agar account hai")
  taaki username/email ka hona pata na chale.
- Email provider env se: EMAIL_PROVIDER=resend|sendgrid|smtp.
  Key/from na ho to email NAHI jayega aur log me saaf warning
  aayegi — jhootha "bhej diya" owner ko kabhi nahi dikhega isliye
  endpoint ka jawab generic rehta hai, par server log sach bolta
  hai. Provider key bahar ke account ka kaam hai (CHANGES list).
- Reset link APP_BASE_URL env se banta hai; na ho to token code
  email me jata hai jo app/web ke reset form me dalega.

Table/column migration audit3d_20261230 se aate hain:
admin_users.email (nullable), password_reset_tokens.
Yahan raw SQL hai taaki models.py (hissa C wala) na chhuna pade;
merge par model me email column jodna sirf safai hai, lazmi nahi.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import secrets
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

TOKEN_TTL_MINUTES = 30
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def valid_email(raw: str | None) -> str | None:
    email = (raw or "").strip().lower()
    if len(email) > 254 or not _EMAIL_RE.match(email):
        return None
    return email


def make_token() -> tuple[str, str]:
    """(asal token jo email me jayega, hash jo DB me rahega)."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def token_expired(expires_at: datetime | None,
                  now: datetime | None = None) -> bool:
    if expires_at is None:
        return True
    moment = now or datetime.now(timezone.utc)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= moment


def email_provider_status(env: dict[str, str] | None = None) -> tuple[bool, str]:
    """(taiyaar hai?, saaf wajah) — config check, crash kabhi nahi."""
    source = env if env is not None else os.environ
    provider = (source.get("EMAIL_PROVIDER") or "").strip().lower()
    if not provider:
        return False, "EMAIL_PROVIDER set nahi hai (resend/sendgrid/smtp)"
    if provider not in ("resend", "sendgrid", "smtp"):
        return False, f"EMAIL_PROVIDER '{provider}' pehchana nahi gaya"
    if not (source.get("EMAIL_FROM") or "").strip():
        return False, "EMAIL_FROM set nahi hai"
    if provider == "resend" and not (source.get("RESEND_API_KEY") or "").strip():
        return False, "RESEND_API_KEY set nahi hai"
    if provider == "sendgrid" and not (source.get("SENDGRID_API_KEY") or "").strip():
        return False, "SENDGRID_API_KEY set nahi hai"
    if provider == "smtp" and not (source.get("SMTP_HOST") or "").strip():
        return False, "SMTP_HOST set nahi hai"
    return True, provider


def reset_link(token: str, env: dict[str, str] | None = None) -> str:
    source = env if env is not None else os.environ
    base = (source.get("APP_BASE_URL") or "").strip().rstrip("/")
    if base:
        return f"{base}/dashboard/reset-password?token={token}"
    return token


async def _send_email(to_email: str, subject: str, body: str) -> bool:
    ready, detail = email_provider_status()
    if not ready:
        logger.warning("password reset email nahi gaya: %s", detail)
        return False
    provider = detail
    sender = os.environ["EMAIL_FROM"].strip()
    try:
        if provider in ("resend", "sendgrid"):
            import httpx

            if provider == "resend":
                url = "https://api.resend.com/emails"
                headers = {"Authorization": f"Bearer {os.environ['RESEND_API_KEY']}"}
                payload = {"from": sender, "to": [to_email],
                           "subject": subject, "text": body}
            else:
                url = "https://api.sendgrid.com/v3/mail/send"
                headers = {"Authorization": f"Bearer {os.environ['SENDGRID_API_KEY']}"}
                payload = {
                    "personalizations": [{"to": [{"email": to_email}]}],
                    "from": {"email": sender},
                    "subject": subject,
                    "content": [{"type": "text/plain", "value": body}],
                }
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
            if resp.status_code >= 400:
                logger.warning(
                    "password reset email provider %s ne %s diya",
                    provider, resp.status_code)
                return False
            return True
        # smtp — blocking hai, thread me chalao taaki event loop na ruke.
        def _smtp_send() -> None:
            msg = EmailMessage()
            msg["From"] = sender
            msg["To"] = to_email
            msg["Subject"] = subject
            msg.set_content(body)
            host = os.environ["SMTP_HOST"].strip()
            port = int(os.environ.get("SMTP_PORT") or "587")
            with smtplib.SMTP(host, port, timeout=10) as smtp:
                if os.environ.get("SMTP_STARTTLS", "1") != "0":
                    smtp.starttls()
                user = (os.environ.get("SMTP_USER") or "").strip()
                if user:
                    smtp.login(user, os.environ.get("SMTP_PASSWORD") or "")
                smtp.send_message(msg)

        await asyncio.to_thread(_smtp_send)
        return True
    except Exception:
        logger.exception("password reset email bhejna fail (%s)", provider)
        return False


async def request_password_reset(db: AsyncSession, identifier: str) -> None:
    """Username ya email — account mile aur email set ho tabhi token
    banta/bhejta hai. Caller hamesha generic jawab deta hai."""
    ident = (identifier or "").strip().lower()
    if not ident:
        return
    row = (
        await db.execute(
            text(
                "SELECT id, email FROM admin_users "
                "WHERE lower(username) = :ident OR lower(email) = :ident "
                "LIMIT 1"
            ),
            {"ident": ident},
        )
    ).first()
    if row is None:
        return
    admin_id, email = int(row[0]), valid_email(row[1])
    if not email:
        logger.warning(
            "password reset maanga gaya par admin %s ka email set nahi",
            admin_id)
        return
    token, token_hash = make_token()
    now = datetime.now(timezone.utc)
    # Naya token = purane saare band (ek samay ek hi zinda link).
    await db.execute(
        text("UPDATE password_reset_tokens SET used_at = :now "
             "WHERE admin_user_id = :aid AND used_at IS NULL"),
        {"now": now, "aid": admin_id},
    )
    await db.execute(
        text(
            "INSERT INTO password_reset_tokens "
            "(admin_user_id, token_hash, expires_at, created_at) "
            "VALUES (:aid, :hash, :exp, :now)"
        ),
        {"aid": admin_id, "hash": token_hash,
         "exp": now + timedelta(minutes=TOKEN_TTL_MINUTES), "now": now},
    )
    await db.commit()
    link = reset_link(token)
    body = (
        "Namaste,\n\n"
        "Aapke account ka password reset maanga gaya hai.\n"
        f"Reset link/code ({TOKEN_TTL_MINUTES} minute ke liye): {link}\n\n"
        "Agar ye aapne nahi maanga to is email ko chhod dein — "
        "password nahi badlega.\n"
    )
    await _send_email(email, "Password reset", body)


async def consume_password_reset(
    db: AsyncSession, token: str, new_password_hash: str
) -> bool:
    """Token sahi/taaza ho to password badlo + purane session band.
    Ek hi transaction: token use, password, token_version, mobile
    session revoke. Galat/expired/use-shuda token par False."""
    if not token or not new_password_hash:
        return False
    now = datetime.now(timezone.utc)
    row = (
        await db.execute(
            text(
                "SELECT id, admin_user_id, expires_at "
                "FROM password_reset_tokens "
                "WHERE token_hash = :hash AND used_at IS NULL "
                "FOR UPDATE"
            ),
            {"hash": hash_token(token)},
        )
    ).first()
    if row is None or token_expired(row[2], now):
        await db.rollback()
        return False
    token_id, admin_id = int(row[0]), int(row[1])
    await db.execute(
        text("UPDATE password_reset_tokens SET used_at = :now "
             "WHERE admin_user_id = :aid AND used_at IS NULL"),
        {"now": now, "aid": admin_id},
    )
    await db.execute(
        text(
            "UPDATE admin_users SET password_hash = :hash, "
            "token_version = token_version + 1 WHERE id = :aid"
        ),
        {"hash": new_password_hash, "aid": admin_id},
    )
    # Purana session band: mobile refresh token bhi marega.
    await db.execute(
        text(
            "UPDATE mobile_sessions SET revoked_at = :now, "
            "expo_push_token = NULL "
            "WHERE admin_user_id = :aid AND revoked_at IS NULL"
        ),
        {"now": now, "aid": admin_id},
    )
    _ = token_id
    await db.commit()
    return True
