# WhatsApp AI Employee OS — Phase Checklist

> **Sare phases ek jagah** · PRD v2.2 §5 + TRD v3.1 §14 (M0–M7) se bana · Kul **94 tick** · ⭐⭐ = interview me sabse zyada poochha jata hai
> Tick karne ka niyam: kaam + **Proof** (screenshot/test output) dono hon, tabhi `[x]` karo.

## Niyam (hamesha yaad rakho)
- Ek baar me ek milestone, ek feature — poora project ek saath generate karna mana hai.
- Milestone ka exit criteria pass kiye bina agla milestone shuru nahi hoga.
- Kabhi cut nahi: idempotency, DB constraint, handoff, evals, security tests.
- Scope cut order (late ho to): Phase 4 → Sheets/Calendar → n8n → rerank → sales agent → report agent.
- Har feature par defensive pass: “isko hack kaise kar sakte hain?”
- Tum code khud type karoge — main senior FDE ki tarah hints dunga, full copy-paste nahi (jab tak tum na kaho).
- Har tick ke saath Proof rakho — screenshot ya test output. Bina proof, tick nahi.

## Phase 1 — Neev (P0 · Resume core)
_Bina iske demo nahi. Pehle ye pakka, phir aage._

### M0 — Setup (Din 1)
**Exit criteria:** /health chalta hai · 11 security tests + 3 zero-work tests pass

- [ ] Python check screenshot — `python --version`, `python -m pip --version`, `git --version` (Python 3.11+, target 3.12) ⭐  ·  _Proof: Screenshot_
- [ ] GitHub repo banao — secret kabhi commit nahi  ·  _Proof: Repo link_
- [ ] Folder structure TRD §13 jaisa hi — iske bahar file nahi  ·  _Proof: Folder screenshot_
- [ ] venv banao + activate karo  ·  _Proof: Terminal screenshot_
- [ ] FastAPI + uvicorn install (TRD §3 pins) · `pip freeze` lockfile ⭐⭐  ·  _Proof: requirements.txt_
- [ ] `main.py` me `/health` route — DB ko touch nahi karega ⭐⭐  ·  _Proof: /health jawab_
- [ ] `/docs` khulna check karo  ·  _Proof: /docs screenshot_
- [ ] Security core repo me — HMAC, grounding, 24h window guard, PII mask, rate limit, JWT, slots (TRD §5, khud type karke samjho) ⭐⭐  ·  _Proof: Code + samajh_
- [ ] 11 security tests pass (HMAC valid/tampered/missing, grounding block/allow, window guard, PII, daily cap, JWT, slots) ⭐⭐  ·  _Proof: pytest output_
- [ ] run_summary + Zero-Work Guard — tools_ran, writes_attempted, changes_made ⭐⭐  ·  _Proof: Summary line_
- [ ] 3 zero-work tests pass — success lekin zero work = fail ⭐⭐  ·  _Proof: pytest output_
- [ ] `.env.example` (bina secret) + `.gitignore`  ·  _Proof: Files_

**Bolo (interview line):** “Security tests maine pehle din se rakhe — bina test ke security code done nahi hota.”

### M1 — Neev (Database + Booking)
**Exit criteria:** Concurrency test pass — 20 parallel bookings, exactly 1 success

- [ ] Docker se PostgreSQL up (docker compose) ⭐⭐  ·  _Proof: compose output_
- [ ] Alembic migration — database.md ki tables (businesses, customers, services, staff, appointments…) ⭐⭐  ·  _Proof: Migration file_
- [ ] Double-booking rokne wala DB exclusion constraint (tstzrange) ⭐⭐  ·  _Proof: Constraint test_
- [ ] Seed data — fake salon (Glow Studio, services + price, staff, working hours)  ·  _Proof: Seed output_
- [ ] Booking service: `check_slots` — sirf DB ke slots ⭐⭐  ·  _Proof: Test_
- [ ] `book_appointment` — idempotency key + customer confirmation zaroori ⭐⭐  ·  _Proof: Test_
- [ ] `reschedule_appointment` + `cancel_appointment` — sirf apni appointment  ·  _Proof: Test_
- [ ] Admin JWT login — PyJWT, password hash (pwdlib Argon2) ⭐  ·  _Proof: Login test_
- [ ] Admin APIs — services CRUD (price + offer), appointments list, daily report (JOIN/GROUP BY SQL) ⭐⭐  ·  _Proof: API jawab_
- [ ] pytest — slot logic unit tests  ·  _Proof: pytest output_
- [ ] Concurrency test — 20 parallel same slot → sirf 1 success ⭐⭐  ·  _Proof: Test output_

