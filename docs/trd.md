# TRD: WhatsApp AI Employee OS — Technical Requirements Document

| Field | Value |
|---|---|
| **Version** | 3.6 (22 Dec 2026: dashboard stack Jinja2 saaf likha; repo root clutter safai M6 Step 0 me) · pehle 3.5 (21 Dec 2026: problems pack — koi nayi library nahi; §3.4 me pytest-asyncio drift note) |
| **Date** | 22 December 2026 |
| **Owner** | Prakash Kumar Shiromani |
| **Status** | M0–M5 built aur proven (M5 9/10 — sirf demo video baki, M6 ke baad). M6 chal raha hai (`m6-plan-v2.md` Steps 0–8) |
| **Parent PRD** | PRD v2.5 (21 Dec 2026) — khaaskar Section 12.1 Defensive Security Mindset aur §7.11 Onboarding |
| **Security Review** | Senior FDE Defensive Audit (17 Dec 2026, verified) |
| **Tech Lead** | Prakash Kumar Shiromani |
| **Saathi files** | `prd.md` v2.5 (kya) · `api.md` v1.5 (endpoints) · `database.md` v3.5 (schema) · `ui.md` v2.9 (screens; preview Space + Figma reference) |

**v3.5 badlav (21 Dec 2026, problems pack):** Stack me koi badlav nahi — problems pack (P1–P14, G1–G8) ki har cheez maujooda stack par bani hai: custom calendar vanilla JS hai (koi nayi frontend library nahi, §3 ka C-rule), bhasha-mirror deterministic template + prompt se hai (naya provider nahi), schema badlav `database.md` v3.5 / migration `g7a8b9c0d1e2` me hai. Ek chhota drift §3.4 me pakda gaya aur note kiya gaya (pytest-asyncio).

**v3.4 badlav (21 Dec 2026):** Dashboard login ki suraksha §5.7 me pakki likhi gayi: rate limit 5/15min/IP + `security_events`, unknown username par dummy hash verify (timing), cookie `Secure` production/HTTPS par, logout sirf POST, `next` redirect sirf `/dashboard` ke andar. CAPTCHA aur 2FA abhi nahi — nayi provider/library chahiye, Step 4+ roadmap candidate hai. Koi nayi library nahi judi; schema badlav nahi.

**v3.3 badlav (20 Dec 2026):** Reality sync — (1) M5 proof pakka: answer-level eval **50/50 (100%)**, holdout 10/10, p95 4.88s, cost ₹0; pytest **64 passed**; demo **live** hai Render + Neon + Pinecone par (commit `35964a5`). (2) Pinecone index **classic spec-style** banta hai — v3.2 ka "schema style" wala daava live test me galat nikla (§9, §18 fix). (3) `DATABASE_URL` ke pakke niyam: `postgresql+asyncpg://` + `?ssl=require`, `channel_binding` nahi (§9). (4) Bot hardening code me hai aur eval se proven hai (§7). (5) Handoff reason `unknown_price` schema + DB constraint dono me hai (migration `a1b2c3d4e5f6`). (6) M6 ab steps me bandha hai — `m6-plan-v1.md` (§14).

**v3.2 badlav (19 Dec 2026):** Cloud vector store **Pinecone** (local Qdrant same) — vector store ab provider abstraction ke andar hai (§9). Host **Render Free** final hai (19 Dec 2026).

**Priority Legend:** `P0` = Phase 1–2 core, bina iske demo nahi. `P1` = Phase 3 differentiators. `P2` = Phase 4 extensions.

**Security Label:** 🛡️ = defensive security control.

**Code Label:** `✅ Working` = code test chala kar pass hua hai (17 Dec 2026, 11 tests). `📝 Scaffold` = structure ready, implementation milestone par hoga.

> **Conflict rule:** Is TRD se bahar ki library/tech use karni hai to pehle ye file update hogi. **Random code mana hai** — har code is file ke kisi section se aana chahiye.

---

## 0. Example TRD se kya liya, kya fix kiya (verified audit)

Tumhari bheji example TRD ka **format** liya gaya hai — metadata, TRD-vs-PRD, architecture diagram, exact versions, security layer, working-code labels. Lekin uske kuch claims **purane ya galat** the; senior audit me verify karke fix kiye:

| # | Example me tha | Problem | v3 me |
|---|---|---|---|
| T1 | FastAPI `0.109.0`, LangGraph `0.0.20`, LangChain `0.1.4` | 2024-era pins; current APIs se tootenge | Verified Dec 2026 pins: FastAPI **0.168.1**, LangGraph **1.3.3**, LangChain **1.6.0** (Section 2) |
| T2 | `google-generativeai==0.3.2` | SDK **EOL 30 Nov 2025**; support khatm | **`google-genai` 3.9.0** (unified SDK, `from google import genai`) |
| T3 | `python-jose` JWT ke liye | Unmaintained + CVE (empty-key, alg confusion); FastAPI docs bhi hat chuke | **PyJWT ≥2.15.0** + **pwdlib** password hashing ke liye |
| T4 | `sarvamai==0.1.0  # Check latest` | Pin hi pakka nahi tha | **sarvamai 0.1.50** verified; phir bhi voice adapter **REST (httpx)** se hoga taaki 0.x SDK churn se bachein |
| T5 | SQLAlchemy models adhoore (file beech me kati) | "Working code" claim bina test ke | Har `✅ Working` block **test chala kar** pass hai; exclusion-constraint DDL compile karke verify kiya |
| T6 | Raw SQL decision gayab | SQL seekhna ★★ interview topic hai | **Hybrid:** SQLAlchemy models + Alembic migrations, lekin report/slot/idempotency queries **explicit SQL** (`text()`) — SQL chhupa nahi |
| T7 | Parent PRD "v1.1" | Hamari PRD v2.1 hai | Parent = **PRD v2.1**; section references usi ke hisaab se |

**Seekh (Cyber Security angle):** Kisi aur ka "security-hardened" label dekh kar bharosa mat karo — **versions aur libraries khud verify karo**. Purani library pin karna hi ek vulnerability hai.

---

## 1. TRD vs PRD: Kya Farq Hai?

| Aspect | PRD | TRD |
|---|---|---|
| **Focus** | What to build, why, user flows | How to build, technical implementation |
| **Audience** | Product, stakeholders, interviewers | Engineers, tech leads, code reviewers |
| **Detail Level** | Requirements, acceptance criteria | Code specs, algorithms, configs, DDL |
| **Example** | "Booking confirmation zaroori hai" | "confirm_node LangGraph interrupt se pause karega, DB commit ke baad resume" |
| **Security** | Threat model, controls list (PRD Section 12) | HMAC code, grounding algorithm, rate limit implementation (Section 5) |

Ye TRD PRD ke har requirement ko **implementable technical spec** me convert karta hai.

---

## 2. Technical Architecture Overview

### 2.1 System Shape: Modular Monolith

**Decision:** Single FastAPI app, modular structure, ek deploy.

**Kyun?** Solo builder, microservices overhead nahi chahiye · Phase 1–2 me independent scaling ki zaroorat nahi · Docker Compose se local aur deploy same · Ek process, ek DB connection pool, simple debugging.

**Trade-off:** Horizontal scaling limited. Phase 4 me workers alag kar sakte hain — state Postgres me hai, isliye mumkin hai.

**Module boundaries:**
```
app/
├── api/          # HTTP layer, request/response
├── channels/     # WhatsApp integration + 24h window guard
├── agents/       # LangGraph orchestration
├── services/     # Business logic (booking, orders, leads) — EK hi jagah
├── tools/        # Agent-callable functions (Pydantic schemas)
├── providers/    # External API adapters (LLM, voice, embeddings)
├── rag/          # Document ingestion, retrieval, reindex
├── security/     # 🛡️ HMAC, grounding, rate limit, PII mask, JWT
├── db/           # SQLAlchemy models, Alembic migrations
└── worker/       # Durable job processing (polling nahi)
```

