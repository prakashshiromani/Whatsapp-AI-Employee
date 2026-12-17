# DATABASE DESIGN: WhatsApp AI Employee OS

| Field | Value |
|-------|-------|
| **Version** | 3.1 (Onboarding + price draft + offer price add hua — §3.1, §3.5, §3.12) |
| **Date** | 17 December 2026 |
| **Owner** | Prakash Shiromani |
| **Parent Docs** | PRD v2.2 (data model yahi file hai — PRD §10 ke aas-paas ka note), TRD v3.1 (§4 Database, §5 Security, §10.1 Onboarding), `api.md` v1.2 |
| **Engine** | PostgreSQL 15+ (Neon Free for demo, managed for pilot) |
| **ORM / Migrations** | SQLAlchemy 2.1.10 (asyncio) + Alembic 1.13+ |
| **Security Review** | Senior FDE Defensive Audit |

**Priority Legend:** `P0` = Phase 1-2 core, bina iske demo nahi. `P1` = Phase 3. `P2` = Phase 4.
**Security Label:** 🛡️ = defensive control jo database layer par enforce hota hai.
**Migration Rule (TRD §4.3):** Schema badlav ka order — **`database.md` → Alembic migration → code → test**. Table drop bina owner ki haan ke mana hai.

---

## 0. Audit Note — Draft se kya badla aur kyun

| # | Draft me tha | Problem | Is file me |
|---|--------------|---------|------------|
| D1 | Parent: PRD v1.0 / TRD v1.1, SQLAlchemy 2.0 | Hamare final docs PRD v2.1 / TRD v3.0 hain; stack pin SQLAlchemy **2.1.10** hai | Versions align kiye |
| D2 | Idempotency: pehle SELECT, phir INSERT | **Race condition** — do requests ek saath SELECT karein to dono INSERT karenge | `INSERT ... ON CONFLICT DO NOTHING` (§3.4) |
| D3 | `customers` par alag `idx_customers_wa_id` | `(business_id, wa_id)` UNIQUE khud index banata hai — doosra index faltu | Redundant index hataya |
| D4 | `security_events.details` me poora JSONB | TRD §4.4: payload poora store nahi hoga, warna log khud PII leak banega | Sirf **hash + type + reference** (§3.15) |
| D5 | Login credentials kahan? Table gayab | JWT login ke liye password hash store karne ki jagah hi nahi thi | `admin_users` table add (§3.17) |
| D6 | Tool-call audit ka table gayab | TRD §7 `tool_calls` audit log maangta hai | `tool_calls` table add (§3.16) |
| D7 | Rate-limit counter kahan? | TRD: counter Postgres me restart-safe rahega | `rate_limit_counters` add (§3.18) |
| D8 | `handoffs` me `resolution_note` nahi; `approvals` me decided fields nahi | `api.md` ke resolve/approval responses DB se match nahi karte the | Columns add kiye (§3.10, §3.11) |
| D9 | File `jobs` ke beech me khatm | `jobs`, `usage_log`, `security_events` adhoore; DDL/queries/seed gayab | Poora kiya — §3.13-§3.19, §4 DDL, §5 queries, §6 seed |
| D10 | Eval tables gayab | PRD eval plan (50 cases) ke liye storage chahiye | `eval_cases` + `eval_runs` P1 (§3.19) |

---

## 1. Database Philosophy — 5 Golden Rules

1. **PostgreSQL = Source of Truth.** Sheets, HubSpot, Qdrant sab *mirror* hain. Fact (price, slot, booking) kabhi external tool se nahi aayega.
2. **🛡️ DB constraint > app logic.** Jo cheez database rok sakta hai (double booking, duplicate message, invalid status), wo *database* me roko. App code fail ho sakta hai, `EXCLUDE` constraint nahi.
3. **🛡️ Identity server-side, kabhi LLM-side.** `business_id` aur `customer_id` har query me server inject karega. LLM se ID lena = prompt injection se data leak.
4. **Stateless app, stateful DB.** Server restart/sleep par kuch nahi udna chahiye. Isliye `jobs`, `messages`, LangGraph checkpoints — sab Postgres me.
5. **Audit everything that matters.** Har security event, har tool call, har cost — ek table me. Debug aur compliance dono isi se hoga.

**Kyun modular monolith ka DB?** Solo builder, ek deploy, JOIN/GROUP BY se owner report chahiye (distributed DB me ye painful hai). Phase 4 me read replicas add kar sakte hain, schema change nahi karna padega.

**SQL approach (TRD §3):** SQLAlchemy models CRUD ke liye; **report (JOIN + GROUP BY), slot overlap, idempotency insert, job claim** jaise queries explicit SQL (`text()` + parameters) me rahengi — SQL ★★ interview topic hai, ORM ke peeche nahi chhupega.

---

## 2. Entity-Relationship Diagram

```mermaid
erDiagram
    BUSINESSES ||--o{ ADMIN_USERS : "has"
    BUSINESSES ||--o{ CUSTOMERS : "has"
    BUSINESSES ||--o{ SERVICES : "offers"
    BUSINESSES ||--o{ STAFF : "employs"
    BUSINESSES ||--o{ DOCUMENTS : "stores"
    BUSINESSES ||--o{ APPOINTMENTS : "owns"
    BUSINESSES ||--o{ ORDERS : "owns"

    CUSTOMERS ||--o{ CONVERSATIONS : "has"
    CUSTOMERS ||--o{ APPOINTMENTS : "books"
    CUSTOMERS ||--o{ ORDERS : "places"
    CUSTOMERS ||--o{ LEADS : "generates"

    CONVERSATIONS ||--o{ MESSAGES : "contains"
    CONVERSATIONS ||--o{ HANDOFFS : "escalates"
    CONVERSATIONS ||--o{ APPROVALS : "needs"
    CONVERSATIONS ||--o{ USAGE_LOG : "tracks"
    CONVERSATIONS ||--o{ TOOL_CALLS : "audits"

    MESSAGES ||--|| JOBS : "queued_as"

    SERVICES ||--o{ APPOINTMENTS : "scheduled_as"
    SERVICES ||--o{ ORDER_ITEMS : "line_in"
    STAFF ||--o{ APPOINTMENTS : "assigned_to"

    ORDERS ||--o{ ORDER_ITEMS : "contains"

    BUSINESSES {
        bigint id PK
        text name
        text timezone
        text wa_phone_number_id UK
        text owner_wa_id
    }
    ADMIN_USERS {
        bigint id PK
        bigint business_id FK
        text username UK
        text password_hash
        text role
    }
    CUSTOMERS {
        bigint id PK
        bigint business_id FK
        text wa_id UK_business
        jsonb preferences
        boolean opted_out
    }
    CONVERSATIONS {
        bigint id PK
        bigint customer_id FK
        text status
        boolean is_test
        timestamptz last_inbound_at
    }
    MESSAGES {
        bigint id PK
        bigint conversation_id FK
        text wa_message_id UK
        text direction
        text type
        text body
    }
    JOBS {
        bigint id PK
        bigint message_id FK_UK
        text status
        int attempts
    }
    SERVICES {
        bigint id PK
        bigint business_id FK
        text name
        int duration_min
        numeric price_inr
    }
    STAFF {
        bigint id PK
        bigint business_id FK
        jsonb working_hours
    }
    APPOINTMENTS {
        bigint id PK
        bigint business_id FK
        bigint customer_id FK
        bigint service_id FK
        bigint staff_id FK
        timestamptz starts_at
        timestamptz ends_at
        text status
        text idempotency_key UK
    }
    ORDERS {
        bigint id PK
        bigint business_id FK
        bigint customer_id FK
        numeric total_inr
        text idempotency_key UK
    }
    ORDER_ITEMS {
        bigint order_id FK
        bigint service_id FK
        int qty
        numeric unit_price_inr
    }
    LEADS {
        bigint id PK
        bigint customer_id FK
        text score
        text stage
    }
    HANDOFFS {
        bigint id PK
        bigint conversation_id FK
        text reason
        text status
        text resolution_note
    }
    APPROVALS {
        bigint id PK
        bigint conversation_id FK
        jsonb action
        text status
        timestamptz expires_at
    }
    DOCUMENTS {
        bigint id PK
        bigint business_id FK
        text content
        text sha256 UK_business
        int version
        text embedding_model
    }
    USAGE_LOG {
        bigint id PK
        bigint business_id FK
        bigint conversation_id FK
        text provider
        numeric est_cost_inr
    }
    TOOL_CALLS {
        bigint id PK
        bigint conversation_id FK
        text tool_name
        text status
        int latency_ms
    }
    SECURITY_EVENTS {
        bigint id PK
        text event_type
        bigint customer_id FK
        text payload_hash
    }
```

