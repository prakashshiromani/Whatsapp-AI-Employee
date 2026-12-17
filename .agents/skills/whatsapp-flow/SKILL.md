---
name: whatsapp-flow
description: WhatsApp ka koi flow banana ya badalna ho to ye skill use karo — booking, price/FAQ, voice note, handoff, reminder; durable inbox, AI disclosure, Confirm se pehle koi DB write nahi.
---

# WhatsApp Flow — Customer ko kya dikhega, peeche kya hoga

## Kab use karo
Booking flow, price/voice jawab, handoff, reminder, order —
koi bhi WhatsApp customer flow bane ya badle tab.

## Steps
1. **Copy pehle padho.** `ui.md` §2.1–§2.3 me tone aur ready message copy hai.
   Screen/message invent mat karo — copy wahi se lo, `{...}` wali jagah
   data se bharo. Flow ka PRD hissa INDEX se route karke padho
   (booking §6.1, price §6.2, voice §6.3, handoff §6.4).
2. **Flow kagaz par likho.** Customer kya bhejege → agent kaun sa tool
   call karega → DB me kya likhega → customer ko kya jawab jayega →
   galti par kya hoga (handoff kab hoga).
3. **Code likho** — neeche wale niyam todna mana hai.

## Flow ke pakke niyam ⭐⭐
- **AI disclosure har flow me:** customer ko pata ho ki AI jawab de raha hai.
- **Confirm se pehle koi DB write nahi.** Booking tabhi banege jab
  customer Confirm dabaye. "Booking ho gayi" wala message
  DB commit ke **baad** jayega, pehle nahi.
- **Durable inbox:** webhook aate hi pehle message DB me save,
  phir turant 200 ACK. Processing baad me `jobs` se hogi.
  Jobs par polling loop mana hai.
- **Duplicate webhook:** wahi `wa_message_id` dobara aaye to
  dusri booking nahi banege (idempotency).
- **IDs server se:** `business_id`/`customer_id` server inject karega.
  LLM ke diye IDs kabhi trust nahi honge.
- **Price sirf DB se:** price `services` table se aayegi, RAG/PDF se nahi.
  Jawab ke numbers tool output me hone chahiye (grounding check) —
  fail ho to handoff, guess wala jawab nahi.
- **24-hour window guard:** window ke bahar bina approved template
  message nahi jayega.
- **Risky kaam par approval:** discount limit se upar, refund, ya
  personal data wali baat — Admin approval ya handoff, seedha action nahi.
- **run_summary lazmi:** har run ke end par `tools_ran`,
  `writes_attempted`, `changes_made` log hoga.
  Success lekin zero work = fail (Zero-Work Guard).

## Test (proof yahi hai)
- Test Chat (`POST /chat/stream`) par poora flow chalao — WhatsApp ke bina.
- Replay test: wahi webhook dobara bhejo — ek hi booking bane.
- Galat price wala case: item list me nahi hai → handoff ho, jhootha price nahi.
- Output/screenshot proof ke roop me dikhao.

## Done kab mana jayega
- Flow ui.md ki copy se match karta hai, disclosure maujood hai
- Confirm → commit → message ka order test me dikha
- Replay aur handoff wale case pass hue
- `STATE.md` update, decision Memory MCP me save