### 2.2 High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                         WhatsApp Cloud API                       │
└────────────────────────────┬────────────────────────────────────┘
                             │ signed webhook (X-Hub-Signature-256)
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                      FastAPI Application                         │
│  API Layer: webhook.py, admin.py, auth.py, chat.py              │
│  🛡️ Security Layer: HMAC verify, rate limit, input guard        │
│  Channels: whatsapp.py (parse, send, 24h window guard)          │
│  Worker: jobs.py (durable queue, in-process, no polling)        │
│  Agents: LangGraph supervisor + support/booking/sales/report    │
│  Tools: Service layer (booking, orders, leads, handoff)         │
│  Providers: llm.py, embeddings.py, voice.py, search.py          │
│  🛡️ Grounding Check: hallucination prevention                    │
│  Observability: Langfuse traces, usage_log, security_events     │
└────────────────────────────┬────────────────────────────────────┘
                             ▼
        ┌────────────────────────────────────────┐
        │  PostgreSQL (Docker → Neon Free)       │
        │  customers, appointments, orders,      │
        │  messages, jobs, handoffs, documents,  │
        │  usage_log, 🛡️ security_events         │
        └────────────────────────────────────────┘
                             ▼
        ┌────────────────────────────────────────┐
        │  Vector Store (Qdrant local /          │
        │  Pinecone cloud)                       │
        │  kb-{model}-{dim} index                │
        │  business-wise isolated search         │
        └────────────────────────────────────────┘
```

### 2.3 Data Flow: Webhook to Reply (Complete)

```
1.  Meta sends POST /webhook with X-Hub-Signature-256
2.  🛡️ HMAC verification (raw body, constant-time compare)
3.  Parse payload, extract wa_message_id
4.  🛡️ Idempotency: INSERT ... ON CONFLICT (wa_message_id) DO NOTHING
5.  Duplicate → return 200 (no processing) — replay attack yahi rukta hai
6.  INSERT messages + jobs (ek transaction)
7.  Return 200 ACK to Meta (fast, LLM call se pehle)
8.  Worker job uthata hai, per-customer advisory lock, context load
9.  Voice ho to STT (Sarvam REST; deployed fallback: text maango)
10. LangGraph supervisor agent chunta hai
11. Agent tools chalata hai (check_slots, search_kb, ...)
12. 🛡️ Server business_id/customer_id inject karta hai (LLM se kabhi nahi)
13. Tools structured output dete hain; booking par exclusion constraint raksha hai
14. 🛡️ Grounding check: jawab ke numbers tool/chunk output me hone chahiye
15. Grounding fail → handoff + security_events log
16. Reply compose, 24h window guard check
17. WhatsApp API se bhejo (text/voice/buttons)
18. usage_log + Langfuse trace save; job completed
```

### 2.4 Key Technical Decisions

| Decision | Choice | Kyun | Trade-off |
|---|---|---|---|
| **Shape** | Modular monolith | Solo builder, ek deploy | Independent scaling nahi |
| **Processing** | jobs table + in-process worker | Restart par message gayab nahi; Redis nahi chahiye | Throughput limited |
| **Source of truth** | Postgres | Sheets/HubSpot mirrors hain | Sync logic chahiye |
| **DB access** | SQLAlchemy 2.1 models + Alembic; report/slot queries explicit SQL | Type safety + SQL seekhna dono | Do style sambhalne padenge |
| **Vector DB** | Provider abstraction: Qdrant (local) + Pinecone (cloud demo) | Local proof Qdrant par hai; Pinecone free hai, card nahi maangta, suspend nahi hota | Do provider sambhalne padenge; Pinecone free sirf us-east-1 |
| **Orchestration** | LangGraph 1.3.x | State, interrupt, routing | Learning curve |
| **LangChain** | Sirf loader/splitter/retriever/prompt | Surface chhota | |
| **Embeddings** | Manual fallback + re-index | Vector space incompatible | Switch slow |
| **Checkpointer** | Postgres | Restart-safe | Extra DB load |
| **Voice adapter** | Sarvam REST (httpx) | SDK 0.x churn se bachaav | Thoda zyada code |

**Free-tier trap:** Worker ko har kuch second DB poll mat karvao. Neon Free 100 CU-hr/month deta hai; 0.25 CU bhi 24×7 jaage to lagbhag 182 CU-hr ho jata hai. Webhook aate hi job process karo, sirf startup/agle webhook par stuck jobs sweep karo. `/health` endpoint DB touch na kare.

---

## 3. Tech Stack: Exact Versions (17 Dec 2026 verified)

### 3.1 Core Framework

| Component | Version | Config | Justification |
|---|---|---|---|
| **Python** | 3.11+ (target 3.12) | `pyproject.toml` | LangChain 1.5+ ko 3.11+ chahiye |
| **FastAPI** | **0.168.1** | `uvicorn[standard]` | Async, auto OpenAPI, Pydantic v2 |
| **Pydantic** | **2.14.4** | Strict mode | Validation, serialization |
| **PostgreSQL** | 15+ | Docker → Neon Free | JSONB, exclusion constraints, CTEs |
| **SQLAlchemy** | **2.1.10** (asyncio) | Async engine + asyncpg | Models, type safety |
| **Alembic** | 1.13+ | Migrations | Schema history |
| **Docker** | 24+ | Compose v2 | Local dev, deploy parity |

### 3.2 AI/LLM Stack

| Component | Primary | Fallback | Config |
|---|---|---|---|
| **LLM** | Gemini Flash-Lite ya Groq (eval gate, PRD Section 10) | Doosra wala | `llm.py` adapter |
| **Gemini SDK** | **google-genai 3.9.0** | — | `from google import genai`; purana `google-generativeai` EOL hai |
| **Embeddings** | Gemini 768-dim | Voyage 1024-dim | Manual re-index on switch |
| **STT** | Sarvam Saaras (REST) | faster-whisper (local) | `voice.py` adapter |
| **TTS** | Sarvam Bulbul V4 Flash (REST) | edge-tts | Cache key: hash(text, voice, model) |
| **Orchestration** | **LangGraph 1.3.3** | — | Postgres checkpointer |
| **RAG** | **LangChain 1.6.0** | — | Loader/splitter/retriever only |
| **Vector** | **qdrant-client 1.20.1 (local) + pinecone 11.0.0 (cloud, API 2026-10)** | — | VECTOR_STORE env switch |

### 3.3 Security Libraries 🛡️

| Library | Purpose | Note |
|---|---|---|
| **hmac** (stdlib) | Webhook signature verification | Constant-time `compare_digest` |
| **PyJWT ≥2.15.0** | JWT tokens | `python-jose` unmaintained + CVE — mana hai |
| **pwdlib[argon2]** | Password hashing | FastAPI current docs ka standard |
| **pydantic** | Input validation | Har route/tool par |
| Rate limit | Apna `DailyCap` + Postgres counter | slowapi jaisi extra dependency nahi — counter DB me restart-safe rahega |

### 3.4 requirements.txt (verified pins + lockfile rule)

```txt
# Core (17 Dec 2026 PyPI se verified)
fastapi==0.168.1
uvicorn[standard]
pydantic==2.14.4
pydantic-settings

# Database
sqlalchemy[asyncio]==2.1.10
asyncpg
alembic
psycopg[binary]          # LangGraph Postgres checkpointer ke liye

# AI/LLM
google-genai==3.9.0
groq
langchain==1.6.0
langgraph==1.3.3
langgraph-checkpoint-postgres

# Vector
qdrant-client==1.20.1
pinecone==11.0.0

# Voice (REST adapter; SDK pin sirf reference)
sarvamai==0.1.50
faster-whisper           # local fallback, optional extra
edge-tts

# Security
PyJWT>=2.15.0
pwdlib[argon2]

# Observability / HTTP / Testing
langfuse
httpx
pytest
pytest-asyncio
python-multipart
python-dotenv
```

**Lockfile rule:** Din 1 par install ke baad `pip freeze > requirements.lock.txt` chalega — wahi exact versions honge jo tumhare laptop par chale. Bina lockfile ke "exact versions" sirf kagaz par hote hain. Model IDs bhi pin honge, `latest` alias mana hai.

**Drift note (v3.5, 21 Dec 2026):** Upar ki list me `pytest-asyncio` hai, par asal test suite use **nahi** karti — saare tests `asyncio.run(...)` pattern par chalte hain (koi `pytest.mark.asyncio` nahi). Ye line sirf reference hai; suite chalane ke liye pytest-asyncio zaroori nahi. Baaki §3 stack code se milta hai (pwdlib[argon2], LangGraph Postgres checkpointer, FastAPI/Pydantic v2) — problems pack me koi nayi library nahi judi.

**SQL approach (senior faisla):** SQLAlchemy models CRUD ke liye; **report (JOIN + GROUP BY), slot overlap, idempotency insert** jaise queries explicit SQL (`text()` + parameters) me rahengi — SQL ★★ interview topic hai, ORM ke peeche nahi chhupega.

---

## 4. Database Implementation (schema `database.md` me hai)

### 4.1 Extensions

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;  -- exclusion constraint ke liye
```

