"""Step 7 hybrid search + TTS cache pure tests.

Bina DB, bina network, bina vector store chalte hain (VM + PC dono):
    python -m pytest tests/test_step7_hybrid_core.py -q

Saare test sync hain (async test bilkul nahi — matrix usool).
Voice cache ke test source-level hain kyunki voice.py httpx/config maangta
hai jo VM pack me nahi hai; asal cache vyavhaar PC par chalega. Ye kamzori
yahan saaf likhi hai, chhupayi nahi.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.rag.hybrid_core import (
    KEYWORD_WEIGHT,
    VECTOR_WEIGHT,
    HybridCandidate,
    bm25_scores,
    hybrid_rank,
    tokenize,
)

ROOT = Path(__file__).resolve().parents[1]


def _cand(chunk_id, text, score, business_id=1):
    return HybridCandidate(
        chunk_id=chunk_id, business_id=business_id, text=text, vector_score=score
    )


def test_weights_jod_ek_hai():
    assert abs(VECTOR_WEIGHT + KEYWORD_WEIGHT - 1.0) < 1e-9
    assert VECTOR_WEIGHT > KEYWORD_WEIGHT  # vector matlab ka raja rehta hai


def test_tokenize_stopword_aur_punctuation_bahar():
    assert tokenize("Keratin ke baad, baal kab dhoyein?") == [
        "keratin",
        "baad",
        "baal",
        "dhoyein",
    ]
    assert tokenize("₹500 price") == ["500", "price"]


def test_bm25_exact_shabd_wala_chunk_upar():
    scores = bm25_scores(
        "keratin ke baad shampoo",
        [
            "Hair spa se baal soft hote hain.",
            "Keratin ke baad sulfate free shampoo use karein.",
        ],
    )
    assert scores[1] > scores[0] > 0 or scores[1] > 0
    assert scores[1] == max(scores)


def test_bm25_khali_query_par_zero():
    assert bm25_scores("", ["keratin treatment"]) == [0.0]
    assert bm25_scores("keratin", []) == []


def test_hybrid_exact_shabd_vector_kram_sudhaarta_hai():
    ranked = hybrid_rank(
        "sunday ko salon khula hai",
        [
            _cand(1, "Appointment pehle book karne par slot pakka rehta hai.", 0.66),
            _cand(2, "Salon 10 se 7 khula hai, Sunday band rehta hai.", 0.63),
        ],
        business_id=1,
    )
    assert ranked[0].chunk_id == 2
    # Formula pakka: final = 0.7*vector + 0.3*keyword_norm
    top = ranked[0]
    assert abs(top.final_score - (0.7 * top.vector_score + 0.3 * top.keyword_norm)) < 1e-9


def test_business_id_scope_kabhi_nahi_tootta():
    ranked = hybrid_rank(
        "keratin shampoo",
        [
            _cand(1, "Keratin shampoo doosre salon ka hai.", 0.95, business_id=2),
            _cand(2, "Keratin ke baad shampoo sulfate free ho.", 0.50, business_id=1),
        ],
        business_id=1,
    )
    assert [r.chunk_id for r in ranked] == [2]


def test_threshold_gate_keyword_se_nahi_tootta():
    # Below-threshold chunk me exact shabd bhare hon, phir bhi andar nahi.
    ranked = hybrid_rank(
        "keratin shampoo",
        [
            _cand(1, "Keratin shampoo keratin shampoo keratin.", 0.20),
            _cand(2, "Baalon ki dekhbhal ki jaankari.", 0.60),
        ],
        business_id=1,
        score_threshold=0.35,
    )
    assert [r.chunk_id for r in ranked] == [2]


def test_keyword_bait_vector_ki_saaf_jeet_nahi_ulta():
    ranked = hybrid_rank(
        "oily skin facial",
        [
            _cand(1, "Oily skin ke liye oil control facial, clay mask ke saath.", 0.74),
            _cand(2, "Oily skin facial oily skin facial offer discount.", 0.52),
        ],
        business_id=1,
    )
    assert ranked[0].chunk_id == 1


def test_tie_par_kram_pakka_hai():
    cands = [_cand(9, "keratin care", 0.60), _cand(3, "keratin care", 0.60)]
    first = hybrid_rank("keratin", cands, business_id=1)
    second = hybrid_rank("keratin", list(reversed(cands)), business_id=1)
    assert [r.chunk_id for r in first] == [r.chunk_id for r in second] == [3, 9]


def test_limit_aur_khali_candidate():
    assert hybrid_rank("keratin", [], business_id=1) == []
    cands = [_cand(i, f"keratin note {i}", 0.50 + i / 100) for i in range(8)]
    assert len(hybrid_rank("keratin", cands, business_id=1, limit=4)) == 4


def test_eval_cases_file_sahi_hai():
    doc = json.loads((ROOT / "evals" / "rag_eval_cases.json").read_text(encoding="utf-8"))
    cases = doc["cases"]
    assert 20 <= len(cases) <= 30
    assert "simulated" in doc["_meta"]["honesty"]
    for case in cases:
        topics = [c["topic"] for c in case["candidates"]]
        assert case["expected_topic"] in topics, case["id"]
        assert all(c["business_id"] == 1 for c in case["candidates"])


def test_voice_edge_fallback_cache_hota_hai():
    src = (ROOT / "app" / "providers" / "voice.py").read_text(encoding="utf-8")
    edge_branch = src.split("# Fallback: edge-tts", 1)[1]
    assert '_cache_put(cache_key, converted, kind="ogg")' in edge_branch
    assert '_cache_put(cache_key, mp3, kind="mp3")' in edge_branch


def test_voice_cache_cap_aur_safai_hai():
    src = (ROOT / "app" / "providers" / "voice.py").read_text(encoding="utf-8")
    assert "TTS_CACHE_MAX_BYTES" in src
    assert "_prune_disk_cache" in src
    assert "popitem(last=False)" in src  # memory LRU safai
    # Render disk udne ki limitation code me saaf likhi hai, jhootha vaada nahi.
    assert "restart/sleep par ud jata hai" in src
