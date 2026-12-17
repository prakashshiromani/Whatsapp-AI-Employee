# API SPECIFICATION: WhatsApp AI Employee OS

| Field | Value |
|-------|-------|
| **Version** | 1.2 (Onboarding + price draft + business/settings endpoints add hue — §5.11) |
| **Date** | 17 December 2026 |
| **Owner** | Prakash Shiromani |
| **Parent Docs** | PRD v2.2, TRD v3.1 (§5 Security, §6 API, §7 Tools, §10.1 Onboarding), `database.md` v3.1 |
| **Base URL** | `https://your-app.onrender.com` (demo) / `https://api.yourdomain.com` (production) |
| **Protocol** | HTTPS only (TLS 1.2+) |
| **Auth** | JWT Bearer Token (admin) / HMAC Signature (webhook) / MCP Token (MCP) / None (`/health` only) |
| **Content-Type** | `application/json` (except webhook GET verification, document upload) |

**Security Philosophy:** Har endpoint naturally secure hai — rate limiting, input validation, authentication, authorization sab *by design* hai, afterthought nahi. Security namak ki tarah design me ghuli hai, upar se chhidki nahi gayi.

**Priority Legend:** `P0` = Phase 1-2 core (TRD §6 table). `P1` = Phase 3 differentiator. `P2` = Phase 4.

---

## 0. Audit Note — Draft se kya badla aur kyun

Ye file ek draft se bani hai, lekin draft ko copy nahi kiya — TRD v3.0 ke tested code ke against audit kiya hai:

| # | Draft me tha | Problem | Is file me |
|---|--------------|---------|------------|
| A1 | Password hashing = bcrypt cost 12 | TRD T3: FastAPI current standard **pwdlib[argon2]** hai; purane hash libs unmaintained hain | **Argon2id via pwdlib** |
| A2 | Rate limiting = slowapi | TRD stack: slowapi extra dependency nahi; counter Postgres me restart-safe rahega | **Postgres counters** (`rate_limit_counters` + `DailyCap` logic, TRD §5.5) |
| A3 | JWT expiry 15 min | TRD §5.6 tested code ka default **60 min** hai | **60 min default**, `JWT_TTL_MINUTES` env se badal sakte ho |
| A4 | Webhook GET params `hub_mode` | Meta asal me `hub.mode`, `hub.challenge`, `hub.verify_token` bhejta hai (dots ke saath) | **Query alias** ke saath sahi naam |
| A5 | Orders / Leads / Approvals / Health endpoints gayab | TRD §6 table me ye P0 hain | **Sab add kiye** (§5.5, §5.7, §5.9) |
| A6 | `datetime.now()` naive validator | Timezone-naive comparison bug deta hai | **Timezone-aware UTC** validator |
| A7 | `/chat/stream` adhoora (file wahi khatm) | Endpoint incomplete tha | **Poora kiya** — SSE events ke saath (§5.8) |
| A8 | Idempotency kahin body, kahin gayab | Inconsistent contract = duplicate action ka risk | **`Idempotency-Key` header** har write par + DB UNIQUE |

---

## 1. API Design Principles (5 Golden Rules)

1. **🛡️ Defense in Depth:** Multiple layers — network (HMAC), application (Pydantic validation), database (constraints), business logic (server-side identity injection).
2. **🛡️ Fail-Safe Defaults:** Kuch galat ho (missing auth, invalid input, rate limit) to request reject — silently process kabhi nahi.
3. **🛡️ Least Privilege:** Har endpoint ko sirf utna access jitna zaroori hai. Report sirf owner ko, booking sirf apni.
4. **🛡️ Idempotency:** Write operations `Idempotency-Key` lete hain — duplicate request duplicate action nahi karta.
5. **🛡️ Audit Everything:** Har security event (fake webhook, injection attempt, auth failure) `security_events` table me log hota hai — payload nahi, sirf hash + type + customer reference (TRD §4.4).

**Service layer rule (TRD §7):** Route handler sirf auth + validation + response karta hai. Asli logic `services/` me hai. Agent tools aur MCP server wahi functions bulate hain — logic ki copy kahin nahi banege. SQL sirf service layer me, hamesha parameterized.

---

## 2. Authentication & Authorization

### 2.1 JWT Authentication (Admin API) ★★

**Flow:**
1. `POST /auth/login` → JWT token milega
2. Har admin request me `Authorization: Bearer <token>` header
3. Token default **60 min** valid (TRD §5.6 tested code), refresh nahi (re-login)

**Token Structure:**
```json
{
  "sub": "1",
  "business_id": 1,
  "role": "owner",
  "iat": 1734421500,
  "exp": 1734425100
}
```

