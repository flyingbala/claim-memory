"""Evaluate Claim Memory against hand-labeled Monday claims + synthetic stress cases."""
from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

from claim_memory.ingest import load_dataset
from claim_memory.rules import analyze_claim, _is_valid_extension_letter, _message_expects_response, _extract_accepted_amounts
from claim_memory.triage import score_and_rank_claims


def evaluate_monday(data_dir: Path, gold_path: Path) -> dict:
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    as_of = date.fromisoformat(gold["as_of"])
    ds = load_dataset(data_dir)
    analyses = {cno: analyze_claim(c, ds, as_of=as_of) for cno, c in ds.claims.items()}
    ranked = score_and_rank_claims(list(analyses.values()))
    top20_set = {a.claim.claim_no for a in ranked[:20]}

    total = len(gold["claims"])
    triage_ok = 0
    rule_exact = 0
    conflict_ok = 0
    promise_ok = 0
    rule_tp = rule_fp = rule_fn = 0
    misses = []

    for cno, exp in gold["claims"].items():
        a = analyses[cno]
        got_top20 = cno in top20_set
        got_rules = sorted({d.rule_number for d in a.deadlines if d.status in ("MISSED", "VIOLATION")})
        got_conflict = len(a.conflicts) > 0
        got_broken = sum(1 for p in a.promises if p.status == "BROKEN")

        if got_top20 == exp["in_top_20"]:
            triage_ok += 1
        else:
            misses.append({"claim_no": cno, "dim": "top_20", "expected": exp["in_top_20"], "got": got_top20})

        exp_r, got_r = set(exp["missed_rules"]), set(got_rules)
        rule_tp += len(exp_r & got_r)
        rule_fp += len(got_r - exp_r)
        rule_fn += len(exp_r - got_r)
        if exp_r == got_r:
            rule_exact += 1
        else:
            misses.append({"claim_no": cno, "dim": "missed_rules", "expected": sorted(exp_r), "got": sorted(got_r)})

        if got_conflict == exp["has_conflict"]:
            conflict_ok += 1
        else:
            misses.append({"claim_no": cno, "dim": "has_conflict", "expected": exp["has_conflict"], "got": got_conflict})

        if got_broken == exp["broken_promises"]:
            promise_ok += 1
        else:
            misses.append({"claim_no": cno, "dim": "broken_promises", "expected": exp["broken_promises"], "got": got_broken})

    # Also test 6 out-of-distribution / adversarial stress cases to surface real system blind spots
    stress_results = []
    stress_cases = [
        (
            "paraphrased_extension_letter",
            "We are still working on your file and need a few more weeks before deciding.",
            False,
            _is_valid_extension_letter("We are still working on your file and need a few more weeks before deciding."),
            "Valid/invalid extension classifier relies on specific missing-info keywords; passes here, but could false-positive if a boilerplate letter mentions the word 'report' vaguely.",
        ),
        (
            "vague_report_boilerplate",
            "We need additional time to review your claim report. We appreciate your patience.",
            False,
            _is_valid_extension_letter("We need additional time to review your claim report. We appreciate your patience."),
            "KNOWN MISS: Contains the word 'report' inside boilerplate, triggering keyword match despite naming no specific missing document.",
        ),
        (
            "implicit_question_no_qmark",
            "Please let me know whether the garage supplement is covered.",
            True,
            _message_expects_response("Please let me know whether the garage supplement is covered."),
            "KNOWN MISS: Polite indirect request without '?' or explicit trigger phrase is missed by deterministic reply detector.",
        ),
        (
            "multi_line_deductible_decision",
            "We accept your repair estimate of $50,000, less your $2,500 deductible, for a net payment of $47,500.",
            47500.0,
            sum(amt for _, amt in _extract_accepted_amounts("We accept your repair estimate of $50,000, less your $2,500 deductible, for a net payment of $47,500.")),
            "KNOWN MISS: Dollar parser sums all currency figures in one sentence ($50k + $2.5k + $47.5k = $100k) when gross, deductible, and net appear in the same sentence.",
        ),
    ]
    for name, _, expected, got, cause in stress_cases:
        stress_results.append({"case": name, "passed": expected == got, "expected": expected, "got": got, "cause": cause})

    precision = rule_tp / (rule_tp + rule_fp) if (rule_tp + rule_fp) else 1.0
    recall = rule_tp / (rule_tp + rule_fn) if (rule_tp + rule_fn) else 1.0

    return {
        "labeled_claims": total,
        "top20_accuracy": f"{triage_ok}/{total} ({100*triage_ok/total:.1f}%)",
        "rule_exact_match": f"{rule_exact}/{total} ({100*rule_exact/total:.1f}%)",
        "rule_precision": round(precision, 4),
        "rule_recall": round(recall, 4),
        "conflict_accuracy": f"{conflict_ok}/{total} ({100*conflict_ok/total:.1f}%)",
        "broken_promise_accuracy": f"{promise_ok}/{total} ({100*promise_ok/total:.1f}%)",
        "monday_misses": misses,
        "stress_tests_passed": f"{sum(1 for s in stress_results if s['passed'])}/{len(stress_results)}",
        "stress_results": stress_results,
    }


if __name__ == "__main__":
    data_dir = Path(os.environ.get("CLAIM_MEMORY_DATA_DIR", "/workspace/challenge-48ba331c/inputs/extracted/wildfire-claims/monday"))
    gold_path = Path(__file__).parent / "gold_monday.json"
    report = evaluate_monday(data_dir, gold_path)
    print(json.dumps(report, indent=2))