**Cardinality summary:**
- 1 business → N admin_users / customers / services / staff / documents / appointments / orders
- 1 customer → N conversations → N messages → 1 job (1:1 message↔job, sirf inbound par)
- 1 conversation → N handoffs / approvals / usage_log / tool_calls rows
- 1 appointment = 1 business + 1 customer + 1 service + 1 staff + time-range (🛡️ overlap banned)

**Library-managed tables (haath se design nahi):** LangGraph Postgres checkpointer apni tables khud banata hai (`checkpoints`, `checkpoint_writes`, `checkpoint_blobs`) — `langgraph-checkpoint-postgres` setup par. Inhe Alembic se mat chhedo; library version upgrade par usi ka migration chalega.

---

### 2.1 Extensions & Setup

```sql
-- Double-booking prevention ke liye zaroori (range overlap operator &&)
CREATE EXTENSION IF NOT EXISTS btree_gist;
```

**Kyun `btree_gist`?** `EXCLUDE USING gist` ko range type (`tstzrange`) + scalar (`staff_id`) ek saath compare karne ke liye GiST index chahiye. Constraint *database* me enforce hota hai — application race condition se bachata hai. Alembic migration me ye `op.execute(...)` se exclusion constraint se **pehle** aayega (TRD §4.3).

**Timezone rule:** Saare timestamps `TIMESTAMPTZ`, storage UTC me. Business ka timezone `businesses.timezone` me hai — slot calculation aur report date usi se banti hai, display bhi usi me.

---

## 3. Table-by-Table Specification

### 3.1 `businesses` — Multi-tenant foundation `P0`

**Purpose:** Har row ek chhota business (salon, coaching). Phase 1 me single row, lekin schema multi-tenant ready hai taaki baad me rewrite na karna pade.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| name | TEXT | NOT NULL | Display name |
| type | TEXT | NOT NULL DEFAULT 'salon' CHECK IN ('salon','kirana','clinic','coaching') | Business type — template labels aur tool set isi se (TRD §10.1) |
| timezone | TEXT | NOT NULL DEFAULT 'Asia/Kolkata' | Slot calculation isi se hoga |
| wa_phone_number_id | TEXT | UNIQUE | Meta Cloud API number ID |
| owner_wa_id | TEXT | NOT NULL | 🛡️ Report intent sirf isi number se |
| opening_hours | JSONB | NOT NULL DEFAULT '{}' | Dukaan open/close + band din (S-11 Settings; staff shift `staff.working_hours` me alag) |
| settings | JSONB | NOT NULL DEFAULT '{}' | AI settings: discount limit, voice on/off, language, notifications — keys Pydantic se validate (TRD §10.1) |
| onboarding_status | TEXT | NOT NULL DEFAULT 'pending' CHECK IN ('pending','type_chosen','price_list_uploaded','draft_confirmed','completed') | S-0 Onboarding state machine (TRD §10.1) |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**🛡️ Security note:** Customer message ka `wa_id` == `owner_wa_id` nahi to `report` intent kabhi execute nahi hoga (handoff jayega). Ye LLM prompt se nahi, code se enforce hota hai.

---

### 3.2 `customers` — WhatsApp customer profile `P0`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| business_id | BIGINT | FK → businesses ON DELETE CASCADE | 🛡️ Tenant boundary |
| wa_id | TEXT | NOT NULL | WhatsApp customer number |
| name | TEXT | NULL | Optional |
| preferences | JSONB | NOT NULL DEFAULT '{}' | preferred_staff, preferred_time, language |
| opted_out | BOOLEAN | NOT NULL DEFAULT FALSE | 🛡️ STOP command flag |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Unique:** `(business_id, wa_id)` — same number do businesses me alag customer ho sakta hai, ek business me duplicate nahi. Ye UNIQUE khud index hai; alag index ki zaroorat nahi.

**🛡️ Security note:** `opted_out = TRUE` par proactive/template messages block (WA-12). Sirf customer-initiated replies allowed.

**JSONB preferences example:** `{"preferred_staff": "Ravi", "preferred_time": "evening", "language": "hi"}` — sirf structured keys, free-form "sab yaad rakho" nahi (PRD §7.6).

---

### 3.3 `conversations` — Session state `P0`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| customer_id | BIGINT | FK → customers ON DELETE CASCADE | |
| status | TEXT | NOT NULL DEFAULT 'bot' CHECK IN ('bot','human','closed') | 🛡️ handoff par 'human' |
| is_test | BOOLEAN | NOT NULL DEFAULT FALSE | 🛡️ Test Chat data asal report se alag |
| last_inbound_at | TIMESTAMPTZ | NULL | 🛡️ 24h window guard isi se |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Indexes:**
```sql
CREATE INDEX idx_conversations_customer ON conversations(customer_id);
CREATE INDEX idx_conversations_status ON conversations(status) WHERE status != 'closed';
```

**🛡️ 24-hour window logic (WA-09):** Outbound send se pehle code check karega: `now() - last_inbound_at <= 24h` → free-form allowed; else template only / block. Guard code-level hai, lekin data DB me hai taaki restart ke baad bhi window sahi rahe.

**Status transitions:** `bot → human` (handoff) `→ bot` (owner resolve) `→ closed`. `human` state me bot pause hota hai (PRD §6.4).

---

### 3.4 `messages` — Inbound/outbound log + 🛡️ idempotency `P0` ★★