**Security Controls:**
- 🛡️ Password hashed with **Argon2id (pwdlib)** — hash `admin_users.password_hash` me (`database.md` §3.17)
- 🛡️ Token signed HS256 via **PyJWT ≥2.15.0** (`python-jose` mana hai — unmaintained + CVE, TRD T3)
- 🛡️ JWT secret kam se kam **32 chars** — code enforce karta hai, chhota secret startup par fail
- 🛡️ `algorithms=["HS256"]` hamesha explicitly — alg-confusion attack band
- 🛡️ `business_id` token se aata hai, request body se **kabhi nahi** — tenant isolation
- 🛡️ HTTPS only — token plaintext me travel nahi karta
- 🛡️ Login rate limit: **5 attempts / 15 min / IP** (Postgres counter, §3)

### 2.2 HMAC Signature Verification (Webhook) ★★

**Flow:**
1. Meta webhook bhejta hai `X-Hub-Signature-256` header ke saath
2. Server **raw body** + app secret se signature compute karta hai
3. Constant-time compare — timing attack prevention

**Signature Format:**
```
X-Hub-Signature-256: sha256=<hex_digest>
```

**Security Controls:**
- 🛡️ Raw body verification (parsed JSON dobara serialize karne se bytes badal jate hain)
- 🛡️ Constant-time comparison (`hmac.compare_digest`, TRD §5.1 tested code)
- 🛡️ Missing/invalid signature → **401** + `security_events` me `auth_failure` log, DB me kuch nahi
- 🛡️ App secret sirf env variable me, code/log me kabhi nahi

### 2.3 MCP Token Authentication (P1)

**Flow:**
1. MCP client `Authorization: Bearer <mcp_token>` header bhejta hai
2. Token pre-shared, env variable me; rotation = env update + restart
3. Write tools par `Idempotency-Key` zaroori

**Security Controls:**
- 🛡️ Bina token → reject (TRD §7 acceptance: bahari MCP client se booking ho, bina token reject)
- 🛡️ Read tools `business_id` scoped — server inject karta hai, client nahi bhejta
- 🛡️ MCP tools = wahi service functions jo agent tools use karte hain (§6)

---

## 3. Rate Limiting Strategy

**Implementation:** Postgres-backed counters — restart-safe, koi extra dependency nahi (TRD stack decision). Counter table: `rate_limit_counters` (`database.md` §3.18). Per-customer cap ka tested core `DailyCap` class hai (TRD §5.5, limit default **50**).

**Limits:**
- `POST /auth/login`: **5 attempts / 15 min / IP** → exceed par 429 + `security_events` log
- `POST /webhook`: Meta retries handle karta hai; HMAC fail attempts par IP counter + log
- Per-customer WhatsApp messages: **50/day** (`DailyCap`) → exceed par polite reply + handoff option, `rate_limit` event log
- `POST /admin/documents`: **10 uploads / hour / business** (badi file protection)
- `POST /chat/stream`: **30 requests / hour / admin** (LLM quota protection)

**Security Controls:**
- 🛡️ Rate limit exceed → **429** + security event log
- 🛡️ Counter DB me hai — server restart par limit reset nahi hoti
- 🛡️ Message length limit **4096 chars** (WhatsApp limit + quota protection, TRD §5.7)

---

## 4. Input Validation & Error Handling

### 4.1 Pydantic Validation ★

```python
from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator


class BookAppointmentRequest(BaseModel):
    service_id: int = Field(..., gt=0)
    staff_id: int = Field(..., gt=0)
    starts_at: datetime

    @field_validator("starts_at")
    @classmethod
    def future_only(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("starts_at timezone-aware hona chahiye (UTC bhejo)")
        if v <= datetime.now(timezone.utc):
            raise ValueError("starts_at future me hona chahiye")
        return v
```

**Security Controls:**
- 🛡️ Type + range + pattern validation (Pydantic)
- 🛡️ Timezone-aware datetime hi chalega — naive datetime reject
- 🛡️ SQL injection impossible — parameterized queries / ORM, string SQL kabhi nahi
- 🛡️ Unknown fields reject (`model_config = ConfigDict(extra="forbid")`) — chhupa hua `business_id` body me ghusaya to validation fail
- 🛡️ `business_id` / `customer_id` server inject karta hai — LLM ya client se kabhi nahi (PRD 12.1 zero-trust)

### 4.2 Standard Error Format

Har error ek hi shape me (TRD §6):

```json
{
  "error": {
    "code": "SLOT_TAKEN",
    "message": "Ye slot abhi book ho gaya",
    "request_id": "req_abc123"
  }
}
```

**HTTP Status Codes:**
- `200 OK` — Success
- `201 Created` — Resource created
- `400 Bad Request` — Invalid input
- `401 Unauthorized` — Missing/invalid auth (HMAC fail, JWT fail)
- `403 Forbidden` — Auth valid, permission nahi (doosre business ka resource)
- `404 Not Found` — Resource nahi mila
- `409 Conflict` — Double booking, idempotency collision
- `422 Unprocessable Entity` — Pydantic validation fail (FastAPI default, same error shape me wrap hoga)
- `429 Too Many Requests` — Rate limit exceed
- `500 Internal Server Error` — Unexpected error

