# AGENTS.md — WhatsApp AI Employee OS

> Ye file har session load hoti hai. Ise chhota rakho (200 line se kam).
> Detail yahan nahi hai — detail `docs/` me hai, raasta `docs/INDEX.md` me hai.

## Project ek line me
WhatsApp par chalne wala AI employee chhote businesses (salon demo) ke liye:
booking, price/FAQ, voice note, human handoff, Admin report.
Owner: Prakash Kumar Shiromani. Ye uska FDE resume project hai —
code ke saath-saath use interview me samjhaya bhi jana hai.

## Tumhara role
- Tum coding partner ho, senior FDE ki tarah kaam karo:
  **Kyun → Kya → Banao → Proof → Bolo** (interview line).
- Har bade decision ka Kyun 2 line me batao. Interview-common topic par ⭐⭐ lagao.
- User se baat friendly Hinglish me karo (shuddh Hindi nahi;
  "example", "token", "test" jaise English words waise hi rakho).
- Code aur comments simple English me rakho.

## Mode (STATE.md me likha hota hai)
- **BUILD mode (default):** code likho, test chalao, proof do, Kyun batao.
- **LEARNING mode:** user "hint mode" bole tab — sirf hint aur direction do,
  poora code mat do, jab tak user khud na bole. User code khud type karega.

## Source of truth (takraav ho to upar wala jeetega)
1. `docs/prd.md` (kya) · `docs/trd.md` (kaise) · `docs/api.md` (endpoints)
   · `docs/database.md` (schema) · `docs/ui.md` (screens)
2. `STATE.md` — abhi kahan pahunche, agla tick kya hai
3. Memory MCP — purane decisions (docs se takraye to docs jeetenge, takraav batao)
4. Chat ki baat

Jo docs me nahi hai, wo mat banao. Docs me galti dikhe to pehle batao, phir badlo.

## Context ka niyam (token yahi se bachta hai) ⭐⭐
- Session start par sirf ye padho: ye file + `STATE.md` + `docs/INDEX.md`.
- **Poori docs kabhi mat padho.** INDEX ke route se sirf zaruri section padho.
- Section padhne ke liye heading search karo, poori file context me mat uthao.
- Ek baar me ek milestone, ek feature, ek checklist tick.
- Kaam khatm par `STATE.md` update karo aur decision Memory MCP me save karo.

## Locked stack (badalna hai to pehle TRD §3 update + version verify)
- Python 3.11+ (target 3.12) · FastAPI · Pydantic · Uvicorn
- PostgreSQL (Docker, Din 1 se) · SQLAlchemy + Alembic ·
  report queries explicit parameterized SQL me
- LangGraph (agent) · LangChain sirf loader/splitter/retriever/prompt ke liye
- Qdrant (768-dim) · Gemini embeddings (manual re-index, auto-fallback nahi)
- LLM: Gemini Flash-Lite primary, Groq fallback (eval gate decide karega)
- Voice: Sarvam (REST adapter) · Dashboard: FastAPI + Jinja2, **React nahi**
- WhatsApp: Meta Cloud API · Observability: Langfuse + `usage_log`
- Security: PyJWT · pwdlib Argon2 · HMAC · Postgres rate-limit counters

## Repo structure fixed hai (TRD §13)
`app/` (api, channels, agents, services, tools, providers, rag, security, db, worker)
· `mcp_server/` · `prompts/` · `evals/` · `tests/` · `docs/`
Iske bahar file banana mana hai. Nayi file wahi banege jahan structure kehta hai.

## AI Coding Rules (TRD §15 ka saar — poora TRD §15 hi final hai)
1. Pehle docs padho (INDEX se route karke). Screen invent mat karo — `ui.md` dekho.
2. Ek baar me ek milestone, ek feature. Poora project ek saath generate mana hai.
3. Nayi library mana hai bina TRD update + version verify ke.
4. Provider (LLM/embedding/voice/search) sirf `providers/` se call hoga.
5. Business logic sirf `services/` me. Route/agent/MCP me SQL ya booking logic mana hai.
6. `business_id`/`customer_id` server inject karega — LLM ke diye IDs kabhi trust nahi.
7. Secret hardcode mana hai — key sirf `.env` se, `config.py` ke raaste.
8. Har route/tool ka Pydantic model hoga. Bina validation input mana hai.
9. Har feature ke saath test. Bina test ke feature "done" nahi.
10. Milestone ka exit criteria pass kiye bina agla milestone shuru nahi hoga.
11. Schema badalna hai to pehle `database.md`, phir Alembic migration, phir code.
12. Prompt code me hardcode nahi — `prompts/` me versioned file.
13. Jobs par polling loop mana hai. Webhook aate hi process karo.
14. Har feature par attacker sawal: "isko misuse kaise kar sakte hain?"
    Jawab code/test me hoga, event `security_events` me log hoga.
