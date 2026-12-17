---
name: build-milestone
description: WhatsApp AI Employee OS ka ek checklist tick ya milestone feature banana ho to ye skill use karo — STATE se agla tick uthana, INDEX se sahi section padhna, Ponytail ladder, code, test, proof, STATE update.
---

# Build Milestone — Ek tick, poora proof ke saath

## Kab use karo
Jab user bole "agla tick karo", "M1 ka booking service banao",
ya koi bhi naya feature/milestone ka kaam aaye.

## Steps (isi order me)
1. **STATE padho.** `STATE.md` se agla tick aur mode (BUILD/LEARNING) dekho.
   Mode LEARNING ho to sirf hint do, poora code mat do.
2. **Route karo.** `docs/INDEX.md` ke route table se is kaam ke section chuno.
   Sirf wahi section padho — poori file kabhi nahi.
3. **Memory search karo.** Is kaam se juda purana decision Memory MCP me
   dhundho. Mile to use follow karo, user se dobara mat puchho.
4. **5 line ka plan dikhao.** Kya banege, kaun si file me, kaun sa test
   proof dega. Plan ke bina code shuru mat karo.
5. **Ponytail ladder chalao.** Code likhne se pehle AGENTS.md wali
   7-step ladder: chahiye hi hai? pehle se hai? stdlib? DB/native feature?
   lagi dependency? ek line? tab sabse chhota code.
   Security, validation, idempotency, tests kabhi cut nahi honge.
6. **Library check.** FastAPI/LangGraph/Qdrant/Pydantic ka API use ho raha hai
   to pehle Context7 se current documentation check karo. Guess mat karo.
7. **Code likho.** TRD §13 ke fixed folder me hi. Business logic sirf
   `services/` me, provider call sirf `providers/` se, har input par
   Pydantic validation, IDs server inject karega.
8. **Attacker sawal.** "Isko misuse kaise kar sakte hain?" — jawab
   code ya test me hona chahiye, event `security_events` me log ho.
9. **Test chalao, proof dikhao.** Test output hi proof hai.
   Test fail ho to saaf batao kya fail hua — "done" mat bolo.
10. **Band karo.** Checklist tick `[x]` karo (proof ke saath),
    `STATE.md` update karo (agla tick, session log),
    naya decision Memory MCP me save karo.

## Done kab mana jayega
- Code sahi folder me hai, Pydantic validation ke saath
- Test pass hua, output dikha
- `.env.example` update hua (nayi key aayi ho to)
- Docs me jo badla, wo update hua
- User ko 2 line me Kyun samjhaya gaya (interview ke liye)

## Mana hai
- Poora milestone ek saath generate karna
- Bina test ke feature ko done bolna
- Milestone ka exit criteria pass kiye bina agla milestone shuru karna
- Docs me jo nahi hai, wo invent karna
