#!/usr/bin/env python3
"""Audit complete source-aligned translations and save editable deliverables.

The Agent supplies translations; this tool never translates or judges meaning.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / "common"
if not COMMON.is_dir():
    COMMON = ROOT.parent / "common"
sys.path.insert(0, str(COMMON))
from finalize import finalize
from materials import normalized, source_map

NUMBER = re.compile(r"(?<![\w.])[+-]?(?:\d+(?:,\d{3})*|\d*\.\d+)(?:[eE][+-]?\d+)?%?(?![\w.])")
MATH = re.compile(r"\$\$.*?\$\$|\$[^$\n]+\$|\\\(.+?\\\)|\\\[.+?\\\]|\\(?:begin|end)\{[^}]+\}|\\[A-Za-z]+(?:\{[^{}]*\})?", re.DOTALL)
CITATION = re.compile(r"\[(?:\d+[-–,;\s]*)+\]|\([^()]*?\b(?:19|20)\d{2}[a-z]?\b[^()]*?\)")
REFERENCE = re.compile(r"\b(?:fig(?:ure)?s?|tables?|equations?|sections?)\s*\.?\s*[A-Za-z]?\d+[A-Za-z]?\b", re.I)
UNIT = re.compile(r"(?<![\w])(?:mg|kg|g|mM|uM|µM|nmol|mol|mL|uL|µL|L|nm|um|µm|mm|cm|km|h|min|s|ms|Hz|kHz|MHz|GHz|Pa|kPa|MPa|eV|keV|K|V|mV|A|mA|W|kW)(?![\w])(?:[-–](?=\d))?")
PROTECTED = re.compile(r"https?://[^\s<>()]+|\b(?:doi|arxiv)\s*:\s*\S+|\b(?:10\.\d{4,9}/\S+|(?:19|20)\d{2}\.\d{4,5}(?:v\d+)?)\b", re.I)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def tokens(pattern, text):
    return Counter(match.group(0).rstrip(".,;:!?。！？") if pattern is PROTECTED else match.group(0)
                   for match in pattern.finditer(text))


def missing(pattern, source, target):
    return list((tokens(pattern, source) - tokens(pattern, target)).elements())


def segments_of(draft, explicit=None):
    if explicit:
        value = read_json(explicit)
        return value.get("segments", value) if isinstance(value, dict) else value
    result = draft.get("result", {})
    if isinstance(result, dict):
        for key in ("segments", "translation_segments", "translations", "bilingual_segments"):
            if isinstance(result.get(key), list):
                return result[key]
    return []


def coverage_of(coverage, mapping):
    """Reconcile a task-scoped ledger without silently dropping source blocks."""
    if coverage is None:
        return set(mapping), [], [], [], []
    entries = coverage.get("blocks", coverage.get("entries", coverage)) if isinstance(coverage, dict) else coverage
    errors, excluded, unresolved = [], [], []
    included, seen = set(), set()
    if not isinstance(entries, list):
        return set(), [], [], [], ["coverage ledger must be an array or an object containing blocks"]
    for index, entry in enumerate(entries):
        location = f"coverage[{index}]"
        if not isinstance(entry, dict):
            errors.append(f"{location}: not an object")
            continue
        block_id = entry.get("block_id")
        disposition = entry.get("disposition", entry.get("status"))
        if block_id not in mapping:
            errors.append(f"{location}: unknown block_id {block_id!r}")
            continue
        if block_id in seen:
            errors.append(f"{location}: duplicate ledger entry for {block_id}")
            continue
        seen.add(block_id)
        reason = str(entry.get("reason", "")).strip()
        task_basis = str(entry.get("task_basis", entry.get("task_reference", ""))).strip()
        record = {"block_id": block_id, "disposition": disposition, "reason": reason,
                  "task_basis": task_basis, "source_id": mapping[block_id].get("source_id"),
                  "paragraph_id": mapping[block_id].get("paragraph_id")}
        if disposition == "translate":
            included.add(block_id)
        elif disposition in {"exclude", "excluded"}:
            if not reason or not task_basis:
                errors.append(f"{location}: exclusion needs a reason and an explicit task_basis")
            record["disposition"] = "excluded"
            excluded.append(record)
        elif disposition in {"unresolved", "partial"}:
            if not reason:
                errors.append(f"{location}: unresolved block needs a reason")
            record["disposition"] = "unresolved"
            unresolved.append(record)
            errors.append(f"coverage: unresolved source block {block_id}: {reason or 'no reason supplied'}")
        else:
            errors.append(f"{location}: disposition must be translate, excluded or unresolved")
    for block_id in mapping:
        if block_id not in seen:
            errors.append(f"coverage ledger: no disposition for source block {block_id}")
    return included, excluded, unresolved, [], errors


def audit(manifest, draft, segments, coverage=None):
    mapping = source_map(manifest)
    included, excluded, unresolved, _, coverage_errors = coverage_of(coverage, mapping)
    errors, warnings, checks = list(coverage_errors), [], []
    seen = set()
    for index, segment in enumerate(segments):
        location = f"segments[{index}]"
        if not isinstance(segment, dict):
            errors.append(f"{location}: not an object")
            continue
        block_id = segment.get("block_id")
        block = mapping.get(block_id)
        if not block:
            errors.append(f"{location}: unknown block_id {block_id!r}")
            continue
        if coverage is not None and block_id not in included:
            errors.append(f"{location}: translated block is not marked translate in the coverage ledger: {block_id}")
        if block_id in seen:
            errors.append(f"{location}: duplicate source block {block_id}")
        seen.add(block_id)
        source = segment.get("source_text", block.get("text", ""))
        target = segment.get("translation", segment.get("translated_text", ""))
        if normalized(source) != normalized(block.get("text", "")):
            errors.append(f"{location}: source_text differs from its real source block")
        if not str(target).strip():
            errors.append(f"{location}: empty translation")
            continue
        source = str(source)
        target = str(target)
        for name, pattern in (("numbers", NUMBER), ("math", MATH),
                              ("units", UNIT), ("identifiers_and_urls", PROTECTED)):
            omitted = missing(pattern, source, target)
            if omitted:
                errors.append(f"{location}: omitted {name}: {omitted}")
        for name, pattern in (("citations", CITATION), ("cross_references", REFERENCE)):
            omitted = missing(pattern, source, target)
            if omitted:
                warnings.append(f"{location}: localized or omitted {name} requires Agent review: {omitted}")
        checks.append({"block_id": block_id, "source_id": block.get("source_id"),
                       "paragraph_id": block.get("paragraph_id"), "page": block.get("page"),
                       "mechanical_token_check": "performed",
                       "semantic_fidelity": "requires Agent review"})
    for block_id in included:
        if block_id not in seen:
            errors.append(f"coverage: source block not translated or explicitly excluded: {block_id}")
    glossary = draft.get("result", {}).get("glossary", []) if isinstance(draft.get("result"), dict) else []
    glossary_rows = []
    glossary_variants = []
    for item in glossary if isinstance(glossary, list) else []:
        if not isinstance(item, dict):
            continue
        term = str(item.get("term", item.get("source_term", "")))
        chosen = str(item.get("translation", item.get("chosen_form", item.get("target_term", ""))))
        if not term or not chosen:
            warnings.append("glossary: an entry has an empty source or chosen target form")
            continue
        affected = [segment for segment in segments if isinstance(segment, dict)
                    and term.lower() in str(segment.get("source_text", mapping.get(segment.get("block_id"), {}).get("text", ""))).lower()]
        absent = [segment.get("block_id") for segment in affected if chosen not in str(segment.get("translation", segment.get("translated_text", "")))]
        if absent:
            permitted = item.get("variant_blocks", {})
            if isinstance(permitted, dict) and all(str(permitted.get(block_id, "")).strip()
                                                   and term.lower() in str(mapping.get(block_id, {}).get("text", "")).lower()
                                                   for block_id in absent):
                glossary_variants.append({"term": term, "chosen_target": chosen,
                                          "blocks": {block_id: permitted[block_id] for block_id in absent}})
            else:
                errors.append(f"glossary {term!r}: chosen form absent in {absent}; add the chosen target or an explicit variant_blocks reason tied to real occurrences")
        if not affected:
            warnings.append(f"glossary {term!r}: no exact source occurrence in the translated scope; check spelling, inflection or supplied glossary provenance")
        glossary_rows.append({"source_term": term, "chosen_target": chosen,
                              "basis": item.get("basis", item.get("rationale", "")),
                              "first_block_id": affected[0].get("block_id") if affected else None,
                              "variant_reason": item.get("variant_reason", ""),
                              "occurrences": len(affected), "possible_variant_blocks": absent})
    ledger = {"scope_block_count": len(included), "excluded": excluded,
              "unresolved": unresolved, "semantic_scope_review": "required from Agent; reasons are not judged by this script"}
    ledger["approved_glossary_variants"] = glossary_variants
    return errors, warnings, checks, glossary_rows, ledger


def write_markdown(path, segments, mapping):
    lines = ["# Source-aligned translation", "",
             "Generated from the Agent's translation draft; semantic fidelity requires Agent review.", ""]
    for index, segment in enumerate(segments, 1):
        if not isinstance(segment, dict):
            continue
        block = mapping.get(segment.get("block_id"), {})
        source = segment.get("source_text", block.get("text", ""))
        lines.extend([f"## Segment {index}", "",
                      f"- Block: `{segment.get('block_id', '')}`",
                      f"- Source ID: `{segment.get('source_id', block.get('source_id'))}`",
                      f"- Paragraph ID: `{segment.get('paragraph_id', block.get('paragraph_id'))}`",
                      f"- Page: `{segment.get('page', block.get('page'))}`", "",
                      "**Source**", "", str(source), "", "**Translation**", "",
                      str(segment.get("translation", segment.get("translated_text", ""))) or "[UNTRANSLATED]", ""])
    Path(path).write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--draft", required=True)
    parser.add_argument("--segments-json", help="Optional explicit segment array for contract-specific result fields")
    parser.add_argument("--coverage-json", help="Task-scoped ledger: every real block marked translate, excluded (reason + task_basis), or unresolved")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--allow-partial", action="store_true", help="Save an honest partial result; never claim complete coverage")
    parser.add_argument("--finalize", action="store_true")
    args = parser.parse_args()
    manifest, draft = read_json(args.manifest), read_json(args.draft)
    segments = segments_of(draft, args.segments_json)
    coverage = read_json(args.coverage_json) if args.coverage_json else None
    errors, warnings, checks, glossary, ledger = audit(manifest, draft, segments, coverage)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    write_markdown(output / "translation.md", segments, source_map(manifest))
    with (output / "glossary.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["source_term", "chosen_target", "basis", "first_block_id", "variant_reason", "occurrences", "possible_variant_blocks"])
        writer.writeheader()
        writer.writerows(glossary)
    failed = bool(errors)
    report = {"status": "issues_found" if failed else "mechanical_checks_complete",
              "draft_status": draft.get("status"),
              "completion_status": draft.get("status"),
              "case_id": manifest.get("case_id"), "source_block_count": len(source_map(manifest)),
              "translated_block_count": len(checks), "errors": errors, "warnings": warnings,
              "coverage": ledger,
              "segment_checks": checks, "semantic_review": "not performed by this script",
              "partial_saved": bool(failed and args.allow_partial)}
    write_json(output / "translation_review.json", report)
    if args.finalize and (not failed or args.allow_partial):
        final_draft = dict(draft)
        if failed:
            final_draft["status"] = "partial"
            final_draft["uncertainties"] = list(draft.get("uncertainties", [])) + [
                {"field": "translation_coverage" if error.startswith(("coverage", "segments")) else "translation_review",
                 "reason": error,
                 "action": "Repair this specific source alignment, protected content, glossary or scope issue before claiming full translation."}
                for error in errors]
        final_path = output / "semantic_draft.audited.json"
        write_json(final_path, final_draft)
        validation = finalize(Path(args.manifest), final_path, output)
        report["finalizer_status"] = validation["status"]
        write_json(output / "translation_review.json", report)
        if validation["status"] == "failed":
            return 2
    print(json.dumps({"status": report["status"], "errors": len(errors), "warnings": len(warnings)}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
