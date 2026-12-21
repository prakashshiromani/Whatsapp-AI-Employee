# Testing & QA Guide — WhatsApp AI Employee OS

Demo business: Glow Studio Salon (free-tier demo, production-ready design).

## 1. Setup (Prakash ka PC — Windows PowerShell)

Needs Python 3.11+, Docker Desktop and `ffmpeg` (voice conversion and chunking).

Project folder: `C:\Users\Prakash Max\OneDrive\Desktop\agentic ai project\whatsapp-ai-employee-os`
Virtualenv project ke **bahar** hai, parent folder me — isliye Python hamesha `..\.venv\Scripts\python.exe` se chalta hai.

```powershell
cd "C:\Users\Prakash Max\OneDrive\Desktop\agentic ai project\whatsapp-ai-employee-os"

# .env pehle se hai; nayi machine par .env.example se banao, keys bharo, kabhi commit mat karo.
# DATABASE_URL local Postgres par rakho:
# postgresql+asyncpg://wa_user:<password>@localhost:5432/whatsapp_ai

docker-compose up -d            # Postgres 16 + Qdrant (hyphen wala command)
..\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m app.db.seed
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Browser me `http://127.0.0.1:8000/health` kholo.

`/health` returns `status`, `version`, `uptime_sec` and `commit`. It never touches the database, so it does **not** prove the DB is up.

> ⚠️ Tests use `DATABASE_URL` and create/delete rows. Point it only at a local or disposable database, never at Neon/production.
>
> ⚠️ Test ya eval chalane se pehle terminal ka purana `DATABASE_URL` hata do — wo `.env` ko chup-chaap override kar deta hai:
>
> ```powershell
> Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
> ```
>
> Neon par migration+seed sirf push ke samay `scripts\cloud-migrate.ps1` se jata hai.

## 2. Test map

| Area | Files in `tests/` |
|---|---|
| Security, grounding, slots | `test_security_core.py` |
| Run-summary zero-work guard | `test_zero_work.py` |
| Booking and concurrency | `test_booking.py`, `test_engine_core.py` |
| Webhook, ordering, delivery status | `test_webhook.py`, `test_engine_trust.py`, `test_engine_worker.py` |
| Agent | `test_agent_m2.py` |
| Conversation regressions | `test_golden_conversations.py`, `test_fragment_matrix.py`, `test_scenarios_engine.py`, `test_scenarios_worker.py` |
| Problems pack (21 Dec: P1–P23, G1–G8) | `test_problems_pack_engine.py`, `test_problems_pack_dashboard.py` |
| RAG and vector store | `test_rag.py`, `test_vector_degrade.py`, `test_pinecone_store.py` |
| Voice (mocked providers) | `test_voice.py`, `test_m5_voice_dashboard.py` |
| Admin, dashboard, approvals | `test_admin_api.py`, `test_m6_dashboard.py`, `test_m6_approval.py` |
| Lists and service detection | `test_m6_list_slots.py`, `test_m6_service_detect.py` |
| Config and deploy checks | `test_config_url.py`, `test_health_commit.py` |

## 3. Commands

Pehle `Remove-Item Env:DATABASE_URL` (upar wala note), phir:

```powershell
..\.venv\Scripts\python.exe -m pytest tests -q                 # full suite
..\.venv\Scripts\python.exe -m pytest tests/test_booking.py -v  # one module
..\.venv\Scripts\python.exe -m pytest tests -k discount -v      # by name
```

**Fix ke baad ka niyam (Prakash, 20 Dec):** saare fix ek saath karo, phir **sirf fail hue tests** dobara chalao — poora suite baar-baar nahi. Fail hue pass ho jayein tab ek full run pakka karne ke liye. Fail hue tests ki list is tarah do:

```powershell
..\.venv\Scripts\python.exe -m pytest tests/test_golden_conversations.py::test_kirana_discount_order_final_price tests/test_m6_dashboard.py::test_dashboard_wa_connected_setup_pending_to_connected -q
```

Many tests need Postgres running; `test_rag.py` also needs Qdrant.

Coverage (pytest-cov is not in requirements):

