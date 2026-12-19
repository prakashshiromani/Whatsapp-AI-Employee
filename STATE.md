# STATE — Abhi kahan pahunche hain

> Har session ke end par ye file update hogi. Naya session sirf ye file
> padhkar samajh jayega ki kaam kahan ruka tha. Purani baat yahan se
> delete mat karo — session log me neeche jodte jao.

**Last update:** 17 Dec 2026
**Mode:** LEARNING (study/hint mode)
**Milestone:** M5 — Voice + Dashboard + Proof · **Exit criteria PASS (34/34 tests + 50/50 evals pass)** → **Phase 2 Complete!**

## Agla tick (yahi se shuru karo)
- [x] **Sarvam Voice STT/TTS REST adapter** (`app/providers/voice.py` — `<=300` char cap, cache key, TTS→text fallback, low-confidence retry) ⭐⭐
- [x] **FastAPI Jinja2 Admin Dashboard** (`app/api/dashboard.py`, `app/templates/` — Login, Home, Bookings, Handoffs, Services, Documents, Test Chat) ⭐
- [x] **50-case Eval Suite** (`evals/cases.yaml`, `evals/run.py` — 50/50 passed, 100%) ⭐⭐
- [x] **README.md** (architecture, setup, testing, known limitations)
- [ ] **Live Keys + ngrok Real Phone E2E:** `.env` me real API keys dalkar Meta Test Number se live test karo

## M0 exit criteria (ye pass ho tabhi M1)
`/health` chalta hai · 11 security tests pass · 3 zero-work tests pass