**Bolo (interview line):** “Double booking maine code se nahi, database constraint se roki — race condition me bhi safe.”

## Phase 2 — WhatsApp + Dimaag (P0 · Resume core)
_Asli product yahi hai — agent, RAG, WhatsApp, voice, proof._

### M2 — Agent core
**Exit criteria:** WhatsApp bina, text se booking complete hoti hai

- [ ] `llm.py` provider abstraction — Gemini Flash-Lite primary, Groq fallback, sirf .env badlo ⭐⭐  ·  _Proof: Code_
- [ ] Ek tool-calling call Hinglish me chala kar dekho ⭐⭐  ·  _Proof: Output_
- [ ] `/chat/stream` endpoint ⭐  ·  _Proof: Stream jawab_
- [ ] LangGraph supervisor + state (business_id, customer_id, intent, pending_action, turn_cost…) ⭐⭐  ·  _Proof: Graph code_
- [ ] Booking agent + tools — business_id/customer_id server inject karega, LLM kabhi nahi ⭐⭐  ·  _Proof: Booking test_
- [ ] Support agent (FAQ/price) + 1 clarifying sawal jab intent unclear ho  ·  _Proof: Test_
- [ ] confirm_node — booking se pehle customer ko details dikha kar confirm ⭐  ·  _Proof: Test_
- [ ] LangGraph Postgres checkpointer — state memory me nahi, DB me ⭐⭐  ·  _Proof: Checkpoint proof_
- [ ] tool_calls audit log — run_id, step number, error_class, duration, read-back verify ⭐⭐  ·  _Proof: Log rows_
- [ ] Short-term memory — last 10–12 turns + pending action  ·  _Proof: Test_
- [ ] Max 4 tool loops + structured errors (tool fail = saaf error, crash nahi)  ·  _Proof: Test_

**Bolo (interview line):** “LLM sirf sochta hai — identity, price aur booking ka sach hamesha server aur database se aata hai.”

### M3 — RAG + Evals
**Exit criteria:** Unknown price par handoff — galat price kabhi nahi

- [ ] Qdrant Docker up · collection naam `kb__{model}__768` ⭐⭐  ·  _Proof: Collection proof_
- [ ] Document upload API — PDF/TXT/MD, type + size validation  ·  _Proof: Upload test_
- [ ] Chunking — 400–600 tokens, 50–80 overlap, price rows na tootein ⭐⭐  ·  _Proof: Chunks sample_
- [ ] Gemini embeddings 768-dim · payload: business_id, doc_id, chunk_id, source, page, version ⭐⭐  ·  _Proof: Vector proof_
- [ ] `search_kb` tool — har query me business_id filter + score threshold ⭐⭐  ·  _Proof: Search test_
- [ ] Grounding check — jawab ke numbers tool/chunk me hon, warna block + handoff ⭐⭐  ·  _Proof: Block test_
- [ ] Price truth = services table, PDF nahi — purani price list se galat rate test karke roko ⭐⭐  ·  _Proof: Test_
- [ ] Jawab ke saath source line  ·  _Proof: Jawab sample_
- [ ] Document update/delete par purane vectors delete · `reindex` script  ·  _Proof: Reindex output_
- [ ] Eval set — 20 cases (sawal, expected, handoff, pass/fail) ⭐⭐  ·  _Proof: Eval table_
- [ ] Unknown price test — agent rate nahi banayega, handoff karega ⭐⭐  ·  _Proof: Handoff proof_

**Bolo (interview line):** “Threshold akela hallucination nahi rokta — isliye grounding check bhi hai, number source me na ho to jawab block.”

