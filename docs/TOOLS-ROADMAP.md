# TOOLS ROADMAP — Kab kya download karna hai

> **Niyam:** Sab tools ek saath nahi lagane hain. Jo zaruri hai wahi lagega.
> Baaki yahan likhe hain taaki sahi time par agent tumhe guide kar sake —
> kya download karna hai, kyun, exact command kya hai, kaun karega
> (agent khud karega ya tumhe karna hoga), aur lag gaya iska proof kya hoga.

## Agent ke liye process (har naye tool/library par yahi chalega)
1. **Trigger check karo.** Neeche diya trigger sach me aaya hai kya?
   Nahi aaya to tool ka naam bhi mat lo, kaam aage badhao.
2. **3 line me batao:** kya chahiye · kyun chahiye · kya fayda hoga.
3. **User ki haan lo.** Haan ke bina download/install shuru nahi hoga.
4. **Kaun karega, saaf batao:**
   - Config file likhna, command chalana, file copy karna → **agent karega.**
   - Account banana, API key banana, browser me sign-in, payment → **user karega,**
     agent har step guide karega. API key chat me ya git me kabhi nahi aayegi.
5. **Proof check karo** (har tool ke neeche diya hai). Proof fail ho to
   "lag gaya" mat bolo — kya atka hai, saaf batao.
6. **`STATE.md` me likho:** tool ka naam · date · kis trigger par laga · proof.

---

## ABHI LAGE HAIN (M0 se — sirf ye 3)

### 1. Ponytail — `DietrichGebert/ponytail` · level: full
- **Kyun:** faltu code rokta hai. Code likhne se pehle 7-step ladder
  (AGENTS.md me hai). Security/validation/test kabhi cut nahi karta.
- **Claude Code me lagana (user type karega, agent guide karega):**
  pehle `/plugin marketplace add DietrichGebert/ponytail` bhejo,
  phir alag message me `/plugin install ponytail@ponytail` bhejo.
- **Cursor / Antigravity me:** plugin nahi chahiye — pack ki
  `.agents/rules/ponytail.md` aur Cursor core rule me ladder pehle se hai.
  Agent bas file sahi jagah copy karega.
- **Proof:** ek chhote task par agent ladder ke hisaab se
  "ye code chahiye hi nahi / ye pehle se hai" jaisa faisla dikhaye.
- **Dhyaan:** `ultra` level mat karna — ye learning project hai,
  code interview me samjhaya jayega.

### 2. Official Memory MCP — `@modelcontextprotocol/server-memory`
- **Kyun:** decisions yaad rakhna, taaki har session me dobara na puchhna pade.
  Local file `memory.jsonl` me rehta hai, free hai, koi account nahi.
- **Shart:** Node.js 24 ya usse naya. Pehle `node -v` chalakar check karo.
  Purana ho to agent guide karega, Node update user karega.
- **Lagana (agent karega):** pack ki MCP config use karo —
  Claude Code: `.mcp.json` · Cursor: `.cursor/mcp.json` ·
  Antigravity: MCP settings me wahi server entry.
  `MEMORY_FILE_PATH` ko project ke andar ki pakki jagah par rakho
  (example: `./.memory/memory.jsonl` — folder pehle banana hoga).
- **Proof:** tool list me memory ke tools dikhen; ek test decision save karke
  search se wapas mile. Phir test memory delete kar do.
- **Dhyaan:** memory me poori docs copy nahi karni. Docs source of truth hain.

### 3. Context7 — `upstash/context7`
- **Kyun:** FastAPI / LangGraph / Qdrant ki current documentation deta hai,
  taaki agent purani yaad se galat API na likhe. Galat API = fail = double token.
- **Lagana — do raaste, ek chuno:**
  - **Raasta A (Claude Code, bina key):** user Claude Code me
    `/plugin marketplace add upstash/context7` phir
    `/plugin install context7@context7-marketplace` type karega,
    phir `/mcp` se browser sign-in karega. Sign-in user karega, agent guide karega.
  - **Raasta B (API key wala, har tool me chalta hai):** user context7.com par
    free API key banayega. Agent config me key ki jagah placeholder rakhega;
    asli key user apni machine par `.env`/config me khud dalega.
    **Key chat me mat bhejo, git me mat dalo.**
- **Proof:** agent se FastAPI ke kisi route ka current tareeka puchho —
  jawab Context7 ke docs se aaye, guess se nahi.
- **Dhyaan:** free quota khatm ho sakta hai. Quota atke to agent bataega,
  bina bole paid plan ki taraf nahi jayega.

