#!/usr/bin/env python3
"""Validate source/output coverage and block-aligned polishing edits."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


def paragraphs(text):
    return [part.strip() for part in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if part.strip()]


def distinct_match(text, excerpt, occupied):
    """Find an occurrence that does not reuse another coverage row's text."""
    return next((match for match in re.finditer(re.escape(excerpt.strip()), text)
                 if not any(match.start() < end and match.end() > start
                            for start, end in occupied)), None)


def remainder_after(text, ranges):
    remainder = text
    for start, end in sorted(ranges, reverse=True):
        remainder = remainder[:start] + " " * (end - start) + remainder[end:]
    return remainder.strip()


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
        actual_blocks = {block.get("block_id"): block.get("text", "")
                         for block in supplied.get("inline_blocks", [])}
        for material in supplied.get("materials", []):
            actual_blocks.update({block.get("block_id"): block.get("text", "")
                                  for block in material.get("blocks", [])})
    rows = ledger.get("coverage")
    if not isinstance(rows, list) or not rows:
        errors.append("coverage must be a non-empty Agent-authored array")
        rows = []
    identifiers = set()
    row_by_id = {}
    block_rows = {}
    source_ranges = []
    output_ranges = []
    source_locations = {}
    output_locations = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            errors.append(f"coverage[{index}] is not an object")
            continue
        identifier = row.get("coverage_id")
        block_id = row.get("block_id")
        if not isinstance(block_id, str) or not block_id:
            errors.append(f"coverage[{index}] lacks a valid string source block_id")
            block_id = None
        if not isinstance(identifier, str) or not identifier.strip() or identifier in identifiers:
            errors.append(f"coverage[{index}] has a missing or duplicate explicit coverage_id")
            continue
        identifiers.add(identifier)
        row_by_id[identifier] = row
        block_rows.setdefault(block_id, []).append(identifier)
        if actual_blocks is not None and block_id not in actual_blocks:
            errors.append(f"coverage[{index}] block_id is absent from prepared source blocks")
        if row.get("disposition") not in {"polished", "unchanged", "unresolved"}:
            errors.append(f"coverage[{index}] has an invalid disposition")
        source_excerpt = row.get("source_excerpt")
        if not isinstance(source_excerpt, str) or not source_excerpt.strip():
            errors.append(f"coverage[{index}] source_excerpt is not contiguous original text")
        else:
            if (actual_blocks is not None and block_id in actual_blocks
                    and source_excerpt.strip() not in actual_blocks[block_id]):
                errors.append(f"coverage[{index}] source_excerpt is outside its declared source block")
            match = distinct_match(source, source_excerpt, source_ranges)
            if match is None:
                errors.append(f"coverage[{index}] source_excerpt is absent, repeated ambiguously, or overlaps another row")
            else:
                source_ranges.append((match.start(), match.end()))
                source_locations[identifier] = match.start()
        output_excerpt = row.get("output_excerpt")
        if row.get("disposition") != "unresolved" and (
                not isinstance(output_excerpt, str) or not output_excerpt.strip()):
            errors.append(f"coverage[{index}] requires a non-empty output_excerpt")
        if isinstance(output_excerpt, str) and output_excerpt.strip():
            match = distinct_match(polished, output_excerpt, output_ranges)
            if match is None:
                errors.append(f"coverage[{index}] output_excerpt is absent, repeated ambiguously, or overlaps another row")
            else:
                output_ranges.append((match.start(), match.end()))
                output_locations[identifier] = match.start()
        if row.get("disposition") == "unresolved" and not row.get("reason"):
            errors.append(f"coverage[{index}] unresolved block lacks a reason")
        if (row.get("disposition") == "unchanged" and isinstance(source_excerpt, str)
                and isinstance(output_excerpt, str) and source_excerpt.strip() != output_excerpt.strip()):
            errors.append(f"coverage[{index}] marked unchanged but its source and output differ")

    # A split or reordered ledger is valid only with explicit IDs and a reason.
    # Source/output positions, rather than paragraph counts, determine reordering.
    ordered_ids = [row.get("coverage_id") for row in rows if isinstance(row, dict)]
    source_order = sorted((identifier for identifier in ordered_ids if identifier in source_locations),
                          key=source_locations.get)
    output_order = sorted((identifier for identifier in ordered_ids if identifier in output_locations),
                          key=output_locations.get)
    source_paragraphs = paragraphs(source)
    exact_paragraph_rows = (len(rows) == len(source_paragraphs) and all(
        isinstance(row, dict) and isinstance(row.get("source_excerpt"), str)
        and row["source_excerpt"].strip() == paragraph
        for row, paragraph in zip(rows, source_paragraphs)))
    reordered = ([item for item in source_order if item in output_locations]
                 != output_order)
    if (not exact_paragraph_rows or reordered or any(len(ids) > 1 for ids in block_rows.values())):
        if not str(ledger.get("restructuring_reason", "")).strip():
            errors.append("Split/reordered coverage requires an explicit restructuring_reason")
    if reordered and any(not row_by_id[identifier].get("coverage_id") for identifier in output_order):
        errors.append("Reordered output rows require explicit coverage_id values")

    remainder = remainder_after(source, source_ranges)
    if remainder:
        errors.append("Coverage excerpts do not account for all non-whitespace source text: " + repr(remainder[:240]))
    polished_remainder = remainder_after(polished, output_ranges)
    if polished_remainder:
        errors.append("Coverage excerpts do not account for all saved manuscript text: " + repr(polished_remainder[:240]))

    edits = ledger.get("edits", [])
    if not isinstance(edits, list):
        errors.append("edits must be an array")
        edits = []
    for index, edit in enumerate(edits):
        if not isinstance(edit, dict):
            errors.append(f"edits[{index}] is not an object")
            continue
        identifier = edit.get("coverage_id")
        block = row_by_id.get(identifier)
        if block is None:
            errors.append(f"edits[{index}] does not reference an explicit coverage_id")
            continue
        if edit.get("block_id") and edit.get("block_id") != block.get("block_id"):
            errors.append(f"edits[{index}] block_id conflicts with its coverage row")
        for key, text in (("original_text", source), ("polished_text", polished)):
            if not isinstance(edit.get(key), str) or edit[key].strip() not in text:
                errors.append(f"edits[{index}] {key} is not in the actual saved text")
        original_text = edit.get("original_text")
        polished_text = edit.get("polished_text")
        source_excerpt = block.get("source_excerpt")
        output_excerpt = block.get("output_excerpt")
        if (isinstance(original_text, str) and isinstance(source_excerpt, str)
                and original_text.strip() not in source_excerpt):
            errors.append(f"edits[{index}] original_text is outside its cited coverage source_excerpt")
        if (isinstance(polished_text, str) and isinstance(output_excerpt, str)
                and polished_text.strip() not in output_excerpt):
            errors.append(f"edits[{index}] polished_text is outside its cited coverage output_excerpt")
        if not edit.get("reason") or not edit.get("edit_type"):
            errors.append(f"edits[{index}] lacks type or specific reason")
        if original_text == polished_text:
            errors.append(f"edits[{index}] is not a substantive edit")
    for identifier, row in row_by_id.items():
        if (row.get("disposition") == "polished" and not any(
                isinstance(edit, dict) and edit.get("coverage_id") == identifier for edit in edits)):
            errors.append(f"coverage row {identifier} marked polished but has no aligned edit record")
    terminology = ledger.get("terminology", [])
    for index, term in enumerate(terminology if isinstance(terminology, list) else []):
        if not isinstance(term, dict):
            errors.append(f"terminology[{index}] is not an object")
        elif term.get("status") == "conflict" and not term.get("resolution"):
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
              "source_paragraphs": len(source_paragraphs), "coverage_rows": len(rows),
              "edits_checked": len(edits), "reordered_output": reordered, "errors": errors,
              "original_path": str(Path(args.original).resolve()),
              "polished_path": str(Path(args.polished).resolve()),
              "original_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
              "polished_sha256": hashlib.sha256(polished.encode("utf-8")).hexdigest(),
              "ledger_sha256": hashlib.sha256(Path(args.ledger).read_bytes()).hexdigest(),
              "semantic_review": "Agent must separately review meaning, terminology, register and bilingual quality."}
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "errors": len(errors)}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