### M4 — WhatsApp
**Exit criteria:** Real phone se booking + replay test pass

- [ ] Meta test number + System User token · 5 verified recipients  ·  _Proof: Number ready_
- [ ] GET webhook verification (WA-01) — galat token par 403  ·  _Proof: Verify proof_
- [ ] POST signature verify raw body par (WA-02) — galat signature → 401, DB me kuch nahi ⭐⭐  ·  _Proof: 401 test_
- [ ] Durable inbox — message DB me save, phir 200 ACK, LLM uske baad (WA-03) ⭐⭐  ·  _Proof: Order proof_
- [ ] Idempotency `wa_message_id` par (WA-04) — same payload 5 baar → 1 action ⭐⭐  ·  _Proof: Replay test_
- [ ] Jobs table worker — stuck job sweep startup/next webhook par (Neon poll nahi)  ·  _Proof: Worker proof_
- [ ] Text + interactive buttons send/receive (WA-06)  ·  _Proof: Phone screenshot_
- [ ] Per-customer ordering — advisory lock, 3 tez messages state na bigadein (WA-05)  ·  _Proof: Test_
- [ ] 24h window guard (WA-09) — window band ho to free-form send code level par block ⭐  ·  _Proof: Block test_
- [ ] Unsupported type (video/sticker/location) par politely text/voice maango (WA-11)  ·  _Proof: Reply sample_
- [ ] Handoff — triggers (insaan maange, RAG fail, complaint, grounding fail…) + queue API view/reply/resolve ⭐⭐  ·  _Proof: Handoff proof_
- [ ] Real phone se poori booking — E2E ⭐⭐  ·  _Proof: Phone video/screenshot_

**Bolo (interview line):** “Webhook pehle DB me save hota hai, phir ACK — server so bhi jaye to message aur booking duplicate nahi hoti.”

### M5 — Voice + Proof
**Exit criteria:** Resume-ready — demo video + eval table tayyar

- [ ] Sarvam Saaras STT — voice note (OGG/Opus) samjho, ffmpeg jahan chahiye ⭐⭐  ·  _Proof: Voice test_
- [ ] Sarvam Bulbul TTS — voice jawab ≤300 characters, voice tabhi jab customer ne voice bheji ⭐⭐  ·  _Proof: Voice reply_
- [ ] TTS fail → text bhejo · lambi audio ki limit check, zaroorat par chunk  ·  _Proof: Fallback test_
- [ ] Langfuse traces + usage_log — har turn ka cost aur time ⭐⭐  ·  _Proof: Trace screenshot_
- [ ] Deploy — Render free (health DB-free rakho, 15-min sleep samjho) ⭐  ·  _Proof: Live link_
- [ ] Eval 50 cases — pass % table ⭐⭐  ·  _Proof: Eval table_
- [ ] p95 latency + cost/conversation measure karo ⭐⭐  ·  _Proof: Numbers_
- [ ] README — architecture diagram, cost table, known limitations, .env.example, koi secret nahi  ·  _Proof: README_
- [ ] 2-minute demo video — real chat, voice reply, booking DB me save ⭐⭐  ·  _Proof: Video_
- [ ] Fresh clone par `docker compose up` test  ·  _Proof: Output_

**Bolo (interview line):** “Ye free-tier demo hai, production-ready design ke saath — numbers measured hain, banaye hue nahi.”

## Phase 3 — Alag banata hai (P1 · Winner banata hai)
_Dashboard, onboarding, apna MCP server — interview me yahi chamkega._

### M6 — Differentiators
**Exit criteria:** Bahari MCP client se booking ho jati hai