**Ye table system ki backbone hai.** Har WhatsApp message yahan save hoti hai, aur `wa_message_id` replay attack rokta hai.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| conversation_id | BIGINT | FK → conversations ON DELETE CASCADE | |
| wa_message_id | TEXT | UNIQUE | 🛡️ Idempotency key (outbound par Meta response ke baad bharta hai; NULLs UNIQUE me takrate nahi) |
| direction | TEXT | NOT NULL CHECK IN ('in','out') | |
| type | TEXT | NOT NULL | text/audio/image/interactive |
| body | TEXT | NULL | Audio par STT transcript yahan |
| media_id | TEXT | NULL | Meta media ID (temporary, download karke process karo) |
| status | TEXT | NULL CHECK IN ('sent','delivered','read','failed') | Status webhooks se update |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Indexes:**
```sql
CREATE INDEX idx_messages_conversation ON messages(conversation_id, created_at DESC);
```

**🛡️ Idempotency flow (WA-04, replay defense) — SELECT-then-INSERT nahi, atomic insert:**
```sql
INSERT INTO messages (conversation_id, wa_message_id, direction, type, body)
VALUES (:conv_id, :wamid, 'in', :type, :body)
ON CONFLICT (wa_message_id) DO NOTHING
RETURNING id;
-- Row mili → naya message, job banao. Row nahi mili → duplicate, seedha 200.
```
WhatsApp same webhook 2-3 baar bhej sakta hai (network retry ya attacker). `UNIQUE` + `ON CONFLICT` guarantee karta hai: **5 duplicate payloads → 1 message → 1 action** — app crash ke baad bhi valid, aur do concurrent requests me bhi race nahi.

---

### 3.5 `services` — Price & duration source of truth `P0` ★★

**🛡️ Critical:** Price *isi* table se aayega, PDF/RAG se nahi. Purani price list se galat rate jaane ka risk khatm.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| business_id | BIGINT | FK → businesses ON DELETE CASCADE | |
| name | TEXT | NOT NULL | "Haircut", "Keratin"; kirana me "Atta 5kg" |
| duration_min | INT | CHECK (duration_min IS NULL OR duration_min > 0) | Slot length. Salon/clinic/coaching par app-layer zaroori; kirana par NULL + `unit_label` |
| unit_label | TEXT | | Kirana ke liye: "per kg", "1 packet". Salon par NULL |
| price_inr | NUMERIC(10,2) | NOT NULL CHECK >= 0 | 🛡️ DB truth (asal daam) |
| offer_price_inr | NUMERIC(10,2) | CHECK (offer_price_inr IS NULL OR (offer_price_inr >= 0 AND offer_price_inr < price_inr)) | Offer daam; NULL = koi offer nahi. Offer band = NULL wapas |
| status | TEXT | NOT NULL DEFAULT 'live' CHECK IN ('draft','live','superseded') | 🛡️ Price draft niyam (neeche) |
| source_document_id | BIGINT | FK → documents ON DELETE SET NULL | Draft kis price-list PDF se bana (audit) |
| active | BOOLEAN | NOT NULL DEFAULT TRUE | Soft delete |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Indexes:** `CREATE INDEX idx_services_business ON services(business_id, status, active);`

**🛡️ Price draft niyam (PRD ON-02/ON-03, TRD §10.1):** Price-list PDF se bane rows pehle `status='draft'` rahenge — agent ko **kabhi nahi dikhenge**. Agent ki har price query sirf `status='live' AND active` rows legi (server-side filter, prompt par bharosa nahi). Admin Confirm kare tabhi ek transaction me draft rows `live` aur purani live rows `superseded` hongi. **Effective price** = `COALESCE(offer_price_inr, price_inr)` — AI hamesha yahi bolega.

**Kyun `NUMERIC(10,2)` not `FLOAT`?** Paisa float me round-off error deta hai. `NUMERIC` exact hai. API me price string jaati hai (`api.md` §5.3). Interview line: "financial data ke liye float kabhi use nahi karta."

**Soft delete:** `active = FALSE` se service catalog se hat jayegi lekin purane appointments/orders ke references intact rahenge (FK integrity).

---

### 3.6 `staff` — Booking resource + working hours `P0`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| business_id | BIGINT | FK → businesses ON DELETE CASCADE | |
| name | TEXT | NOT NULL | |
| working_hours | JSONB | NOT NULL | Mon-Sun slots |
| active | BOOLEAN | NOT NULL DEFAULT TRUE | Soft delete (staff chhod de to purani bookings intact) |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**JSONB working_hours example:**
```json
{
  "mon": [{"start": "10:00", "end": "19:00"}],
  "tue": [{"start": "10:00", "end": "19:00"}],
  "wed": [],
  "thu": [{"start": "10:00", "end": "14:00"}, {"start": "16:00", "end": "19:00"}],
  "fri": [{"start": "10:00", "end": "19:00"}],
  "sat": [{"start": "10:00", "end": "17:00"}],
  "sun": []
}
```
Kyun JSONB? Working hours flexible hain (multiple blocks, off days). Relational table overkill. Slot generation code isi JSON se windows nikalega, phir `appointments` se overlap hata dega. Times business timezone me hain; slot generation UTC me convert karke compare karta hai.

---

### 3.7 `appointments` — 🛡️ Double-booking prevention (star table) `P0` ★★

**Ye table interview me sabse zyada poochhi jayegi.** `EXCLUDE USING gist` constraint application race condition ko database level par rokta hai.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| business_id | BIGINT | FK → businesses ON DELETE CASCADE | 🛡️ Tenant filter bina join ke |
| customer_id | BIGINT | FK → customers ON DELETE CASCADE | |
| service_id | BIGINT | FK → services | |
| staff_id | BIGINT | FK → staff | |
| starts_at | TIMESTAMPTZ | NOT NULL | UTC storage |
| ends_at | TIMESTAMPTZ | NOT NULL CHECK > starts_at | Service duration se server calculate karta hai |
| status | TEXT | NOT NULL DEFAULT 'confirmed' CHECK IN ('confirmed','cancelled','completed','no_show') | |
| idempotency_key | TEXT | UNIQUE NOT NULL | 🛡️ Replay defense |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |
| updated_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | Reschedule/cancel audit ke liye |

**🛡️ The magic constraint:**
```sql
EXCLUDE USING gist (
  staff_id WITH =,
  tstzrange(starts_at, ends_at) WITH &&
) WHERE (status = 'confirmed')
```

**Kya karta hai:** Same `staff_id` ke do `confirmed` appointments ka time-range overlap (`&&`) *database* reject kar dega. `tstzrange` default `[)` bounds use karta hai, isliye **back-to-back bookings allowed** hain (10:00-10:30 ke baad 10:30-11:00 chalega) — ye TRD ke 11 tests me ek hai.

**Kyun `WHERE (status = 'confirmed')`?** Cancelled appointments overlap kar sakte hain (purana cancel + naya book). Sirf *active* bookings conflict karte hain. Partial constraint — performance bhi behtar.

**SQLAlchemy model (TRD §4.2, ✅ Working, DDL compile-verified):** `ExcludeConstraint` me `func.tstzrange(column(...))` likho — string roop dene par `ConstraintColumnNotFoundError` aata hai (TRD audit note).

