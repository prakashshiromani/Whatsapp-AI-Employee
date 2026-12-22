# WhatsApp AI Employee OS — Phase Checklist

> **Sare phases ek jagah** · PRD v2.4 §5 + TRD v3.3 §14 (M0–M7) se bana · Kul **94 tick** · ⭐⭐ = interview me sabse zyada poochha jata hai
> **20 Dec 2026 status:** M5 **9/10** — answer-level eval **50/50 (100%)**, holdout 10/10, p95 4.88s, cost ₹0; pytest 64 passed; demo live (Render + Neon + Pinecone, commit `35964a5`), phone tests pass. Sirf demo video baki hai — M6 ke baad (user faisla). M6 steps me bandha hai: `m6-plan-v1.md` (Step 0 safai → Step 1 customer experience → Step 2 dashboard → Step 3 approval → Step 4 documents/onboarding → Step 5 MCP → Step 6 n8n/Sheets → Step 7 hardening).
> **19 Dec 2026 note:** Deploy item update — cloud vectors **Pinecone**, host **Render Free** final. Completed ticks aur proof bilkul nahi badle.
> Tick karne ka niyam: kaam + **Proof** (screenshot/test output) dono hon, tabhi `[x]` karo.
> **Status 18 Dec 2026 (Block A verified):** Antigravity ke 5 proof files (`proof/block-a/`) verify hue — naye credential `wa_user` se psql login success (volume recreate, backup `pre-credential-change.sql`), migration `initial_schema` + Glow Studio seed (business_id 1), `/health` 200 `{"status":"ok","version":"1.1"}` + `/docs` 200, pytest 11 security + 3 zero-work pass, concurrency 20→1 (1 success / 19 slot_taken). **M0 + M1 exit criteria PASS.** Tick lage: M0 8/12, M1 9/11. Bache chhote tick — GitHub repo link, folder screenshot, pip freeze lockfile, security samajh (10-minute check), Admin JWT login + Admin APIs output — Block B ke saath band honge. Findings: Qdrant abhi start nahi tha (test_rag 1 fail), M2 e2e + webhook replay test checkpointer/worker par atke — Block B me pehle ye theek hoga. `.env` me sirf 3 Meta values baki hain (Block C).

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

- [x] Python check screenshot — `python --version`, `python -m pip --version`, `git --version` (Python 3.11+, target 3.12) ⭐  ·  _Proof: Screenshot_
- [x] GitHub repo banao — secret kabhi commit nahi  ·  _Proof: https://github.com/prakashshiromani/Whatsapp-AI-Employee (public, commit 35964a5 verified 2026-12-20; .env kabhi commit nahi hua)_
- [ ] Folder structure TRD §13 jaisa hi — iske bahar file nahi  ·  _Proof: Folder screenshot_
- [x] venv banao + activate karo  ·  _Proof: Terminal screenshot_
- [x] FastAPI + uvicorn install (TRD §3 pins) · `pip freeze` lockfile ⭐⭐  ·  _Proof: requirements.txt — 2026-12-19 `proof/block-b/07-pip-freeze.txt` + `requirements.lock.txt`_
- [x] `main.py` me `/health` route — DB ko touch nahi karega ⭐⭐  ·  _Proof: /health jawab_
- [x] `/docs` khulna check karo  ·  _Proof: /docs screenshot_
- [ ] Security core repo me — HMAC, grounding, 24h window guard, PII mask, rate limit, JWT, slots (TRD §5, khud type karke samjho) ⭐⭐  ·  _Proof: Code + samajh_
- [x] 11 security tests pass (HMAC valid/tampered/missing, grounding block/allow, window guard, PII, daily cap, JWT, slots) ⭐⭐  ·  _Proof: pytest output_
- [x] run_summary + Zero-Work Guard — tools_ran, writes_attempted, changes_made ⭐⭐  ·  _Proof: Summary line_
- [x] 3 zero-work tests pass — success lekin zero work = fail ⭐⭐  ·  _Proof: pytest output_
- [x] `.env.example` (bina secret) + `.gitignore`  ·  _Proof: Files_

