# WhatsApp AI Employee OS

An AI "employee" for small businesses that answers customers on WhatsApp — booking appointments, quoting live prices, taking voice notes, and handing over to a human whenever it is unsure. The demo business is **Glow Studio Salon**, and the bot speaks the way its customers do: Hinglish ("Kal 4 baje haircut book kar do").

> **Honest framing:** this is a **free-tier demo with a production-ready design**. It runs on Meta's free WhatsApp test number and free/local infrastructure. It has no live paying customers yet, and this README does not claim otherwise.
>
> **Live demo:** https://whatsapp-ai-employee-os.onrender.com (Render Free — the instance sleeps after ~15 minutes idle, so the first request can take about a minute to wake).

## What it does

**For customers (on WhatsApp)**

- Books, reschedules and cancels appointments with a confirm-before-write step — nothing is saved until the customer taps **Confirm**.
- Quotes prices only from the live `services` table in Postgres. If a price is not in the database, the bot hands over to a human instead of inventing a number.
- Understands Hinglish dates and times ("kal 4 baje", "parso 10 baje", weekday names) in the Asia/Kolkata timezone, and offers the next open day's real slots when the requested day is closed.
- Shows tappable slot lists and confirm buttons instead of long text blocks.
- Accepts voice notes (Sarvam Saaras STT, Roman/Hinglish output) and replies with a voice note (Sarvam Bulbul TTS) plus text.
- Negotiates within limits: a discount request beyond the owner's limit pauses the chat and asks the owner for approval (see below).

**For the business owner (Admin Dashboard)**

- A server-rendered dashboard (FastAPI + Jinja2 templates + HTML/CSS + vanilla JavaScript, installable as a PWA) with login, today's bookings, bookings calendar, approvals, leads, handoffs, reports, services & prices, documents, test chat and settings.
- **Approval flow:** when a customer asks for a discount beyond the limit (₹500), the agent pauses with a LangGraph interrupt; the owner approves, rejects or counter-offers from the dashboard, and the conversation resumes from exactly where it stopped.
- **Handoff queue:** grounding failures, provider failures or repeated confusion pause the bot and create a handoff record the owner can view, reply to and resolve.
- Reports with bookings, collection and top services; price snapshots on each booking, so a later price change never rewrites what a customer was charged.
- Notification centre (bell) for new bookings, approvals and handoffs.

## Architecture