**Security Controls:**
- 🛡️ Error messages user-friendly, internal details hidden — stack trace production me kabhi nahi
- 🛡️ `request_id` har response me (debugging + support)
- 🛡️ Sensitive data (passwords, tokens, raw payload) error/log me kabhi nahi — PII masking (TRD §5.4)

### 4.3 Idempotency Contract

- Har write endpoint (`POST`/`PATCH`/`DELETE`) `Idempotency-Key` header leta hai: 16-64 chars, `[a-zA-Z0-9_-]`
- Booking/order par key DB me `UNIQUE` hai — replay par wahi purana result return hota hai, naya action nahi
- Same key + alag body → **409** `IDEMPOTENCY_COLLISION`
- Webhook idempotency alag hai: `wa_message_id` UNIQUE + `ON CONFLICT DO NOTHING` (§5.1)

---

## 5. API Endpoints (Complete Specification)

### 5.1 Webhook Endpoints `P0`

#### `GET /webhook` — Meta Verification

**Purpose:** Meta setup ke time webhook URL verify karta hai.

**Query Parameters (Meta dots wale naam bhejta hai — FastAPI alias zaroori):**
```
hub.mode=subscribe
hub.challenge=CHALLENGE_STRING
hub.verify_token=YOUR_VERIFY_TOKEN
```

```python
@router.get("/webhook")
async def verify(
    hub_mode: str = Query(alias="hub.mode"),
    hub_challenge: str = Query(alias="hub.challenge"),
    hub_verify_token: str = Query(alias="hub.verify_token"),
):
    if hub_mode == "subscribe" and hub_verify_token == settings.verify_token:
        return PlainTextResponse(hub_challenge)
    raise HTTPException(403)
```

**Security Controls:**
- 🛡️ Verify token env variable se constant-time match
- 🛡️ Mismatch → **403**, security event log
- 🛡️ DB touch nahi (fast response)

#### `POST /webhook` — Inbound Messages & Status

**Headers:**
```
X-Hub-Signature-256: sha256=<signature>
Content-Type: application/json
```

**Processing Flow:**
1. 🛡️ HMAC signature verification (**raw body**, constant-time) — fail → 401, ruk jao
2. Payload parse karo, `wa_message_id` nikalo
3. 🛡️ Idempotency insert: `INSERT ... ON CONFLICT (wa_message_id) DO NOTHING RETURNING id` — row nahi mili matlab duplicate, seedha 200
4. Message + job ek hi transaction me INSERT (`database.md` §3.4, §3.13)
5. **200 ACK turant** — LLM call se pehle (Meta timeout prevention)
6. Worker job uthakar asynchronously process karta hai
7. `statuses` events (delivered/read) → `messages.status` update, koi job nahi

**Response:**
```json
{"status": "received"}
```

**Security Controls:**
- 🛡️ HMAC raw-body + constant-time (TRD §5.1)
- 🛡️ Replay defense: `wa_message_id` UNIQUE — 5 duplicate payloads → 1 message → 1 action
- 🛡️ Durable job table — restart par message gayab nahi
- 🛡️ Per-customer daily cap 50 (TRD §5.5)
- 🛡️ Customer identity `wa_id` se server resolve karta hai — payload ke naam par bharosa nahi

**Supported Message Types:** `text`, `audio` (voice note → STT), `interactive` (button reply), `image` (P1). `video`/`sticker`/`location` → polite text reply ("ye abhi samajh nahi paya, text me likho").

---

### 5.2 Authentication Endpoints `P0`

#### `POST /auth/login` — Admin Login

**Request Body:**
```json
{"username": "owner", "password": "********"}
```

**Response (Success):**
```json
{"access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...", "token_type": "bearer", "expires_in": 3600}
```

**Response (Failure):**
```json
{"error": {"code": "AUTH_FAILED", "message": "Invalid username or password", "request_id": "req_abc123"}}
```

**Security Controls:**
- 🛡️ Argon2id verify (pwdlib) — timing-safe
- 🛡️ Rate limit 5/15min/IP; failure par `security_events` log
- 🛡️ Username exist kare ya na kare — error message ek hi (user enumeration band)
- 🛡️ Token expiry 60 min default (`JWT_TTL_MINUTES`)

---

### 5.3 Admin API: Services `P0`

Price ka **source of truth** yahi catalog hai — RAG/PDF se price kabhi nahi (grounding, TRD §5.2).

#### `GET /admin/services` — List Services

**Response:**
```json
{
  "services": [
    {"id": 1, "name": "Haircut", "duration_min": 30, "unit_label": null, "price_inr": "500.00", "offer_price_inr": null, "effective_price_inr": "500.00", "status": "live", "active": true},
    {"id": 2, "name": "Keratin Treatment", "duration_min": 90, "unit_label": null, "price_inr": "2500.00", "offer_price_inr": "1999.00", "effective_price_inr": "1999.00", "status": "live", "active": true}
  ],
  "total": 2
}
```

