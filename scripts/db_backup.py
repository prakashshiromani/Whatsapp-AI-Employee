"""DB backup / restore / verify — Audit3 hissa D.

Chalana (PC/server par, yahan test me nahi chala):
    python scripts/db_backup.py backup [--dir backups] [--keep 14]
    python scripts/db_backup.py verify backups/<file>.dump
    python scripts/db_backup.py restore backups/<file>.dump --yes

Niyam:
- DATABASE_URL sirf env se; URL kabhi print/log nahi hota (password
  usi me hota hai). pg_dump/pg_restore ko URL argument me nahi,
  PG* env me tod kar diya jata hai taaki process list me bhi na dikhe.
- Backup custom format (-Fc) + saath me .sha256 manifest. Verify
  pehle hash, phir pg_restore --list se dump padhna jaanchta hai.
- Restore bina --yes nahi chalega, aur hash mismatch par rukega.
  Restore se pehle maujooda DB ka safety backup khud banta hai
  (--no-safety-backup se band, jaan-boojh kar hi use karo).
- Retention: --keep N se purane backup (sirf is script ke naam
  wale) delete hote hain; haath se rakhi file kabhi nahi udti.
- Neon/Render par pg_dump ka version server se purana ho to
  pg_dump saaf error dega — wahi message dikhega, chup nahi.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

PREFIX = "wa-backup-"
_NAME_RE = re.compile(r"^wa-backup-\d{8}-\d{6}\.dump$")


def pg_env_from_url(url: str) -> dict[str, str]:
    """DATABASE_URL -> PG* env (password argv me kabhi nahi)."""
    raw = (url or "").strip().strip('"').strip("'")
    if not raw:
        raise ValueError("DATABASE_URL env set nahi hai")
    parts = urlsplit(raw)
    if parts.scheme not in ("postgres", "postgresql", "postgresql+asyncpg"):
        raise ValueError("DATABASE_URL postgres wala nahi lagta")
    db = (parts.path or "/").lstrip("/")
    if not db:
        raise ValueError("DATABASE_URL me database naam nahi hai")
    env = {
        "PGHOST": parts.hostname or "localhost",
        "PGPORT": str(parts.port or 5432),
        "PGDATABASE": unquote(db),
        "PGUSER": unquote(parts.username or "postgres"),
    }
    if parts.password:
        env["PGPASSWORD"] = unquote(parts.password)
    # Neon jaisi jagah sslmode=require aata hai; libpq wahi samajhta hai.
    if "sslmode=require" in (parts.query or "") or (
        parts.hostname and "neon.tech" in parts.hostname
    ):
        env["PGSSLMODE"] = "require"
    return env


def backup_filename(now: datetime | None = None) -> str:
    moment = now or datetime.now(timezone.utc)
    return moment.strftime(PREFIX + "%Y%m%d-%H%M%S.dump")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_manifest(dump: Path) -> Path:
    manifest = dump.with_suffix(dump.suffix + ".sha256")
    manifest.write_text(
        f"{sha256_file(dump)}  {dump.name}\n", encoding="utf-8")
    return manifest


def verify_manifest(dump: Path) -> bool:
    manifest = dump.with_suffix(dump.suffix + ".sha256")
    if not manifest.exists():
        return False
    expected = manifest.read_text(encoding="utf-8").split()[0].strip().lower()
    return bool(expected) and expected == sha256_file(dump)


def prune_old(directory: Path, keep: int) -> list[Path]:
    """Sirf is script ke naam wale purane backup hatao."""
    if keep < 1:
        raise ValueError("--keep kam se kam 1 rakho")
    files = sorted(
        (p for p in directory.glob(PREFIX + "*.dump")
         if _NAME_RE.match(p.name)),
        key=lambda p: p.name, reverse=True)
    removed: list[Path] = []
    for old in files[keep:]:
        old.unlink(missing_ok=True)
        old.with_suffix(old.suffix + ".sha256").unlink(missing_ok=True)
        removed.append(old)
    return removed


def _run(cmd: list[str], env: dict[str, str]) -> None:
    full_env = {**os.environ, **env}
    proc = subprocess.run(cmd, env=full_env, capture_output=True, text=True)
    if proc.returncode != 0:
        # stderr me URL/password nahi hota (PG* env se gaya tha).
        raise RuntimeError(
            f"{cmd[0]} fail (exit {proc.returncode}): "
            f"{(proc.stderr or proc.stdout or '').strip()[:500]}")


def do_backup(directory: Path, keep: int, env: dict[str, str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    dump = directory / backup_filename()
    if dump.exists():
        raise RuntimeError(f"{dump.name} pehle se hai, ek second ruko")
    _run(["pg_dump", "-Fc", "--no-owner", "--no-privileges",
          "-f", str(dump)], env)
    if not dump.exists() or dump.stat().st_size == 0:
        raise RuntimeError("pg_dump ke baad file khaali hai — backup nahi bana")
    write_manifest(dump)
    removed = prune_old(directory, keep)
    print(f"Backup ban gaya: {dump} ({dump.stat().st_size} bytes)")
    if removed:
        print(f"Purane {len(removed)} backup retention se hataye")
    return dump


def do_verify(dump: Path, env: dict[str, str]) -> None:
    if not dump.exists():
        raise RuntimeError(f"File nahi mili: {dump}")
    if not verify_manifest(dump):
        raise RuntimeError(
            "sha256 manifest match nahi hua — file kharab/badli hui hai")
    _run(["pg_restore", "--list", str(dump)], env)
    print(f"Verify theek hai: {dump.name} (hash + dump list dono sahi)")


def do_restore(dump: Path, directory: Path, env: dict[str, str],
               *, yes: bool, safety_backup: bool) -> None:
    if not yes:
        raise RuntimeError(
            "Restore maujooda data par likhega. Pakka ho to --yes lagao")
    do_verify(dump, env)
    if safety_backup:
        print("Pehle maujooda DB ka safety backup...")
        do_backup(directory, keep=10_000, env=env)
    _run(["pg_restore", "--clean", "--if-exists", "--no-owner",
          "--no-privileges", "-d", env["PGDATABASE"], str(dump)], env)
    print("Restore ho gaya. App restart karke /health jaancho")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DB backup/restore/verify")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_backup = sub.add_parser("backup")
    p_backup.add_argument("--dir", default="backups")
    p_backup.add_argument("--keep", type=int, default=14)
    p_verify = sub.add_parser("verify")
    p_verify.add_argument("file")
    p_restore = sub.add_parser("restore")
    p_restore.add_argument("file")
    p_restore.add_argument("--dir", default="backups")
    p_restore.add_argument("--yes", action="store_true")
    p_restore.add_argument("--no-safety-backup", action="store_true")
    args = parser.parse_args(argv)
    try:
        env = pg_env_from_url(os.environ.get("DATABASE_URL", ""))
        if args.cmd == "backup":
            do_backup(Path(args.dir), args.keep, env)
        elif args.cmd == "verify":
            do_verify(Path(args.file), env)
        else:
            do_restore(Path(args.file), Path(args.dir), env,
                       yes=args.yes,
                       safety_backup=not args.no_safety_backup)
    except (ValueError, RuntimeError) as exc:
        print(f"RUKA: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