**Bolo (interview line):** “Security tests maine pehle din se rakhe — bina test ke security code done nahi hota.”

### M1 — Neev (Database + Booking)
**Exit criteria:** Concurrency test pass — 20 parallel bookings, exactly 1 success

- [x] Docker se PostgreSQL up (docker compose) ⭐⭐  ·  _Proof: compose output_
- [x] Alembic migration — database.md ki tables (businesses, customers, services, staff, appointments…) ⭐⭐  ·  _Proof: Migration file_
- [x] Double-booking rokne wala DB exclusion constraint (tstzrange) ⭐⭐  ·  _Proof: Constraint test_
- [x] Seed data — fake salon (Glow Studio, services + price, staff, working hours)  ·  _Proof: Seed output_
- [x] Booking service: `check_slots` — sirf DB ke slots ⭐⭐  ·  _Proof: Test_
- [x] `book_appointment` — idempotency key + customer confirmation zaroori ⭐⭐  ·  _Proof: Test_
- [x] `reschedule_appointment` + `cancel_appointment` — sirf apni appointment  ·  _Proof: Test_
- [x] Admin JWT login — PyJWT, password hash (pwdlib Argon2) ⭐  ·  _Proof: Login test — 2026-12-19 `test_admin_login_and_services_crud` PASS, `proof/block-b/06-admin-api.txt`_
- [x] Admin APIs — services CRUD (price + offer), appointments list, daily report (JOIN/GROUP BY SQL) ⭐⭐  ·  _Proof: API jawab — 2026-12-19 test_admin_api 2/2 PASS, `proof/block-b/06-admin-api.txt`_
- [x] pytest — slot logic unit tests  ·  _Proof: pytest output_
- [x] Concurrency test — 20 parallel same slot → sirf 1 success ⭐⭐  ·  _Proof: Test output_

**Bolo (interview line):** “Double booking maine code se nahi, database constraint se roki — race condition me bhi safe.”

## Phase 2 — WhatsApp + Dimaag (P0 · Resume core)
_Asli product yahi hai — agent, RAG, WhatsApp, voice, proof._

### M2 — Agent core
**Exit criteria:** WhatsApp bina, text se booking complete hoti hai

- [x] `llm.py` provider abstraction — Gemini Flash-Lite primary, Groq fallback, sirf .env badlo ⭐⭐  ·  _Proof: Code — 2026-12-19 Block B verified (evidence map `proof/block-b/08-m2-m3-evidence-map.txt`; 36 regression tests pass)_
- [x] Ek tool-calling call Hinglish me chala kar dekho ⭐⭐  ·  _Proof: Output — 2026-12-19 Block B verified (evidence map `proof/block-b/08-m2-m3-evidence-map.txt`; 36 regression tests pass)_
- [x] `/chat/stream` endpoint ⭐  ·  _Proof: Stream jawab — 2026-12-19 Block B verified (evidence map `proof/block-b/08-m2-m3-evidence-map.txt`; 36 regression tests pass)_
- [x] LangGraph supervisor + state (business_id, customer_id, intent, pending_action, turn_cost…) ⭐⭐  ·  _Proof: Graph code — 2026-12-19 Block B verified (evidence map `proof/block-b/08-m2-m3-evidence-map.txt`; 36 regression tests pass)_
- [x] Booking agent + tools — business_id/customer_id server inject karega, LLM kabhi nahi ⭐⭐  ·  _Proof: Booking test — 2026-12-19 Block B verified (evidence map `proof/block-b/08-m2-m3-evidence-map.txt`; 36 regression tests pass)_
- [x] Support agent (FAQ/price) + 1 clarifying sawal jab intent unclear ho  ·  _Proof: Test — 2026-12-19 Block B verified (evidence map `proof/block-b/08-m2-m3-evidence-map.txt`; 36 regression tests pass)_
- [x] confirm_node — booking se pehle customer ko details dikha kar confirm ⭐  ·  _Proof: Test — 2026-12-19 Block B verified (evidence map `proof/block-b/08-m2-m3-evidence-map.txt`; 36 regression tests pass)_
- [x] LangGraph Postgres checkpointer — state memory me nahi, DB me ⭐⭐  ·  _Proof: Checkpoint proof — 2026-12-19 Block B verified (evidence map `proof/block-b/08-m2-m3-evidence-map.txt`; 36 regression tests pass)_
- [x] tool_calls audit log — run_id, step number, error_class, duration, read-back verify ⭐⭐  ·  _Proof: Log rows — 2026-12-19 Block B verified (evidence map `proof/block-b/08-m2-m3-evidence-map.txt`; 36 regression tests pass)_
- [x] Short-term memory — last 10–12 turns + pending action  ·  _Proof: Test — 2026-12-19 Block B verified (evidence map `proof/block-b/08-m2-m3-evidence-map.txt`; 36 regression tests pass)_
- [x] Max 4 tool loops + structured errors (tool fail = saaf error, crash nahi)  ·  _Proof: Test — 2026-12-19 Block B verified (evidence map `proof/block-b/08-m2-m3-evidence-map.txt`; 36 regression tests pass)_

