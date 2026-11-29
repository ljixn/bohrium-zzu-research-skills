#!/usr/bin/env python3
"""Validate an Agent's source-to-polished coverage ledger and edit evidence."""
import argparse
import json
import re
import sys
from pathlib import Path


def paragraphs(text):
    return [part.strip() for part in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if part.strip()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", required=True)
    parser.add_argument("--polished", required=True)
    parser.add_argument("--ledger", required=True, help="Agent-written JSON, not generated prose")
    parser.add_argument("--source-blocks", help="prepare-generated source_blocks.json for actual block-id verification")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    source = Path(args.original).read_text(encoding="utf-8-sig")
    polished = Path(args.polished).read_text(encoding="utf-8-sig")
    ledger = json.loads(Path(args.ledger).read_text(encoding="utf-8-sig"))
    errors = []
    if not isinstance(ledger, dict):
        errors.append("ledger must be one JSON object")
        ledger = {}
    actual_blocks = None
    if args.source_blocks:
        supplied = json.loads(Path(args.source_blocks).read_text(encoding="utf-8-sig"))
        actual_blocks = {block.get("block_id"): block.get("text", "") for block in supplied.get("inline_blocks", [])}
        for material in supplied.get("materials", []):
            actual_blocks.update({block.get("block_id"): block.get("text", "") for block in material.get("blocks", [])})
    rows = ledger.get("coverage") if isinstance(ledger, dict) else None
    if not isinstance(rows, list) or not rows:
        errors.append("coverage must be a non-empty Agent-authored array")
        rows = []
    identifiers = set()
    covered_ranges = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            errors.append(f"coverage[{index}] is not an object")
            continue
        identifier = row.get("coverage_id") or row.get("block_id")
        if not identifier or identifier in identifiers:
            errors.append(f"coverage[{index}] has a missing or duplicate coverage_id")
        if actual_blocks is not None and row.get("block_id") not in actual_blocks:
            errors.append(f"coverage[{index}] block_id is absent from prepared source blocks")
        identifiers.add(identifier)
        if row.get("disposition") not in {"polished", "unchanged", "unresolved"}:
            errors.append(f"coverage[{index}] has an invalid disposition")
        source_excerpt = row.get("source_excerpt")
        if not isinstance(source_excerpt, str) or not source_excerpt.strip():
            errors.append(f"coverage[{index}] source_excerpt is not contiguous original text")
        else:
            matches = list(re.finditer(re.escape(source_excerpt.strip()), source))
            if not matches:
                errors.append(f"coverage[{index}] source_excerpt is not contiguous original text")
            else:
                match = next((item for item in matches if not any(
                    item.start() < end and item.end() > start for start, end in covered_ranges)), None)
                if match is None:
                    errors.append(f"coverage[{index}] reuses a repeated source paragraph without a distinct occurrence")
                else:
                    covered_ranges.append((match.start(), match.end()))
        output_excerpt = row.get("output_excerpt")
        if row.get("disposition") != "unresolved" and (
                not isinstance(output_excerpt, str) or output_excerpt.strip() not in polished):
            errors.append(f"coverage[{index}] output_excerpt is absent from the saved manuscript")
        if row.get("disposition") == "unresolved" and not row.get("reason"):
            errors.append(f"coverage[{index}] unresolved block lacks a reason")
        if (row.get("disposition") == "unchanged" and isinstance(source_excerpt, str)
                and isinstance(output_excerpt, str) and source_excerpt.strip() != output_excerpt.strip()):
            errors.append(f"coverage[{index}] marked unchanged but its source and output differ")
    if (len(paragraphs(source)) != len(rows) or len(covered_ranges) != len(rows)
            or any((row.get("source_excerpt") or "").strip() != paragraph for row, paragraph in zip(rows, paragraphs(source)))):
        if not ledger.get("restructuring_reason"):
            errors.append("Coverage row count differs from source paragraph count; explicitly reconcile intentional splits.")
    for (_, previous_end), (start, _) in zip(sorted(covered_ranges), sorted(covered_ranges)[1:]):
        if start < previous_end:
            errors.append("Coverage excerpts overlap; every source character must have one accountable disposition")
            break
    remainder = source
    for start, end in sorted(covered_ranges, reverse=True):
        remainder = remainder[:start] + " " * (end - start) + remainder[end:]
    if remainder.strip():
        errors.append("Coverage excerpts do not account for all non-whitespace source text: " + repr(remainder.strip()[:240]))
    polished_remainder = polished
    output_ranges = []
    for row in rows:
        excerpt = row.get("output_excerpt") if isinstance(row, dict) else None
        if not isinstance(excerpt, str) or not excerpt.strip():
            continue
        matches = list(re.finditer(re.escape(excerpt.strip()), polished))
        match = next((item for item in matches if item.start() not in [start for start, _ in output_ranges]), None)
        if match is not None:
            output_ranges.append((match.start(), match.end()))
    for start, end in sorted(output_ranges, reverse=True):
        polished_remainder = polished_remainder[:start] + " " * (end - start) + polished_remainder[end:]
    if polished_remainder.strip():
        errors.append("Coverage excerpts do not account for all saved manuscript text: " + repr(polished_remainder.strip()[:240]))
    edits = ledger.get("edits", []) if isinstance(ledger, dict) else []
    if not isinstance(edits, list):
        errors.append("edits must be an array")
        edits = []
    for index, edit in enumerate(edits):
        if not isinstance(edit, dict):
            errors.append(f"edits[{index}] is not an object")
            continue
        if (edit.get("coverage_id") or edit.get("block_id")) not in identifiers:
            errors.append(f"edits[{index}] does not reference a coverage block")
        for key, text in (("original_text", source), ("polished_text", polished)):
            if not isinstance(edit.get(key), str) or edit[key].strip() not in text:
                errors.append(f"edits[{index}] {key} is not in the actual saved text")
        block = next((row for row in rows if isinstance(row, dict)
                      and (row.get("coverage_id") or row.get("block_id")) == (edit.get("coverage_id") or edit.get("block_id"))), {})
        if (isinstance(edit.get("original_text"), str) and isinstance(block.get("source_excerpt"), str)
                and edit["original_text"].strip() not in block["source_excerpt"]):
            errors.append(f"edits[{index}] original_text is outside its cited coverage block")
        if not edit.get("reason") or not edit.get("edit_type"):
            errors.append(f"edits[{index}] lacks type or specific reason")
        if edit.get("original_text") == edit.get("polished_text"):
            errors.append(f"edits[{index}] is not a substantive edit")
    for index, row in enumerate(rows):
        if (isinstance(row, dict) and row.get("disposition") == "polished"
                and not any(isinstance(edit, dict) and (edit.get("coverage_id") or edit.get("block_id")) == (row.get("coverage_id") or row.get("block_id")) for edit in edits)):
            errors.append(f"coverage[{index}] marked polished but has no aligned edit record")
    terminology = ledger.get("terminology", [])
    for index, term in enumerate(terminology if isinstance(terminology, list) else []):
        if term.get("status") == "conflict" and not term.get("resolution"):
            errors.append(f"terminology[{index}] conflict lacks an explicit resolution")
    review = ledger.get("semantic_review")
    if not isinstance(review, dict):
        errors.append("semantic_review must record actual Agent checks; scripts cannot infer them")
    else:
        for key in ("qualifiers_negation_causality", "abbreviations_symbols", "requested_style", "bilingual_quality"):
            item = review.get(key)
            if not isinstance(item, dict) or item.get("status") not in {"reviewed", "not_applicable", "issues_found"}:
                errors.append(f"semantic_review.{key} requires reviewed, not_applicable or issues_found")
            elif not str(item.get("notes", "")).strip():
                errors.append(f"semantic_review.{key} requires actual review notes or a not-applicable reason")
    report = {"status": "issues_found" if errors else "coverage_checks_complete",
              "source_paragraphs": len(paragraphs(source)), "coverage_rows": len(rows),
              "edits_checked": len(edits), "errors": errors,
              "semantic_review": "Agent must separately review meaning, terminology, register and bilingual quality."}
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "errors": len(errors)}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