```mermaid
flowchart TD
    subgraph CLIENTS[Clients]
        C[Customer on WhatsApp<br/>text / voice note / button + slot-list tap]
        OWNER[Business owner / staff<br/>phone or desktop browser]
    end

    subgraph META_BOX[Meta platform]
        META[WhatsApp Cloud API<br/>free test number, WABA subscribed_apps]
    end

    subgraph EDGE[Edge - FastAPI routers, app/api/]
        WH[webhook.py<br/>GET verify + POST messages]
        CHATAPI[chat.py<br/>test-chat stream for demos]
        AUTH[auth.py<br/>login, session cookie, rate limit]
        ADMIN[admin.py<br/>handoff queue + admin APIs]
        DASH[dashboard.py + dashboard_q60.py<br/>bookings, approvals, leads, report,<br/>services, documents, notifications, settings]
    end

    subgraph SECURITY[Security - app/security/]
        HMAC[hmac_verify.py<br/>signature check on raw body]
        GROUND[grounding.py<br/>unverified number in reply = block]
        JWT[jwt_auth.py - rate_limit.py - pii.py<br/>auth, abuse limits, PII masking]
    end

    subgraph ASYNC[Async processing]
        INBOX[(Durable inbox in Postgres<br/>messages + jobs<br/>wa_message_id UNIQUE = idempotency)]
        WORKER[app/worker/jobs.py<br/>job claim + stuck-job sweep<br/>per-customer advisory lock = ordering]
    end

    subgraph AGENT_BOX[Agent core - app/agents/]
        GRAPH[graph.py<br/>LangGraph state machine<br/>Postgres checkpointer, memory fallback]
        SUP[supervisor.py<br/>intent routing: booking / price / FAQ /<br/>discount / handoff / small talk]
        NODES[nodes.py + state.py<br/>pending action, slot prefetch,<br/>confirm card, language mirror]
        INTERRUPT{{interrupt<br/>discount beyond owner limit:<br/>graph pauses, state saved}}
    end

    subgraph DOMAIN[Domain services - app/services/ + app/tools/]
        TOOLS[tools/registry.py + schemas.py<br/>check_slots / book / prices / handoff]
        SLOTS[slots.py<br/>Hinglish date-time parsing, Asia/Kolkata<br/>open days, staff mapping, slot maths]
        BOOK[booking.py<br/>confirm-first write, price snapshot<br/>double-booking blocked in DB]
        APPR[approval.py<br/>owner limit 500 rupees<br/>approve / reject / counter-offer]
        HAND[handoff.py<br/>pause bot, owner queue, resolve]
        REP[reports.py + run_summary.py<br/>bookings, collection, top services]
    end

    subgraph CHANNEL[Channel - app/channels/]
        CHAN[whatsapp.py<br/>send text / buttons / slot lists<br/>media upload + download]
        WIN[window.py<br/>24h WhatsApp window guard]
    end

    subgraph UI[Dashboard UI - server rendered]
        TPL[app/templates/*.html<br/>Jinja2: home, bookings, approvals,<br/>leads, handoffs, report, services,<br/>documents, notifications, settings]
        STATIC[app/static/<br/>CSS + vanilla JS, PWA manifest,<br/>service worker, sounds]
    end

    subgraph DATA[Data - Postgres is the source of truth]
        DB[(PostgreSQL 16<br/>local Docker / Neon cloud<br/>services status=live = price truth<br/>bookings, customers, messages, jobs,<br/>handoffs, approvals, notifications)]
        MIG[app/db/models.py + migrations + seed.py<br/>Alembic schema, demo salon seed]
        VEC[(Vector store<br/>Qdrant local / Pinecone cloud)]
        RAG[app/rag/ingest.py + retrieve.py + reindex.py<br/>business documents to chunks to search]
    end

    subgraph PROVIDERS[External providers - app/providers/]
        LLM[llm.py<br/>Gemini primary, Groq fallback]
        VOICE[voice.py<br/>Sarvam Saaras STT + Bulbul TTS<br/>TTS cache + edge-tts fallback]
        EMB[embeddings.py + vector_store.py<br/>qdrant_store.py / pinecone_store.py]
        TRACE[tracing.py<br/>Langfuse spans, optional, log-only]
    end

    subgraph HOSTING[Demo hosting - free tier]
        RENDER[Render Free<br/>FastAPI service, sleeps when idle<br/>/health is DB-free, /docs off in prod]
    end

    C -->|message| META
    META -->|POST /webhook| WH
    WH --> HMAC
    HMAC -->|valid: store + fast 200 ACK| INBOX
    HMAC -->|invalid signature: 401, nothing stored| META
    INBOX --> WORKER
    WORKER -->|voice note: download media| CHAN
    CHAN --> VOICE
    VOICE -->|Hinglish transcript| GRAPH
    WORKER -->|text / button / slot tap| GRAPH
    GRAPH --> SUP
    SUP --> NODES
    NODES <-->|reasoning| LLM
    NODES -->|knowledge question| RAG
    RAG --> EMB
    EMB <--> VEC
    NODES --> TOOLS
    TOOLS --> SLOTS
    TOOLS --> BOOK
    TOOLS --> HAND
    SLOTS <--> DB
    BOOK <--> DB
    NODES -->|discount ask| APPR
    APPR --> INTERRUPT
    INTERRUPT -->|approval record + notification| DB
    NODES --> GROUND
    GROUND -->|pass| CHAN
    GROUND -->|fail: no guess, human handoff| HAND
    HAND --> DB
    CHAN --> WIN
    WIN -->|inside 24h window| META
    META --> C
    NODES -.->|voice reply when input was voice| VOICE
    VOICE -.-> CHAN

    OWNER <-->|HTTPS| AUTH
    AUTH --> JWT
    OWNER <--> DASH
    OWNER <--> ADMIN
    DASH --> TPL
    TPL --> STATIC
    DASH <--> DB
    DASH --> REP
    REP --> DB
    DASH -->|approve / reject / counter-offer| APPR
    APPR -->|resume paused graph| GRAPH
    ADMIN --> HAND
    CHATAPI --> GRAPH
    MIG --> DB
    WORKER -.-> TRACE
    GRAPH -.-> TRACE
    RENDER -.->|runs| WH
```

