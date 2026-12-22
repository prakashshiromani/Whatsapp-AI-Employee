# spec-matrix-v1 — State × Intent regression matrix

## Problem
Engine bugs phone par tab dikhte the jab asal conversation purana pending state carry karti thi.
Har bug ek missing (state, message) cell tha. Golden tests kuch sequences band karte hain; matrix poori
jodi-table band karta hai.

## Design niyam
1. **Cells DATA hain.** Registry (`STATES`, `INTENTS`, `build_cells()`, `NA_CELLS`) mein row/column + cells. Naya feature = pehle registry.
2. **State asal turns se** (builders). Predicate assert karta hai. Predicate fail = builder/state drift.
3. **Invariants har turn:** cancel daava↔DB, booking↔price snapshot, har rakam sach, no-write turn mein write nahi, pending consistency, payload valid.
4. **LLM band** (`_FailingProvider`): sirf deterministic raaste. LLM raaste `evals/`.
5. **N/A kabhi chhupta nahi:** har (state, intent, category) cell ya wajah ke saath N/A. `test_registry_integrity` aur `test_audit_*` isse force karte hain.
6. **Traceability:** purana bug → cells ka mapping (`TRACEABILITY`); har pair covered hona chahiye.
7. **Tiers:** `core` har proof gate par, `full` release se pehle.

## Registry ka size (22 Dec 2026)
States 20 (+ `ai_off` excluded), intents 40, cells 1962, N/A 438, categories 4.

## Extension (test_matrix_extended.py)
- VARIANTS: wahi iraada, alag likhawat. Expectation base cell se.
- PROBES: naye state/intent par sirf safety invariants. Jo behaviour nahi hai wo `KNOWN_GAPS` strict-xfail.
- RANDOM: seeded, 14 step, 4 categories.
- AUDIT: registry integrity (pure).

## Failure-triage
1. `MATRIX_NOW` se wahi din/ghanta dobara chalao.
2. Predicate assertion = builder toota. Cell assertion = engine ya expectation galat.
3. Test kamzor karke pass nahi. Engine fix, ya (sirf jab engine ka behaviour sahi hai) expectation sudharo aur wajah likho.
4. Naya gap mile to `KNOWN_*GAPS` mein strict-xfail + ID, aur docs mein row.

## Safety
Matrix DB mein rows banata/hataata hai. `_assert_safe_db` remote host par mana karta hai
(`MATRIX_ALLOW_REMOTE_DB=1` se override).