### 4.2 SQLAlchemy Model — Appointment (✅ Working, DDL compile-verified)

```python
# app/db/models.py (excerpt)
from sqlalchemy import BigInteger, CheckConstraint, DateTime, Text, column, func
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Appointment(Base):
    __tablename__ = "appointments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    staff_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    starts_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[DateTime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        CheckConstraint("ends_at > starts_at"),
        ExcludeConstraint(
            (column("staff_id"), "="),
            (func.tstzrange(column("starts_at"), column("ends_at")), "&&"),
            where="status = 'confirmed'",
            using="gist",
            name="excl_no_double_booking",
        ),
    )
```

> **Audit note:** Pehle try me `tstzrange(...)` string ke roop me diya to SQLAlchemy ne `ConstraintColumnNotFoundError` diya — test ne pakda, `func.tstzrange(column(...))` se fix hua. Isi liye har `✅ Working` block test se guzra hai.

### 4.3 Migration rule

Schema badlav ka order: **`database.md` → Alembic migration → code → test**. Exclusion constraint migration me `op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")` ke baad aayega. Table drop bina owner ki haan ke mana hai.

### 4.4 security_events (PRD 12.1 requirement)

Injection attempt, rate-limit hit, auth failure, grounding fail — `security_events` table me log honge (DDL `database.md` Section 3). Payload poora store nahi hoga, sirf hash + type + customer reference — log khud PII leak na bane.

---

## 5. Security Implementation 🛡️ (✅ Working — 11 tests pass, 17 Dec 2026)

> Neeche ke saare code blocks test chala kar pass hue hain (`tests/test_security_core.py`). Test file Section 11 me hai. **Prompt guardrail nahi hai** — asli rok ye code hai: HMAC, allow-list, server-side IDs, DB constraints, grounding, window guard.

### 5.1 HMAC Webhook Verification (WA-02)

```python
# app/security/hmac_verify.py
"""Webhook HMAC verification — raw body par, constant-time compare."""
import hashlib
import hmac


def verify_signature(raw_body: bytes, signature_header: str | None, app_secret: str) -> bool:
    """Meta ka X-Hub-Signature-256 verify karo. Fail = False, koi exception nahi."""
    if not signature_header or not app_secret:
        return False
    if not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(
        app_secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    received = signature_header.removeprefix("sha256=").strip()
    return hmac.compare_digest(expected, received)
```

**Niyam:** Signature **raw body** par verify hoga — JSON parse karke dobara serialize karne se bytes badal jate hain aur sahi webhook bhi reject hoga. Compare hamesha `hmac.compare_digest` (timing attack se bachaav). Fail par 401, DB me kuch nahi, `security_events` me `auth_failure` log.

### 5.2 Grounding Check (PRD 7.4)

```python
# app/security/grounding.py
"""Grounding check — jawab ke numbers tool/chunk output me hone chahiye."""
import re
from dataclasses import dataclass

_NUMBER_RE = re.compile(r"\d[\d,]*\.?\d*")


def _normalize(token: str) -> str:
    token = token.replace(",", "").strip()
    if token.endswith("."):
        token = token[:-1]
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token.lstrip("0") or "0"


def extract_numbers(text: str) -> set[str]:
    return {_normalize(m.group()) for m in _NUMBER_RE.finditer(text)}


@dataclass
class GroundingResult:
    ok: bool
    invented: set[str]


def grounding_check(reply: str, allowed_sources: list[str]) -> GroundingResult:
    """Reply ke har number ko allowed sources (tool output + chunks) me hona chahiye."""
    allowed: set[str] = set()
    for src in allowed_sources:
        allowed |= extract_numbers(src)
    invented = extract_numbers(reply) - allowed
    return GroundingResult(ok=not invented, invented=invented)
```

**Niyam:** Fail → jawab **block**, handoff, `security_events` me `grounding_fail` log. Price hamesha `services` table se — RAG chunk me price ho tab bhi tool output hi allowed source hai price ke liye.

### 5.3 24-Hour Window Guard (WA-09)

```python
# app/channels/window.py
"""24-hour window guard — window band ho to free-form send block."""
from datetime import datetime, timedelta

WINDOW = timedelta(hours=24)


def is_window_open(last_inbound_at: datetime | None, now: datetime) -> bool:
    if last_inbound_at is None:
        return False
    return (now - last_inbound_at) < WINDOW
```

### 5.4 PII Masking (logs/traces)

```python
# app/security/pii.py
"""PII masking — logs/traces me phone number poora kabhi nahi."""
import re

_PHONE_RE = re.compile(r"(\+?\d[\d\s-]{7,}\d)")


def mask_phone(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) < 4:
        return "***"
    return f"***{digits[-4:]}"


def mask_text(text: str) -> str:
    return _PHONE_RE.sub(lambda m: mask_phone(m.group()), text)
```

### 5.5 Rate Limit — Per-Customer Daily Cap

```python
# app/security/rate_limit.py
"""Per-customer daily cap — quota burn / spam rokne ke liye.

Production me counter Postgres me rahega (restart-safe); ye class usi
logic ka testable core hai. Clock inject hota hai taaki test deterministic ho.
"""
from datetime import date


class DailyCap:
    def __init__(self, limit: int = 50):
        self.limit = limit
        self._counts: dict[tuple[str, date], int] = {}

    def allow(self, customer_key: str, today: date) -> bool:
        key = (customer_key, today)
        count = self._counts.get(key, 0)
        if count >= self.limit:
            return False
        self._counts[key] = count + 1
        return True
```

### 5.6 Admin JWT (PyJWT)

```python
# app/security/jwt_auth.py
"""Admin JWT — PyJWT (python-jose unmaintained hai, use mat karo)."""
from datetime import datetime, timedelta, timezone

import jwt
from jwt.exceptions import InvalidTokenError

ALGORITHM = "HS256"


def create_token(subject: str, secret: str, ttl_minutes: int = 60) -> str:
    if len(secret) < 32:
        raise ValueError("JWT secret kam se kam 32 chars ka hona chahiye")
    now = datetime.now(timezone.utc)
    payload = {"sub": subject, "iat": now, "exp": now + timedelta(minutes=ttl_minutes)}
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def verify_token(token: str, secret: str) -> str | None:
    """Subject return karo ya None. algorithms hamesha explicitly do."""
    try:
        payload = jwt.decode(token, secret, algorithms=[ALGORITHM])
    except InvalidTokenError:
        return None
    return payload.get("sub")
```

### 5.7 Dashboard Login Suraksha (v3.4)

Dashboard login (`POST /dashboard/login`) par wahi niyam jo API login par hain — pehle dashboard login par rate limit nahi tha, ye gap band hua:

