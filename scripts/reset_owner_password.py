"""Owner password reset: admin_users row ka password_hash badlo.

Usage (project root se, PowerShell):
    $env:DATABASE_URL = "<Neon URL apne Notepad se>"
    ..\\.venv\\Scripts\\python.exe scripts\\reset_owner_password.py --dry-run
    ..\\.venv\\Scripts\\python.exe scripts\\reset_owner_password.py
    Remove-Item Env:DATABASE_URL

- Naya password terminal me chhupa hua (getpass) do baar manga jata hai.
  Password argument/env/chat me kabhi nahi aata, print/log bhi nahi hota.
- DATABASE_URL sirf env se aata hai, kabhi print nahi hota.
- Hash wahi helper banata hai jo web/mobile login verify karta hai:
  pwdlib PasswordHash.recommended() (app/api/dashboard.py, app/api/mobile.py).
- Saath me login rate-limit counter (rate_limit_counters, key login:<ip_hash>)
  saaf hota hai taaki 15-minute lock khul jaye, aur us user ke saare
  mobile_sessions delete hote hain taaki purane token na chalein.
- Bookings/services/WhatsApp jod ko haath nahi lagta.
- --dry-run: sirf row milna check karta hai, password nahi mangta,
  kuch badalta nahi.
"""

import argparse
import asyncio
import getpass
import os
import sys

import asyncpg
from pwdlib import PasswordHash

MIN_PASSWORD_LEN = 8

FIND_USER_QUERY = """
SELECT a.id, a.username, a.role, b.name AS business_name
FROM admin_users a
LEFT JOIN businesses b ON b.id = a.business_id
WHERE lower(a.username) = lower($1)
"""


def _database_url() -> str | None:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        print("DATABASE_URL set nahi hai. Pehle terminal me set karo:")
        print('  $env:DATABASE_URL = "<Neon URL>"')
        return None
    if "neon.tech" not in url:
        # cloud-migrate.ps1 wala hi pattern: local DB par galti rokne ke liye
        # chetaavni + confirm. URL kabhi print nahi hota.
        print("CHETAAVNI: URL me neon.tech nahi hai. Ye local database ho sakta hai!")
        confirm = input("Phir bhi chalana hai? (haan/na) ").strip().lower()
        if confirm not in ("haan", "yes", "y"):
            print("Band kar diya. Kuch nahi badla.")
            return None
    return url


def _ask_new_password() -> str | None:
    password = getpass.getpass("Naya password likho (dikhega nahi): ")
    if len(password) < MIN_PASSWORD_LEN:
        print(f"Password kam se kam {MIN_PASSWORD_LEN} akshar ka rakho. Kuch nahi badla.")
        return None
    again = getpass.getpass("Wahi password dobara likho: ")
    if password != again:
        print("Dono password match nahi hue. Kuch nahi badla.")
        return None
    return password


async def main() -> int:
    parser = argparse.ArgumentParser(description="Owner password reset")
    parser.add_argument(
        "username",
        nargs="?",
        default="owner",
        help="username (default: owner)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="sirf row milna check karo, kuch badlo mat",
    )
    args = parser.parse_args()
    username = args.username.strip()
    if not username:
        print("Username khaali hai. Kuch nahi badla.")
        return 1

    url = _database_url()
    if url is None:
        return 1
    dsn = url.replace("postgresql+asyncpg://", "postgresql://", 1)

    try:
        conn = await asyncpg.connect(dsn)
    except Exception as exc:  # URL/password error me kabhi mat dikhao
        print(f"Database se jud nahi paya ({type(exc).__name__}).")
        print("DATABASE_URL sahi hai ya nahi, check karke dobara chalao.")
        return 1

    try:
        row = await conn.fetchrow(FIND_USER_QUERY, username)
        if row is None:
            print(f"Username '{username}' database me mila hi nahi. Kuch nahi badla.")
            return 1

        if args.dry_run:
            print(f"Row mil gayi: username={row['username']}, role={row['role']}, "
                  f"business={row['business_name'] or '-'}")
            print("Dry-run hai, kuch badla nahi. Asal reset ke liye bina "
                  "--dry-run chalao.")
            return 0

        password = _ask_new_password()
        if password is None:
            return 1
        password_hash = PasswordHash.recommended().hash(password)
        del password

        async with conn.transaction():
            # Audit-3: token_version bhi badhao — warna emergency
            # reset ke baad purana web cookie/bearer token (7 din
            # tak) chalta rahega, sirf mobile session marega.
            await conn.execute(
                "UPDATE admin_users SET password_hash = $1, "
                "token_version = token_version + 1 WHERE id = $2",
                password_hash,
                row["id"],
            )
            # Login lock counter per-IP hota hai (key login:<ip_hash>,
            # app/api/auth.py); phone ka IP yahan pata nahi, isliye saare
            # login counter saaf — ye sirf 15-minute ki galat-koshish
            # ginti hai, koi data nahi.
            await conn.execute(
                "DELETE FROM rate_limit_counters WHERE key LIKE 'login:%'"
            )
            await conn.execute(
                "DELETE FROM mobile_sessions WHERE admin_user_id = $1",
                row["id"],
            )

        print(f"Username: {row['username']}")
        if row["business_name"]:
            print(f"Business: {row['business_name']}")
        print("Password reset ho gaya. Login lock, purane mobile "
              "session aur purane web/bearer token (token_version) "
              "bhi saaf ho gaye.")
        return 0
    except Exception as exc:  # URL/password error me kabhi mat dikhao
        print(f"Ruk gaya ({type(exc).__name__}). Kuch pakka badla nahi, "
              "dobara try karo ya error ka naam batao.")
        return 1
    finally:
        await conn.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
