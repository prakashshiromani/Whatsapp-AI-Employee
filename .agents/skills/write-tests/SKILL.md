---
name: write-tests
description: Test ya eval case likhna ho to ye skill use karo — security tests, zero-work tests, concurrency/replay tests aur 50-case eval set; bina test ke koi feature done nahi hota.
---

# Write Tests — Proof ke bina "done" nahi

## Kab use karo
Naya feature bane, security code badle, bug fix ho,
ya eval case jodna ho tab.

## Pehle ye padho (INDEX se route karke)
TRD §11 (testing + evals) · PRD §13 (50 cases, gate) ·
PRD §14.1 · checklist tick me likha Proof

## Test ki 4 parat (kaam ke hisaab se chuno)
1. **Unit test** — ek function ka sahi/galat input.
   Example: slot logic, price calculation, PII mask.
2. **Security test ⭐⭐** — har security code ke saath lazmi:
   HMAC valid/tampered/missing · grounding block/allow ·
   24h window guard · daily cap · JWT galat/expired.
   M0 ke 11 security tests isi parat ke hain.
3. **Race/replay test ⭐⭐** — jahan do request takra sakti hain:
   20 parallel booking → sirf 1 success ·
   wahi webhook dobara → ek hi entry.
4. **Eval case** — agent ke jawab ki quality:
   `evals/cases.yaml` me case jodo (input, expected behaviour,
   pass/fail ka saaf niyam). 50 cases me 10 holdout rahenge —
   holdout par tuning mat karo.

## Zero-Work Guard ⭐⭐ (bhoolna mat)
Har agent run ke end par summary banege:
`tools_ran` · `writes_attempted` · `changes_made`.
**Success lekin zero work = fail.** Iske 3 test M0 me lazmi hain:
kaam hona chahiye tha aur nahi hua → test fail hona chahiye.

## Test likhne ka tareeka
1. Pehle test likho jo **fail** ho (bug/feature ki kami dikhaye).
2. Phir code likho jo test ko **pass** kare.
3. Poora test suite chalao — sirf naya test nahi,
   purana kuch toota to nahi, ye bhi proof hai.
4. Output dikhao. "Test pass ho gaya" bolna proof nahi hai,
   output dikhana proof hai.

## Mana hai
- Test ko pass karne ke liye test kamzor karna
- Jo code test nahi hua use "Working" bolna
- Eval gate fail hone par bhi feature ko done bolna
  (critical failure = block, PRD §13.3)

## Done kab mana jayega
- Naya test pehle fail, phir pass — dono output dikhe
- Poora suite pass hua
- Security/race wala kaam ho to us parat ka test maujood hai
- `STATE.md` me proof ke saath tick hua