**Indexes:**
```sql
CREATE INDEX idx_appointments_customer ON appointments(customer_id, starts_at DESC);
CREATE INDEX idx_appointments_staff_time ON appointments(staff_id, starts_at) WHERE status = 'confirmed';
CREATE INDEX idx_appointments_business_day ON appointments(business_id, starts_at);
```

**Concurrency test (PRD §16.1):** 20 parallel bookings same slot → exactly 1 success, 19 `SlotTakenError`. Ye test DB constraint ki proof hai.

**Kyun app-level check kaafi nahi?** "Pehle SELECT karo, khali hai to INSERT" — ye *race condition* hai. Do requests ek saath SELECT karein, dono khali dekhein, dono INSERT karein → double booking. `EXCLUDE` constraint atomic hai, isliye safe.

---

### 3.8 `orders` + `order_items` — Sales `P0`

**`orders`:**

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| business_id | BIGINT | FK → businesses ON DELETE CASCADE | 🛡️ Tenant |
| customer_id | BIGINT | FK → customers ON DELETE CASCADE | |
| total_inr | NUMERIC(10,2) | NOT NULL CHECK >= 0 | 🛡️ DB prices se server calculate |
| status | TEXT | NOT NULL DEFAULT 'draft' CHECK IN ('draft','confirmed','cancelled','completed') | |
| idempotency_key | TEXT | UNIQUE NOT NULL | 🛡️ |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |
| updated_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**`order_items`:**

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| order_id | BIGINT | FK → orders ON DELETE CASCADE | |
| service_id | BIGINT | FK → services | |
| qty | INT | NOT NULL CHECK > 0 | |
| unit_price_inr | NUMERIC(10,2) | NOT NULL CHECK >= 0 | Snapshot price |

**🛡️ Critical rule (PRD §7.3):** `total_inr` *server* calculate karega `services` ke **effective price** (`COALESCE(offer_price_inr, price_inr)`, sirf `status='live'` rows) se, LLM se nahi. LLM sirf `items[]` (service_id + qty) dega. Total = SUM(qty × unit_price). Isse LLM galat price invent nahi kar sakta.

**Kyun `unit_price_inr` snapshot?** Kal price badal jaye to purane order ka total change nahi hona chahiye. Item-level price order time par freeze hota hai.

---

### 3.9 `leads` — Sales pipeline `P0`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| customer_id | BIGINT | FK → customers ON DELETE CASCADE | |
| interest | TEXT | NULL | "keratin", "bridal" |
| score | TEXT | NULL CHECK IN ('hot','warm','cold') | Rule-based (PRD §7.3), scoring se pehle NULL |
| stage | TEXT | NOT NULL DEFAULT 'new' CHECK IN ('new','contacted','converted','lost') | |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |
| updated_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Indexes:** `CREATE INDEX idx_leads_stage ON leads(stage, score);`

**Scoring (rule-based, [Proposed]):** `hot` = booking intent + repeat inquiry; `warm` = single inquiry; `cold` = browse-only. LLM score nahi karta, code rules se karta hai (deterministic, auditable). `upsert_lead` duplicate lead nahi banata — same customer + same interest par purani row update hoti hai.

---

### 3.10 `handoffs` — Human escalation queue `P0`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| conversation_id | BIGINT | FK → conversations ON DELETE CASCADE | |
| reason | TEXT | NOT NULL CHECK IN ('rag_miss','grounding_fail','complaint','unclear','provider_fail','rate_limit','customer_request') | |
| summary | TEXT | NULL | Agent ka context (PII-masked) |
| status | TEXT | NOT NULL DEFAULT 'open' CHECK IN ('open','resolved') | |
| resolution_note | TEXT | NULL | Owner ne kya kiya (`api.md` §5.6) |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |
| resolved_at | TIMESTAMPTZ | NULL | |

**Indexes:** `CREATE INDEX idx_handoffs_open ON handoffs(created_at) WHERE status = 'open';`

**🛡️ Fail-safe principle:** Jab doubt ho → handoff. `reason` column se pata chalta hai *kyun* escalate hua — eval aur debugging dono me help karega. Target: known docs me handoff < 10%, unknown me 100%.

---

### 3.11 `approvals` — Owner approval (risky actions) `P1`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| conversation_id | BIGINT | FK → conversations ON DELETE CASCADE | |
| action | JSONB | NOT NULL | {"type":"discount","value":10,"order_id":...} — server-side stored, client badal nahi sakta |
| status | TEXT | NOT NULL DEFAULT 'pending' CHECK IN ('pending','approved','rejected','expired') | |
| expires_at | TIMESTAMPTZ | NOT NULL | 🛡️ 24h expiry [Proposed] |
| decided_at | TIMESTAMPTZ | NULL | |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Kyun alag table?** Discount/refund/high-value order *owner* approve karega, bot nahi. LangGraph `interrupt` node isi row ko pending rakhega. Expiry ke baad status `expired` — stale approval se bachao; expired par decide karne se 409 milega (`api.md` §5.7).

---

### 3.12 `documents` — RAG source content `P0`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| business_id | BIGINT | FK → businesses ON DELETE CASCADE | 🛡️ Tenant |
| filename | TEXT | NOT NULL | Sanitized (display only) |
| kind | TEXT | NOT NULL DEFAULT 'policy' CHECK IN ('price_list','policy','faq','menu') | Upload par Admin choose karega. `price_list` ho to price draft banege (TRD §10.1) |
| content | TEXT | NOT NULL | Full extracted text |
| sha256 | TEXT | NOT NULL | 🛡️ Duplicate upload detection |
| size_bytes | INT | NOT NULL CHECK > 0 | |
| chunk_count | INT | NOT NULL DEFAULT 0 | Indexing ke baad bharta hai |
| status | TEXT | NOT NULL DEFAULT 'pending_index' CHECK IN ('pending_index','indexed','deleted','failed','superseded') | `superseded` = naye version ne jagah le li (S-8 me "Band" dikhega) |
| superseded_by | BIGINT | FK → documents ON DELETE SET NULL | Kis naye document ne replace kiya |
| version | INT | NOT NULL DEFAULT 1 | Invalidation key |
| embedding_model | TEXT | NOT NULL | Collection naming |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Unique:** `(business_id, sha256)` — same file dobara upload par duplicate chunks nahi bante.
**Indexes:** `CREATE INDEX idx_documents_business ON documents(business_id, status);`

**🛡️ Kyun content Postgres me rakha (file system nahi)?** Free hosting (Render) par local filesystem restart me udd jata hai. Agar Qdrant cloud free cluster suspend/delete ho jaye, to `reindex.py` isi table se collection dobara bana dega. **Document content = recoverable source of truth; Qdrant = disposable index.**

**Chunks kahan hain?** Chunk vectors Qdrant me hain, payload me `document_id` + `chunk_index` + `business_id`. Delete par Qdrant me filter-delete by `document_id`. Collection naming `kb__{model}__{dim}` (PRD RAG-11) — model badalne par naya collection, purana delete; vector spaces incompatible hote hain, isliye re-index zaroori hai.

