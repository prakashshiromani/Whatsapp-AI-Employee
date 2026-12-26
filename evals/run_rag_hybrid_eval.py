"""RAG hybrid offline ranking eval (Step 7) — pure, VM par chalta hai.

    python evals/run_rag_hybrid_eval.py
    python evals/run_rag_hybrid_eval.py --keyword-weight 0.2

IMAANDARI: ye live RAG eval NAHI hai. Asal vector DB (Qdrant/Pinecone) aur
asal KB chunk VM par nahi hain, isliye cases me candidate text topic-level
stand-in hai aur vector_score simulated hai. Ye sirf itna naapta hai ki
diye gaye vector kram par BM25 keyword jodne se sahi topic upar aata hai
ya neeche jata hai. Asal number PC par asal KB + asal embedding ke saath
aayega. Is report ke number ko live quality bolna jhooth hoga.

Metrics: top-1 accuracy (sahi topic pehle), MRR (sahi topic ke kram ka
ulta ausat), recall@4 (sahi topic pehle 4 me). Vector-only aur hybrid
dono ek hi cases, ek hi threshold (0.35) par.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

try:
    from app.rag.hybrid_core import KEYWORD_WEIGHT, VECTOR_WEIGHT, HybridCandidate, hybrid_rank
except ImportError:  # partial tree (VM pack): file se seedha load karo
    spec = importlib.util.spec_from_file_location(
        "hybrid_core", ROOT / "app" / "rag" / "hybrid_core.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["hybrid_core"] = mod
    spec.loader.exec_module(mod)
    KEYWORD_WEIGHT, VECTOR_WEIGHT = mod.KEYWORD_WEIGHT, mod.VECTOR_WEIGHT
    HybridCandidate, hybrid_rank = mod.HybridCandidate, mod.hybrid_rank

THRESHOLD = 0.35
LIMIT = 4


def _rank_of_expected(order: list[str], expected: str) -> int | None:
    return order.index(expected) + 1 if expected in order else None


def run(cases: list[dict], *, keyword_weight: float) -> dict:
    vector_weight = 1.0 - keyword_weight
    rows = []
    for case in cases:
        cands = [
            HybridCandidate(
                chunk_id=c["chunk_id"],
                business_id=c.get("business_id", 1),
                text=c["text"],
                vector_score=c["vector_score"],
            )
            for c in case["candidates"]
        ]
        topic_by_chunk = {c["chunk_id"]: c["topic"] for c in case["candidates"]}
        eligible = [c for c in cands if c.vector_score >= THRESHOLD]
        vector_order = [
            topic_by_chunk[c.chunk_id]
            for c in sorted(eligible, key=lambda c: (-c.vector_score, c.chunk_id))[:LIMIT]
        ]
        hybrid_order = [
            topic_by_chunk[r.chunk_id]
            for r in hybrid_rank(
                case["query"],
                cands,
                business_id=1,
                limit=LIMIT,
                score_threshold=THRESHOLD,
                vector_weight=vector_weight,
                keyword_weight=keyword_weight,
            )
        ]
        rows.append(
            {
                "id": case["id"],
                "query": case["query"],
                "expected": case["expected_topic"],
                "vector_rank": _rank_of_expected(vector_order, case["expected_topic"]),
                "hybrid_rank": _rank_of_expected(hybrid_order, case["expected_topic"]),
                "vector_top1": vector_order[0] if vector_order else None,
                "hybrid_top1": hybrid_order[0] if hybrid_order else None,
            }
        )

    def metrics(key: str) -> dict:
        ranks = [r[key] for r in rows]
        n = len(rows)
        return {
            "top1": sum(1 for r in ranks if r == 1),
            "top1_pct": round(100.0 * sum(1 for r in ranks if r == 1) / n, 1),
            "mrr": round(sum(1.0 / r for r in ranks if r) / n, 4),
            "recall_at_4": sum(1 for r in ranks if r and r <= 4),
        }

    return {"rows": rows, "vector": metrics("vector_rank"), "hybrid": metrics("hybrid_rank")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cases", default=str(HERE / "rag_eval_cases.json"))
    ap.add_argument("--keyword-weight", type=float, default=KEYWORD_WEIGHT)
    args = ap.parse_args()

    doc = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    cases = doc["cases"]
    result = run(cases, keyword_weight=args.keyword_weight)
    v, h = result["vector"], result["hybrid"]
    print(f"Cases: {len(cases)}  (offline ranking eval, vector_score simulated)")
    print(f"Weights: vector={1.0 - args.keyword_weight:.2f} keyword={args.keyword_weight:.2f}")
    print(f"{'':14}{'top-1':>10}{'MRR':>10}{'recall@4':>12}")
    print(f"{'vector-only':14}{v['top1']:>4}/{len(cases):<5}{v['mrr']:>10}{v['recall_at_4']:>7}/{len(cases)}")
    print(f"{'hybrid':14}{h['top1']:>4}/{len(cases):<5}{h['mrr']:>10}{h['recall_at_4']:>7}/{len(cases)}")
    changed = [r for r in result["rows"] if r["vector_rank"] != r["hybrid_rank"]]
    print(f"\nKram badla: {len(changed)} case")
    for r in changed:
        print(
            f"  {r['id']} vector_rank={r['vector_rank']} -> hybrid_rank={r['hybrid_rank']}"
            f"  expected={r['expected']}  query={r['query']!r}"
        )
    worse = [r for r in result["rows"] if (r["hybrid_rank"] or 99) > (r["vector_rank"] or 99)]
    print(f"Hybrid se bigda: {len(worse)} case")
    for r in worse:
        print(f"  {r['id']} {r['vector_rank']} -> {r['hybrid_rank']}  {r['query']!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