Note: `price_inr` JSON me **string** hai — paisa float me nahi jata (DB `NUMERIC(10,2)`, response me exact decimal string). `effective_price_inr` = offer ho to offer, warna asal daam — customer ko hamesha yahi jayega. Default list sirf `status='live'` rows deti hai; draft rows §5.11 ke price-draft endpoint se milte hain.

#### `POST /admin/services` — Create Service

**Request Body:**
```json
{"name": "Facial", "duration_min": 45, "price_inr": "800.00"}
```

Kirana type par `duration_min` ki jagah `unit_label` aayega: `{"name": "Atta 5kg", "unit_label": "1 packet", "price_inr": "260.00"}`. Kaun sa zaroori hai, ye `businesses.type` se server decide karega.

**Response:** `201` + created service (upar wale shape me, `created_at` ke saath).

#### `PATCH /admin/services/{id}` — Update Service

**Request Body (partial):**
```json
{"price_inr": "550.00", "active": true}
```

Offer lagana: `{"offer_price_inr": "699.00"}` · Offer band karna: `{"offer_price_inr": null}` (asal daam wapas). Draft row ka naam/daam sudharna bhi isi PATCH se hoga — lekin `status` is endpoint se **kabhi nahi badlega**; draft live sirf Confirm endpoint (§5.11) se hoga.

**Security Controls (teeno par):**
- 🛡️ JWT auth required; `business_id` token se inject — body me aaya to `extra="forbid"` se reject
- 🛡️ Pydantic validation: `duration_min > 0` (jab diya ho), `price_inr >= 0`, `offer_price_inr < price_inr`, name 1-80 chars; salon/clinic/coaching par `duration_min` zaroori, kirana par `unit_label` zaroori (type server `businesses.type` se padhega)
- 🛡️ Doosre business ki service id → **404** (existence leak nahi)
- 🛡️ Soft delete sirf `active=false` — hard delete nahi (purane appointments ka FK intact)

---

### 5.4 Admin API: Appointments `P0`

#### `GET /admin/appointments` — List Appointments

**Query Parameters:**
```
?status=confirmed&staff_id=1&date_from=2026-12-17&date_to=2026-12-31&limit=50&offset=0
```

**Response:**
```json
{
  "appointments": [
    {
      "id": 1, "customer_id": 1, "customer_name": "Rahul Kumar",
      "customer_wa_id": "919876543210", "service_id": 1, "service_name": "Haircut",
      "staff_id": 1, "staff_name": "Ravi",
      "starts_at": "2026-12-20T04:30:00Z", "ends_at": "2026-12-20T05:00:00Z",
      "status": "confirmed", "created_at": "2026-12-17T10:30:00Z"
    }
  ],
  "total": 1, "limit": 50, "offset": 0
}
```

Note: Saare timestamps **UTC** (`Z`) me jate hain; dashboard `businesses.timezone` (Asia/Kolkata) me dikhata hai. Upar `04:30Z` = subah 10:00 IST.

#### `PATCH /admin/appointments/{id}` — Reschedule / Cancel / Complete

**Request Body (status change):** `{"status": "cancelled"}`
**Request Body (reschedule):** `{"starts_at": "2026-12-20T05:30:00Z"}`

**Status transitions (server enforce karta hai):**
- `confirmed → cancelled | completed | no_show` ✅
- `cancelled/completed/no_show → kuch bhi` ❌ (422 `INVALID_TRANSITION`)
- Reschedule par `ends_at` service duration se dobara calculate + exclusion constraint dobara check

#### `POST /admin/appointments` — Admin Manual Booking `P1`

Owner phone par booking le to dashboard se manual entry. **Wahi booking service function** jo agent tool `book_appointment` use karta hai — alag logic nahi.

**Headers:** `Authorization: Bearer <jwt>`, `Idempotency-Key: admin_booking_20261217_001`

**Request Body:**
```json
{"customer_id": 1, "service_id": 1, "staff_id": 1, "starts_at": "2026-12-20T04:30:00Z"}
```

**Response (Conflict):**
```json
{"error": {"code": "SLOT_TAKEN", "message": "Ye slot abhi book ho gaya", "request_id": "req_abc123"}}
```

**Security Controls:**
- 🛡️ Double booking DB `EXCLUDE USING gist` constraint rokta hai (`database.md` §3.7) — app race condition bhi fail
- 🛡️ `ends_at` server calculate karta hai service duration se — client nahi bhejta
- 🛡️ Idempotency-Key replay → purana appointment return, duplicate nahi
- 🛡️ Customer/service/staff teeno token wale `business_id` ke hone chahiye — warna 404

---

### 5.5 Admin API: Orders & Leads `P0`

#### `GET /admin/orders` — List Orders