**Booking + discount-approval flow (sequence)**

```mermaid
sequenceDiagram
    actor Customer
    participant Meta as WhatsApp Cloud API
    participant WH as Webhook (FastAPI)
    participant DB as Postgres
    participant Worker as Jobs worker
    participant Agent as LangGraph agent
    participant Owner as Owner dashboard

    Customer->>Meta: "Kal 4 baje keratin, 1900 me kar do"
    Meta->>WH: POST /webhook (signed)
    WH->>WH: HMAC verify on raw body
    WH->>DB: store message + job (wa_message_id unique)
    WH-->>Meta: 200 ACK immediately
    Worker->>DB: claim job (per-customer advisory lock)
    Worker->>Agent: run turn with saved state
    Agent->>DB: check_slots + live price from services table
    Agent->>Agent: discount 600 beyond owner limit 500
    Agent->>DB: interrupt - save state + approval record
    Agent->>Meta: "Owner se poochh kar batata hoon"
    Meta->>Customer: please wait message
    Owner->>DB: open Approvals, see request with context
    Owner->>Agent: approve 1900 (resume interrupt)
    Agent->>Meta: confirm card - Keratin, kal 4 baje, 1900
    Meta->>Customer: tap Confirm
    Customer->>Meta: Confirm
    Meta->>WH: POST /webhook (button tap)
    WH->>DB: store message + job
    Worker->>Agent: resume same conversation
    Agent->>DB: save booking with price snapshot 1900
    Agent->>Meta: "Booking confirm ho gayi - Appointment ID ..."
    Meta->>Customer: confirmation with ID
    Note over DB,Owner: Booking + notification visible in dashboard
```

**One customer turn, end to end**

1. Meta delivers the message to `POST /webhook`. The app verifies the HMAC signature on the raw body, stores the message and a job durably, and returns `200` immediately — the LLM never runs inside the webhook request.
2. The jobs worker picks the job up under a per-customer advisory lock, so two fast messages from the same customer can never corrupt each other's state. A replayed webhook is harmless: `wa_message_id` is unique, so it creates exactly one message and one job.
3. Voice notes are transcribed first (Sarvam Saaras); text and button taps go straight to the LangGraph agent.
4. The agent answers from tools, not from memory: slots and prices come from Postgres (`services` with `status='live'`), business knowledge comes from RAG over the vector store.
5. Before anything is sent, the grounding check scans the reply: any price, date or slot number that no tool returned blocks the reply and creates a human handoff instead.
6. Writes are confirm-first. A booking, reschedule or cancel is only saved after the customer confirms; a discount beyond the owner's limit pauses the graph (LangGraph interrupt) until the owner decides in the dashboard.

### Design rules that hold the system together

- **Postgres is the source of truth.** Prices come only from the `services` table — never from a PDF, a document upload, or the LLM's memory. Each booking stores a price snapshot.
- **Webhook = fast ACK, real work in background.** Durable inbox + jobs worker; Meta retries and duplicate deliveries are safe by construction (idempotency key = `wa_message_id`).
- **Grounding check before every reply.** An unverified number means handoff, not a guess.
- **Confirm before write.** Bookings, reschedules, cancels and approved discounts all need an explicit customer "Haan / Confirm".
- **Server-injected identity.** `business_id` and customer identity come from the session/webhook, never from anything the LLM or the customer claims in text.
- **`/health` never touches the DB**, so liveness checks stay honest during database trouble. In production, `/docs` and `/openapi.json` are disabled and `/` goes to the login page.
- **Every dashboard control is real.** Each button/line is a DB write, a DB read, or pure UI — the UI never promises something the backend does not do.

## Tech stack

