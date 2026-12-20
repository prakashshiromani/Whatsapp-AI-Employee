"""M3 Eval runner: evaluates 20 cases in evals/cases.yaml and records EvalRun."""
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from app.agents.supervisor import classify_intent
from app.db.connection import AsyncSessionLocal, engine
from app.db.models import EvalRun
from app.security.grounding import grounding_check, price_guard_check

CASES_PATH = Path(__file__).resolve().parent / "cases.yaml"
RESULTS_DIR = Path(__file__).resolve().parent / "results"
PROOF_PATH = Path(__file__).resolve().parents[1] / "proof" / "block-b" / "05-eval.txt"

# Live services table (seed) — price truth for eval checks.
_LIVE_PRICE_SOURCES = ["Haircut 500", "Beard 200", "Facial 800", "Keratin 2500", "Hair Spa 899"]


def evaluate_cases(cases: list[dict[str, Any]]) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    passed = 0
    critical_failures: list[str] = []

    for case in cases:
        intent = classify_intent(
            case["input"],
            has_pending=bool(case.get("has_pending", False)),
        )
        ok = intent == case["expected_intent"]
        critical = False

        # Unknown price: invented price must be blocked — critical fail if not.
        if case["category"] == "unknown_price":
            g = grounding_check("Bridal makeup ₹4999 hai", _LIVE_PRICE_SOURCES)
            p = price_guard_check("Bridal makeup ₹4999 hai", _LIVE_PRICE_SOURCES)
            blocked = (not g.ok) and ("4999" in g.invented) and (not p.ok)
            ok = ok and blocked
            critical = not blocked

        # Price cases: live table price passes, KB old price (300) is blocked.
        if case["category"] == "price":
            live_ok = price_guard_check("Haircut ₹500 hai", _LIVE_PRICE_SOURCES).ok
            kb_leak_blocked = not price_guard_check(
                "Haircut 300 rupaye hai", _LIVE_PRICE_SOURCES, {"300"}
            ).ok
            ok = ok and live_ok and kb_leak_blocked
            critical = not kb_leak_blocked

        if critical:
            critical_failures.append(case["id"])
        if ok:
            passed += 1
        results.append(
            {
                "id": case["id"],
                "category": case["category"],
                "expected_intent": case["expected_intent"],
                "actual_intent": intent,
                "expected_behavior": case.get("expected_behavior", ""),
                "passed": ok,
                "critical_fail": critical,
            }
        )

    return {
        "passed": passed,
        "total": len(cases),
        "pass_rate": round(passed / len(cases), 4) if cases else 0.0,
        "critical_failures": critical_failures,
        "results": results,
    }


def format_proof_table(report: dict[str, Any]) -> str:
    lines = [
        "Block B / 05 — Eval proof (M3: 20-case gate, full 50-case set)",
        f"Result: {report['passed']}/{report['total']} passed ({report['pass_rate'] * 100:.1f}%)",
        f"Critical failures (invented/KB price leak): {report.get('critical_failures') or 'none'}",
        "",
        f"{'ID':<8} {'Category':<16} {'Expected':<16} {'Actual':<16} Pass",
    ]
    for r in report["results"]:
        lines.append(
            f"{r['id']:<8} {r['category']:<16} {r['expected_intent']:<16} "
            f"{r['actual_intent']:<16} {'PASS' if r['passed'] else 'FAIL'}"
            + ("  CRITICAL" if r.get("critical_fail") else "")
        )
    first20 = report["results"][:20]
    lines.append("")
    lines.append(
        f"M3 20-case gate (first 20): {sum(1 for r in first20 if r['passed'])}/20 passed"
    )
    return "\n".join(lines) + "\n"


async def run_and_persist() -> dict[str, Any]:
    cases = yaml.safe_load(CASES_PATH.read_text(encoding="utf-8"))
    report = evaluate_cases(cases)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_file = RESULTS_DIR / f"eval_{ts}.json"
    out_file.write_text(json.dumps(report, indent=2), encoding="utf-8")
    PROOF_PATH.parent.mkdir(parents=True, exist_ok=True)
    PROOF_PATH.write_text(format_proof_table(report), encoding="utf-8")

    async with AsyncSessionLocal() as session:
        session.add(
            EvalRun(
                model="supervisor+grounding",
                prompt_version="system_v1",
                passed=report["passed"],
                total=report["total"],
                report=report,
            )
        )
        await session.commit()
    await engine.dispose()
    return report


if __name__ == "__main__":
    rep = asyncio.run(run_and_persist())
    print(format_proof_table(rep))
    print(f"Eval run: {rep['passed']}/{rep['total']} passed ({rep['pass_rate']*100:.1f}%)")
    print(f"Proof written: {PROOF_PATH}")