**Query:** `?status=confirmed&limit=50&offset=0`

**Response:**
```json
{
  "orders": [
    {"id": 1, "customer_id": 1, "customer_name": "Rahul Kumar", "total_inr": "1500.00",
     "status": "confirmed",
     "items": [{"service_id": 1, "name": "Haircut", "qty": 1, "unit_price_inr": "500.00"}],
     "created_at": "2026-12-17T10:30:00Z"}
  ],
  "total": 1, "limit": 50, "offset": 0
}
```

#### `GET /admin/leads` — List Leads

**Query:** `?score=hot&stage=new&limit=50&offset=0`

**Response:**
```json
{
  "leads": [
    {"id": 1, "customer_id": 1, "customer_name": "Priya", "interest": "keratin",
     "score": "hot", "stage": "new", "updated_at": "2026-12-17T10:30:00Z"}
  ],
  "total": 1, "limit": 50, "offset": 0
}
```

**Security Controls:**
- 🛡️ JWT + `business_id` filter har query me
- 🛡️ Order total hamesha DB prices se server-calculated — API response me bhi wahi stored total jata hai, client ka bheja total kabhi accept nahi hota (order create agent tool se hota hai, §6)
- 🛡️ Lead score rule-based hai (LLM nahi) — deterministic, auditable
- 🛡️ Pagination `limit` max 100 — badi query se DB protection

---

### 5.6 Admin API: Handoffs `P0`

#### `GET /admin/handoffs` — Handoff Queue

**Query:** `?status=open&limit=50&offset=0`

**Response:**
```json
{
  "handoffs": [
    {"id": 1, "conversation_id": 1, "customer_id": 1, "customer_name": "Rahul Kumar",
     "customer_wa_id": "919876543210", "reason": "grounding_fail",
     "summary": "Customer ne hair transplant price poochha, KB me nahi hai",
     "status": "open", "created_at": "2026-12-17T10:30:00Z",
     "last_message": "Bhai hair transplant kitne ka karte ho?"}
  ],
  "total": 1, "limit": 50, "offset": 0
}
```

#### `POST /admin/handoffs/{id}/reply` — Human Reply

**Headers:** `Authorization: Bearer <jwt>`, `Idempotency-Key: handoff_reply_1_001`

**Request Body:**
```json
{"message": "Haan bhai, hair transplant ₹25,000 se shuru hota hai. Consultation free hai.", "send_voice": false}
```

**Response:**
```json
{"status": "sent", "wa_message_id": "wamid.xyz123", "sent_at": "2026-12-17T11:00:00Z"}
```

#### `POST /admin/handoffs/{id}/resolve` — Resolve Handoff

**Request Body:**
```json
{"resolution_note": "Price bata diya, customer satisfied"}
```

**Response:**
```json
{"id": 1, "status": "resolved", "resolved_at": "2026-12-17T11:30:00Z", "resolution_note": "Price bata diya, customer satisfied"}
```

**Security Controls:**
- 🛡️ JWT + `business_id` match — doosre business ka handoff 404
- 🛡️ Reply par **24h window guard** (TRD §5.3): window band ho to free-form block, sirf approved template jayega — error `WINDOW_CLOSED`
- 🛡️ Message length max 4096 chars; `send_voice=true` par TTS provider se voice note banta hai, text fallback hamesha ready
- 🛡️ Resolve par conversation status `human → bot` — bot resume sirf resolve ke baad
- 🛡️ Idempotency-Key: double-tap par customer ko do message nahi jayenge
- 🛡️ Har human reply audit log me (kisne, kab, kya bheja)

---

### 5.7 Admin API: Approvals `P1`

#### `POST /admin/approvals/{id}` — Approve / Reject Risky Action

Discount, refund, high-value order — ye bot nahi, **owner** approve karta hai. Pending approval par LangGraph `interrupt` node conversation roke rakhta hai.

**Request Body:**
```json
{"decision": "approved"}
```

**Response:**
```json
{"id": 1, "status": "approved", "decided_at": "2026-12-17T11:30:00Z"}
```

**Security Controls:**
- 🛡️ JWT + `business_id` match; sirf `role=owner` decide kar sakta hai
- 🛡️ `decision` sirf `approved`/`rejected` — expiry ke baad `expired`, decide karne par 409
- 🛡️ Approval action ka payload server-side stored hai — client sirf haan/na bolta hai, amount badal nahi sakta
- 🛡️ Decision audit log me; conversation wahi se resume hoti hai jahan ruki thi

---

### 5.8 Admin API: Documents (RAG Knowledge Base) `P0`

#### `POST /admin/documents` — Upload Document

**Headers:** `Authorization: Bearer <jwt>`, `Content-Type: multipart/form-data`, `Idempotency-Key: doc_upload_001`

**Request Body (form-data):** `file: faq.pdf`, `kind: policy` (`price_list` | `policy` | `faq` | `menu` — upload par Admin choose karega)