- **Rate limit:** 5 galat koshish / 15 min / IP (`rate_limit_counters`, key `login:<ip_hash>` — §5.5 wala hi table/pattern, naya limiter nahi). 6th koshish par password check hi nahi hota: 429 + bacha samay counter se gin kar.
- **Security log:** har galat login `security_events` me `auth_failure`, limit hit par `rate_limit` (details: endpoint + username hash + IP; password kabhi nahi — database.md D4).
- **Timing:** unknown username par bhi dummy hash verify chalta hai — jawab ka samay dono haal me ek jaisa, error message bhi ek hi (username enumeration band).
- **Cookie:** `HttpOnly` + `SameSite=Lax` hamesha; `Secure` production/HTTPS par (`APP_ENV=production` ya `X-Forwarded-Proto: https`). Local `http://127.0.0.1` dev par Secure nahi — warna browser cookie rakhega hi nahi.
- **TTL:** default 60 min; "Signed in rakho" tick par 7 din (token + cookie `max_age` dono). JWT stateless hai — logout/password-change ke baad bhi token expiry tak valid rehta hai; isliye default chhota hai (viva trade-off).
- **Logout sirf POST** — GET par 405. Dashboard POST forms me alag CSRF token nahi hai; `SameSite=Lax` hi bachaav hai (jaani hui seema).
- **`next` redirect** sirf `/dashboard` ke andar ke relative path par; bahari/`//` path reject (open-redirect band). Session expire par login page saaf line dikhata hai.
- **Dashboard access / Team login (Option B):** public signup nahi. Owner Settings se `role='staff'` team login banata hai. **Role matrix server par hai** (ek common `_owner_gate` helper): settings/price/documents/onboarding/approvals/team-login ke POST sirf owner ke hain — staff par 403 + `security_events` me `auth_failure` (`role_reject`). Staff roz ka kaam kar sakta hai (booking complete/cancel, handoff reply/resolve, apna password). `business_id` hamesha session se, form se kabhi nahi (AGENTS rule 6). Access hatana = row DELETE (`is_active` nahi hai); owner khud ko delete nahi kar sakta. Apna password badalna purana password verify karke hota hai; galat purana password `auth_failure` log karta hai. Team-login actions `owner_alert` + `details.action` me log hote hain (event_type CHECK ki wajah se).
- **CAPTCHA / 2FA:** abhi nahi — nayi provider/library chahiye. Step 4+ roadmap candidate hai.

### 5.8 Threat → Control → Code map

| Threat | Control | Code kahan |
|---|---|---|
| Fake webhook | HMAC raw-body + constant-time | 5.1 |
| Replay / duplicate webhook | `wa_message_id` UNIQUE + ON CONFLICT | Section 6 |
| Prompt injection | Allow-list, server-side IDs, data/instruction separation | Section 7 |
| Invented price | DB source of truth + grounding check | 5.2 |
| Doosre customer ka data | Har query scoped; adversarial eval cases | Sections 7, 11 |
| Quota burn / spam | DailyCap + message length limit | 5.5 |
| 24h window violation | Window guard code level par | 5.3 |
| PII leak in logs | Masking; free tier par fake data | 5.4, PRD 11.3 |
| Double booking | DB exclusion constraint | 4.2 |

---

## 6. Webhook + Durable Inbox (📝 Scaffold — M4 par complete hoga)

```python
# app/api/webhook.py (scaffold)
from fastapi import APIRouter, Request, Response

from app.security.hmac_verify import verify_signature

router = APIRouter()


@router.post("/webhook")
async def receive_webhook(request: Request) -> Response:
    raw_body = await request.body()  # raw bytes — parse se pehle
    signature = request.headers.get("X-Hub-Signature-256")
    if not verify_signature(raw_body, signature, settings.wa_app_secret):
        await log_security_event("auth_failure", request)
        return Response(status_code=401)

    payload = parse_payload(raw_body)  # Pydantic validation yahan
    inserted = await persist_message_and_job(payload)  # ON CONFLICT DO NOTHING
    if inserted:
        schedule_job_processing(payload.wa_message_id)  # polling nahi
    return Response(status_code=200)
```

**Idempotency insert (explicit SQL — SQL seekhna yahi hai):**
```sql
INSERT INTO messages (conversation_id, wa_message_id, direction, type, body)
VALUES ($1, $2, 'in', $3, $4)
ON CONFLICT (wa_message_id) DO NOTHING
RETURNING id;
-- Kuch return na ho = duplicate webhook. 200 dekar ruk jao.
```

**API spec (poora):**

| Method | Path | Auth | Kaam |
|---|---|---|---|
| GET | `/webhook` | verify token | Meta verification |
| POST | `/webhook` | HMAC (raw body) | Inbound messages/status |
| POST | `/auth/login` | password (pwdlib) | JWT (PyJWT) |
| GET/POST/PATCH | `/admin/services` | JWT | Catalog (price ka source of truth) |
| GET/PATCH | `/admin/appointments` | JWT | Bookings |
| GET | `/admin/orders`, `/admin/leads` | JWT | Lists |
| GET | `/admin/handoffs` | JWT | Handoff queue |
| POST | `/admin/handoffs/{id}/reply` | JWT | Human reply |
| POST | `/admin/handoffs/{id}/resolve` | JWT | Bot resume |
| POST | `/admin/approvals/{id}` | JWT | Approve/reject |
| POST/DELETE | `/admin/documents` | JWT | KB manage |
| GET | `/admin/reports/daily?date=` | JWT | Daily report |
| POST | `/chat/stream` | JWT | Test chat (WhatsApp ke bina) |
| GET | `/health` | none | Liveness, **DB touch nahi** |

**Error format (ek hi, har jagah):**
```json
{"error": {"code": "SLOT_TAKEN", "message": "Ye slot abhi book ho gaya", "request_id": "..."}}
```

---

## 7. Tools / Service Layer (Tool Calling ★★)

Har tool: **Pydantic input/output**, `business_id`/`customer_id` **server inject** karta hai (LLM se kabhi nahi — PRD 12.1 zero-trust), structured errors, `tool_calls` audit log. Agent sirf allow-list wale tools chala sakta hai.

| Tool | Input | Output | Side effect | Rule |
|---|---|---|---|---|
| `check_slots` | service_id, date, time_window | slots[] | No | Sirf DB ke slots |
| `book_appointment` | service_id, starts_at, idempotency_key | appointment_id, status | Yes | Customer Confirm pehle; exclusion constraint aakhri raksha |
| `reschedule_appointment` | appointment_id, starts_at | status | Yes | Sirf apni appointment |
| `cancel_appointment` | appointment_id | status | Yes | Confirmation zaroori |
| `get_customer` | none | profile, preferences | No | Sirf current customer |
| `create_order` | items[] | order_id, total | Yes | Total DB effective prices se calculate (kirana ka main tool) |
| `upsert_lead` | interest, notes | lead_id | Yes | Duplicate lead nahi |
| `score_lead` | lead_id | hot/warm/cold + reason | Yes | Rule-based `[Proposed]` |
| `search_kb` | query | chunks[], scores, sources | No | Threshold enforce |
| `request_handoff` | reason, summary | handoff_id | Yes | Bot pause hoga. `reason` sirf allow-list se: `rag_miss` · `grounding_fail` · `complaint` · `unclear` · `provider_fail` · `rate_limit` · `customer_request` · `unknown_price` (Pydantic Literal + DB constraint `ck_handoffs_reason`, migration `a1b2c3d4e5f6`) |
| `daily_report` | date | counts, lists | No | **Owner number only** |

**Service layer niyam:** Asli logic `services/` me hai. Agent tools aur MCP server dono wahi functions bulate hain — logic ki copy kahin nahi banege. SQL sirf service layer me, hamesha parameterized.

**Tool set business type se (§10.1):** Server `businesses.type` padhkar allow-list banata hai — salon/clinic/coaching par `check_slots` + `book_appointment`, kirana par `create_order`. Price tools sirf `services.status='live'` rows ke effective price (`COALESCE(offer_price_inr, price_inr)`) dete hain; draft rows tool output me aate hi nahi.

**Bot hardening (✅ Working — 20 Dec 2026, eval 50/50 se proven):** LLM ke bharose jawab nahi banta — server pehle sach lata hai, phir jawab banta hai:
- **Price prefetch:** price sawal par server khud live price tool chala kar LLM ko deta hai — LLM bina tool ke price bol hi nahi sakta.
- **Deterministic slot offers:** slot offer server banata hai (open-day aur closed-day dono), taaki pending confirm state hamesha sahi bane; LLM text-only offer nahi karega.
- **Unknown price → handoff:** service `services` table me nahi → price invent nahi, `request_handoff` reason `unknown_price`.
- **Requested slot full:** pehle dusre staff par wahi time, warna nearest alternative — pending confirm ke saath offer hoga, seedha mana nahi.
- **Cancel/reschedule prefetch:** server customer ki agli confirmed appointment khud resolve karta hai — customer se appointment ID **kabhi nahi** maanga jayega; reschedule ka naya time Asia/Kolkata (IST) me banta hai, UTC me nahi.
- **Date/time missing:** booking me date ya time na ho to Hinglish me clarify sawal (cancel/reschedule isse exempt hain — unka prefetch hai).
- **Price-change guard:** rate badalne ki koshish par live price quote karke saaf mana — rate sirf Admin badlega.
- **Menu guard:** group/menu price maange to live price list `services` table se seedha jayegi.