---

## BAAD ME — TRIGGER AANE PAR HI

### 4. Graphify — `Graphify-Labs/graphify`
- **Trigger:** M2 complete ho jaye **ya** codebase 20+ files ka ho jaye
  **ya** agent baar-baar galat file padhkar token waste kare.
- **Kyun:** code + docs ka map (graph) banata hai; agent file grep karne ki
  jagah graph se jawab leta hai.
- **Lagana:** `uv tool install graphifyy` (agent command dega;
  user ke PC par chalana hai to permission lekar agent guide karega),
  phir agent me `/graphify .` chalao.
- **Proof:** `graphify-out/graph.json` bane aur ek graph sawal
  ("booking service kahan hai, use kaun call karta hai?") ka sahi jawab mile.
- **Dhyaan:** Graphify **ya** Serena — dono ek saath nahi.

### 5. Serena — `oraios/serena` (Graphify ka alternative)
- **Trigger:** Graphify se kaam na bane, **ya** bade refactor / rename /
  cross-file change baar-baar karne padein.
- **Kyun:** poori file ki jagah sirf zaruri function (symbol) lata hai.
- **Lagana:** `uv tool install -p 3.13 serena-agent`, phir `serena init`,
  phir `serena setup claude-code` (Cursor ke liye MCP config me
  `serena start-mcp-server` entry — agent config likhega).
- **Proof:** `find_symbol` se ek function ki sahi jagah mile
  aur uske references sahi aayein.
- **Dhyaan:** Serena lagao to Graphify band rakho. Ek kaam, ek tool.

### 6. Superpowers — `obra/superpowers`
- **Trigger:** bada milestone shuru ho (M2, M4 ya M6) jahan
  plan → test → proof ka sakht discipline chahiye.
- **Kyun:** brainstorming, plan, TDD aur verification ke skills deta hai.
  Galat code dobara likhne se bachata hai, lekin token zyada kharch karta hai.
- **Lagana (user type karega):** Claude Code me
  `/plugin install superpowers@claude-plugins-official`.
- **Proof:** naye feature par pehle design/plan bane, code baad me;
  test pehle fail, phir pass dikhe.
- **Dhyaan:** chhote kaam par off rakho. Har tick par Superpowers chalana
  token waste hai — chun ke use karo.

### 7. Graphiti — `getzep/graphiti`
- **Trigger:** pehla real client mile **aur** time ke saath badalte facts
  track karne padein (price kab badla, policy kab badli, purana sach kya tha).
- **Kyun:** temporal knowledge graph — fact ke saath uska time bhi yaad rakhta hai.
- **Lagana:** heavy hai — Docker + FalkorDB + LLM API key lagega.
  Agent pehle poora setup aur cost samjhayega, user ki haan ke baad hi aage badhega.
  Graphiti ka MCP server public internet par kabhi expose mat karna
  (usme apna auth nahi hota).
- **Proof:** ek fact save karo, phir badal kar naya save karo —
  search me naya sach aaye aur purana time ke saath dikhe.

### 8. Mem0 — `mem0ai/mem0`
- **Trigger:** multiple clients ka kaam ho aur vector-search wali memory
  chahiye, Graphiti se halka solution chahiye.
- **Kyun:** meaning se search hone wali memory; session start par
  purane decisions dhoondh kar lata hai.
- **Lagana:** self-hosted (Qdrant + Ollama) ya cloud — agent dono ka
  cost/privacy farq samjhayega. **Client ka data cloud me dalne se pehle
  client ki permission lazmi hai.**
- **Proof:** ek decision save karke dusre shabdon me search karo —
  wahi decision wapas mile.

### 9. Caveman — `JuliusBrussee/caveman`
- **Trigger:** sirf aisi session jahan seekhna nahi hai, sirf output chahiye
  (example: bulk file saaf karna, lambi list chhoti karni).
- **Kyun:** agent ke jawab chhote karta hai, output token bachata hai.
- **Dhyaan:** learning sessions me **kabhi nahi** — wahan explanation chahiye.
  Default hamesha OFF rahega. Lagana ho to agent pehle wajah puchega.

---

## Kabhi nahi / mana hai
- Poora repo ek file me pack karke agent ko bhej dene wale tareeke —
  ye token badhate hain, ghatate nahi. INDEX + section wala tareeka hi chalega.
- Internet se random rules copy-paste karna. Rules is project ke
  TRD se aayenge, kisi aur ke repo se nahi.
- Bina wajah, bina haan, koi bhi download. Har download ke peeche
  trigger + wajah + proof hoga.