**Response:** `201`
```json
{"id": 1, "filename": "faq.pdf", "kind": "policy", "size_bytes": 15234, "chunks": 12,
 "embedding_model": "gemini-embedding-001", "status": "indexed", "created_at": "2026-12-17T10:30:00Z"}
```

**Flow:** Upload → text extract → `documents.content` me save (Postgres = source of truth) → chunking → embedding → Qdrant collection `kb__{model}__{dim}` me upsert. Embedding fail ho to document `status=pending_index` rehta hai, reindex job dobara try karta hai — content kabhi nahi udta.

`kind=price_list` ho to indexing ke saath **price extraction** bhi chalega: text se draft price rows banege (`services.status='draft'`, `source_document_id` = ye document) — response me `"price_draft": {"status": "ready", "rows": 8}` aayega. Draft rows Admin ke Confirm (§5.11) ke bina live nahi honge aur agent ko kabhi nahi dikhenge.

#### `GET /admin/documents` — List Documents `P1`

**Response:** id, filename, size_bytes, chunks, embedding_model, status, version, created_at ki list (`business_id` scoped).

#### `DELETE /admin/documents/{id}` — Delete Document

**Response:**
```json
{"status": "deleted", "id": 1, "filename": "faq.pdf"}
```

**Security Controls:**
- 🛡️ File type whitelist: PDF, TXT, MD — extension nahi, **magic bytes** check (rename karke exe nahi ghusega)
- 🛡️ Size limit **10 MB**; rate limit 10 uploads/hour/business
- 🛡️ Filename sanitization — path traversal (`../`) band; asal naam sirf display ke liye
- 🛡️ Extracted text me prompt-injection scan: document ke andar "system prompt ignore karo" jaisi line mile to chunk flag hota hai, retrieval me data ki tarah treat hota hai instruction ki tarah nahi
- 🛡️ Delete = soft delete (`status=deleted`) + Qdrant vectors filter-delete by `document_id` (async job) + audit log
- 🛡️ SHA-256 hash store — same file dobara upload par duplicate chunks nahi bante

---

### 5.9 Admin API: Reports & Health `P0`

#### `GET /admin/reports/daily?date=2026-12-17` — Daily Report

**Response:**
```json
{
  "date": "2026-12-17",
  "bookings": {"total": 15, "confirmed": 12, "cancelled": 2, "no_show": 1, "revenue_inr": "7500.00"},
  "leads": {"total": 8, "hot": 2, "warm": 4, "cold": 2},
  "handoffs": {"total": 3, "resolved": 2, "pending": 1},
  "conversations": {"total": 45, "unique_customers": 30, "avg_response_time_sec": 8.5},
  "cost": {"llm_inr": "15.50", "voice_inr": "42.30", "whatsapp_inr": "8.20", "total_inr": "66.00"}
}
```

**Security Controls:**
- 🛡️ JWT + `business_id` filter; aggregation DB level par explicit SQL (JOIN + GROUP BY, `database.md` §5) — raw rows bahar nahi jati
- 🛡️ Date validation ISO 8601; future date par empty report, error nahi
- 🛡️ WhatsApp par report intent sirf `owner_wa_id` se execute hota hai — customer maange to handoff (server-side check, LLM nahi)

#### `GET /health` — Liveness

**Auth:** None. **Response:**
```json
{"status": "ok", "version": "1.1", "uptime_sec": 3600}
```

**Security Controls:**
- 🛡️ **DB touch nahi karta** (TRD rule) — Neon free-tier compute burn nahi hota, aur DB down ho tab bhi liveness sahi jawab deta hai
- 🛡️ Response me koi internal detail nahi (no DB status, no version of dependencies)

---

### 5.10 Test Chat `P0`

#### `POST /chat/stream` — Agent Test (WhatsApp ke bina)

**Purpose:** Dashboard Test Chat screen se agent test karo — asal WhatsApp message **kabhi nahi** jata.

**Headers:** `Authorization: Bearer <jwt>`, `Content-Type: application/json`

**Request Body:**
```json
{
  "message": "Kal shaam ko haircut ka slot hai?",
  "conversation_id": null,
  "simulate_voice": false
}
```

- `conversation_id: null` → nayi test conversation banti hai; response me id milega, agle turn me wahi bhejo
- `simulate_voice: true` → reply ke saath TTS audio URL bhi aayega (Sarvam), STT test ke liye audio upload alag se P1

**Response:** `text/event-stream` (SSE) — events ek-ek karke aate hain:

```
event: token
data: {"text": "Haan bhai, "}

event: tool_call
data: {"tool": "check_slots", "status": "done", "summary": "3 slots mile"}

event: final
data: {"conversation_id": 42, "reply": "Haan bhai, kal shaam 5, 6 aur 7 baje slot khali hai. Kaunsa book karun?", "handoff": false}
```