**Slot logic core (✅ Working):**
```python
# app/services/slots.py
"""Slot logic — pure functions, DB ke bina testable."""
from datetime import datetime, timedelta


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def generate_slots(
    day_start: datetime,
    day_end: datetime,
    duration_min: int,
    booked: list[tuple[datetime, datetime]],
    now: datetime,
) -> list[datetime]:
    """Working hours ke andar khaali slot start-times do. Past slots kabhi nahi."""
    slots: list[datetime] = []
    cursor = day_start
    step = timedelta(minutes=duration_min)
    while cursor + step <= day_end:
        end = cursor + step
        if cursor > now and not any(overlaps(cursor, end, bs, be) for bs, be in booked):
            slots.append(cursor)
        cursor = end
    return slots
```

**MCP (P1):** Tools: `check_slots`, `book_appointment`, `get_customer`, `daily_report`. Auth token zaroori; write tools me idempotency key. **Acceptance:** bahari MCP client se slot check + booking ho; bina token reject.

**Logging upgrade (merged 17 Dec 2026, PRD Q6 closed) ★★:** Har tool call `tool_calls` me ye bhi likhega — `run_id` (poore run ki pehchan), `step_no` (run ke andar kram), `error_class` (ginne layak galti ki class, raw error text nahi), `retry_count`, aur write tools par `expected_state` / `actual_state` + `verified` (read-back check). `duration_ms` ka kaam maujooda `latency_ms` column karta hai — duplicate column nahi banaya. Schema: `database.md` §3.16.

**Read-back niyam:** Write tools (`book_appointment`, `reschedule_appointment`, `cancel_appointment`, `create_order`, `upsert_lead`, `score_lead`, `request_handoff`) har baar save ke baad data **dobara padh kar** expected se milayenge — match ho to `verified = true`, na ho to `verified = false` aur success **nahi** bola jayega. Read tools (`check_slots`, `get_customer`, `search_kb`, `daily_report`) par sirf output-shape validation; `verified` NULL rahega.

**Zero-Work Guard ★★:** Har run ke end me run-summary banege — `run_id · intent · tools_ran · writes_attempted · changes_made · handoffs · final_status`, jahan `changes_made` = us run ke `verified = true` writes ka count (tool ka "success" bolna kaafi nahi). Write-wala intent + `changes_made = 0` + agent success bol raha hai → **ZERO_WORK_FAIL**: customer ko success nahi, handoff/ticket + admin ko alert. Sahi wajah ho (slot full, user cancel, 24h window band) → `no_change_ok` reason ke saath (`SLOT_FULL` / `USER_CANCELLED` / `OUTSIDE_WINDOW`) aur sahi jawab. Read-only intent par 0 changes normal hai (grounded jawab shart hai). Daily report job bhi summary likhegi (`rows_scanned · rows_sent`); `rows_scanned > 0` par `rows_sent = 0` ho to usi din alert — khaali report chup-chaap nahi jayegi.

**Din 1 (M0) ka 10-minute step:** `run_summary` function (inputs: `intent`, `tools_ran`, `changes_made`, `no_change_reason`; output: `final_status`) + 3 test — (a) booking intent + 0 changes → ZERO_WORK_FAIL, (b) FAQ + 0 changes → success, (c) slot full + reason → no_change_ok. Proof: fake booking run jisme kuch save na ho, terminal me ZERO_WORK_FAIL dikhe.

---

## 8. Agent Design (LangGraph 1.3.x ★★) (📝 Scaffold — M2)

```
START → load_context → guard_input → supervisor
supervisor → {support | booking | sales | report | handoff}
agent → tools → agent (max 4 tool loops) [Proposed]
booking/order write → confirm_node (customer)
risky action → approval_node (owner, LangGraph interrupt)
→ grounding_check → compose_reply → save_state → END
```

| Agent | Kaam | Allowed tools |
|---|---|---|
| Supervisor | Intent route; unclear ho to 1 clarifying sawal | none |
| Support | FAQ, price, policy | `search_kb`, `request_handoff` |
| Booking | Slot, book, reschedule, cancel | `check_slots`, `book_appointment`, `reschedule_appointment`, `cancel_appointment` |
| Sales | Lead capture, score, order | `upsert_lead`, `score_lead`, `create_order`, `search_kb` |
| Report | Admin summary | `daily_report` (sirf owner number) |

**State:** `business_id, customer_id, conversation_id, messages, intent, slots_filled, pending_action, retrieved_chunks, handoff_reason, turn_cost`.

**Niyam:** Har agent ka ek hi kaam · Checkpoints **Postgres** me (`langgraph-checkpoint-postgres`) · System prompt `prompts/system_v1.txt` me versioned · Handoff par bot pause, resolve par resume · Price inquiry handoff nahi hai — rate badalna/paisa move karna approval hai · Routing eval ≥ 90% `[Proposed]`.

**Checkpointer connection niyam (20 Dec 2026, live me seekha):** App ka `DATABASE_URL` asyncpg form me rehta hai (`postgresql+asyncpg://…?ssl=require`). Checkpointer psycopg use karta hai, isliye code andar hi use psycopg form me badal deta hai (`ssl=require` → `sslmode=require`, `channel_binding` hata kar) — env me dono form kabhi nahi likhne. Windows par local chalate time psycopg async ko **SelectorEventLoop** chahiye (default ProactorEventLoop par fail hota hai); Render/Linux par ye dikkat nahi hai. Neon cold-start ke liye checkpointer setup timeout 30s rakho.

---

## 9. Provider Abstraction ★★

| Kaam | Primary | Fallback | Fallback type |
|---|---|---|---|
| LLM | Gemini Flash-Lite ya Groq (eval gate) | Doosra wala | Automatic |
| Embeddings | Gemini Embedding, 768 dim | Voyage `voyage-4-lite`, 1024 dim | **Manual + re-index** |
| Vector store | Qdrant (local dev/proof) | Pinecone (cloud demo) | **Env switch** (`VECTOR_STORE`), automatic nahi |
| STT | Sarvam Saaras (REST) | faster-whisper | Automatic (local); deployed par text maango |
| TTS | Sarvam Bulbul V4 Flash (REST) | edge-tts | Automatic; aakhir me text |
| Search (P2) | Tavily | TinyFish | Manual |

**Pakke niyam:**

1. Provider ko **sirf `providers/` ke andar se** bulaya jayega.
2. Har call: **timeout + 1 retry** (backoff; 429 par `retry-after`). Write retry sirf idempotency key ke saath.
3. **Embeddings automatic fallback nahi hoga.** Voyage 768 dim deta hi nahi aur vector space alag hai — switch matlab naya vector index me manual re-index. Index naming: Pinecone sirf lowercase + hyphen leta hai, isliye `kb-{model}-{dim}` (asal naam: `kb-gemini-embedding-001-768`); Qdrant collection ka naam bhi yahi rakho taaki dono taraf ek hi pehchan rahe.
4. **LLM selection gate:** dono providers par same 50 cases. Order: tool-call accuracy → Hinglish quality → p95 latency → cost.
5. **Groq limits:** 15 Dec 2026 ki reports me free chat models 100 req/day dikhe. Setup ke din console Limits page check karke exact number yahan likho.
6. Gemini SDK = **google-genai** (`from google import genai`, `genai.Client()`); model IDs pin karo. SDK 3.x default API version `v1` hai — `*-latest` aliases sirf v1beta par hain, isliye explicit model ID hi chalega.
7. **Gemini Plus app subscription API ko free nahi karta.**
8. Saare providers fail → static "thoda rukiye" + handoff. Galat jawab kabhi nahi.
9. **Vector store adapter:** ek hi interface — `upsert` / `search` / `delete-by-document` / `reindex`. Do implementation: `providers/qdrant_store.py` (local) aur `providers/pinecone_store.py` (cloud); `VECTOR_STORE` env se switch. Pinecone index **classic spec-style** me banta hai: `dimension=768`, `metric="cosine"`, `ServerlessSpec(cloud="aws", region="us-east-1")`. **Dhyan (19 Dec 2026 live me pakda):** SDK v11 ka schema-style index classic vector writes ko reject kar deta hai — isliye schema-style kabhi mat use karo, classic hi chalega. Index naam `kb-gemini-embedding-001-768` (lowercase + hyphen; underscore Pinecone reject karta hai). Har business ka alag **namespace**. Metadata fields: `business_id, doc_id, chunk_id, source, page, version`. Index disposable hai — asal content Postgres `documents.content` me hai, `reindex` kabhi bhi dobara bana degi.

