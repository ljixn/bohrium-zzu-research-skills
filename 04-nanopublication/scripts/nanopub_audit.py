#!/usr/bin/env python3
"""Validate atomic assertion records, evidence binding and reusable JSON export."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / "common"
if not COMMON.is_dir():
    COMMON = ROOT.parent / "common"
sys.path.insert(0, str(COMMON))
from finalize import finalize
from materials import normalized, source_map


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def optional_json(path, default):
    return read_json(path) if path else default


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def assertions_of(draft, explicit=None):
    if explicit:
        value = read_json(explicit)
        return value.get("assertions", value) if isinstance(value, dict) else value
    result = draft.get("result", {})
    return result.get("assertions", []) if isinstance(result, dict) else []


def values_of(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return value
    return []


def list_field(item, key):
    return item.get(key, []) if isinstance(item, dict) else []


def evidence_pool(draft, errors, explicit=None):
    result = draft.get("result", {})
    pool = result.get("evidence", []) if isinstance(result, dict) else []
    if explicit:
        value = read_json(explicit)
        pool = value.get("evidence", value) if isinstance(value, dict) else value
    indexed = {}
    if not isinstance(pool, list):
        errors.append("result.evidence must be an array")
        return indexed
    for index, item in enumerate(pool):
        if not isinstance(item, dict):
            errors.append(f"result.evidence[{index}]: not an object")
            continue
        evidence_id = item.get("evidence_id", item.get("id"))
        if not evidence_id:
            errors.append(f"result.evidence[{index}]: missing stable evidence_id")
            continue
        if evidence_id in indexed:
            errors.append(f"result.evidence: duplicate evidence_id {evidence_id!r}")
            continue
        indexed[evidence_id] = item
    return indexed


def audit(manifest, draft, assertions, evidence_path=None, provenance=None, quality=None, rejected=None):
    mapping = source_map(manifest)
    errors, warnings, records = [], [], []
    pool = evidence_pool(draft, errors, evidence_path)
    bindings = {}

    def bind(assertion_id, evidence_id, item):
        key = (assertion_id, evidence_id)
        if evidence_id in pool:
            source = pool[evidence_id]
            if item.get("block_id") and source.get("block_id") != item.get("block_id"):
                errors.append(f"Evidence {evidence_id!r} has inconsistent source block bindings")
            # The ID identifies the source record; the outer envelope may
            # repeat its quote/rationale but may not replace them.
            item = {**item, **source}
        signature = (item.get("block_id"), item.get("quote"),
                     item.get("evidence_relation", item.get("relation")))
        if key in bindings and bindings[key][0] != signature:
            errors.append(f"Evidence {evidence_id!r} has conflicting bindings for assertion {assertion_id!r}")
        # Prefer the fully quoted source-aligned record when both envelopes bind
        # the same real evidence in the same way.
        if key not in bindings or (not bindings[key][0][1] and signature[1]):
            bindings[key] = (signature, item)

    for item in draft.get("evidence", []):
        if not isinstance(item, dict):
            continue
        assertion_ids = item.get("assertion_ids", item.get("assertion_id"))
        if assertion_ids is None:
            # The explicit ID in supports is a backwards-compatible binding,
            # not a general-purpose search for arbitrary identifiers in prose.
            assertion_ids = re.findall(r"\b[A-Za-z][\w.-]*\d+\b", str(item.get("supports", "")))
        for assertion_id in values_of(assertion_ids):
            for evidence_id in values_of(item.get("evidence_ids", item.get("evidence_id"))):
                bind(assertion_id, evidence_id, item)
    for evidence_id, item in pool.items():
        for assertion_id in values_of(item.get("assertion_ids", item.get("assertion_id"))):
            bind(assertion_id, evidence_id, item)
        if item.get("assertion_id") is None and item.get("assertion_ids") is None:
            # Compatibility with the legacy example: an explicitly listed
            # evidence ID names the evidence record, supports links its claim.
            for outer in draft.get("evidence", []):
                if not isinstance(outer, dict):
                    continue
                for assertion_id in values_of(outer.get("assertion_ids", outer.get("assertion_id"))) or re.findall(r"\b[A-Za-z][\w.-]*\d+\b", str(outer.get("supports", ""))):
                    if re.search(rf"(?<![\w.-]){re.escape(str(evidence_id))}(?![\w.-])", str(outer.get("supports", ""))):
                        bind(assertion_id, evidence_id, {**outer, **item})
    ids = {assertion.get("assertion_id", assertion.get("local_id", assertion.get("id")))
           for assertion in assertions if isinstance(assertion, dict)}
    seen_ids = set()
    if not assertions:
        errors.append("No assertions supplied; a reading-only or unsupported result must be explicitly partial.")
    for index, assertion in enumerate(assertions):
        location = f"assertions[{index}]"
        if not isinstance(assertion, dict):
            errors.append(f"{location}: not an object")
            continue
        local_id = assertion.get("assertion_id", assertion.get("local_id", assertion.get("id")))
        statement = assertion.get("assertion", assertion.get("statement", assertion.get("content", "")))
        if not local_id or local_id in seen_ids:
            errors.append(f"{location}: missing or duplicate local assertion ID")
        seen_ids.add(local_id)
        if not str(statement).strip():
            errors.append(f"{location}: empty assertion statement")
        if not assertion.get("type"):
            warnings.append(f"{location}: missing local assertion type or controlled-vocabulary mapping")
        evidence_ids = assertion.get("evidence_ids", assertion.get("evidence", []))
        if isinstance(evidence_ids, str):
            evidence_ids = [evidence_ids]
        if not evidence_ids:
            errors.append(f"{location}: no evidence IDs bound")
        linked, bound = [], set()
        for evidence_id in evidence_ids:
            item = bindings.get((local_id, evidence_id), (None, None))[1]
            if item is None:
                errors.append(f"{location}: evidence ID is unknown or not explicitly bound to this assertion: {evidence_id!r}")
                continue
            block = mapping.get(item.get("block_id"))
            if not block:
                errors.append(f"{location}/{evidence_id}: unknown source block")
                continue
            if evidence_id in bound:
                errors.append(f"{location}: duplicate evidence ID {evidence_id!r}")
                continue
            bound.add(evidence_id)
            quote = item.get("quote")
            if not isinstance(quote, str) or not normalized(quote):
                errors.append(f"{location}/{evidence_id}: missing or empty exact quote; do not substitute a whole source block")
            elif normalized(quote) not in normalized(block.get("text", "")):
                errors.append(f"{location}/{evidence_id}: quote is not an exact source substring")
            if not any(block.get(key) is not None for key in ("page", "paragraph_id", "line_start", "source_id")):
                warnings.append(f"{location}/{evidence_id}: local block ID is the only locator; record source position if supplied")
            relation = item.get("evidence_relation", item.get("relation", "unspecified"))
            if relation not in {"direct", "indirect", "inference", "background"}:
                warnings.append(f"{location}/{evidence_id}: declare direct, indirect/inference or background evidence")
            linked.append({"evidence_id": evidence_id, "block_id": item.get("block_id"),
                           "source_file": block.get("source_file"),
                           "source_id": block.get("source_id"), "paragraph_id": block.get("paragraph_id"),
                           "page": block.get("page"), "line_start": block.get("line_start"),
                           "quote": quote, "relation": relation,
                           "binding": item.get("binding_basis", item.get("supports", "explicit assertion_id/evidence_id"))})
        confidence = assertion.get("confidence_rationale", assertion.get("confidence_basis"))
        if not confidence:
            confidence = assertion.get("confidence") if isinstance(assertion.get("confidence"), str) else None
        if not str(confidence or "").strip():
            warnings.append(f"{location}: missing confidence rationale; add an explanation, not a bare score")
        for key in ("subject", "predicate", "object"):
            if key not in assertion:
                warnings.append(f"{location}: {key} not explicitly represented; verify that statement is independently assessable")
        records.append({"local_id": local_id, "statement": statement,
                        "subject": assertion.get("subject"),
                        "predicate": assertion.get("predicate"),
                        "object": assertion.get("object"),
                        "qualifiers": assertion.get("qualifiers", assertion.get("conditions", assertion.get("scope"))),
                        "type": assertion.get("type"), "evidence": linked,
                        "controlled_vocabulary_mapping": assertion.get("controlled_vocabulary_mapping"),
                        "confidence_rationale": confidence,
                        "conditions": assertion.get("conditions", assertion.get("scope")),
                        "review_status": assertion.get("review_status", "requires Agent semantic review"),
                        "semantic_atomicity": "requires Agent review"})
    result = draft.get("result", {})
    provenance = provenance if provenance is not None else result.get("provenance") if isinstance(result, dict) else None
    if not isinstance(provenance, dict):
        errors.append("result.provenance is missing; use explicit null/not-reported fields rather than omitting provenance")
    else:
        for key in ("title", "authors", "year", "doi", "version", "source_file"):
            if key not in provenance:
                warnings.append(f"provenance.{key} absent; add null/not reported when unavailable")
    quality = quality if quality is not None else result.get("quality_check", {}) if isinstance(result, dict) else {}
    conflicts = quality.get("conflicts", quality.get("source_conflicts", [])) if isinstance(quality, dict) else []
    for index, conflict in enumerate(conflicts if isinstance(conflicts, list) else []):
        if not isinstance(conflict, dict):
            errors.append(f"quality_check.conflicts[{index}]: not an object")
            continue
        related = conflict.get("assertion_ids", conflict.get("assertions", []))
        related = values_of(related)
        if not related or any(identifier not in ids for identifier in related):
            errors.append(f"quality_check.conflicts[{index}]: conflict must name actual assertion_ids")
        for evidence_id in values_of(conflict.get("evidence_ids", [])):
            if evidence_id not in pool:
                errors.append(f"quality_check.conflicts[{index}]: unknown evidence ID {evidence_id!r}")
        if not str(conflict.get("description", conflict.get("reason", ""))).strip():
            errors.append(f"quality_check.conflicts[{index}]: describe the conflict; do not silently merge it")
    return errors, warnings, records, conflicts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--draft", required=True)
    parser.add_argument("--assertions-json", help="Optional explicit assertion array for contract-specific fields")
    parser.add_argument("--evidence-json", help="Optional evidence array for a contract using another evidence field")
    parser.add_argument("--provenance-json", help="Optional explicit provenance object")
    parser.add_argument("--quality-json", help="Optional explicit quality_check object, including conflicts")
    parser.add_argument("--rejected-json", help="Optional explicit rejected-candidate array")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--finalize", action="store_true")
    args = parser.parse_args()
    manifest, draft = read_json(args.manifest), read_json(args.draft)
    assertions = assertions_of(draft, args.assertions_json)
    provenance = optional_json(args.provenance_json, None)
    quality = optional_json(args.quality_json, None)
    rejected = optional_json(args.rejected_json, None)
    errors, warnings, records, conflicts = audit(manifest, draft, assertions, args.evidence_json, provenance, quality, rejected)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    result = draft.get("result", {})
    rejected_candidates = rejected if rejected is not None else (
        list_field(result.get("quality_check", {}), "rejected_inferences")
        + list_field(result.get("quality_check", {}), "rejected_candidates")
        + list_field(result, "rejected_candidates")) if isinstance(result, dict) else []
    review = {"status": "issues_found" if errors else "mechanical_checks_complete",
              "draft_status": draft.get("status"),
              "case_id": manifest.get("case_id"), "assertion_record_count": len(records),
              "accepted_assertion_count": len(records) if not errors else 0,
              "errors": errors, "warnings": warnings, "assertions": records,
              "rejected_candidates": rejected_candidates,
              "conflicts": conflicts,
              "semantic_atomicity_and_evidence_sufficiency": "not performed by this script",
              "rdf_uri_or_signature_validation": "not claimed"}
    write_json(output / "assertion_review.json", review)
    export = {"case_id": manifest.get("case_id"),
              "status": "partial" if errors or draft.get("status") != "success" else "mechanical_checks_complete_semantic_review_required",
              "draft_status": draft.get("status"),
              "assertions": records,
              "provenance": provenance if provenance is not None else result.get("provenance") if isinstance(result, dict) else None,
              "conflicts": conflicts,
              "rejected_candidates": rejected_candidates,
              "uncertainties": draft.get("uncertainties", []),
              "change_log": draft.get("change_log", [])}
    write_json(output / "nanopublications.json", export)
    if args.finalize and (not errors or args.allow_partial):
        final_draft = dict(draft)
        if errors:
            final_draft["status"] = "partial"
            final_draft["uncertainties"] = list(draft.get("uncertainties", [])) + [
                {"field": "assertion_evidence_binding", "reason": error,
                 "action": "Reject or repair this assertion before claiming success."} for error in errors]
        path = output / "semantic_draft.audited.json"
        write_json(path, final_draft)
        validation = finalize(Path(args.manifest), path, output)
        review["finalizer_status"] = validation["status"]
        write_json(output / "assertion_review.json", review)
        if validation["status"] == "failed":
            return 2
    print(json.dumps({"status": review["status"], "assertions": len(records),
                      "errors": len(errors), "warnings": len(warnings)}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