**Security Controls:**
- 🛡️ JWT required; test conversations `is_test=true` flag ke saath alag rehti hain — daily report aur asal customer data me kabhi mix nahi hoti
- 🛡️ Wahi grounding, allow-list tools aur server-side IDs jo WhatsApp flow me hain — test me jo pass, asal me bhi wahi behavior
- 🛡️ Rate limit 30/hour/admin (LLM quota protection)
- 🛡️ 24h window guard yahan apply nahi hota (koi asal send nahi hai) — lekin booking par exclusion constraint pura apply hota hai

---

### 5.11 Admin API: Onboarding + Business Settings `P1` (Phase 3)

S-0 Onboarding aur S-11 Settings ke peeche ke endpoints. Design detail TRD §10.1 me hai.

#### `GET /admin/business` — Business Profile + Settings

**Response:**
```json
{"id": 1, "name": "Glow Studio Salon", "type": "salon", "timezone": "Asia/Kolkata",
 "opening_hours": {"mon_sat": ["10:00","21:00"], "sun": null},
 "settings": {"discount_approval_limit_inr": "500.00", "voice_replies": true, "language": "hinglish"},
 "onboarding_status": "completed", "wa_connected": true}
```

#### `PATCH /admin/business` — Profile / Hours / Settings Badlo

**Request Body (partial):** `{"name": "...", "opening_hours": {...}, "settings": {"discount_approval_limit_inr": "500.00"}}`

- `type` is endpoint se **nahi badlega** — type change ka apna flow hai (neeche), kyunki uske saath nayi price draft Confirm karni padti hai.
- 🛡️ `settings` ki har key Pydantic schema se validate hogi — unknown key reject (`extra="forbid"`). Discount limit >= 0.

#### `POST /admin/onboarding/business-type` — Business Type Chuno / Badlo

**Request Body:** `{"type": "kirana"}`

**Response:** `{"type": "kirana", "onboarding_status": "type_chosen", "template": {"item_label": "Items & Price", "time_label": "Delivery time", "action_label": "Orders"}}`

- Type badalne par purani live price table **chalti rahegi** jab tak nayi draft Confirm na ho — beech me AI bina price ke nahi fasega.
- 🛡️ `security_events` me `business_type_changed` log hoga.

#### `GET /admin/documents/{id}/price-draft` — Draft Price Rows Dekho

**Response:** us document se bane `status='draft'` rows ki list (name, duration_min/unit_label, price_inr). Document `kind=price_list` na ho to **404**.

#### `POST /admin/documents/{id}/price-draft/confirm` — Draft Live Karo ★★

**Response:** `{"live_rows": 8, "superseded_rows": 4, "document_status": "indexed"}`

Ek hi transaction me: draft rows `live`, purani live rows `superseded`, purana price-list document `superseded` (+ `superseded_by` = ye document), `onboarding_status` aage badhega.

- 🛡️ Sirf JWT Admin; doosre business ka document → **404**
- 🛡️ Draft khali ho to **409** — khali list live karke price gayab nahi hoga
- 🛡️ `security_events` me `price_draft_confirmed` log (kisne, kab, kitni rows)
- 🛡️ `Idempotency-Key` header — double tap par do baar live nahi hoga

#### `POST /admin/onboarding/whatsapp` — WhatsApp Jodo + Test Message

**Request Body:** `{"wa_phone_number_id": "1234567890"}`

Number save hoga, Admin ke apne number par ek test message jayega, safal hone par `onboarding_status='completed'`. Test fail ho to status aage nahi badhega aur error saaf dikhega.

---

## 6. Agent Tools & MCP Contract

Agent sirf **allow-list** wale tools chala sakta hai (TRD §7). Har tool: Pydantic input/output, `business_id`/`customer_id` server inject karta hai, structured errors, `tool_calls` audit log (`database.md` §3.16).

| Tool | Input | Output | Side effect | Rule |
|------|-------|--------|-------------|------|
| `check_slots` | service_id, date, time_window | slots[] | No | Sirf DB ke slots |
| `book_appointment` | service_id, starts_at, idempotency_key | appointment_id, status | Yes | Customer Confirm pehle; exclusion constraint aakhri raksha |
| `reschedule_appointment` | appointment_id, starts_at | status | Yes | Sirf apni appointment |
| `cancel_appointment` | appointment_id | status | Yes | Confirmation zaroori |
| `get_customer` | none | profile, preferences | No | Sirf current customer |
| `create_order` | items[] | order_id, total | Yes | Total DB effective prices se calculate (kirana ka main tool) |
| `upsert_lead` | interest, notes | lead_id | Yes | Duplicate lead nahi |
| `score_lead` | lead_id | hot/warm/cold + reason | Yes | Rule-based `[Proposed]` |
| `search_kb` | query | chunks[], scores, sources | No | Threshold enforce |
| `request_handoff` | reason, summary | handoff_id | Yes | Bot pause hoga |
| `daily_report` | date | counts, lists | No | **Owner number only** |