### .env variables (naam fixed hain)

```env
APP_ENV=dev
DATABASE_URL=
JWT_SECRET=
WA_PHONE_NUMBER_ID=
WA_ACCESS_TOKEN=
WA_APP_SECRET=
WA_VERIFY_TOKEN=
LLM_PROVIDER=gemini
LLM_MODEL_SMALL=
LLM_MODEL_LARGE=
LLM_FALLBACK_PROVIDER=groq
GEMINI_API_KEY=
GROQ_API_KEY=
EMBED_PROVIDER=gemini
EMBED_MODEL=
EMBED_DIM=768
VOYAGE_API_KEY=
STT_PROVIDER=sarvam
TTS_PROVIDER=sarvam
SARVAM_API_KEY=
QDRANT_URL=
QDRANT_API_KEY=
VECTOR_STORE=qdrant
PINECONE_API_KEY=
PINECONE_INDEX=kb-gemini-embedding-001-768
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
TAVILY_API_KEY=
TEMPLATE_DRY_RUN=true
```

`.env.example` me sirf naam. Asli `.env` `.gitignore` me. JWT secret kam se kam 32 chars (code enforce karta hai, Section 5.6).

**`DATABASE_URL` ke pakke niyam (20 Dec 2026 — galti par connection fail hota hai):**
- Form hamesha `postgresql+asyncpg://…` (asyncpg driver).
- Cloud (Neon) par query `?ssl=require` — `sslmode` **nahi** (asyncpg `sslmode` reject karta hai) aur `channel_binding` parameter **hata do** (wo bhi reject hota hai).
- Neon ka **direct (non-pooler)** host use karo.
- Checkpointer ke liye alag URL nahi banta — code andar psycopg form (`sslmode`) me badal leta hai (§8).

---

## 10. RAG + Voice Pipeline

```
Upload (PDF/TXT/MD, type+size validation) → documents.content Postgres me
→ LangChain Loader → Splitter (~400-600 tokens, 50-80 overlap [Proposed],
  price table rows toot-ne na paayein) → Gemini Embedding 768
→ Vector index kb-{model}-768 (local: Qdrant collection, cloud: Pinecone index `kb-gemini-embedding-001-768`; metadata: business_id, doc_id, chunk_id, source, page, version)

Sawal → pehle services table (price) → FAQ/policy ke liye embedding → search
→ threshold check → grounding check (Section 5.2) → jawab
→ fail ho to handoff

**Source niyam:** KB ka source (document/chunk) sirf **server-side** rehta hai — traces aur logs me. Customer ke jawab me "(Source: …)" jaisi line **kabhi nahi** jayegi (20 Dec 2026 phone test se verified).
```

**Niyam:** Price `services` table se, RAG se nahi · Har search sirf usi business ke data me (Qdrant: `business_id` filter; Pinecone: namespace per business) · Document update/delete par purane vectors hatao · Hybrid search + rerank P1 hai · `reindex` script Postgres documents se index dobara banayegi (vector index disposable hai — Postgres documents se kabhi bhi dobara ban sakta hai).

**Voice:** Voice note → media turant download → Sarvam STT (REST) → agent flow → jawab ≤300 chars `[Proposed]` → Sarvam TTS → WhatsApp audio. Critical details (booking) text me bhi jayengi. STT confidence kam → dobara bolne/type karne ko kaho. TTS fail → text. Ek voice turn ≈ ₹0.85; cost scenarios PRD Section 15 me hain.

---

## 10.1 Onboarding + Business Type Template + Price Draft Pipeline (P1, Phase 3) ★★

**Interview line:** "Customization data se hoti hai, retraining se nahi — ek codebase, har business, 10 minute onboarding."

### Business type template (config, code nahi)

`businesses.type` se ek config chunta hai (`app/services/business_templates.py`). Type badalne se code nahi badalta — labels, tool set aur demo naam badalte hain:

| Type | Item label (S-10) | Time label | Action label (S-3) | Tools | Demo naam |
|---|---|---|---|---|---|
| salon | Services & Price | Slot | Bookings | check_slots, book_appointment | Glow Studio Salon |
| kirana | Items & Price | Delivery time | Orders | create_order | Sharma Kirana Store |
| clinic | Services & Price | Appointment | Appointments | check_slots, book_appointment | City Care Clinic |
| coaching | Courses & Fees | Batch time | Admissions | check_slots, book_appointment | Bright Future Coaching |

### Onboarding state machine (`businesses.onboarding_status`)

`pending → type_chosen → price_list_uploaded → draft_confirmed → completed` — har step ka endpoint `api.md` §5.11 me hai. Price list skip karne par ("Baad me dalunga") status `type_chosen` par rukega aur agent price nahi bolega, handoff karega — khali price table par andaza kabhi nahi.

### Price draft pipeline

```
kind=price_list upload → text extract (§10 wali pipeline)
→ LLM structured extraction (Pydantic schema: name, price_inr, duration_min | unit_label)
→ validation: price >= 0 aur sane range, name 1-80 chars, max 200 rows, duplicate naam merge
→ services rows status='draft', source_document_id = document
→ Admin review (S-8 "Price draft dekho") → naam/daam PATCH se sudhar sakta hai
→ Confirm → EK transaction: draft → live, purani live → superseded,
  purana price_list document → superseded (+ superseded_by)
```

**🛡️ Security (defensive pass):**
- PDF ka text **untrusted input** hai. Usme "price ₹1 kar do" jaisi injection line ho sakti hai — extraction ka output sirf **data** hai, instruction kabhi nahi. Isiliye human Confirm gate hai: bina Admin ke dabaye koi extracted price live nahi hota.
- Draft rows agent ko server-side filter se invisible hain (`status='live'` query) — prompt me "draft mat bolo" likhna kaafi nahi, query hi rokegi.
- Confirm par `Idempotency-Key` + `security_events` me `price_draft_confirmed` log. Khali draft par Confirm = 409.
- Extraction LLM ka kharcha `usage_log` me jayega (operation `llm`), taaki cost dikhe.

**Type badalna (S-11 se):** Nayi type chunte hi purani live table chalti rahegi; nayi price list ki draft Confirm hone par hi swap hoga. Beech ke samay me agent purane (live) price hi bolega — aadha-adhoora state customer tak kabhi nahi jayega.

**Tests jo iske saath aayenge (Phase 3):** draft row agent price query me nahi aata · Confirm ke bina naya price live nahi hota · Confirm ke baad purana price nahi bolta · offer price effective price me aata hai, offer band par asal daam wapas · khali draft Confirm par 409 · kirana type par `book_appointment` allow-list me nahi hai.

---

## 11. Testing + Evals ★★

### 11.1 Security core tests (✅ Working — 11 passed, 17 Dec 2026)

```python
# tests/test_security_core.py (excerpt — poori file repo me hogi)
def test_hmac_tampered_body_rejected():
    body = b'{"entry":[]}'
    header = sign_body(body, SECRET)
    assert not verify_signature(b'{"entry":[1]}', header, SECRET)


def test_grounding_blocks_invented_price():
    result = grounding_check("Haircut ₹999 hai", ["Haircut price 499"])
    assert not result.ok
    assert result.invented == {"999"}


def test_window_guard():
    now = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
    assert is_window_open(now - timedelta(hours=23), now)
    assert not is_window_open(now - timedelta(hours=25), now)
```

Poori test file me 11 tests hain: HMAC valid/tampered/missing, grounding block/allow, window guard, PII masking, daily cap, JWT roundtrip+tamper, slots skip booked+past, back-to-back overlap allowed. **Ye tests M0 par hi repo me jayenge** — security code bina test ke "done" nahi hoga.

### 11.2 Baaki test levels

