"""Hybrid search ka pure core (Step 7): BM25 keyword + vector score milaana.

Koi external library nahi — BM25 yahin custom code me hai (guardrail usool:
no external library, custom code enforces). Ye module pure hai: na DB, na
network, na vector store. Isliye VM par bina kisi setup ke test hota hai.

PAKKA FORMULA (spec-worthy, badlo to eval dobara chalao):
    keyword_norm = bm25(query, chunk) / max_bm25_over_candidates   (0..1,
                   max 0 ho to sab 0)
    final_score  = VECTOR_WEIGHT * vector_score
                 + KEYWORD_WEIGHT * keyword_norm
    VECTOR_WEIGHT = 0.7, KEYWORD_WEIGHT = 0.3  (jod = 1.0)

Wajah: vector matlab (meaning) pakadta hai, BM25 exact shabd (service ka
naam, "keratin", "Sunday", policy wala shabd) pakadta hai jo embedding kabhi
kabhi ghuma deta hai. 0.7/0.3 par keyword kram badal sakta hai lekin vector
ki saaf jeet ko ulta nahi sakta. Weight evals/rag_eval_cases.json par
naapa gaya hai (offline ranking eval — asal vector DB wala live eval PC par
hoga, dekho eval-compare report).

SURAKSHA Niyam (kabhi na tootein):
1. business_id scope: doosre business ka candidate yahan bhi kat jata hai
   (vector store pehle hi scope karta hai; ye doosri deewar hai).
2. Threshold gate vector_score par hi rehta hai: keyword score kisi
   below-threshold chunk ko andar NAHI la sakta. Matlab grounding waisa hi
   rehta hai jaisa vector-only me tha — hybrid sirf kram (order) sudhaarta
   hai, naya saboot nahi banata.
3. Price/policy kabhi web se nahi, kabhi keyword se nahi banti: ye module
   sirf pehle se mile KB chunks ko rank karta hai. Price ka sach services
   table hai, policy ka sach KB chunk hai — dono yahan badalte nahi.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

VECTOR_WEIGHT = 0.7
KEYWORD_WEIGHT = 0.3

# BM25 ke standard parameter (Robertson): k1 = term-frequency saturation,
# b = lambai (document length) ka asar.
BM25_K1 = 1.5
BM25_B = 0.75

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

# Chhote aam shabd jo matlab nahi dete (English + Hinglish). Service/policy
# wale shabd jaan-bujh kar yahan NAHI hain.
STOPWORDS = frozenset(
    """
    a an the is are was were be been to of in on for and or with at by from
    it its this that i you he she we they me my your our their
    hai hain tha thi ka ki ke ko me mein se par aur ya bhi nahi kya kab
    kaise kitna kitne kahan kaun mujhe mera meri aap tum hum
    """.split()
)


def tokenize(text: str) -> list[str]:
    """Chhota, pakka tokenizer: lowercase, shabd-ank token, stopword bahar.

    Devanagari token bhi bachte hain (unicode \\w), lekin Hinglish Roman hi
    aam raasta hai. ₹/punctuation token nahi bante — price keyword se kabhi
    match nahi hoga, ye jaan-bujh kar hai.
    """
    return [t for t in _TOKEN_RE.findall((text or "").lower()) if t not in STOPWORDS]


@dataclass(frozen=True)
class HybridCandidate:
    """Ek vector-store hit, hybrid ranking ke liye taiyaar."""

    chunk_id: int
    business_id: int
    text: str
    vector_score: float


@dataclass(frozen=True)
class RankedChunk:
    chunk_id: int
    business_id: int
    text: str
    vector_score: float
    bm25_score: float
    keyword_norm: float
    final_score: float


def bm25_scores(query: str, texts: list[str]) -> list[float]:
    """Har text ka BM25 score query ke khilaf. Khali query/text par 0.

    IDF yahin candidate set se banta hai (poora KB yahan nahi aata), isliye
    ye rerank ke liye hai, poori khoj ke liye nahi — candidate vector store
    hi laata hai, BM25 sirf unka kram theek karta hai.
    """
    q_terms = tokenize(query)
    if not q_terms or not texts:
        return [0.0] * len(texts)
    docs = [tokenize(t) for t in texts]
    n = len(docs)
    avg_len = sum(len(d) for d in docs) / n if n else 0.0
    if avg_len == 0:
        return [0.0] * len(texts)

    df: dict[str, int] = {}
    for doc in docs:
        for term in set(doc):
            df[term] = df.get(term, 0) + 1

    scores: list[float] = []
    for doc in docs:
        tf: dict[str, int] = {}
        for term in doc:
            tf[term] = tf.get(term, 0) + 1
        score = 0.0
        for term in q_terms:
            freq = tf.get(term, 0)
            if not freq:
                continue
            doc_freq = df.get(term, 0)
            idf = math.log(1.0 + (n - doc_freq + 0.5) / (doc_freq + 0.5))
            denom = freq + BM25_K1 * (1.0 - BM25_B + BM25_B * len(doc) / avg_len)
            score += idf * (freq * (BM25_K1 + 1.0)) / denom
        scores.append(score)
    return scores


def hybrid_rank(
    query: str,
    candidates: list[HybridCandidate],
    *,
    business_id: int,
    limit: int = 4,
    score_threshold: float = 0.35,
    vector_weight: float = VECTOR_WEIGHT,
    keyword_weight: float = KEYWORD_WEIGHT,
) -> list[RankedChunk]:
    """Vector hits ko hybrid final_score se rank karo.

    Gate pehle: sirf wahi candidate aage jayega jiska business_id mile aur
    vector_score >= score_threshold ho. Phir upar wala formula. Barabari
    (tie) par vector_score zyada wala pehle, phir chunk_id chhota pehle —
    kram har baar ek jaisa (deterministic), test me pakda ja sakta hai.
    """
    if limit <= 0:
        return []
    eligible = [
        c
        for c in candidates
        if c.business_id == business_id and c.vector_score >= score_threshold
    ]
    if not eligible:
        return []
    raw = bm25_scores(query, [c.text for c in eligible])
    top_bm25 = max(raw) if raw else 0.0
    ranked = [
        RankedChunk(
            chunk_id=c.chunk_id,
            business_id=c.business_id,
            text=c.text,
            vector_score=c.vector_score,
            bm25_score=b,
            keyword_norm=(b / top_bm25) if top_bm25 > 0 else 0.0,
            final_score=vector_weight * c.vector_score
            + keyword_weight * ((b / top_bm25) if top_bm25 > 0 else 0.0),
        )
        for c, b in zip(eligible, raw)
    ]
    ranked.sort(key=lambda r: (-r.final_score, -r.vector_score, r.chunk_id))
    return ranked[:limit]