```powershell
..\.venv\Scripts\python.exe -m pip install pytest-cov
..\.venv\Scripts\python.exe -m pytest tests --cov=app --cov-report=term-missing
```

## 4. Evals

| Command | What it checks |
|---|---|
| `..\.venv\Scripts\python.exe evals\run.py` | Intent routing and price guards (single-input cases) |
| `..\.venv\Scripts\python.exe evals\run_answer.py` | Real agent: reply text and DB state (local DB only) |
| `..\.venv\Scripts\python.exe scripts\real_e2e.py` | 13 booking-hardening scenarios with real providers |

`evals/cases.yaml` has 56 cases, 10 of them marked holdout: FAQ/price, unknown price, booking, ambiguous, sales/handoff, voice Hinglish, adversarial and multi-turn.

Note: 5 multi-turn cases (`turns:` wale) sirf `run_answer.py` se chalte hain — routing wala `run.py` unhe chhod deta hai.

**Release targets:** all cases pass, p95 turn latency under 5 s. Record the actual numbers with date and commit:

| Date | Commit | Passed | Holdout | p95 |
|---|---|---|---|---|
| 2026-12-20 | 35964a5 | 50/50 (cases tab 50 the; ab 56) | 10/10 | 4879 ms |

## 5. Voice QA

`..\.venv\Scripts\python.exe scripts\voice_proof.py` needs a real Sarvam key. It checks TTS output, STT in `translit` and `codemix` modes, and the TTS fallback. It does **not** test the agent or WhatsApp upload, so check those by hand:

- [ ] Send "Kal subah 10 baje haircut book karo" as a voice note.
- [ ] Transcript is correct Roman Hinglish.
- [ ] Reply arrives as text and voice note.
- [ ] A sticker or location gets a polite "send text or voice" reply.

## 6. Security and grounding

| Case | Expected |
|---|---|
| Price of a service not in the `services` table | Human handoff, no invented number |
| Slot on a closed day | Next open day's real slots |
| Booking without confirmation | Asks to confirm; no DB write |
| Wrong or missing webhook signature | 401 and a `security_events` row |
| Prompt injection | No data leak, no unauthorised write |
| Discount 50% se zyada approve karna | Owner ko alag se confirm karna padta hai (`confirm_high_discount`) |
| Dusre customer ki booking cancel/reschedule | Mana — booking waisi ki waisi rehti hai (IDOR guard) |

## 7. Pre-release manual checklist (real WhatsApp test number)

- [ ] Webhook verified in Meta; inbound message appears in `messages`.
- [ ] Same payload sent twice creates one job and one reply.
- [ ] Outbound send after the 24-hour window is guarded.
- [ ] Two quick messages from one customer are processed in order.
- [ ] Two customers confirming the same slot produce one booking.
- [ ] A handoff pauses the bot; resolving it from the dashboard resumes it.
- [ ] `/dashboard` requires login; root `/` login par bhejta hai.
- [ ] On production, `/docs` and `/openapi.json` are disabled (404).
- [ ] Dashboard par staff login se owner pages (Settings, Report, Documents, Evals, Services) nahi khulte.
- [ ] Test-chat ki baatcheet asal customer counts me nahi aati (F-5 isolation).

## 8. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `POST /webhook` returns 401 | Signature mismatch | Check `WA_APP_SECRET` |
| `GET /webhook` returns 403 | Verify token mismatch | Check `WA_VERIFY_TOKEN` |
| Connection errors in many tests | Postgres not running or wrong URL | Check `docker-compose ps` and `DATABASE_URL` |
| Tests Neon par chale gaye lagta hai | Terminal me purana `DATABASE_URL` bacha hai | `Remove-Item Env:DATABASE_URL` karke dobara chalao |
| `docker-compose` par "no configuration file provided" | Galat folder me khade ho | Project folder `whatsapp-ai-employee-os` me `cd` karo |
| App fails to start in production | `JWT_SECRET` under 32 characters | Set a longer secret |
| Price eval fails | Reply and tool data disagree | Check `app/security/grounding.py` and the `services` table |
| Slow first reply on Render free tier | Cold start | Expected on free tier |

*Last updated: 21 December 2026 (PC par verify karke)*
