#!/usr/bin/env python3
"""Compare two actual translation runs without inventing quality scores.

Inputs are translation_review.json files from the same case. Optional runtime
statistics must come from real traces or measurements, not estimates.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "common"))
from materials import dump_json, load_json

STAT_FIELDS = ("wall_seconds", "model_requests", "input_tokens", "output_tokens",
               "manual_corrections", "human_relation_accuracy", "human_factual_accuracy")


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def deltas(baseline, candidate, fields):
    result = {}
    for field in fields:
        before, after = baseline.get(field), candidate.get(field)
        if finite_number(before) and finite_number(after):
            result[field] = {"baseline": before, "candidate": after, "delta_candidate_minus_baseline": after - before}
    return result


def normalized_metrics(review):
    metrics = dict(review.get("metrics")) if isinstance(review.get("metrics"), dict) else {}
    derived = []
    if "source_block_coverage_rate" not in metrics and isinstance(review.get("coverage"), dict):
        coverage = review["coverage"]
        required = coverage.get("scope_block_count")
        translated = coverage.get("translated_block_ids")
        covered = len(translated) if isinstance(translated, list) else review.get("translated_block_count")
        if finite_number(required) and required > 0 and finite_number(covered):
            metrics["source_block_coverage_rate"] = covered / required
            derived.append("source_block_coverage_rate")
    return metrics, derived


def compare(baseline, candidate, baseline_stats=None, candidate_stats=None):
    if not isinstance(baseline, dict) or not isinstance(candidate, dict):
        raise ValueError("Both reviews must be JSON objects")
    if baseline_stats is not None and not isinstance(baseline_stats, dict):
        raise ValueError("baseline stats must be a JSON object")
    if candidate_stats is not None and not isinstance(candidate_stats, dict):
        raise ValueError("candidate stats must be a JSON object")
    if baseline.get("case_id") != candidate.get("case_id"):
        raise ValueError("A/B reviews must belong to the same case_id")
    baseline_metrics, baseline_derived = normalized_metrics(baseline)
    candidate_metrics, candidate_derived = normalized_metrics(candidate)
    fields = sorted(set(baseline_metrics) | set(candidate_metrics))
    report = {
        "schema_version": "translation-ab/v1", "case_id": candidate.get("case_id"),
        "quality_and_coverage": deltas(baseline_metrics, candidate_metrics, fields),
        "derived_metrics": {"baseline": baseline_derived, "candidate": candidate_derived},
        "error_counts": {
            "baseline": len(baseline.get("errors", [])) if isinstance(baseline.get("errors"), list) else None,
            "candidate": len(candidate.get("errors", [])) if isinstance(candidate.get("errors"), list) else None,
        },
        "efficiency_and_human_review": deltas(baseline_stats or {}, candidate_stats or {}, STAT_FIELDS),
        "evidence_boundary": [
            "Only supplied measurements are compared; missing values remain unreported.",
            "Mechanical coverage and glossary consistency do not prove semantic translation quality.",
            "Human accuracy fields require an actual blinded or explicitly documented human review.",
            "This comparison is not an official score or a guarantee of improvement on unseen cases.",
        ],
    }
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--baseline-stats")
    parser.add_argument("--candidate-stats")
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    try:
        baseline, candidate = load_json(Path(args.baseline)), load_json(Path(args.candidate))
        if not isinstance(baseline, dict) or not isinstance(candidate, dict):
            raise ValueError("Both reviews must be JSON objects")
        baseline_stats = load_json(Path(args.baseline_stats)) if args.baseline_stats else None
        candidate_stats = load_json(Path(args.candidate_stats)) if args.candidate_stats else None
        report = compare(baseline, candidate, baseline_stats, candidate_stats)
        dump_json(Path(args.output), report)
        print(json.dumps({"status": "compared", "case_id": report["case_id"],
                          "metric_count": len(report["quality_and_coverage"]),
                          "efficiency_metric_count": len(report["efficiency_and_human_review"])}, ensure_ascii=False))
        return 0
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
        print(json.dumps({"status": "failed", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