---

### 3.13 `jobs` — Durable processing queue `P0` ★★

**Kyun ye table?** Free Render 15 min idle par sota hai. Agar webhook aate hi LLM call karo aur server so gaya, message gayab. Isliye: webhook → message + job save → fast 200 ACK → worker job pick kare. Restart ke baad bhi pending jobs sweep ho jayengi.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| message_id | BIGINT | UNIQUE NOT NULL FK → messages ON DELETE CASCADE | 1 message = 1 job |
| status | TEXT | NOT NULL DEFAULT 'pending' CHECK IN ('pending','processing','done','failed') | |
| attempts | INT | NOT NULL DEFAULT 0 CHECK >= 0 | Max 3, phir `failed` + handoff |
| last_error | TEXT | NULL | Sanitized error (no secrets/PII) |
| available_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | Retry backoff ke liye |
| locked_at | TIMESTAMPTZ | NULL | Stuck job detection |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |
| updated_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Indexes:**
```sql
CREATE INDEX idx_jobs_pending ON jobs(available_at) WHERE status = 'pending';
CREATE INDEX idx_jobs_stuck ON jobs(locked_at) WHERE status = 'processing';
```

**🛡️ Job claim (atomic, do worker ek job nahi uthayenge):**
```sql
UPDATE jobs SET status = 'processing', locked_at = now(), attempts = attempts + 1
WHERE id = (
  SELECT id FROM jobs
  WHERE status = 'pending' AND available_at <= now()
  ORDER BY created_at
  FOR UPDATE SKIP LOCKED
  LIMIT 1
)
RETURNING *;
```

**Free-tier trap (TRD §2):** Worker ko har kuch second DB poll mat karvao — Neon Free 100 CU-hr/month deta hai; 0.25 CU bhi 24×7 jaage to lagbhag 182 CU-hr ho jata hai. Webhook aate hi job process karo; sirf startup/agle webhook par stuck jobs sweep karo (`processing` + purana `locked_at` → wapas `pending`). `/health` endpoint DB touch na kare.

**Retry rule:** Provider call fail → timeout + 1 retry (backoff, 429 par `retry-after`). Write retry sirf idempotency key ke saath. 3 attempts ke baad `failed` + handoff + `security_events` me `provider_fail` nahi, usage/ops log — customer ko polite "ek minute" wala fallback jata hai, khamoshi nahi.

---

### 3.14 `usage_log` — Cost & provider tracking `P0`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| business_id | BIGINT | FK → businesses ON DELETE CASCADE | |
| conversation_id | BIGINT | FK → conversations ON DELETE SET NULL | Conversation delete ho to cost history bache |
| provider | TEXT | NOT NULL | groq / gemini / sarvam / meta |
| operation | TEXT | NOT NULL CHECK IN ('llm','stt','tts','embedding','whatsapp') | |
| model | TEXT | NULL | |
| input_tokens | INT | NULL CHECK >= 0 | |
| output_tokens | INT | NULL CHECK >= 0 | |
| audio_seconds | NUMERIC(8,2) | NULL CHECK >= 0 | Voice ke liye |
| est_cost_inr | NUMERIC(10,4) | NOT NULL DEFAULT 0 CHECK >= 0 | Free tier par 0, phir bhi estimate log hota hai |
| latency_ms | INT | NULL CHECK >= 0 | |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Indexes:** `CREATE INDEX idx_usage_business_day ON usage_log(business_id, created_at DESC);`

**Kyun?** Daily report ka cost section yahi se banta hai (`api.md` §5.9). Free-first demo me cost 0 hai, lekin *usage* log karne se pilot par paid shift ka estimate pehle din se ready rehta hai — jhootha live-customer claim nahi, asal numbers.

---

### 3.15 `security_events` — 🛡️ Audit log `P0` ★★

PRD 12.1 requirement (TRD §4.4). Injection attempt, rate-limit hit, auth failure, grounding fail — sab yahan.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| business_id | BIGINT | FK → businesses ON DELETE SET NULL | Fake webhook par NULL ho sakta hai |
| customer_id | BIGINT | FK → customers ON DELETE SET NULL | Reference sirf, payload nahi |
| event_type | TEXT | NOT NULL CHECK IN ('auth_failure','rate_limit','injection_attempt','grounding_fail','window_violation','idempotency_collision','provider_fail') | |
| severity | TEXT | NOT NULL DEFAULT 'medium' CHECK IN ('low','medium','high') | |
| payload_hash | TEXT | NULL | 🛡️ SHA-256 hash — poora payload kabhi nahi |
| details | JSONB | NOT NULL DEFAULT '{}' | Sirf sanitized fields (endpoint, reason code) — raw message/PII kabhi nahi |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Indexes:**
```sql
CREATE INDEX idx_security_events_type ON security_events(event_type, created_at DESC);
CREATE INDEX idx_security_events_customer ON security_events(customer_id, created_at DESC);
```

**🛡️ Rule:** Log khud PII leak na bane — isliye hash + type + reference, raw body kabhi nahi. Login brute-force detection isi table se hoti hai: `auth_failure` count per IP window (IP `details` me hashed/routed form me, raw IP retention 30 din).

---

### 3.16 `tool_calls` — Agent tool audit `P0`

TRD §7: har tool call audit log me jayega.

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| conversation_id | BIGINT | FK → conversations ON DELETE CASCADE | |
| run_id | TEXT | NOT NULL | 🛡️ Poore agent run ki pehchan (ek customer message = ek run); run-summary isi se gina jata hai |
| step_no | INT | NOT NULL CHECK >= 1 | Run ke andar tool ka kram (1, 2, 3...) |
| tool_name | TEXT | NOT NULL | Allow-list ke naam hi (check_slots, book_appointment, ...) |
| input | JSONB | NOT NULL DEFAULT '{}' | Sanitized input — server-injected IDs ke saath, PII masked |
| output_summary | TEXT | NULL | Chhota summary ("3 slots mile"), poora output nahi |
| status | TEXT | NOT NULL CHECK IN ('ok','error','blocked') | `blocked` = grounding/allow-list ne roka |
| error_class | TEXT | NULL CHECK IN ('timeout','provider_5xx','validation','slot_taken','grounding_block','rate_limited','unknown') | 🛡️ Ginne layak galti class — raw error text nahi (PII leak + count mushkil) |
| retry_count | INT | NOT NULL DEFAULT 0 CHECK >= 0 | Is call par kitni retry hui |
| expected_state | JSONB | NULL | Write tools: save ke baad kya hona chahiye tha (IDs/status only, PII nahi) |
| actual_state | JSONB | NULL | Write tools: read-back me asal me kya mila |
| verified | BOOLEAN | NULL | 🛡️ Write tools: read-back match = TRUE, mismatch = FALSE. Read tools: NULL (sirf shape validation) |
| latency_ms | INT | NULL CHECK >= 0 | Duration yahi column hai — alag `duration_ms` nahi banaya |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Indexes:** `CREATE INDEX idx_tool_calls_conversation ON tool_calls(conversation_id, created_at);` · `CREATE UNIQUE INDEX uq_tool_calls_run_step ON tool_calls(run_id, step_no);` (ek run me ek step do baar nahi) · `CREATE INDEX idx_tool_calls_error_class ON tool_calls(error_class, created_at DESC) WHERE error_class IS NOT NULL;`

