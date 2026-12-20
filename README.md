# WhatsApp AI Employee OS

An AI "employee" for small businesses that answers customers on WhatsApp — booking appointments, quoting live prices, and handing over to a human whenever it is unsure. The demo business is **Glow Studio Salon**.

> **Honest framing:** this is a **free-tier demo with a production-ready design**. It runs on Meta's free WhatsApp test number and free/local infrastructure. It has no live paying customers yet, and this README does not claim otherwise.

## Architecture

```mermaid
flowchart TD
    C[Customer on WhatsApp] -->|message / voice note| META[Meta WhatsApp Cloud API]
    META -->|POST /webhook| WH[app/api/webhook.py<br/>HMAC verify: app/security/hmac_verify.py]
    WH -->|fast ACK + durable insert| INBOX[(Postgres: messages + jobs<br/>wa_message_id UNIQUE = idempotency)]
    INBOX --> WORKER[app/worker/jobs.py<br/>per-customer advisory lock = ordering]
    WORKER -->|audio message| MEDIA[app/channels/whatsapp.py<br/>media download]
    MEDIA --> STT[app/providers/voice.py<br/>Sarvam Saaras STT, translit mode]
    STT -->|transcript| AGENT
    WORKER -->|text message| AGENT[LangGraph agent<br/>app/agents/graph.py + supervisor.py + nodes.py]
    AGENT --> TOOLS[app/tools/registry.py<br/>check_slots / book / prices / handoff]
    TOOLS --> SVC[app/services/slots.py + booking.py<br/>Hinglish date parsing, slot logic]
    SVC --> DB[(Postgres 16<br/>services table = price truth)]
    AGENT --> LLM[app/providers/llm.py<br/>Gemini primary, Groq fallback]
    AGENT --> RAG[app/rag/retrieve.py] --> QD[(Qdrant<br/>business knowledge)]
    AGENT --> GROUND[app/security/grounding.py<br/>unverified number = block]
    GROUND -->|fail| HANDOFF[app/services/handoff.py<br/>human handoff, chat pauses]
    GROUND -->|pass| REPLY[Reply send<br/>app/channels/whatsapp.py]
    REPLY -->|voice input only| TTS[app/providers/voice.py<br/>Sarvam Bulbul TTS, female voice<br/>cache + edge-tts fallback]
    TTS -->|media upload + voice note| META
    REPLY -->|text / buttons| META
    META --> C
    WORKER -.-> TRACE[app/providers/tracing.py<br/>Langfuse spans, optional]
```

Design rules that hold the system together:

- **Postgres is the source of truth.** Prices come only from the `services` table (`status='live'`) — never from a PDF or the LLM's memory.
- **Webhook = fast ACK, real work in background.** The webhook verifies the HMAC signature, stores the message durably, returns 200, and a jobs worker processes it. Meta retries are safe: `wa_message_id` is unique, so a replayed webhook creates exactly one message and one job.
- **Grounding check before every reply.** If the reply contains a number (price, date, slot) that no tool returned, the reply is blocked and the conversation is handed to a human instead of guessing.
- **Confirm before write.** Bookings, reschedules and cancels always ask the customer to confirm first.
- **`/health` never touches the DB**, so liveness checks stay honest during database trouble.

## Features (built and tested)

- Appointment booking on real WhatsApp: price → slot offer → confirm → booking saved in Postgres (verified end-to-end on a real phone, 19 Dec 2026).
- Hinglish date/time parsing ("kal 4 baje", "parso 10 baje", weekday names) with Asia/Kolkata timezone handling.
- Closed-day handling: if the requested day is closed (e.g. Sunday), the bot offers the next open day's real slots instead of failing.
- Slot prefetch: the server checks slots before the LLM replies, so the bot can never invent a date from conversation history.
- Live price answers grounded in the `services` table; unknown price → human handoff, never an invented number.
- Voice notes: Sarvam Saaras STT (Roman/Hinglish output) + Bulbul TTS female voice reply (≤300 chars, cached, edge-tts fallback, text always sent alongside).
- Unsupported message types (sticker/video/location) get a polite "please send text or a voice note" reply.
- Human handoff: on grounding failure, provider failure or repeated confusion, the bot pauses and a handoff record is created for the owner.
- 24-hour WhatsApp window guard on outbound sends.
- Per-customer message ordering via Postgres advisory locks; double-booking prevented at the database level.
- Test chat endpoint (`/chat/stream`) and a basic server-rendered dashboard page (login + test chat) for local demos.
- Optional Langfuse tracing for voice turns (log-only when keys are absent; tracing can never break a reply).

## Setup (local, Windows)

Prerequisites: Python 3.11+, Docker Desktop, ffmpeg (for voice conversion fallback), a Meta developer app with WhatsApp test number, and free API keys for Gemini and Sarvam.

```powershell
# 1. Start Postgres + Qdrant (project root se chalao)
docker-compose up -d

# 2. Create venv and install dependencies
python -m venv .venv
..\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Configure environment
copy .env.example .env
# .env me apni values bharo: DATABASE_URL, WA_* (Meta), GEMINI_API_KEY,
# SARVAM_API_KEY, JWT_SECRET. .env kabhi commit mat karo.

# 4. Run migrations and seed the demo salon
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m app.db.seed

# 5. Start the server
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

Health check: `http://127.0.0.1:8000/health` → `{"status":"ok", ...}`
API docs: `http://127.0.0.1:8000/docs`