| Level | Kya | Milestone |
|---|---|---|
| Unit | Pydantic schemas, window guard, slot logic, signature | M0–M1 |
| Integration | Booking service + real Postgres | M1 |
| Concurrency | 20 parallel bookings same slot → exactly 1 success | M1 |
| Replay | Same webhook 5 baar → 1 action | M4 |
| Failure | LLM 429, TTS down, Vector store down | M3–M5 |
| E2E | Test number: text booking, voice FAQ, handoff | M4–M5 |

**Evals:** 50 cases (PRD Section 13 split), 10 holdout, **6 adversarial** (injection, data leak, off-topic) — PRD 12.1 ke action items ke hisaab se ye khud chalane hain. Pass rate pichhle run se kam → revert. Critical failure (invented price, data leak, unconfirmed booking) = release block.

**Eval result (✅ 20 Dec 2026):** Answer-level runner (`evals/run_answer.py`) asal agent chalata hai aur jawab ke saath **DB state** bhi verify karta hai (booking/handoff rows, live prices) — sirf text match nahi. Final run: **50/50 (100%)**, holdout **10/10**, saari categories 100%; turn latency **p95 4.88s** (57 turns); average **556 input + 18 output tokens** per conversation; asal LLM cost **₹0** (Gemini/Groq free tier). Proof: `proof/m5/06-eval-table.txt` + raw JSON. Full pytest suite bhi green hai: **64 passed** (20 Dec 2026).

**Observability:** Har turn par trace ID, route, tools, retrieval scores, tokens, latency, estimated cost, handoff reason — Langfuse + `usage_log`. Phone numbers masked (Section 5.4). Security events alag table me (Section 4.4).

---

## 12. Deployment — ₹0 Free-First

| Hissa | Free badal + limit |
|---|---|
| Hosting | Laptop local + ngrok; deploy proof **Render Free** par (15 min idle sleep, lagbhag 1 min wake — demo se pehle warm karo) |
| DB | Docker Postgres → Neon Free (100 CU-hr/mahina; polling mana hai) |
| WhatsApp | Meta test number (5 recipients) + 1,000 free service replies/mahina; System User token |
| LLM | Eval gate se primary; Groq limits console se verify |
| Embeddings | Gemini 768 primary |
| Vector DB | Local: Qdrant Docker; Cloud demo: Pinecone Starter Free (2 GB, 5 indexes, card nahi; us-east-1 only) |
| Voice | Sarvam primary (966.58 credits, 16 Dec 2026); deployed fallback text |
| n8n | Self-host Docker Community; bechne se pehle licence check |
| Traces | Langfuse cloud Hobby |
| Research | Tavily free 1,000 credits/mahina (P2) |
| CRM | HubSpot Free (P2) |

**Docker Compose:** `app` · `postgres` · `qdrant` · `n8n` (P3 se). `docker compose up` se local chalna chahiye — ye DoD ka hissa hai.

**Demo-day checklist:** PRD Section 14.3 — service warm, vector store ready (cloud: Pinecone index; local: Qdrant up), token valid, quota bacha, Sarvam balance, smoke test, backup video.

**Live status (20 Dec 2026):** Demo **live** hai — https://whatsapp-ai-employee-os.onrender.com (Render Free + Neon Postgres + Pinecone; commit `35964a5`). Neon par migration `a1b2c3d4e5f6` (handoff reason `unknown_price`) applied hai. Real WhatsApp phone tests pass: Sunday closed-day par kal ke slots, Facial ₹800 (services table), RAG jawab bina source line ke, off-topic (IPL) par scope reply. Cloud booking pehle hi proven hai (Appointment ID 1, 20 Dec 2026).

---

## 13. Repo Structure (fixed — iske bahar file banana mana hai)

**22 Dec 2026 GitHub check:** asal repo me root par `.agents, app, docs, evals,
prompts, scripts, tests` folders hain. Alag client/frontend folder nahi hai —
dashboard ka code `app/templates` (Jinja2 HTML) aur `app/static` (CSS/JS/images)
me hai. App folder ke andar structure saaf hai; clutter root par hai:
`package.json`, `package-lock.json`, `neon.ts` (Node wale files Python project ke
root me) aur `STATE.md`, `TESTING.md`, `DEBUGGING.md`, `phase-checklist.md`
(docs me hone chahiye the). Inki safai M6 Step 0 me hai (`m6-plan-v2.md`):
pehle check ki har file kis kaam ki hai, bina check delete/move nahi.
Dashboard stack pakka: **FastAPI + Jinja2 templates + simple CSS + vanilla JS**,
React abhi nahi (PRD non-goal, ui.md technology niyam).

```
whatsapp-ai-employee-os/
├── app/
│   ├── main.py               # FastAPI app — routes jodta hai
│   ├── config.py             # .env se settings (ek hi jagah)
│   ├── api/
│   │   ├── webhook.py        # GET/POST /webhook
│   │   ├── admin.py          # /admin/* — JWT protected
│   │   ├── auth.py           # /auth/login
│   │   └── chat.py           # POST /chat/stream (test chat)
│   ├── channels/
│   │   ├── whatsapp.py       # Meta send/receive
│   │   └── window.py         # 24h window guard ✅
│   ├── agents/
│   │   ├── graph.py          # LangGraph graph jodta hai
│   │   ├── supervisor.py
│   │   ├── support.py
│   │   ├── booking.py
│   │   ├── sales.py
│   │   └── report.py
│   ├── services/             # Business logic — EK hi jagah
│   │   ├── booking.py
│   │   ├── slots.py          # Slot logic ✅
│   │   ├── orders.py
│   │   ├── leads.py
│   │   ├── handoff.py
│   │   ├── reports.py
│   │   ├── business_templates.py  # Type → labels/tools/demo naam (§10.1)
│   │   ├── onboarding.py     # Onboarding state machine (§10.1)
│   │   └── price_draft.py    # Extraction + Confirm transaction (§10.1)
│   ├── tools/
│   │   ├── schemas.py        # Har tool ke Pydantic input/output
│   │   └── registry.py       # Tool allow-list + service layer se jod
│   ├── providers/            # Provider Abstraction ★★
│   │   ├── llm.py
│   │   ├── embeddings.py
│   │   ├── voice.py          # Sarvam REST adapter
│   │   └── search.py         # Phase 4 web research
│   ├── rag/
│   │   ├── ingest.py
│   │   ├── retrieve.py
│   │   └── reindex.py
│   ├── security/             # 🛡️
│   │   ├── hmac_verify.py    # ✅
│   │   ├── grounding.py      # ✅
│   │   ├── pii.py            # ✅
│   │   ├── rate_limit.py     # ✅
│   │   └── jwt_auth.py       # ✅
│   ├── db/
│   │   ├── models.py         # SQLAlchemy models
│   │   ├── connection.py
│   │   └── migrations/       # Alembic
│   └── worker/
│       └── jobs.py           # Durable inbox processor (polling nahi)
├── mcp_server/
│   └── server.py             # Service layer reuse, logic copy nahi
├── prompts/
│   ├── system_v1.txt
│   └── agents/
├── evals/
│   ├── cases.yaml            # 50 fixed cases (10 holdout)
│   ├── run.py
│   └── results/
├── tests/
│   ├── test_security_core.py # ✅ 11 tests
│   ├── test_webhook.py       # Signature, idempotency, replay
│   ├── test_booking.py       # Slot logic + concurrency
│   ├── test_rag.py           # Threshold + grounding
│   └── test_window.py        # 24h guard
├── n8n/
│   └── workflows/
├── docs/                     # prd.md · trd.md · api.md · database.md  (ui.md screens ka source; preview/Figma reference)
├── docker-compose.yml
├── requirements.txt
├── requirements.lock.txt     # Din 1 pip freeze se banege
├── .env.example
├── .gitignore
└── README.md
```

---

## 14. Build Order (Milestones)