| Layer | Choice |
|---|---|
| Backend | Python, FastAPI (modular monolith), Uvicorn |
| Agent | LangGraph (supervisor + nodes, interrupt for owner approval) |
| LLM | Gemini (primary), Groq (fallback) — free tiers |
| Database | PostgreSQL 16 (local Docker / Neon in cloud), Alembic migrations |
| Vector store | Qdrant (local) / Pinecone (cloud) |
| Voice | Sarvam Saaras STT + Bulbul TTS, edge-tts fallback |
| Dashboard | Jinja2 templates + HTML/CSS + vanilla JavaScript, PWA (no React — deliberate, see `docs/prd.md`) |
| WhatsApp | Meta WhatsApp Cloud API (free test number) |
| Hosting (demo) | Render Free + Neon + Pinecone |
| Observability | Langfuse tracing (optional), step-level worker logs |
| Tests | pytest + answer-level evals + state×intent matrix |

## Project structure

```
app/
  main.py            FastAPI app + /health (DB-free)
  config.py          Settings from .env (pydantic-settings)
  i18n.py            Dashboard/customer language strings
  api/               webhook, chat, admin, auth, dashboard routers
  agents/            LangGraph graph, supervisor, nodes, state
  channels/          WhatsApp send/receive, media, 24h window guard
  providers/         LLM (Gemini/Groq), voice (Sarvam), embeddings, tracing
  services/          slots, booking, approval, handoff, reports, language
  tools/             agent tools (check_slots, book, prices, handoff)
  rag/               document ingest + retrieval (Qdrant/Pinecone)
  security/          HMAC verify, grounding check, JWT/session, rate limit, PII
  db/                models, migrations (Alembic), seed
  templates/         Jinja2 dashboard pages
  static/            dashboard CSS/JS, PWA assets, sounds
  worker/            durable jobs worker
docs/                PRD, TRD, API, database, UI specs (start: docs/INDEX.md)
evals/               answer-level eval cases + runners
prompts/             agent prompt assets
scripts/             voice_proof.py, real_e2e.py, cloud-migrate.ps1, ...
tests/               pytest suite (booking, agent, webhook, dashboard, matrix, ...)
phase-checklist.md   milestone checklist with proof for every tick
```

## Setup (local, Windows)

Prerequisites: Python 3.11+, Docker Desktop, ffmpeg (voice conversion fallback), a Meta developer app with a WhatsApp test number, and free API keys for Gemini and Sarvam.

```powershell
# 1. Start Postgres + Qdrant (run from the project root)
docker-compose up -d

# 2. Create venv and install dependencies
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Configure environment
copy .env.example .env
# Fill in your own values: DATABASE_URL, WA_* (Meta), GEMINI_API_KEY,
# SARVAM_API_KEY, JWT_SECRET. Never commit .env.

# 4. Run migrations and seed the demo salon
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m app.db.seed

# 5. Start the server
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Health check: `http://127.0.0.1:8000/health` → `{"status":"ok", ...}`
API docs (local only): `http://127.0.0.1:8000/docs`
Dashboard: `http://127.0.0.1:8000/` → login page.

**Database password note:** `docker-compose.yml` ships with a local-only Postgres password. Change it to your own value and use the same password in `DATABASE_URL` inside `.env`. Never push a real password to a public repo. Tests run against the **local** database only — if `DATABASE_URL` points at Neon/cloud, stop and fix `.env` first.

### Connect WhatsApp (Meta test number)

1. Expose the local server: `ngrok http 8000` — note the `https://...ngrok-free.dev` forwarding URL.
2. In the Meta app dashboard: **Use cases → Connect on WhatsApp → Customize → Basic setup → Configure Webhooks**.
3. Callback URL: `https://<your-ngrok-domain>/webhook`, verify token: the same value as `WA_VERIFY_TOKEN` in `.env`.
4. Subscribe the `messages` field, and make sure the WhatsApp Business Account (WABA) is subscribed to the app (`subscribed_apps`) — without this second layer Meta delivers nothing.
5. Add your own phone number as a verified recipient on the test number, message the test number once from your phone, then try: `Kal 4 baje haircut book kar do`.

## Tests and evals

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

The suite covers booking/slot logic, the agent, webhook idempotency, voice, dashboard screens, the approval flow, security core (HMAC, grounding, rate limit, PII), RAG, and regression guards:

- **State×intent matrix** (`tests/test_state_intent_matrix.py`, `tests/test_matrix_extended.py`) — every conversation state crossed with every customer intent, with invariants checked on each turn (e.g. a "cancelled" claim implies the DB row is actually cancelled; a quoted price implies it matches the `services` table; no stale buttons). This exists because fixing one reported case at a time kept breaking another.
- **Golden conversations** (`tests/test_golden_conversations.py`) — long, dirty-state flows end to end (book → "baad me bataunga" → "Hi" → confirm; discount approve and reject branches), always on the same conversation, never only fresh-customer tests.

Measured results (dated, not evergreen claims):

- Answer-level eval, 20 Dec 2026: **50/50 cases passed**, holdout 10/10, every category 100% — price, FAQ/RAG, unknown-price handoff, booking/reschedule/cancel, ambiguous, voice Hinglish, adversarial. The runner (`evals/run_answer.py`) drives the real agent and verifies database state (booking rows, handoff rows, live prices), not just reply text.
- Turn latency p95 **4.88s** over 57 turns; average 556 input + 18 output tokens per conversation; actual LLM cost **₹0** (Gemini/Groq free tiers).
- Real-phone proof: end-to-end booking on a real WhatsApp number (19 Dec 2026), and cloud booking on the deployed service (20 Dec 2026).

Voice proof script (real Sarvam keys):

```powershell
.\.venv\Scripts\python.exe scripts\voice_proof.py
```

## Cost (measured, not invented)

| Item | Rate | Measured (19 Dec 2026) |
|---|---|---|
| Sarvam Saaras STT | ₹0.49 / minute | 751 ms for a short voice note |
| Sarvam Bulbul TTS | ₹2.00 / 1,000 chars | 1,027 ms for a short reply |
| One full voice turn (STT + TTS) | ≈ ₹0.85 | — |
| LLM (Gemini / Groq) | free tiers | ₹0 per conversation in the eval run |
| Postgres + Qdrant | local Docker (₹0) | — |
| WhatsApp | Meta test number (₹0) | — |
| Hosting | Render Free + Neon + Pinecone free tiers | sleeps when idle |

## Status and roadmap

Milestones M0–M5 are done with proof (see `phase-checklist.md` — a tick needs a screenshot or test output, not just code). **M6 is in progress:**

- ✅ Customer WhatsApp experience: tappable slot lists, confirm cards, language mirroring
- ✅ Admin Dashboard (S-1…S-11) on real data, PWA, notifications, reports
- 🔄 Owner approval flow (discount limit, approve/reject/counter-offer) — built, final phone proof in progress
- ⏳ Documents upload + onboarding for new businesses
- ⏳ Own MCP server (`check_slots`, `book_appointment`, `get_customer`, `daily_report`) with token auth
- ⏳ n8n automations (reminders, morning owner report, Sheets/Calendar sync)
- ⏳ Hardening: guardrails, search quality, rate limits

M7 (optional, later): HubSpot MCP, web research, invoice-photo GST extraction, Redis scale-up. The 2-minute demo video is planned after M6 polish.

Full specs: [`docs/prd.md`](docs/prd.md) · [`docs/trd.md`](docs/trd.md) · [`docs/api.md`](docs/api.md) · [`docs/database.md`](docs/database.md) · [`docs/ui.md`](docs/ui.md) · [`phase-checklist.md`](phase-checklist.md)

## Known limitations

- **Free-tier demo.** Meta test number only (up to 5 verified recipients); no production number, payment method, or business verification yet.
- **Free-tier hosting sleeps.** Render Free instance sleeps after ~15 minutes idle and takes about a minute to wake, so the first reply after idle time is slow.
- **Eval is local-DB only.** The 50-case eval runs against the local database with a real LLM; cloud behaviour is verified separately by WhatsApp phone tests on the deployed service.
- **Checkpointer fallback.** If the Postgres LangGraph checkpointer fails to set up, the agent falls back to an in-process memory saver — fine for a demo, not acceptable for production.
- **STT confidence threshold (0.5) is provisional** and will be tuned from real transcripts.
- **M6 is not finished.** Documents/onboarding, the MCP server and n8n automations are still pending (see roadmap); the dashboard is a web PWA, not a native app.

## License

See `LICENSE`.
