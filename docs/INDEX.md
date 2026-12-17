# INDEX — Kaun sa kaam, kaun sa section padho

> **Agent ke liye niyam:** Poori file kabhi mat padho. Pehle neeche wale
> route table se section chuno, phir sirf wahi section padho.
> Section padhne ke liye heading ka exact text search karo
> (example: `### 3.7` ya `## 15. AI Coding Rules`).

## Route table — kaam dekho, section padho

| Kaam | Sirf ye section padho |
|---|---|
| Din 1 setup (M0) | `phase-checklist.md` M0 · TRD §3 (versions) · TRD §5 (security code) · TRD §11.1 (11 tests) · TRD §13 (repo structure) |
| Naya milestone shuru karna | `phase-checklist.md` us milestone ke ticks · TRD §14 (exit criteria) · `STATE.md` |
| Naya API endpoint | `api.md` §1 (5 Golden Rules) · §4.3 (idempotency) · §5 me us endpoint ka hissa · TRD §7 (service layer) |
| DB table / migration | `database.md` §3 me us table ka hissa · §4 DDL me wahi table · TRD §4.3 (migration rule) |
| Booking / slot | PRD §6.1 · TRD §7 (slots) · DB §3.7 `appointments` · DB query 6.1 · API §5.4 |
| Price / FAQ (RAG) | PRD §6.2 + §7.4 · TRD §10 · DB §3.5 `services` · DB query 6.7 · API §5.8 |
| Voice note | PRD §6.3 + §7.5 · TRD §10 (voice pipeline) · UI §2.4 |
| Webhook (WhatsApp) | TRD §6 (durable inbox) · TRD §5.1 (HMAC) · API §5.1 · DB §3.4 `messages` · DB §3.13 `jobs` · PRD §6.6 |
| Agent / LangGraph graph | PRD §7.2 + §7.3 + §8 · TRD §8 · API §6 (tools contract) · DB §3.16 `tool_calls` |
| Tool (agent ka function) banana | TRD §7 · API §6 · PRD §7.3 · DB me us kaam ki table |
| Handoff / approval | PRD §6.4 + §7.7 · API §5.6 + §5.7 · DB §3.10 `handoffs` · DB §3.11 `approvals` |
| Admin dashboard screen | UI §3 (screen list) · UI §5 + §5.1 (design, animation/sound) · API §5.3–§5.9 |
| WhatsApp message copy | UI §2.1–§2.3 (tone + ready copy) · PRD §8 (agent behaviour) |
| Onboarding / business type | PRD §6.7 + §7.11 · TRD §10.1 · API §5.11 · DB §3.1 `businesses` · DB §3.5 (draft/live) |
| Security wala feature | PRD §11.2 + §12 + §12.1 · TRD §5 · TRD §5.7 (threat map) · API §2 + §7 · DB §3.15 + §3.18 |
| Test / eval likhna | TRD §11 · PRD §13 (50 cases) · PRD §14.1 · DB §3.19 · checklist tick ka Proof |
| Deploy / cost | TRD §12 (₹0 free-first) · PRD §15 · PRD §11.4 |
| Nayi library / tool download | `docs/TOOLS-ROADMAP.md` (trigger + process) · TRD §3 (versions) · TRD §15 Rule 4 |
| Interview ki taiyaari | PRD §20 · TRD §16 · API §10 · DB §9 · checklist ki Bolo lines |
| MCP server (Phase 3) | PRD §7.9 · API §2.3 · TRD §13 (`mcp_server/`) |

## Doc map — har file me kya hai (ek line me)

### `prd.md` — KYA banana hai
§0 source docs ki 12 verified corrections · §1–2 summary + problem ·
§3 goals/non-goals · §5 phases · §6 core flows (booking, RAG, voice,
handoff, report, duplicate webhook, onboarding) · §7 functional requirements ·
§8 agent behaviour · §11 non-functional · §12 threats + §12.1 defensive mindset ·
§13 eval plan (50 cases) · §15 cost model · §16 milestones ·
§19 Definition of Done · §20 interview ke 8 sawal · §22 AI coding niyam

### `trd.md` — KAISE banana hai
§2 architecture (modular monolith, data flow) · §3 exact versions + requirements.txt ·
§4 database implementation · §5 security implementation (✅ Working, 11 tests) ·
§6 webhook + durable inbox · §7 tools/service layer · §8 LangGraph agent ·
§9 provider abstraction + .env naam · §10 RAG + voice · §10.1 onboarding/templates ·
§11 testing + evals · §12 deployment ₹0 · §13 repo structure (fixed) ·
§14 build order M0–M7 · §15 AI Coding Rules (17) · §16 interview star map

### `api.md` — Endpoints ka contract
§1 5 Golden Rules · §2 JWT + HMAC + MCP token · §3 rate limiting ·
§4 validation + error format + idempotency · §5 saare endpoints
(webhook, auth, services, appointments, orders/leads, handoffs, approvals,
documents, reports/health, test chat, onboarding) · §6 agent tools contract ·
§7 security event map · §9 testing checklist

### `database.md` — Schema ka sach
§1 5 Golden Rules · §2 ER diagram · §3 har table ki detail
(businesses, customers, conversations, messages, services, staff,
appointments, orders, leads, handoffs, approvals, documents, jobs,
usage_log, security_events, tool_calls, admin_users, rate_limit_counters,
eval tables) · §4 complete DDL · §5 essential queries (6.1–6.8) ·
§6 seed data · §8 M1 checklist

### `ui.md` — Screens aur copy ka sach
§2 WhatsApp UX (tone, message niyam, ready copy, voice/image UX) ·
§3 Admin Dashboard screens (S-1 se S-11) · §4 Test Chat ·
§5 design system · §5.1 animation + sound (sirf Admin Dashboard) ·
§6 UI coding niyam · §7 open decisions

### `phase-checklist.md` — Kaam ki list (94 tick)
Phase 1: M0 Setup, M1 Database+Booking · Phase 2: M2 Agent, M3 RAG+Evals,
M4 WhatsApp, M5 Voice+Proof · Phase 3: M6 Differentiators ·
Phase 4: M7 Extensions · Final Gate (PRD §19).
Har tick ke saath Proof aur Bolo (interview line) di hai.

### `docs/TOOLS-ROADMAP.md` — Tools kab lagenge
Abhi wale 3 tools (Ponytail, Memory MCP, Context7) + baad wale tools ke
trigger, install command, kaun karega, proof check.
