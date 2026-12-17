---
name: db-migration
description: Database table, column, constraint ya Alembic migration ka kaam ho to ye skill use karo — database.md pehle update, phir migration, phir code; double-booking constraint aur idempotency kabhi nahi tootenge.
---

# DB Migration — Schema ka sach pehle, code baad me

## Kab use karo
Nayi table, naya column, constraint badalna, Alembic migration likhna,
ya seed data ka kaam aaye tab.

## Steps (isi order me — order ulta mat karo)
1. **Section padho.** `docs/INDEX.md` se route karke `database.md` §3 me
   us table ka hissa aur §4 DDL me wahi table padho. TRD §4.3 migration rule dekho.
2. **Pehle `database.md` update karo.** Schema ka sach wahi hai.
   Table/column ka matlab, type, constraint, index — pehle wahan likho.
3. **Phir Alembic migration likho.** Ek migration = ek saaf badlav.
   `upgrade` ke saath `downgrade` bhi likho, taaki wapas ja sakein.
4. **Phir code badlo.** SQLAlchemy model (`app/db/models.py`) aur
   service layer. Report queries explicit parameterized SQL me rahengi.
5. **Test chalao.** Migration up → test → migration down → phir up.
   Teeno ka output proof hai.

## Kabhi nahi tootega (ye is project ki jaan hai) ⭐⭐
- **Double booking:** `appointments` par DB exclusion constraint
  (`tstzrange` overlap rokta hai). Sirf code ka check kaafi nahi —
  race condition me do request ek saath aa sakti hain.
- **Idempotency:** `messages.wa_message_id` unique rahega.
  Duplicate webhook aaye to `ON CONFLICT` se sambhalo,
  SELECT-then-INSERT wala race wala tareeka nahi.
- **Price ka sach:** live price `services` table se aayegi.
  Draft price Admin Confirm ke bina live nahi hoga
  (`status`: draft → live → superseded).
- **SQL hamesha parameterized.** String jodkar query banana mana hai.
- **Har table me `business_id`** jahan tenant data hai —
  ek business ka data dusre ko kabhi nahi dikhega.

## Attacker sawal (har schema badlav par)
- Koi dusre business ka data nikaal sakta hai kya? (business_id filter har query me)
- Duplicate request se double entry ban sakti hai kya? (unique + ON CONFLICT)
- Galat price live ho sakta hai kya? (draft → Confirm → live, purana auto band)

## Done kab mana jayega
- `database.md` update hua, migration bani, code badla — isi order me
- Migration up/down/up teeno chale, output proof me dikha
- Constraint ka test pass hua (example: 20 parallel booking, sirf 1 success)
- `STATE.md` update hua, decision Memory MCP me save hua