**Bolo (interview line):** “LLM sirf sochta hai — identity, price aur booking ka sach hamesha server aur database se aata hai.”

### M3 — RAG + Evals
**Exit criteria:** Unknown price par handoff — galat price kabhi nahi

- [x] Qdrant Docker up · collection naam `kb__{model}__768` ⭐⭐  ·  _Proof: Collection proof — 2026-12-19 Block B verified (ingestion `proof/block-b/01-03`, test_rag 5/5, eval 50/50 zero critical)_
- [x] Document upload API — PDF/TXT/MD, type + size validation  ·  _Proof: Upload test — 2026-12-19 Block B verified (ingestion `proof/block-b/01-03`, test_rag 5/5, eval 50/50 zero critical)_
- [x] Chunking — 400–600 tokens, 50–80 overlap, price rows na tootein ⭐⭐  ·  _Proof: Chunks sample — 2026-12-19 Block B verified (ingestion `proof/block-b/01-03`, test_rag 5/5, eval 50/50 zero critical)_
- [x] Gemini embeddings 768-dim · payload: business_id, doc_id, chunk_id, source, page, version ⭐⭐  ·  _Proof: Vector proof — 2026-12-19 Block B verified (ingestion `proof/block-b/01-03`, test_rag 5/5, eval 50/50 zero critical)_
- [x] `search_kb` tool — har query me business_id filter + score threshold ⭐⭐  ·  _Proof: Search test — 2026-12-19 Block B verified (ingestion `proof/block-b/01-03`, test_rag 5/5, eval 50/50 zero critical)_
- [x] Grounding check — jawab ke numbers tool/chunk me hon, warna block + handoff ⭐⭐  ·  _Proof: Block test — 2026-12-19 Block B verified (ingestion `proof/block-b/01-03`, test_rag 5/5, eval 50/50 zero critical)_
- [x] Price truth = services table, PDF nahi — purani price list se galat rate test karke roko ⭐⭐  ·  _Proof: Test — 2026-12-19 Block B verified (ingestion `proof/block-b/01-03`, test_rag 5/5, eval 50/50 zero critical)_
- [x] Jawab ke saath source line  ·  _Proof: Jawab sample — 2026-12-19 Block B verified; **user ka 2026-12-19 faisla: source line customer ko NAHI dikhegi** (file naam customer ke liye ajeeb hai) — source server-side audit/logs me rahega, customer ko sirf saaf jawab. Badlav proof `proof/block-c/17-source-line-removed.txt`_
- [x] Document update/delete par purane vectors delete · `reindex` script  ·  _Proof: Reindex output — 2026-12-19 Block B verified (ingestion `proof/block-b/01-03`, test_rag 5/5, eval 50/50 zero critical)_
- [x] Eval set — 20 cases (sawal, expected, handoff, pass/fail) ⭐⭐  ·  _Proof: Eval table — 2026-12-19 Block B verified (ingestion `proof/block-b/01-03`, test_rag 5/5, eval 50/50 zero critical)_
- [x] Unknown price test — agent rate nahi banayega, handoff karega ⭐⭐  ·  _Proof: Handoff proof — 2026-12-19 Block B verified (ingestion `proof/block-b/01-03`, test_rag 5/5, eval 50/50 zero critical)_