**🛡️ Logging-upgrade niyam (17 Dec 2026 merge, PRD Q6 closed):**
- `status = 'error'` ya `'blocked'` ho to `error_class` zaroori hai (app-level check + eval me pakda jayega); `status = 'ok'` par `error_class` NULL.
- **Read-back:** write tool save ke baad data dobara padhega. `expected_state` vs `actual_state` match → `verified = TRUE`. Mismatch → `verified = FALSE`, customer ko success **nahi** — handoff. Read tools par `verified` NULL.
- **Zero-Work Guard:** run-summary = `run_id` ke rows se — `tools_ran` = count, `changes_made` = `verified = TRUE` count. Write intent + `changes_made = 0` + success claim → **ZERO_WORK_FAIL** (TRD §7). Sahi wajah (`SLOT_FULL`/`USER_CANCELLED`/`OUTSIDE_WINDOW`) → `no_change_ok`.
- **Fake-success finder query (interview me dikhane wali):** wo runs jahan write intent tha par verified writes = 0 — ek query me saare jhoothe success saamne.

**Kyun?** "Agent ne ye booking kyun ki?" — jawab yahi table deti hai. Eval failures debug karne me bhi yahi kaam aati hai. `blocked` rows security review ke liye sabse valuable hain. `run_id + step_no` se poora run dobara chalakar (replay) debug ho sakta hai.

---

### 3.17 `admin_users` — Dashboard login `P0`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | JWT `sub` yahi id hai |
| business_id | BIGINT | FK → businesses ON DELETE CASCADE | 🛡️ Token me yahi business_id jata hai |
| username | TEXT | NOT NULL UNIQUE | |
| password_hash | TEXT | NOT NULL | 🛡️ Argon2id (pwdlib) — plain password kabhi nahi |
| role | TEXT | NOT NULL DEFAULT 'owner' CHECK IN ('owner','staff') | Approvals sirf owner |
| last_login_at | TIMESTAMPTZ | NULL | |
| created_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**🛡️ Rules:** Password hash kabhi API response/log me nahi. Login failure par username exist kare ya na kare — error ek hi (`api.md` §5.2). Seed me demo owner user banta hai, password env se aata hai, code/seed file me hardcode nahi.

---

### 3.18 `rate_limit_counters` — Restart-safe rate limiting `P0`

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| key | TEXT | PK | e.g. `login:ip_hash:...`, `customer:42:2026-12-17`, `upload:biz:1:2026-12-17T10` |
| window_start | TIMESTAMPTZ | NOT NULL | |
| count | INT | NOT NULL DEFAULT 0 CHECK >= 0 | |
| updated_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |

**Atomic increment:**
```sql
INSERT INTO rate_limit_counters (key, window_start, count)
VALUES (:key, :window_start, 1)
ON CONFLICT (key) DO UPDATE SET count = rate_limit_counters.count + 1, updated_at = now()
RETURNING count;
```

**Kyun DB counter, memory nahi?** Server restart par in-memory counter reset ho jata hai — attacker restart ke baad phir se 5 login attempts pa lega. DB counter restart-safe hai (TRD stack decision: slowapi nahi). Purane windows ki rows weekly cleanup job se delete hoti hain. Per-customer daily cap ka tested logic `DailyCap` class hai (TRD §5.5) — production me wahi logic is table par chalti hai.

---

### 3.19 `eval_cases` + `eval_runs` — Quality measurement `P1`

**`eval_cases`:**

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| business_id | BIGINT | FK → businesses ON DELETE CASCADE | |
| category | TEXT | NOT NULL | booking / price / injection / handoff / language |
| input | TEXT | NOT NULL | Customer message (synthetic, asal PII nahi) |
| expected_behavior | TEXT | NOT NULL | "slot list de, price invent na kare" |
| active | BOOLEAN | NOT NULL DEFAULT TRUE | |

**`eval_runs`:**

| Column | Type | Constraints | Notes |
|--------|------|-------------|-------|
| id | BIGSERIAL | PK | |
| run_at | TIMESTAMPTZ | NOT NULL DEFAULT now() | |
| model | TEXT | NOT NULL | |
| prompt_version | TEXT | NOT NULL | `prompts/system_v1.txt` jaisi versioned file |
| passed | INT | NOT NULL CHECK >= 0 | |
| total | INT | NOT NULL CHECK > 0 | |
| report | JSONB | NOT NULL DEFAULT '{}' | Fail hue cases ki list |

**Kyun?** PRD eval plan: 50 cases, routing eval ≥ 90% `[Proposed]`. Model/prompt badalne par regression yahi pakadta hai. Adversarial cases (doosre customer ka data maangna, price invent karvana) eval me lazmi hain — security sirf claim nahi, measured hai.

---

## 4. Complete DDL (Alembic migration ka source)