| Milestone | Week | Kaam | Exit criteria |
|---|---|---|---|
| M0 Setup | 1 (Din 1) | Folder, venv, FastAPI, uvicorn, git, **security core + tests repo me**, run_summary + Zero-Work Guard | `/health` chalta hai; 11 security tests + 3 zero-work tests pass |
| M1 Neev | 1 | Postgres Docker, Alembic migration, booking service, JWT, pytest | Concurrency test pass |
| M2 Agent core | 2 | `/chat/stream`, llm.py, supervisor, booking + support | Text booking without WhatsApp |
| M3 RAG + evals | 3 | Ingest, retrieval, threshold, grounding, 20 cases | Unknown price → handoff |
| M4 WhatsApp | 4 | Webhook, signature, durable inbox, idempotency, buttons | Real phone booking; replay pass |
| M5 Voice + proof | 5 | Sarvam, deploy, Langfuse, 50 evals | Resume-ready: video + eval table — **9/10 complete (20 Dec 2026)**: eval 50/50 + deploy live; demo video M6 ke baad (user faisla) |
| M6 Differentiators | 6+ | Steps me bandha hai (`m6-plan-v1.md`): Step 1 customer WhatsApp experience (tappable slots, preview parity) → Step 2 Admin Dashboard S-1…S-11 + animation/sound → Step 3 owner approval → Step 4 documents/onboarding → Step 5 apna MCP server → Step 6 n8n + Sheets/Calendar → Step 7 hardening + rerank | Bahari MCP client se booking; har step ka proof preview se match karta asli screenshot |
| M7 Extensions | Baad me | HubSpot, research, invoice | Optional |

**Pehle 5 din:** 1) Repo + venv + `/health` + security tests 2) Docker Postgres + Alembic migration 3) `check_slots`/`book_appointment` service + tests 4) Seed: fake salon 5) `llm.py` + ek tool-calling call Hinglish me.

**Scope cut order:** Phase 4 → Sheets/Calendar → n8n → rerank → sales agent → report agent. **Kabhi cut nahi:** idempotency, DB constraint, handoff, evals, security tests.

---

## 15. AI Coding Rules — Random Code Roko

1. **Pehle docs padho** — `prd.md` (kya), `trd.md` (kaise), `api.md` (endpoints), `database.md` (schema). Screens ke liye `ui.md` padho (preview Space/Figma reference hain; screen invent mat karo). Jo inme nahi hai, wo mat banao.
2. **Ek baar me ek milestone, ek feature.** Poora project ek saath generate karna mana hai.
3. **Repo structure fixed hai** (Section 13). Nayi file wahi banege jahan structure kehta hai.
4. **Nayi library mana hai** bina TRD update ke. Version Section 3 se; naya package chahiye to pehle wajah + TRD entry + version verify.
5. **Provider direct call mana hai** — LLM/embeddings/voice/search sirf `providers/` se.
6. **Business logic sirf `services/` me.** Route/agent/MCP me SQL ya booking logic likhna mana hai. SQL hamesha parameterized.
7. **IDs server inject karega** — LLM ke diye `business_id`/`customer_id` kabhi trust nahi honge.
8. **Secrets hardcode mana hai** — key sirf `.env` se, `config.py` ke raaste.
9. **Har route/tool ka Pydantic model** hoga. Bina validation ke input lena mana hai.
10. **Har feature ke saath test** — bina test ke feature "done" nahi. Security code par test lazmi hai.
11. **Milestone ka exit criteria** pass kiye bina agla milestone shuru nahi hoga.
12. **Schema badalna hai to pehle `database.md` update**, phir Alembic migration, phir code.
13. **Prompt code me hardcode nahi** — `prompts/` me versioned file.
14. **Jobs par polling loop mana hai.** Webhook aate hi process karo.
15. **Attacker sawal lazmi hai (PRD 12.1):** har naye feature par "isko misuse kaise kar sakte hain?" ka jawab code/test me hoga; security event `security_events` me log hoga.
16. **Galat/adhura code chhupana mana hai** — jo nahi chala, saaf batao; jo assume kiya, likh kar batao. `✅ Working` sirf test-pass code par lagega.
17. **Code chhota aur samajhne layak** — junior engineer use padh kar samjha sake.

### Definition of Done (har feature ke liye)

- [ ] Code sahi folder me hai, Pydantic validation ke saath
- [ ] Test likha aur pass hua (concurrency/replay/security jahan lage)
- [ ] `.env.example` update hua (nayi key aayi ho to)
- [ ] Docs me jo badla, wo update hua
- [ ] Proof dikha (screenshot / live link / test output)

---

## 16. Interview Star Map

| Sawal | Jawab ka core |
|---|---|
| Security kaise handle ki? ★★ | PRD Section 20 ki 3 lines — HMAC+idempotency (replay), server-side IDs (injection impact), grounding (hallucination). Har line ke peeche tested code hai (Section 5) |
| Provider band ho gaya? ★★ | LLM/voice adapter se automatic fallback. **Embeddings automatic nahi** — dimension aur vector space alag, alag collection me re-index |
| Offer message kyun nahi bheja? ★★ | 24h window ke bahar approved template chahiye; scope reply-first hai, guard code me hai |
| Item price list me nahi? ★★ | Price DB se, FAQ RAG se; threshold + grounding check; warna handoff |
| 1,000 users ek saath? ★★ | Free tier par nahi jhel payega — saaf bolo. Design: durable queue, per-user cap, model routing, cache; scale par paid tier |
| Restart par booking gayab? ★★ | Postgres + durable jobs; `wa_message_id` idempotency; exclusion constraint se double booking impossible |
| Kaise pata sahi hai? ★★ | 50-case eval set (6 adversarial), regression gate, critical failure = block |
| Library purani ho gayi to? ★ | Versions verified + lockfile; example TRD audit (Section 0) me `google-generativeai` EOL aur `python-jose` CVE pakde — yahi defensive habit hai |

---

## 17. Open Technical Decisions

| # | Sawal | Default / kab tay hoga |
|---|---|---|
| T-1 | Python exact version | Din 1 check par — jo laptop par hai, wahi pin hoga (target 3.12) |
| T-2 | Chunk size, threshold, reranker | PRD ke `[Proposed]` number se shuru, eval se tune |
| T-3 | LLM primary: Gemini Flash-Lite ya Groq? | M2 ke end me eval gate decide karega |
| T-4 | Groq exact free limits | Setup ke din console Limits page se likho |
| T-5 | Logging upgrade merge (run_id columns) | **Closed 17 Dec 2026** — §7 + database.md §3.16 me merged (PRD Q6) |
| T-6 | Demo vertical salon pakka? | Default salon `[Proposed]` (PRD Q1) |
| T-7 | Baaki package exact pins (uvicorn, alembic, groq…) | Din 1 `pip freeze` lockfile se pakke honge |

---

## 18. References (checked 17 Dec 2026)

- PyPI: FastAPI 0.168.1 (14 Dec 2026), LangGraph 1.3.3 (12 Dec 2026), LangChain 1.6.0 (10 Dec 2026), Pydantic 2.14.4, SQLAlchemy 2.1.10, qdrant-client 1.20.1, pinecone 11.0.0 (11 Dec 2026), google-genai 3.9.0, PyJWT 2.15.1, sarvamai 0.1.50 (27 Nov 2026)
- Google: `google-generativeai` Python SDK deprecated, EOL 30 Nov 2025 — unified `google-genai` use karo (github.com/google-gemini/deprecated-generative-ai-python)
- FastAPI docs: JWT ke liye PyJWT + pwdlib (python-jose/passlib unmaintained)
- Voyage docs: `voyage-4-lite` dimensions 256/512/1024/2048 (docs.voyageai.com/docs/embeddings)
- Qdrant docs: free cluster 1 hafte idle suspend, 4 hafte delete (qdrant.tech/documentation/cloud/create-cluster/) — yahi wajah hai ki cloud demo Pinecone par gaya
- Pinecone: Starter free (2 GB, 5 indexes, card nahi; us-east-1 only); SDK v11 (PyPI pinecone 11.0.0, 11 Dec 2026, API 2026-10) — index **classic spec-style** (`dimension=768`, `metric="cosine"`, `ServerlessSpec(aws, us-east-1)`) me banao; schema-style index classic vector writes reject karta hai (19 Dec 2026 live test me verified)
- Meta policy: general-purpose chatbots barred 15 Jan 2026; business customer AI allowed (TechCrunch, 18 Oct 2025)

---

*Saathi files: `api.md` v1.4 (endpoints) · `database.md` v3.3 (schema). Screens: `ui.md` v2.7 (preview Space + Figma reference). M6 steps: `m6-plan-v1.md`.*