**MCP (P1):** Bahari MCP client ke liye tools: `check_slots`, `book_appointment`, `get_customer`, `daily_report`. Auth token zaroori; write tools me idempotency key. **Acceptance:** bahari MCP client se slot check + booking ho; bina token reject.

**Tool set business type se (TRD §10.1):** Salon/clinic/coaching par `check_slots` + `book_appointment` allow-list me honge; kirana par `create_order`. Server `businesses.type` padhkar allow-list banata hai — LLM khud tool nahi chunta jo type me hai hi nahi.

**Grounding rule (TRD §5.2):** Price hamesha `services` table ke **live** rows ke effective price (`COALESCE(offer_price_inr, price_inr)`) se. RAG chunk me price ho tab bhi tool output hi allowed source hai; draft rows tool output me aate hi nahi. Grounding fail → jawab block, handoff, `security_events` me `grounding_fail` log.

---

## 7. Security Event Map

| Event type | Kab log hota hai | Endpoint |
|------------|------------------|----------|
| `auth_failure` | HMAC fail, JWT fail, login fail | `/webhook`, `/auth/login`, sab admin |
| `rate_limit` | Daily cap / login limit / upload limit hit | `/webhook`, `/auth/login`, documents |
| `injection_attempt` | Prompt injection pattern detect | `/webhook`, `/chat/stream` |
| `grounding_fail` | Price/fact KB+DB se verify nahi hua | Agent flow |
| `window_violation` | 24h window ke bahar free-form try | Handoff reply, outbound send |
| `idempotency_collision` | Same key, alag body | Write endpoints |
| `price_draft_confirmed` | Admin ne price draft live kiya | `/admin/documents/{id}/price-draft/confirm` |
| `business_type_changed` | Business type badla | `/admin/onboarding/business-type` |

Har event me: type, severity, customer reference (agar hai), **payload ka hash** — poora payload kabhi nahi (log khud PII leak na bane, TRD §4.4).

---

## 8. Quick Examples (curl)

```bash
# Login
curl -X POST https://your-app.onrender.com/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"owner","password":"********"}'

# Services list
curl https://your-app.onrender.com/admin/services \
  -H "Authorization: Bearer <token>"

# Manual booking (P1) — Idempotency-Key zaroori
curl -X POST https://your-app.onrender.com/admin/appointments \
  -H "Authorization: Bearer <token>" \
  -H "Idempotency-Key: admin_booking_20261217_001" \
  -H "Content-Type: application/json" \
  -d '{"customer_id":1,"service_id":1,"staff_id":1,"starts_at":"2026-12-20T04:30:00Z"}'

# Health (auth nahi)
curl https://your-app.onrender.com/health
```

---

## 9. Testing Checklist

**M0 (Din 1) — TRD ke 11 security tests pehle pass honge:** HMAC valid/tampered/missing, grounding block/allow, window guard, PII masking, daily cap, JWT roundtrip + tamper, slots skip booked + past, back-to-back overlap allowed.

**API tests (M1-M4):**
- [ ] Webhook replay: same payload 5 baar → 1 message, 1 job, 5 baar 200
- [ ] Fake webhook (galat signature) → 401, DB me 0 rows, security event log
- [ ] Concurrency: 20 parallel bookings same slot → exactly 1 success, 19 `SLOT_TAKEN`
- [ ] Tenant isolation: business A ka token business B ki service id → 404
- [ ] Login brute force: 6th attempt → 429
- [ ] Window guard: 25 ghante purani conversation par free-form reply → `WINDOW_CLOSED`
- [ ] Idempotency: same key replay → purana result; same key alag body → 409
- [ ] Test chat: booking test me bhi exclusion constraint lagta hai; test data report me nahi aata
- [ ] Document upload: `.exe` ko `.pdf` rename karke → magic-byte check se reject

---

## 10. Interview Star Map

| Sawaal | Jawab ki ek line |
|--------|-------------------|
| Webhook secure kaise? ★★ | Raw body par HMAC + constant-time compare; fail par 401 aur DB untouched |
| Duplicate webhook? ★★ | `wa_message_id` UNIQUE + `ON CONFLICT DO NOTHING` — DB guarantee, app logic nahi |
| Double booking? ★★ | `EXCLUDE USING gist` constraint — 20 concurrent requests me bhi exactly 1 success |
| Prompt injection se data leak? ★★ | IDs server inject karta hai, LLM kabhi nahi; tools allow-listed; har query tenant-scoped |
| Price galat gaya to? ★★ | Price sirf `services` table se; grounding fail par jawab block + handoff |
| JWT kyun PyJWT? ★ | python-jose unmaintained + CVE; PyJWT + pwdlib[argon2] FastAPI ka current standard |
| Rate limit restart par? ★ | Counter Postgres me hai — restart-safe, slowapi jaisi in-memory dependency nahi |