**Bolo (interview line):** “Threshold akela hallucination nahi rokta — isliye grounding check bhi hai, number source me na ho to jawab block.”

### M4 — WhatsApp
**Exit criteria:** Real phone se booking + replay test pass

- [x] Meta test number + System User token · 5 verified recipients  ·  _Proof: Number ready_ · _Ticked 19 Dec: number +1-555-652-8901 delivering, System User token verified, 1 recipient verified (capacity 5)_
- [x] GET webhook verification (WA-01) — galat token par 403  ·  _Proof: Verify proof_ · _Ticked 19 Dec: Meta Verify PASS 18 Dec, webhook live since (proof/block-c/01)_
- [x] POST signature verify raw body par (WA-02) — galat signature → 401, DB me kuch nahi ⭐⭐  ·  _Proof: 401 test_ · _Ticked 19 Dec: unsigned/wrong-signature POST → 401 (Muse tests 18 Dec, proof/block-c/02)_
- [x] Durable inbox — message DB me save, phir 200 ACK, LLM uske baad (WA-03) ⭐⭐  ·  _Proof: Order proof_ · _Ticked 19 Dec: server logs inbox saved → 200 ACK → job (msg 139/160/161)_
- [x] Idempotency `wa_message_id` par (WA-04) — same payload 5 baar → 1 action ⭐⭐  ·  _Proof: Replay test_ · _Ticked 19 Dec: replay 5x → DB messages count 1 (ACK-fix tests) + scenario 09 duplicate→single booking (proof/block-c/11)_
- [x] Jobs table worker — stuck job sweep startup/next webhook par (Neon poll nahi)  ·  _Proof: Worker proof_ · _Ticked 19 Dec: job trails with lock/step logs (jobs 45–69), paused-conversation skip proven (proof/block-c/09)_
- [x] Text + interactive buttons send/receive (WA-06)  ·  _Proof: Phone screenshot_ · _Ticked 19 Dec: real WhatsApp text + confirm buttons (proof/block-c/09 transcript, phone screenshots)_
- [x] Per-customer ordering — advisory lock, 3 tez messages state na bigadein (WA-05)  ·  _Proof: Test_ · _Ticked 19 Dec: test_per_customer_ordering_interactive_and_window_guard PASS (pytest run 19 Dec 18:05 IST)_
- [x] 24h window guard (WA-09) — window band ho to free-form send code level par block ⭐  ·  _Proof: Block test_ · _Ticked 19 Dec: same test PASS — window guard code-level block proven_
- [x] Unsupported type (video/sticker/location) par politely text/voice maango (WA-11)  ·  _Proof: Reply sample — 2026-12-19 19:07 IST real WhatsApp sticker test PASS ("Main abhi text aur voice note samajh sakta hoon..."), screenshot `Screenshot_20261219-190943_WhatsApp_Business_0_2fcm.png`; M4 12/12 complete_
- [x] Handoff — triggers (insaan maange, RAG fail, complaint, grounding fail…) + queue API view/reply/resolve ⭐⭐  ·  _Proof: Handoff proof_ · _Ticked 19 Dec: triggers proven live (handoffs 17/26/31) + test_admin_handoff_queue_reply_and_resolve PASS_
- [x] Real phone se poori booking — E2E ⭐⭐  ·  _Proof: Phone video/screenshot_ · _Ticked 19 Dec: Appointment ID 323, 21 Dec 2026 10:00 IST Haircut ₹500, real WhatsApp_

