# STATE — Abhi kahan pahunche hain

> Har session ke end par ye file update hogi. Naya session sirf ye file
> padhkar samajh jayega ki kaam kahan ruka tha. Purani baat yahan se
> delete mat karo — session log me neeche jodte jao.

**Last update:** 17 Dec 2026
**Mode:** LEARNING (study/hint mode)
**Milestone:** M0 — Setup (Din 1) · **Exit criteria PASS (14/14 tests pass)** → M1 ke liye ready

## Agla tick (yahi se shuru karo)
- [ ] **GitHub repo banao / push karo** — secret kabhi commit nahi · _Proof: Repo link_
- [ ] **M1 shuru:** Docker se PostgreSQL up (`docker-compose.yml`) ⭐⭐ · _Proof: compose output_

## M0 exit criteria (ye pass ho tabhi M1)
`/health` chalta hai · 11 security tests pass · 3 zero-work tests pass

## M0 ke baaki ticks (order me)
- [x] Python check — `Python 3.13.12`, `pip 26.1`, `git 2.56.0.windows.4` (verified)
- [ ] GitHub repo banao — secret kabhi commit nahi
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