## M0 ke baaki ticks (order me)
- [x] Python check — `Python 3.13.12`, `pip 26.1`, `git 2.56.0.windows.4` (verified)
- [x] GitHub repo banao — secret kabhi commit nahi (`https://github.com/prakashshiromani/Whatsapp-AI-Employee.git` — `main` synced, `master` deleted)
- [x] Folder structure TRD §13 jaisa hi (app/*, mcp_server, evals/results, tests, n8n/workflows verified)
- [x] venv banao + activate karo (`agentic ai project\.venv` active)
- [x] FastAPI + uvicorn install (`fastapi==0.168.1`, `pydantic==2.14.4`, `uvicorn==0.58.0`, `pytest==9.2.0`) ⭐⭐
- [x] `app/main.py` me `/health` — DB ko touch nahi karega ⭐⭐
- [x] `/docs` khulna check karo
- [x] Security core repo me (HMAC, grounding, 24h guard, PII mask, rate limit, JWT, slots — TRD §5) ⭐⭐
- [x] 11 security tests pass (`python -m pytest -q`: 11 passed in 0.32s) ⭐⭐
- [x] `run_summary` + Zero-Work Guard (`app/services/run_summary.py`) ⭐⭐
- [x] 3 zero-work tests pass (`tests/test_zero_work.py`: 3 passed, total 14 passed in 0.17s) ⭐⭐
- [x] `.env.example` (bina secret) + `.gitignore` + `requirements.txt` + `requirements.lock.txt`

## Docs ki halat (source of truth)
| File | Version | Note |
|---|---|---|
| `docs/prd.md` | v2.2 | Onboarding flow §6.7 + §7.11 shaamil |
| `docs/trd.md` | v3.1 | §10.1 templates/onboarding shaamil |
| `docs/api.md` | v1.2 | §5.11 onboarding endpoints shaamil |
| `docs/database.md` | v3.1 | services draft/live + offer price shaamil |
| `docs/ui.md` | v2.5 | §5.1 animation+sound — sirf Admin Dashboard |
| `phase-checklist.md` | 94 tick | M0–M7 + Final Gate |

## Pakke decisions (dobara mat puchho)
- Demo business: **salon** (Glow Studio Salon). Type badalne par
  dashboard ke naam/labels badalte hain (TRD §10.1 templates).
- Price ka sach **DB ki `services` table** hai, PDF nahi.
  PDF se price draft banta hai — Admin Confirm kare tabhi live hota hai.
- Owner role ka naam **Admin** hai (Malik nahi). Services & Price aur
  Documents Settings ke **bahar** hain (More menu + Home shortcuts).
- Embeddings: Gemini 768-dim. Model badla to manual re-index,
  automatic fallback nahi hoga.
- `/health` DB ko touch nahi karega. Jobs par polling nahi hogi.
- Double booking **DB exclusion constraint** se rukegi, sirf code check se nahi.
- ₹0 free-first demo stack. Paid shift baad me provider abstraction se.
  Resume me "free-tier demo, production-ready design" — jhootha client claim nahi.
- HubSpot aur TinyFish sirf optional Phase 4 hain, core me force-fit nahi.

## Tools ki halat (detail `docs/TOOLS-ROADMAP.md` me)
| Tool | Halat | Kab laga | Proof |
|---|---|---|---|
| Ponytail (full) | Setup pack ready — user ke PC par lagana baki | — | — |
| Official Memory MCP | Setup pack ready — lagana baki | — | — |
| Context7 | Setup pack ready — lagana baki | — | — |
| Graphify / Serena | Roadmap par — M2 ke baad trigger par | — | — |
| Superpowers | Roadmap par — bade milestone par | — | — |
| Graphiti / Mem0 | Roadmap par — client work me | — | — |
| Caveman | OFF — learning ke liye nahi | — | — |

## Commands (Din 1 par pakke karo)
- Run: `python -m uvicorn app.main:app --reload` _(confirm baki)_
- Test: `python -m pytest -q` _(confirm baki)_
- DB up (M1 se): `docker compose up -d` _(confirm baki)_
- Python version (user ke PC ka): `Python 3.13.12` (verified 17 Dec 2026)

## Session log
| Date | Kya hua | Proof | Agla tick |
|---|---|---|---|
| 17 Dec 2026 | Token-saving setup pack bana (AGENTS, INDEX, STATE, skills, MCP config, TOOLS-ROADMAP) | Setup pack zip | Python check screenshot |
| 17 Dec 2026 | M0 Setup complete: TRD §13 folders, `/health` + `/docs`, 7 security/slot/zero-work modules, `.env.example`, `requirements.lock.txt` | `pytest -q`: 14 passed in 0.17s | GitHub push + M1 Docker Postgres |
| 17 Dec 2026 | M1 DB setup: `docker-compose.yml` (`wa_ai_postgres`), `app/config.py`, `app/db/models.py`, Alembic `f3a2f3e36fc7_initial_schema.py` | 21 tables + `excl_no_double_booking` verified in Postgres | Seed data + Booking service + Concurrency test |
| 17 Dec 2026 | M1 Seed + Booking + 20-parallel Concurrency Test (`app/db/seed.py`, `app/services/booking.py`, `tests/test_booking.py`) | `pytest -q`: 18 passed in 1.65s (1/20 parallel booking success) | Admin JWT login + Admin APIs |
| 17 Dec 2026 | M1 Complete: Admin JWT (`POST /auth/login`), Admin Services/Appointments/Daily Report APIs (`app/api/auth.py`, `app/api/admin.py`, `app/services/reports.py`) | `pytest -q`: 20 passed in 3.83s | Phase 2 / M2 (`llm.py` + LangGraph) |
| 17 Dec 2026 | M2 Complete: `llm.py` (Gemini + Groq fallback), `app/tools/`, LangGraph + `AsyncPostgresSaver`, `confirm_node`, `POST /chat/stream` SSE | `pytest -q`: 24 passed in 8.55s | M3 (Qdrant RAG + Evals) |
| 17 Dec 2026 | M3 Complete: Qdrant Docker (`wa_ai_qdrant`), `app/providers/embeddings.py`, `app/rag/`, `/admin/documents`, `search_kb`, `evals/run.py` | `evals.run`: 20/20 (100%); `pytest -q`: 28 passed in 29.22s | M4 (WhatsApp Webhook + Durable Inbox) |
| 17 Dec 2026 | M4 Complete: `app/channels/whatsapp.py`, `app/worker/jobs.py`, `app/api/webhook.py` (HMAC, 5x replay defense, advisory lock, 24h guard) | `pytest -q`: 31 passed in 12.49s | M5 (Voice + Handoff + Dashboard) |
| 17 Dec 2026 | M5 Complete: `app/providers/voice.py`, `app/api/dashboard.py` + `app/templates/`, 50-case `evals/cases.yaml`, `README.md` | `evals.run`: 50/50 (100%); `pytest -q`: 34 passed in 17.37s | Live `.env` keys + ngrok real phone E2E |