**Bolo (interview line):** “Webhook pehle DB me save hota hai, phir ACK — server so bhi jaye to message aur booking duplicate nahi hoti.”

### M5 — Voice + Proof
**Exit criteria:** Resume-ready — demo video + eval table tayyar

- [x] Sarvam Saaras STT — voice note (OGG/Opus) samjho, ffmpeg jahan chahiye ⭐⭐  ·  _Proof: Voice test — 2026-12-19 real Sarvam proof (STT 751ms, translit mode), `proof/m5/01-voice-stt.txt`; 37 tests pass_
- [x] Sarvam Bulbul TTS — voice jawab ≤300 characters, voice tabhi jab customer ne voice bheji ⭐⭐  ·  _Proof: Voice reply — 2026-12-19 real TTS 1027ms, female speaker `aparna_hi_customer`; bot voice note real WhatsApp par dikha (screenshot 19:09 IST); `proof/m5/02-voice-tts.txt`_
- [x] TTS fail → text bhejo · lambi audio ki limit check, zaroorat par chunk  ·  _Proof: Fallback test — `proof/m5/03-voice-fallback.txt` + test_voice fallback tests pass_
- [x] Langfuse traces + usage_log — har turn ka cost aur time ⭐⭐  ·  _Proof: Trace — `proof/m5/04-langfuse-trace.txt` (stt/tts spans real numbers ke saath); usage_log me audio_seconds + est_cost_inr_
- [x] Deploy — Render Free host (cloud vectors Pinecone; health DB-free rakho, sleep/wake samjho) ⭐  ·  _Proof: Live link https://whatsapp-ai-employee-os.onrender.com — 2026-12-20 00:50 IST cloud booking proof: WhatsApp confirm buttons → "Booking confirm ho gayi! kal, 21 Dec ko shaam 4 baje Haircut (₹500) — Appointment ID: 1" (Neon DB row), duplicate booking sahi roki gayi. Cloud fixes: asyncpg ssl=require, checkpointer sslmode + setup timeout, price prefetch, deterministic open-day offer. 20 Dec 2026: naya code live (commit 35964a5, Neon migration a1b2c3d4e5f6) aur phone tests pass — Sunday closed-day par kal ke slots, Facial ₹800, RAG jawab bina source line ke, IPL par scope reply._
- [x] Eval 50 cases — pass % table ⭐⭐  ·  _Proof: Eval table — 2026-12-20 answer-level eval 50/50 pass (100%), holdout 10/10, saari categories 100% (price 6/6, faq 5/5, unknown_price 8/8, booking 12/12, unclear 5/5, handoff 3/3, voice_hinglish 5/5, injection 6/6); `proof/m5/06-eval-table.txt`, raw JSON `evals/results/answer_eval_20261220_094016.json`. Runner `evals/run_answer.py` real bot chalata hai aur DB state verify karta hai (booking/handoff rows). Failures se fixes: unknown-price handoff guard, slot-full alternative pending, server-side cancel/reschedule, price-change guard, menu guard, handoff-reason migration a1b2c3d4e5f6_
- [x] p95 latency + cost/conversation measure karo ⭐⭐  ·  _Proof: Numbers — 2026-12-20 eval run: turn latency p95 4879ms (57 turns), avg 556 input + 18 output tokens per conversation, actual cost Rs 0 per conversation (Gemini/Groq free tier, UsageLog est_cost_inr); `proof/m5/06-eval-table.txt`_
- [x] README — architecture diagram, cost table, known limitations, .env.example, koi secret nahi  ·  _Proof: README — 2026-12-19 PC par bana (Mermaid diagram, measured cost table, limitations sach-sach; `.env.example` 36/36 vars verified), `proof/m5/07-readme.txt`_
- [ ] 2-minute demo video — real chat, voice reply, booking DB me save ⭐⭐ (M6 ke baad — user faisla 2026-12-20)  ·  _Proof: Video_
- [x] Fresh clone par `docker compose up` test  ·  _Proof: Output — 2026-12-19 19:33 IST naye folder `whatsapp-fresh-test` se server + fresh DB (alembic + seed) chalaya; WhatsApp "hello" ka sahi jawab aaya. Seekha: container_name fixed hone se dusri copy ek saath nahi chal sakti (pehle purane container hatane pade)_