**Database password note:** `docker-compose.yml` ships with a local-only Postgres password. Change it to your own value and use the same password in `DATABASE_URL` inside `.env`. Never push a real password to a public repo.

### Connect WhatsApp (Meta test number)

1. Expose the local server: `ngrok http 8000` — note the `https://...ngrok-free.dev` forwarding URL.
2. In the Meta app dashboard: **Use cases → Connect on WhatsApp → Customize → Basic setup → Configure Webhooks**.
3. Callback URL: `https://<your-ngrok-domain>/webhook`, verify token: the same value as `WA_VERIFY_TOKEN` in `.env`.
4. Subscribe the `messages` field, and make sure the WhatsApp Business Account (WABA) is subscribed to the app (`subscribed_apps`) — without this second layer Meta delivers nothing.
5. Add your own phone number as a verified recipient on the test number, message the test number once from your phone, then try: `Kal 4 baje haircut book kar do`.

## Tests

```powershell
..\.venv\Scripts\python.exe -m pytest tests/test_voice.py tests/test_m5_voice_dashboard.py tests/test_booking.py tests/test_agent_m2.py tests/test_webhook.py -v
```

64 tests passed on 20 Dec 2026 (full suite: voice, booking, agent, webhook, dashboard, Pinecone store, vector degrade). Test files also cover security core, RAG, admin API and zero-work guards (`tests/test_security_core.py`, `tests/test_rag.py`, `tests/test_admin_api.py`, `tests/test_zero_work.py`).

Answer-level eval (20 Dec 2026): 50/50 cases passed (100%), holdout 10/10, every category 100% — price, FAQ/RAG, unknown-price handoff, booking/reschedule/cancel, ambiguous, voice Hinglish, adversarial. The runner (`evals/run_answer.py`) drives the real agent and verifies database state (booking rows, handoff rows, live prices), not just reply text. Turn latency p95: 4.88s over 57 turns; average 556 input + 18 output tokens per conversation; actual LLM cost ₹0 (Gemini/Groq free tiers).

Voice proof script (real Sarvam keys):

```powershell
..\.venv\Scripts\python.exe scripts\voice_proof.py
```

## Cost (measured, not invented)

| Item | Rate | Measured (19 Dec 2026) |
|---|---|---|
| Sarvam Saaras STT | ₹0.49 / minute | 751 ms for a short voice note |
| Sarvam Bulbul TTS | ₹2.00 / 1,000 chars | 1,027 ms for a short reply |
| One full voice turn (STT + TTS) | ≈ ₹0.85 | — |
| LLM (Gemini / Groq) | free tiers | — |
| Postgres + Qdrant | local Docker (₹0) | — |
| WhatsApp | Meta test number (₹0) | — |

End-to-end numbers measured in the 20 Dec 2026 eval run: turn latency p95 4.88s (57 turns), average 556 input + 18 output tokens per conversation, actual cost ₹0 per conversation on free tiers.

## Known limitations

- **Free-tier demo.** Meta test number only (up to 5 verified recipients); no production number, payment method, or business verification yet.
- **Slot offers are text + confirm buttons.** Tappable slot lists matching the UI preview are planned for M6.
- **Eval is local-DB only.** The 50-case eval runs against the local database with a real LLM; cloud behavior is verified separately by WhatsApp phone tests on the deployed service.
- **Checkpointer fallback.** If the Postgres LangGraph checkpointer fails to set up, the agent falls back to an in-process memory saver — fine for a demo, not acceptable for production.
- **STT confidence threshold (0.5) is provisional** and will be tuned from real transcripts.
- **Free-tier hosting sleeps.** Deployed on Render Free (Neon Postgres + Pinecone vectors): https://whatsapp-ai-employee-os.onrender.com — the instance sleeps after 15 minutes idle and takes about a minute to wake, so the first reply after idle time is slow.
- The basic dashboard page is for local testing; the full Admin Dashboard UI is M6 work.

## Roadmap

- **M5:** done except the 2-minute demo video, planned after M6 polish.
- **M6:** Admin Dashboard UI (S-1…S-11) with animation/sound, owner approval flow, tappable slot-list UX matching the UI preview, own MCP server, n8n automations.

## Project structure

```
app/
  main.py            FastAPI app + /health (DB-free)
  config.py          Settings from .env (pydantic-settings)
  api/               webhook, chat, admin, auth, dashboard routers
  agents/            LangGraph graph, supervisor, nodes, state
  channels/          WhatsApp send/receive + 24h window guard
  providers/         LLM (Gemini/Groq), voice (Sarvam), embeddings, tracing
  services/          slots, booking, handoff, reports
  tools/             agent tools (check_slots, book, prices, handoff)
  rag/               document ingest + retrieval (Qdrant)
  security/          HMAC verify, grounding check, JWT, rate limit, PII
  db/                models, migrations (Alembic), seed
  worker/            durable jobs worker
tests/               pytest suite
proof/               milestone proof files (block-a, block-c, m5)
scripts/             voice_proof.py, reset_conversation.py, real_e2e.py
```

## License

See `LICENSE`.
