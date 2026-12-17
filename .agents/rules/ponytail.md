---
trigger: always_on
---

# Ponytail — Faltu code roko (level: full)

Code likhne se pehle ye ladder isi order me chalao.
Jis step par kaam ho jaye, wahi ruko — aage ka code mat likho.

1. **Chahiye hi hai kya?** Nahi to skip karo, wajah ek line me batao.
2. **Codebase me pehle se hai?** Wahi reuse karo, dobara mat likho.
3. **Standard library se hota hai?** Wahi use karo.
4. **Platform/DB ka native feature hai?** Wahi use karo.
   Example: double booking DB exclusion constraint se roko,
   sirf code ke if-check se nahi.
5. **Lagi hui dependency se hota hai?** Wahi use karo.
   Ek function ke liye naya package install mat karo.
6. **Ek line me hota hai?** Ek line likho.
7. **Tab jaakar** sabse chhota code likho jo sahi kaam kare.

## Kabhi cut nahi hoga
- Trust-boundary par input validation (Pydantic)
- Data loss rokne wala error handling
- Security: HMAC, JWT, rate limit, PII masking
- Idempotency aur DB constraints
- Human handoff ka raasta
- Tests aur evals

## Kaise chalao
- Ladder problem samajhne ke **baad** chalegi. Pehle code aur flow padho.
  Solution me lazy bano, samajhne me nahi.
- Jaan-boojh kar simple rakha hai to ek chhota comment likho:
  kya chhoda, kyun chhoda, kab wapas lana hai.
- Do barabar ke raaste hon to wo chuno jo sahi kaam kare,
  jo sirf chhota dikhe wo nahi.
- Ye rule TRD §15 ke 17 AI Coding Rules ke **upar** ki parat hai,
  unki jagah nahi. Takraav ho to TRD jeetega.
- Level `full` rakho. `ultra` mat karo — ye learning project hai,
  code interview me samjhaya jayega.