**Bolo (interview line):** “Ye free-tier demo hai, production-ready design ke saath — numbers measured hain, banaye hue nahi.”

## Phase 3 — Alag banata hai (P1 · Winner banata hai)
_Dashboard, onboarding, apna MCP server — interview me yahi chamkega._

### M6 — Differentiators
**Exit criteria:** Bahari MCP client se booking ho jati hai

**Steps (22 Dec 2026, `m6-plan-v2.md`):** Step 0 safai (Neon rotation, screenshots, `.env` restore, folder screenshot, 10-minute check, **root clutter safai** — package.json/package-lock/neon.ts pehle check, STATE/TESTING/DEBUGGING/phase-checklist docs me, proof: tests pass + deploy na toote) → Step 1 customer WhatsApp experience (tappable slots, preview parity — neeche wali aakhri line) → Step 2 Admin Dashboard S-1…S-11 + animation/sound → Step 3 owner approval + handoff queue UI/report/AI cost → Step 4 documents UI + price draft + onboarding + offer price + type-aware labels → Step 5 apna MCP server + bahari client → Step 6 n8n + Sheets/Calendar → Step 7 guardrails hardening + hybrid search/rerank. Har step ka proof preview se match karta asli screenshot/test hoga.

- [ ] Admin Dashboard (ui.md v2.7, S-1…S-11) — Login, Aaj ka Din, Bookings, Approvals, Leads, Handoff, Report, Documents, Evals, Services, Settings ⭐  ·  _Proof: Dashboard screenshots_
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
- [ ] Customer WhatsApp UI preview jaisa banao (user ka 2026-12-19 ka faisla) — slots tappable list/buttons me, lamba text block nahi; bot ke jawab preview (`whatsapp-ai-employee-os-ui-preview`) ke customer-flow jaise dikhne chahiye  ·  _Proof: Phone screenshot, preview se match_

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

- [x] GitHub repo — README, architecture diagram, cost table, .env.example, koi secret nahi  ·  _Proof: 2026-12-20 commit 35964a5 pushed; GitHub page par verified — README me 64 tests, eval 50/50, p95 numbers, live link; .env.example placeholders only_
- [x] `docker compose up` se local chalta hai  ·  _Proof: 2026-12-19 fresh-clone test (server + fresh DB chalaya) + roz ka local dev isi se chalta hai_
- [ ] 2-min video — real chat, voice reply, booking DB me save (M6 ke baad — user faisla 2026-12-20)
- [x] Eval table — sawal, expected, actual, handoff, pass/fail  ·  _Proof: 2026-12-20 answer-level eval 50/50, `proof/m5/06-eval-table.txt` + sawalon ki list `eval-50-questions-interview-guide.md`_
- [x] Measured p95 latency + cost/conversation  ·  _Proof: p95 4879ms, avg 556/18 tokens, Rs 0 free tier — `proof/m5/06-eval-table.txt`_
- [x] Concurrency + replay test pass  ·  _Proof: 2026-12-20 full pytest suite 64 passed (23.91s), booking concurrency + webhook replay/idempotency tests included_
- [x] “Known limitations” section likha hai  ·  _Proof: README Known limitations section — free-tier demo, eval local-DB only, Render sleep, checkpointer fallback, M6 dashboard pending (2026-12-20 refresh)_

**Agla step (20 Dec 2026):** M6 Step 0 safai (Neon password rotation, phone-test screenshots file karna, `.env` local form me wapas, folder screenshot, 10-minute samajh check), phir M6 Step 1 — customer WhatsApp experience preview jaisa (tappable slots). Poora plan: `m6-plan-v1.md`.