- [ ] Admin Dashboard (ui.md v2.5, S-1…S-11) — Login, Aaj ka Din, Bookings, Approvals, Leads, Handoff, Report, Documents, Evals, Services, Settings ⭐  ·  _Proof: Dashboard screenshots_
- [ ] Animation + Sound lagao (ui.md §5.1) — sirf Admin Dashboard: 8 sounds important events par, transitions 200–350ms, S-11 me Sound/Volume/Motion controls, sound akela signal kabhi nahi ⭐  ·  _Proof: Sound + animation video_
- [ ] Owner approval — LangGraph interrupt, approve/reject, 24h expiry, discount limit ₹500 ⭐⭐  ·  _Proof: Approval test_
- [ ] Handoff queue UI + Report page + AI Cost card  ·  _Proof: Screenshots_
- [ ] Documents UI — kind choose (Price list/Policy/FAQ/Menu), Processing/Ready saaf bhasha me  ·  _Proof: Screenshots_
- [ ] Onboarding S-0 — type choose (Salon/Kirana/Clinic/Coaching) → price PDF → draft → Confirm → WhatsApp test message (ON-01…06) ⭐⭐  ·  _Proof: Onboarding video_
- [ ] Price draft pipeline — PDF injection defensive check, draft price agent kabhi nahi bolega, Confirm par purana superseded, khali draft par 409 ⭐⭐  ·  _Proof: Tests_
- [ ] Offer price S-10 — offer hamesha asal daam se kam, offer band par asal daam wapas  ·  _Proof: Test_
- [ ] Type-aware labels — Bookings/Orders/Appointments/Admissions (TRD §10.1 ekmatra sach)  ·  _Proof: Screenshots_
- [ ] Apna MCP server — check_slots, book_appointment, get_customer, daily_report · token auth · write me idempotency key ⭐⭐  ·  _Proof: MCP proof_
- [ ] Bahari MCP client se slot check + booking — bina token request reject ⭐⭐  ·  _Proof: Client screenshot_
- [ ] n8n — reminder, subah owner report, naya lead alert (template rules ke saath) ⭐  ·  _Proof: Workflow screenshot_
- [ ] Sheets sync (one-way Postgres → Sheet) + Calendar event create/update  ·  _Proof: Sync proof_
- [ ] Guardrails hardening — security_events dikho, injection → approval cases, long-term memory preferences, delivery status, opt-out (STOP), template dry-run, TTS cache ⭐⭐  ·  _Proof: Tests_
- [ ] Hybrid search / rerank — pehle baseline eval, phir sudhaar measure karo ⭐  ·  _Proof: Eval compare_

**Bolo (interview line):** “Naya business matlab naya data — type template, price table, documents. Retraining kabhi nahi, ek codebase har business ke liye.”

## Phase 4 — Extensions (P2 · Optional)
_Phase 1–2 ke exit pass kiye bina ye shuru nahi hoga. Jo bane, sirf wahi resume me._

### M7 — Extensions
**Exit criteria:** Optional — time bache tabhi

- [ ] HubSpot MCP — lead → contact/deal/ticket, stage update (sirf jab client ke paas CRM ho; demo free account, jhootha client claim nahi) ⭐  ·  _Proof: HubSpot proof_
- [ ] Web research (Tavily free) — sirf RAG fail par, source ke saath; web se price/policy fact nahi banegi  ·  _Proof: Research test_
- [ ] Invoice photo → GST fields → Sheet, human review ke saath  ·  _Proof: Invoice test_
- [ ] Cache + queue scale-up — Redis tabhi jab asal zaroorat dikhe  ·  _Proof: Measure proof_
- [ ] Sales agent polish — lead score (rule-based) + order flow pakka karo  ·  _Proof: Test_

**Bolo (interview line):** “HubSpot core me force-fit nahi hai — chhoti dukaan SQL se chalti hai, CRM ho to connector jud jata hai.”

## Final Gate — Resume-Ready (PRD §19)

- [ ] GitHub repo — README, architecture diagram, cost table, .env.example, koi secret nahi
- [ ] `docker compose up` se local chalta hai
- [ ] 2-min video — real chat, voice reply, booking DB me save
- [ ] Eval table — sawal, expected, actual, handoff, pass/fail
- [ ] Measured p95 latency + cost/conversation
- [ ] Concurrency + replay test pass
- [ ] “Known limitations” section likha hai

**Agla step:** M0 ka pehla tick — Python check screenshot. Uske baad Din 1 hum saath me karenge, step by step.