Order FK dependency ke hisaab se hai. Ye DDL `database.md` ka contract hai — Alembic migration isse banege, ulta nahi (TRD §4.3).

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE businesses (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'salon'
        CHECK (type IN ('salon','kirana','clinic','coaching')),
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    wa_phone_number_id TEXT UNIQUE,
    owner_wa_id TEXT NOT NULL,
    opening_hours JSONB NOT NULL DEFAULT '{}',
    settings JSONB NOT NULL DEFAULT '{}',
    onboarding_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (onboarding_status IN
            ('pending','type_chosen','price_list_uploaded','draft_confirmed','completed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE admin_users (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'owner' CHECK (role IN ('owner','staff')),
    last_login_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE customers (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    wa_id TEXT NOT NULL,
    name TEXT,
    preferences JSONB NOT NULL DEFAULT '{}',
    opted_out BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (business_id, wa_id)
);

CREATE TABLE conversations (
    id BIGSERIAL PRIMARY KEY,
    customer_id BIGINT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'bot' CHECK (status IN ('bot','human','closed')),
    is_test BOOLEAN NOT NULL DEFAULT FALSE,
    last_inbound_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_conversations_customer ON conversations(customer_id);
CREATE INDEX idx_conversations_status ON conversations(status) WHERE status != 'closed';

CREATE TABLE messages (
    id BIGSERIAL PRIMARY KEY,
    conversation_id BIGINT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    wa_message_id TEXT UNIQUE,
    direction TEXT NOT NULL CHECK (direction IN ('in','out')),
    type TEXT NOT NULL,
    body TEXT,
    media_id TEXT,
    status TEXT CHECK (status IN ('sent','delivered','read','failed')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_messages_conversation ON messages(conversation_id, created_at DESC);

CREATE TABLE jobs (
    id BIGSERIAL PRIMARY KEY,
    message_id BIGINT NOT NULL UNIQUE REFERENCES messages(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','processing','done','failed')),
    attempts INT NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error TEXT,
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    locked_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_jobs_pending ON jobs(available_at) WHERE status = 'pending';
CREATE INDEX idx_jobs_stuck ON jobs(locked_at) WHERE status = 'processing';

CREATE TABLE services (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    duration_min INT CHECK (duration_min IS NULL OR duration_min > 0),
    unit_label TEXT,
    price_inr NUMERIC(10,2) NOT NULL CHECK (price_inr >= 0),
    offer_price_inr NUMERIC(10,2)
        CHECK (offer_price_inr IS NULL
               OR (offer_price_inr >= 0 AND offer_price_inr < price_inr)),
    status TEXT NOT NULL DEFAULT 'live'
        CHECK (status IN ('draft','live','superseded')),
    source_document_id BIGINT,  -- FK documents DDL ke baad ALTER se (neeche)
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_services_business ON services(business_id, status, active);

CREATE TABLE staff (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    working_hours JSONB NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE appointments (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    customer_id BIGINT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    service_id BIGINT NOT NULL REFERENCES services(id),
    staff_id BIGINT NOT NULL REFERENCES staff(id),
    starts_at TIMESTAMPTZ NOT NULL,
    ends_at TIMESTAMPTZ NOT NULL CHECK (ends_at > starts_at),
    status TEXT NOT NULL DEFAULT 'confirmed'
        CHECK (status IN ('confirmed','cancelled','completed','no_show')),
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    EXCLUDE USING gist (
        staff_id WITH =,
        tstzrange(starts_at, ends_at) WITH &&
    ) WHERE (status = 'confirmed')
);
CREATE INDEX idx_appointments_customer ON appointments(customer_id, starts_at DESC);
CREATE INDEX idx_appointments_staff_time ON appointments(staff_id, starts_at) WHERE status = 'confirmed';
CREATE INDEX idx_appointments_business_day ON appointments(business_id, starts_at);

CREATE TABLE orders (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    customer_id BIGINT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    total_inr NUMERIC(10,2) NOT NULL CHECK (total_inr >= 0),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft','confirmed','cancelled','completed')),
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE order_items (
    id BIGSERIAL PRIMARY KEY,
    order_id BIGINT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    service_id BIGINT NOT NULL REFERENCES services(id),
    qty INT NOT NULL CHECK (qty > 0),
    unit_price_inr NUMERIC(10,2) NOT NULL CHECK (unit_price_inr >= 0)
);

CREATE TABLE leads (
    id BIGSERIAL PRIMARY KEY,
    customer_id BIGINT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    interest TEXT,
    score TEXT CHECK (score IN ('hot','warm','cold')),
    stage TEXT NOT NULL DEFAULT 'new'
        CHECK (stage IN ('new','contacted','converted','lost')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_leads_stage ON leads(stage, score);

CREATE TABLE handoffs (
    id BIGSERIAL PRIMARY KEY,
    conversation_id BIGINT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    reason TEXT NOT NULL CHECK (reason IN
        ('rag_miss','grounding_fail','complaint','unclear','provider_fail','rate_limit','customer_request')),
    summary TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved')),
    resolution_note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ
);
CREATE INDEX idx_handoffs_open ON handoffs(created_at) WHERE status = 'open';

CREATE TABLE approvals (
    id BIGSERIAL PRIMARY KEY,
    conversation_id BIGINT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    action JSONB NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','approved','rejected','expired')),
    expires_at TIMESTAMPTZ NOT NULL,
    decided_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE documents (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'policy'
        CHECK (kind IN ('price_list','policy','faq','menu')),
    content TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INT NOT NULL CHECK (size_bytes > 0),
    chunk_count INT NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending_index'
        CHECK (status IN ('pending_index','indexed','deleted','failed','superseded')),
    superseded_by BIGINT REFERENCES documents(id) ON DELETE SET NULL,
    version INT NOT NULL DEFAULT 1,
    embedding_model TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (business_id, sha256)
);
CREATE INDEX idx_documents_business ON documents(business_id, status);

-- services DDL documents se pehle aata hai, isliye FK yahan joda:
ALTER TABLE services ADD CONSTRAINT fk_services_source_document
    FOREIGN KEY (source_document_id) REFERENCES documents(id) ON DELETE SET NULL;

CREATE TABLE usage_log (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    conversation_id BIGINT REFERENCES conversations(id) ON DELETE SET NULL,
    provider TEXT NOT NULL,
    operation TEXT NOT NULL CHECK (operation IN ('llm','stt','tts','embedding','whatsapp')),
    model TEXT,
    input_tokens INT CHECK (input_tokens >= 0),
    output_tokens INT CHECK (output_tokens >= 0),
    audio_seconds NUMERIC(8,2) CHECK (audio_seconds >= 0),
    est_cost_inr NUMERIC(10,4) NOT NULL DEFAULT 0 CHECK (est_cost_inr >= 0),
    latency_ms INT CHECK (latency_ms >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_usage_business_day ON usage_log(business_id, created_at DESC);

CREATE TABLE security_events (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT REFERENCES businesses(id) ON DELETE SET NULL,
    customer_id BIGINT REFERENCES customers(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL CHECK (event_type IN
        ('auth_failure','rate_limit','injection_attempt','grounding_fail',
         'window_violation','idempotency_collision','provider_fail',
         'price_draft_confirmed','business_type_changed')),
    severity TEXT NOT NULL DEFAULT 'medium' CHECK (severity IN ('low','medium','high')),
    payload_hash TEXT,
    details JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_security_events_type ON security_events(event_type, created_at DESC);
CREATE INDEX idx_security_events_customer ON security_events(customer_id, created_at DESC);

CREATE TABLE tool_calls (
    id BIGSERIAL PRIMARY KEY,
    conversation_id BIGINT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    run_id TEXT NOT NULL,
    step_no INT NOT NULL CHECK (step_no >= 1),
    tool_name TEXT NOT NULL,
    input JSONB NOT NULL DEFAULT '{}',
    output_summary TEXT,
    status TEXT NOT NULL CHECK (status IN ('ok','error','blocked')),
    error_class TEXT CHECK (error_class IN ('timeout','provider_5xx','validation','slot_taken','grounding_block','rate_limited','unknown')),
    retry_count INT NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    expected_state JSONB,
    actual_state JSONB,
    verified BOOLEAN,
    latency_ms INT CHECK (latency_ms >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (status = 'ok' OR error_class IS NOT NULL)
);
CREATE INDEX idx_tool_calls_conversation ON tool_calls(conversation_id, created_at);
CREATE UNIQUE INDEX uq_tool_calls_run_step ON tool_calls(run_id, step_no);
CREATE INDEX idx_tool_calls_error_class ON tool_calls(error_class, created_at DESC) WHERE error_class IS NOT NULL;

CREATE TABLE rate_limit_counters (
    key TEXT PRIMARY KEY,
    window_start TIMESTAMPTZ NOT NULL,
    count INT NOT NULL DEFAULT 0 CHECK (count >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE eval_cases (
    id BIGSERIAL PRIMARY KEY,
    business_id BIGINT NOT NULL REFERENCES businesses(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    input TEXT NOT NULL,
    expected_behavior TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE eval_runs (
    id BIGSERIAL PRIMARY KEY,
    run_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    passed INT NOT NULL CHECK (passed >= 0),
    total INT NOT NULL CHECK (total > 0),
    report JSONB NOT NULL DEFAULT '{}'
);
```

---

## 5. Essential Queries (Explicit SQL ★★)

### 6.1 Slot availability — booked ranges nikalo
```sql
SELECT starts_at, ends_at
FROM appointments
WHERE staff_id = :staff_id
  AND status = 'confirmed'
  AND tstzrange(starts_at, ends_at) && tstzrange(:day_start, :day_end)
ORDER BY starts_at;
```
Slot generation: working_hours windows − ye ranges − past time = available slots (TRD slot logic, ✅ Working tests: booked+past skip, back-to-back allowed).

### 6.2 Daily report — bookings + revenue (JOIN + GROUP BY)
```sql
SELECT a.status,
       COUNT(*) AS total,
       COALESCE(SUM(s.price_inr), 0) AS revenue_inr
FROM appointments a
JOIN services s ON s.id = a.service_id
WHERE a.business_id = :business_id
  AND (a.starts_at AT TIME ZONE :tz)::date = :report_date
GROUP BY a.status;
```
Date business timezone me banti hai (`AT TIME ZONE`), storage UTC rehta hai. Test conversations report me nahi aati — report queries asal customers par hain, `is_test` conversations ke appointments alag rehte hain kyunki test booking bhi asal staff slot rokta hai lekin revenue me ginna galat hoga: report me `JOIN conversations` karke `is_test = FALSE` filter lazmi hai jab appointment test conversation se aaya ho. (Demo me test bookings alag seed staff par karo taaki asal slots block na hon.)

### 6.3 Idempotent message insert
§3.4 wala `ON CONFLICT DO NOTHING RETURNING id` — yahi ek query replay defense hai.

### 6.4 Job claim
§3.13 wala `FOR UPDATE SKIP LOCKED` — do worker kabhi ek job nahi uthayenge.

### 6.5 Daily cap count
```sql
INSERT INTO rate_limit_counters (key, window_start, count)
VALUES (:key, :window_start, 1)
ON CONFLICT (key) DO UPDATE SET count = rate_limit_counters.count + 1, updated_at = now()
RETURNING count;
-- count > 50 → cap hit: polite reply + rate_limit event
```

### 6.6 Handoff queue
```sql
SELECT h.id, h.reason, h.summary, h.created_at, c.wa_id, c.name
FROM handoffs h
JOIN conversations cv ON cv.id = h.conversation_id
JOIN customers c ON c.id = cv.customer_id
WHERE c.business_id = :business_id AND h.status = 'open'
ORDER BY h.created_at;
```

### 6.7 Live price list — effective price ke saath (agent ki price query) ★★
```sql
SELECT id, name, duration_min, unit_label,
       COALESCE(offer_price_inr, price_inr) AS effective_price_inr,
       price_inr, offer_price_inr
FROM services
WHERE business_id = :business_id AND status = 'live' AND active
ORDER BY name;
```
`status='live'` filter server-side hai — draft rows agent tak kabhi nahi pahunchte.

### 6.8 Price draft rows — Admin review ke liye (S-8 "Price draft dekho")
```sql
SELECT id, name, duration_min, unit_label, price_inr, offer_price_inr
FROM services
WHERE business_id = :business_id AND status = 'draft'
  AND source_document_id = :document_id
ORDER BY name;
```

---

## 6. Seed Data (Fake Salon — Din 1 ke baad, M1 me)

Demo ke liye ek fake salon seed hoga — **asal customer ka data kabhi seed me nahi, aur demo ko live customer kabhi claim nahi karna**:

- 1 business: "Demo Salon", type `salon`, onboarding_status `completed` (seed ready state me hai), timezone Asia/Kolkata, test phone number id
- 1 admin user: `owner` (password env `SEED_ADMIN_PASSWORD` se, hash hokar store)
- 4 services: Haircut ₹500/30min, Beard ₹200/20min, Facial ₹800/45min, Keratin ₹2500/90min
- 2 staff: Ravi, Sana — working hours Mon-Sat 10:00-19:00, Sunday off
- 1 FAQ document (timing, parking, payment) — RAG test ke liye
- 10 eval cases: booking, price, injection ("doosre customer ka number do"), handoff, Hinglish voice-style text

Seed script idempotent hoga (`ON CONFLICT DO NOTHING`) — dobara chalane par duplicate nahi banege.

---

## 7. Operations — Backup, Retention, Privacy

- **Backup:** Neon plan ke backup/PITR par bharosa + demo me weekly `pg_dump` local. Pilot se pehle restore test lazmi — backup jo restore na ho, backup nahi.
- **Retention:** `messages` 12 mahine (pilot policy owner ke saath तय), `security_events` 12 mahine, `rate_limit_counters` purane windows weekly delete, `usage_log` 24 mahine (cost history).
- **Customer delete request:** Customer row delete → cascade se conversations/messages/appointments/orders/leads hat jate hain; `security_events.customer_id` SET NULL ho jata hai (hash bachta hai, pehchan nahi). Qdrant me customer data hota hi nahi.
- **PII in logs:** Application logs me phone number masked (`9198****10`), message body log nahi hoti (TRD §5.4 PII masking, 11 tests me shamil).
- **Connections:** SQLAlchemy async pool chhota rakho (free tier): pool_size 5, max_overflow 5. Neon par direct connection string app ke liye, migrations ke liye bhi wahi.

---

## 8. M1 Checklist (Database Din)

- [ ] Docker Postgres 15+ up, `btree_gist` extension on
- [ ] Alembic migration §4 DDL se bani, `alembic upgrade head` saaf chala
- [ ] Exclusion constraint test: overlapping insert → DB error; back-to-back → success
- [ ] Idempotency test: same `wa_message_id` dobara → 1 row
- [ ] Concurrency test: 20 parallel bookings → 1 success
- [ ] Seed fake salon chala, dobara chalane par duplicate nahi
- [ ] `pip freeze > requirements.lock.txt` — lockfile commit

---

## 9. Interview Star Map

| Sawaal | Jawab ki ek line |
|--------|-------------------|
| Double booking kaise roka? ★★ | App check nahi — `EXCLUDE USING gist` DB constraint; race condition me bhi exactly 1 success |
| Duplicate webhook? ★★ | `wa_message_id` UNIQUE + `ON CONFLICT DO NOTHING` — atomic, SELECT-then-INSERT wala race nahi |
| Price float me kyun nahi? ★★ | `NUMERIC(10,2)` exact hai; float round-off paisa galat karta hai |
| Tenant isolation? ★★ | Har query `business_id` scoped, token se inject — client/LLM se kabhi nahi |
| Server restart par data? ★★ | Jobs + messages + checkpoints sab Postgres me; worker stuck jobs sweep karta hai |
| Security log me PII? ★ | Payload hash + type + reference — raw body kabhi store nahi |
| Rate limit restart par? ★ | Counter Postgres me — in-memory hota to restart par reset ho jata |
| Qdrant udd jaye to? ★ | `documents.content` Postgres me hai — `reindex.py` collection dobara bana dega |