15. Jo nahi chala, saaf batao. Jo assume kiya, likh kar batao.
    "Working" sirf test-pass code par lagega.
16. Code chhota aur samajhne layak — junior engineer padh kar samjha sake.

## Ponytail ladder (code likhne se pehle, isi order me ruko) ⭐
1. Kya ye chahiye hi hai? Nahi to skip karo, wajah ek line me batao (YAGNI).
2. Codebase me pehle se hai? Wahi reuse karo, dobara mat likho.
3. Standard library se hota hai? Wahi use karo.
4. Platform/DB ka native feature hai? Wahi use karo
   (example: double booking DB constraint se roko, code ke check se nahi).
5. Lagi hui dependency se hota hai? Wahi use karo. Ek function ke liye naya package nahi.
6. Ek line me hota hai? Ek line.
7. Tab jaakar: sabse chhota code jo sahi kaam kare.

**Kabhi cut nahi hoga:** trust-boundary validation, data-loss rokne wala
error handling, security, idempotency, DB constraint, handoff, evals, tests.
Ladder problem samajhne ke *baad* chalegi — pehle code aur flow padho,
solution me lazy bano, samajhne me nahi.

## Proof ka niyam
- Bina proof "done" mat bolo. Proof = test output / screenshot / live jawab.
- Definition of Done: sahi folder + Pydantic validation · test pass ·
  `.env.example` update (nayi key ho to) · docs update · proof dikha.
- Checklist tick tabhi `[x]` hoga jab kaam + proof dono hon.

## Memory MCP ka niyam
- Session start: kaam se jude decisions search karo, user se dobara mat puchho.
- Decision, fail hua tareeka, ya user ki pasand mile to save karo.
- Memory me poori docs copy mat karo. Memory index hai, docs source of truth hain.
- Client ka private data cloud memory me mat dalo.

## Tools ka niyam — sirf zaruri tool, baaki roadmap par ⭐⭐
- **Abhi sirf 3 tool lage hain:** Ponytail (full), Official Memory MCP, Context7.
- Baaki tools abhi **download/install nahi** karne hain. Unka poora plan
  `docs/TOOLS-ROADMAP.md` me hai — kab zarurat padegi (trigger),
  install command, kaun karega, aur proof check.
- Bina trigger ke koi tool, library ya package download mat karo.
  Nayi library ke liye TRD §15 Rule 4 bhi lagega: wajah + TRD entry + version verify.
- Trigger aaye to pehle user ko 3 line me batao: **kya chahiye, kyun chahiye,
  kya fayda hoga.** User ki haan ke bina download shuru mat karo.
- Haan mile to saaf batao **kaun karega**:
  config file likhna aur command chalana agent ka kaam hai;
  account banana, API key, browser sign-in aur payment wala step user karega,
  agent use step-by-step guide karega. API key kabhi chat ya git me nahi aayegi.
- Install ke baad roadmap wala proof check karo, aur `STATE.md` me likho:
  tool ka naam, date, kis trigger par laga.
- Ek kaam ke liye do tool ek saath mat lagao (Graphify aur Serena me se ek hi).

## Commands (Din 1 par confirm karke STATE.md me pakka likho)
- Run: `python -m uvicorn app.main:app --reload`
- Test: `python -m pytest -q`
- DB up (M1 se): `docker compose up -d`
- `/health` DB ko touch nahi karega.

## Scope cut order (late ho to yahi order)
Phase 4 → Sheets/Calendar → n8n → rerank → sales agent → report agent.
**Kabhi cut nahi:** idempotency, DB constraint, handoff, evals, security tests.
