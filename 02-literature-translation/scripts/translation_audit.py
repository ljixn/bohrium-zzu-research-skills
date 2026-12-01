#!/usr/bin/env python3
"""Audit complete source-aligned translations and save editable deliverables.

The Agent supplies translations and semantic judgments; this tool never
translates text or treats matching tokens as proof of semantic fidelity.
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
from finalize import contract_fields, finalize
from materials import normalized, source_map

SIGN = r"+\-\u2212\u207a\u207b"
NUMBER = re.compile(
    rf"(?<![A-Za-z0-9_])[{SIGN}]?(?:(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?|\.\d+)"
    rf"(?:[eE][{SIGN}]?\d+)?[%‰‱]?(?![A-Za-z0-9_])"
)
SUPERSCRIPT = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ]+")
SUBSCRIPT = re.compile(r"[₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎]+")
MATH = re.compile(
    r"\$\$.*?\$\$|\$[^$\n]+\$|\\\(.+?\\\)|\\\[.+?\\\]|"
    r"\\(?:begin|end)\{[^}]+\}|\\[A-Za-z]+(?:\{[^{}]*\})?",
    re.DOTALL,
)
# A plain Unicode/ASCII equation is protected in addition to delimited TeX.
ATOM = (
    r"(?:\\[A-Za-z]+(?:\{[^{}\n]*\})?|[A-Za-zΑ-Ωα-ωϐ-Ͽ]+|\d+(?:\.\d+)?)"
    r"(?:[_^](?:\{[^{}\n]*\}|\\?[A-Za-z0-9Α-Ωα-ω]+)|[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻₀-₉₊₋])*"
)
EQUATION = re.compile(
    rf"(?<![\w]){ATOM}(?:\s*(?:\+|−|\*|/|·|×)\s*{ATOM})*"
    rf"\s*(?:=|≈|≠|≤|≥|∝)\s*[+\-−]?\s*{ATOM}"
    rf"(?:\s*(?:\+|−|\*|/|·|×)\s*[+\-−]?\s*{ATOM})*"
)
GREEK_AND_MATH = re.compile(
    r"[Α-Ωα-ωϐ-Ͽℏℓ∞∂∆∇∑∏∫√±−×÷≈≠≤≥∝→←↔⇒⇔∈∉⊂⊆∪∩]"
)
CITATION = re.compile(r"\[(?:\d+[-–,;\s]*)+\]|\([^()]*?\b(?:19|20)\d{2}[a-z]?\b[^()]*?\)")
REFERENCE = re.compile(r"\b(?:fig(?:ure)?s?|tables?|equations?|sections?)\s*\.?\s*[A-Za-z]?\d+[A-Za-z]?\b", re.I)
BASE_UNIT = (
    r"(?:°[CFK]|℃|℉|Å|Å|(?:m|k|M|G)?Ω|"
    r"(?:n|p|u|µ|μ|m|c|k)?(?:mol|g|L|m|s|Hz|Pa|eV|V|A|W|J|N|bar)|"
    r"min|h|Hz|kHz|MHz|GHz|Pa|kPa|MPa|eV|keV|MeV|K|V|mV|A|mA|W|kW|J|kJ)"
)
UNIT = re.compile(
    rf"(?:(?<![\w])|(?<=\d))(?:{BASE_UNIT})(?:\s*(?:/|·)\s*(?:{BASE_UNIT}))?"
    rf"(?:[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+)?(?![\w])"
)
PROTECTED = re.compile(
    r"https?://[^\s<>()]+|\b(?:doi|arxiv)\s*:\s*\S+|"
    r"\b(?:10\.\d{4,9}/\S+|(?:19|20)\d{2}\.\d{4,5}(?:v\d+)?)\b",
    re.I,
)
GLOSSARY_FIELDS = (
    "glossary", "terminology", "terms", "term_table", "terminology_table",
    "glossary_entries", "terminology_entries", "bilingual_glossary",
    "bilingual_terminology", "bilingual_terms", "term_mapping", "term_mappings",
    "terminology_list", "bilingual_terminology_list", "terminology_glossary",
    "glossaryEntries", "terminologyEntries", "terminologyTable",
    "bilingualTerms", "termMapping", "termMappings",
)
SOURCE_ALIASES = (
    "term", "source_term", "sourceTerm", "source", "english", "english_term",
    "englishTerm", "en", "source_language_term",
)
TARGET_ALIASES = (
    "translation", "chosen_form", "chosenForm", "target_term", "targetTerm", "target",
    "chinese", "chinese_term", "chineseTerm", "zh", "preferred_translation",
    "preferredTranslation", "preferred_term", "preferredTarget", "target_language_term",
)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def tokens(pattern, text):
    return Counter(
        match.group(0).rstrip(".,;:!?。！？") if pattern is PROTECTED else match.group(0)
        for match in pattern.finditer(text)
    )


def unit_tokens(text):
    """Protect quantity units without treating an English article as ampere."""
    found = Counter()
    for match in UNIT.finditer(text):
        token = match.group(0)
        if token in {"A", "K", "V", "W", "J", "N", "L", "m", "s", "g", "h"}:
            if not re.search(r"\d\s*$", text[:match.start()]):
                continue
        found[token] += 1
    return found


def missing(pattern, source, target):
    return list((tokens(pattern, source) - tokens(pattern, target)).elements())


def added(pattern, source, target):
    return list((tokens(pattern, target) - tokens(pattern, source)).elements())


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
        if not isinstance(block_id, str) or block_id not in mapping:
            errors.append(f"{location}: unknown block_id {block_id!r}")
            continue
        disposition = entry.get("disposition", entry.get("status"))
        if block_id in seen:
            errors.append(f"{location}: duplicate ledger entry for {block_id}")
            continue
        seen.add(block_id)
        reason = str(entry.get("reason", "")).strip()
        task_basis = str(entry.get("task_basis", entry.get("task_reference", ""))).strip()
        record = {
            "block_id": block_id, "disposition": disposition, "reason": reason,
            "task_basis": task_basis, "source_id": mapping[block_id].get("source_id"),
            "paragraph_id": mapping[block_id].get("paragraph_id"),
        }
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


def term_pattern(term):
    """Literal phrase matching with word edges: cat does not match Catalyst."""
    term = str(term).strip()
    if not term:
        return None
    body = r"\s+".join(re.escape(part) for part in re.split(r"\s+", term))
    # ASCII word edges prevent cat/Catalyst false positives. Chinese and other
    # scripts without inter-word spaces must remain searchable as exact phrases.
    left = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", term[0]) else ""
    right = r"(?![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", term[-1]) else ""
    return re.compile(left + body + right, re.IGNORECASE)


def term_occurs(term, text):
    pattern = term_pattern(term)
    return bool(pattern and pattern.search(str(text)))


def first_alias(item, aliases):
    for key in aliases:
        if key in item:
            return item[key]
    return ""


def glossary_items(manifest, draft, errors):
    """Read the glossary under a field actually declared by the case contract."""
    result = draft.get("result", {})
    if not isinstance(result, dict):
        return []
    declared = set(contract_fields(manifest.get("output_contract")))
    declared_glossaries = [key for key in GLOSSARY_FIELDS if key in declared]
    keys = declared_glossaries or [key for key in GLOSSARY_FIELDS if key in result]
    entries = []
    for key in keys:
        value = result.get(key)
        if value is None and key in declared:
            errors.append(f"contract glossary field {key!r} is missing")
            continue
        if isinstance(value, dict):
            nested = next((value[key] for key in ("entries", "items", "terms") if isinstance(value.get(key), list)), None)
            if nested is not None:
                value = nested
            else:
                # A direct source->target mapping is an unambiguous glossary alias.
                value = [{"source_term": source, "target_term": target} for source, target in value.items()]
        if not isinstance(value, list):
            errors.append(f"glossary field {key!r} must be an array or source-to-target object")
            continue
        for index, item in enumerate(value):
            if not isinstance(item, dict):
                errors.append(f"glossary {key}[{index}]: entry must be an object")
                continue
            entries.append((key, index, item))
    # Some contracts use parallel English/source and Chinese/target arrays.
    source_keys = [key for key in ("english_terms", "source_terms") if key in declared and key in result]
    target_keys = [key for key in ("chinese_terms", "target_terms") if key in declared and key in result]
    if source_keys or target_keys:
        if len(source_keys) != 1 or len(target_keys) != 1:
            errors.append("parallel contract terminology needs exactly one source_terms/english_terms and one target_terms/chinese_terms array")
        else:
            source_values, target_values = result[source_keys[0]], result[target_keys[0]]
            if not isinstance(source_values, list) or not isinstance(target_values, list):
                errors.append("parallel contract terminology fields must both be arrays")
            elif len(source_values) != len(target_values):
                errors.append("parallel contract terminology arrays have different lengths")
            else:
                entries.extend(
                    (f"{source_keys[0]}/{target_keys[0]}", index,
                     {"source_term": source, "target_term": target})
                    for index, (source, target) in enumerate(zip(source_values, target_values))
                )
    return entries


def audit(manifest, draft, segments, coverage=None):
    mapping = source_map(manifest)
    included, excluded, unresolved, _, coverage_errors = coverage_of(coverage, mapping)
    errors, warnings, checks = list(coverage_errors), [], []
    ledger = {
        "scope_block_count": len(included), "excluded": excluded, "unresolved": unresolved,
        "translated_block_ids": sorted(included),
        "semantic_scope_review": "required from Agent; reasons are not judged by this script",
    }
    if not isinstance(segments, list):
        errors.append("segments must be an array of source-aligned objects")
        ledger["approved_glossary_variants"] = []
        return errors, warnings, checks, [], ledger
    seen = set()
    valid_segments = []
    for index, segment in enumerate(segments):
        location = f"segments[{index}]"
        if not isinstance(segment, dict):
            errors.append(f"{location}: not an object")
            continue
        block_id = segment.get("block_id")
        if not isinstance(block_id, str):
            errors.append(f"{location}: block_id must be a string")
            continue
        block = mapping.get(block_id)
        if not block:
            errors.append(f"{location}: unknown block_id {block_id!r}")
            continue
        if coverage is not None and block_id not in included:
            errors.append(f"{location}: translated block is not marked translate in the coverage ledger: {block_id}")
        if block_id in seen:
            errors.append(f"{location}: duplicate source block {block_id}")
        else:
            valid_segments.append(segment)
        seen.add(block_id)
        source = segment.get("source_text", block.get("text", ""))
        target = segment.get("translation", segment.get("translated_text", ""))
        if normalized(source) != normalized(block.get("text", "")):
            errors.append(f"{location}: source_text differs from its real source block")
        if not isinstance(target, str):
            errors.append(f"{location}: translation must be a string")
            continue
        if not target.strip():
            errors.append(f"{location}: empty translation")
            continue
        source = str(source)
        local_error_start = len(errors)
        for name, pattern in (
            ("numbers", NUMBER), ("superscripts", SUPERSCRIPT), ("subscripts", SUBSCRIPT),
            ("math", MATH), ("equations", EQUATION),
            ("greek_and_math_symbols", GREEK_AND_MATH),
            ("identifiers_and_urls", PROTECTED),
        ):
            omitted = missing(pattern, source, target)
            if omitted:
                errors.append(f"{location}: omitted {name}: {omitted}")
        omitted_units = list((unit_tokens(source) - unit_tokens(target)).elements())
        if omitted_units:
            errors.append(f"{location}: omitted units: {omitted_units}")
        extra_numbers = added(NUMBER, source, target)
        if extra_numbers:
            errors.append(f"{location}: target-added numbers require correction or explicit source evidence: {extra_numbers}")
        for name, pattern in (("superscripts", SUPERSCRIPT), ("subscripts", SUBSCRIPT)):
            extra = added(pattern, source, target)
            if extra:
                errors.append(f"{location}: target-added numeric {name} require correction or explicit source evidence: {extra}")
        for name, pattern in (("citations", CITATION), ("cross_references", REFERENCE)):
            omitted = missing(pattern, source, target)
            if omitted:
                warnings.append(f"{location}: localized or omitted {name} requires Agent review: {omitted}")
        checks.append({
            "block_id": block_id, "source_id": block.get("source_id"),
            "paragraph_id": block.get("paragraph_id"), "page": block.get("page"),
            "mechanical_token_check": "performed",
            "mechanical_errors": errors[local_error_start:],
            "semantic_checks": segment.get("semantic_checks"),
            "semantic_fidelity": "requires Agent review",
        })
    for block_id in included:
        if block_id not in seen:
            errors.append(f"coverage: source block not translated or explicitly excluded: {block_id}")
    glossary_rows, glossary_variants = [], []
    for field, index, item in glossary_items(manifest, draft, errors):
        term_value = first_alias(item, SOURCE_ALIASES)
        chosen_value = first_alias(item, TARGET_ALIASES)
        if not isinstance(term_value, str) or not isinstance(chosen_value, str) or not term_value.strip() or not chosen_value.strip():
            errors.append(f"glossary {field}[{index}]: a non-empty source and chosen target term are required")
            continue
        term, chosen = term_value.strip(), chosen_value.strip()
        affected = []
        for segment in valid_segments:
            block_id = segment.get("block_id")
            if block_id not in included:
                continue
            source_text = mapping.get(block_id, {}).get("text", "")
            if term_occurs(term, source_text):
                affected.append(segment)
        absent = [
            segment.get("block_id") for segment in affected
            if not term_occurs(chosen, str(segment.get("translation", segment.get("translated_text", ""))))
        ]
        if absent:
            permitted = item.get("variant_blocks", item.get("variants", {}))
            if isinstance(permitted, dict) and all(
                str(permitted.get(block_id, "")).strip()
                and term_occurs(term, str(mapping.get(block_id, {}).get("text", "")))
                for block_id in absent
            ):
                glossary_variants.append({
                    "term": term, "chosen_target": chosen,
                    "blocks": {block_id: permitted[block_id] for block_id in absent},
                })
            else:
                errors.append(
                    f"glossary {term!r}: chosen form absent in {absent}; add the chosen target or an explicit variant_blocks reason tied to real occurrences"
                )
        if not affected:
            warnings.append(
                f"glossary {term!r}: no whole-term source occurrence in the translated scope; check spelling, inflection or supplied glossary provenance"
            )
        glossary_rows.append({
            "source_term": term, "chosen_target": chosen,
            "basis": item.get("basis", item.get("rationale", "")),
            "first_block_id": affected[0].get("block_id") if affected else None,
            "variant_reason": item.get("variant_reason", ""),
            "occurrences": len(affected), "possible_variant_blocks": absent,
            "contract_field": field,
        })
    ledger["approved_glossary_variants"] = glossary_variants
    return errors, warnings, checks, glossary_rows, ledger


def write_markdown(path, segments, mapping):
    lines = [
        "# Source-aligned translation", "",
        "Generated from the Agent's translation draft; semantic fidelity requires Agent review.", "",
    ]
    if not isinstance(segments, list):
        segments = []
    for index, segment in enumerate(segments, 1):
        if not isinstance(segment, dict):
            continue
        block = mapping.get(segment.get("block_id"), {})
        source = segment.get("source_text", block.get("text", ""))
        target = segment.get("translation", segment.get("translated_text", ""))
        lines.extend([
            f"## Segment {index}", "", f"- Block: `{segment.get('block_id', '')}`",
            f"- Source ID: `{segment.get('source_id', block.get('source_id'))}`",
            f"- Paragraph ID: `{segment.get('paragraph_id', block.get('paragraph_id'))}`",
            f"- Page: `{segment.get('page', block.get('page'))}`", "",
            "**Source**", "", str(source), "", "**Translation**", "",
            str(target) if isinstance(target, str) and target.strip() else "[UNTRANSLATED]", "",
        ])
    Path(path).write_text("\n".join(lines), encoding="utf-8", newline="\n")


def semantic_checks_of(draft, existing, case_id=None):
    result = draft.get("result", {}) if isinstance(draft, dict) else {}
    current_case = case_id
    candidates = [
        draft.get("semantic_checks") if isinstance(draft, dict) else None,
        result.get("semantic_checks") if isinstance(result, dict) else None,
        result.get("review", {}).get("semantic_checks")
        if isinstance(result, dict) and isinstance(result.get("review"), dict) else None,
    ]
    if isinstance(existing, dict) and existing.get("case_id") == current_case:
        candidates.append(existing.get("semantic_checks"))
    return next((value for value in candidates if value is not None), None)


def write_glossary(path, rows):
    with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "source_term", "chosen_target", "basis", "first_block_id", "variant_reason",
            "occurrences", "possible_variant_blocks", "contract_field",
        ])
        writer.writeheader()
        writer.writerows(rows)


def stale_success_exists(output):
    for name in ("validation.json", "result.json"):
        try:
            value = read_json(output / name)
            if isinstance(value, dict) and value.get("status") == "success":
                return True
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
    return False


def failure_finalization(manifest_path, output):
    """Use the shared finalizer to replace any stale successful final result."""
    try:
        return finalize(Path(manifest_path), None, output)
    except Exception as exc:
        # A missing/malformed manifest can prevent even the shared failure writer.
        failure = {
            "case_id": None, "status": "failed", "result": None, "sources": [],
            "uncertainties": [{"field": "manifest", "reason": f"{type(exc).__name__}: {exc}"}],
            "change_log": [{"action": "invalidate_stale_success"}],
        }
        write_json(output / "result.json", failure)
        validation = {"status": "failed", "case_id": None, "errors": failure["uncertainties"]}
        write_json(output / "validation.json", validation)
        return validation


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--draft", required=True)
    parser.add_argument("--segments-json", help="Optional explicit segment array for contract-specific result fields")
    parser.add_argument("--coverage-json", help="Task-scoped ledger: every real block marked translate, excluded (reason + task_basis), or unresolved")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--allow-partial", action="store_true", help="Save an honest partial result; never claim complete coverage")
    parser.add_argument("--finalize", action="store_true")
    args = parser.parse_args(argv)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    existing = {}
    try:
        candidate = read_json(output / "translation_review.json")
        if isinstance(candidate, dict):
            existing = candidate
    except (OSError, UnicodeError, json.JSONDecodeError):
        existing = {}
    draft, manifest, segments = {}, {}, []
    try:
        manifest = read_json(args.manifest)
        draft = read_json(args.draft)
        if not isinstance(manifest, dict) or not isinstance(draft, dict):
            raise ValueError("manifest and draft must each be one JSON object")
        segments = segments_of(draft, args.segments_json)
        coverage = read_json(args.coverage_json) if args.coverage_json else None
        if coverage is not None:
            write_json(output / "coverage.json", coverage)
        errors, warnings, checks, glossary, ledger = audit(manifest, draft, segments, coverage)
        if draft.get("status") not in {"success", "partial", "failed"}:
            errors.append("draft status must be success, partial or failed")
        write_markdown(output / "translation.md", segments, source_map(manifest))
        write_glossary(output / "glossary.csv", glossary)
        incomplete = draft.get("status") != "success"
        report = {
            "status": "issues_found" if errors else "partial" if incomplete else "mechanical_checks_complete",
            "draft_status": draft.get("status"), "completion_status": draft.get("status"),
            "case_id": manifest.get("case_id"), "source_block_count": len(source_map(manifest)),
            "segment_record_count": len(segments) if isinstance(segments, list) else 0,
            "translated_block_count": len({check["block_id"] for check in checks}),
            "errors": errors, "warnings": warnings, "coverage": ledger,
            "segment_checks": checks, "semantic_checks": semantic_checks_of(draft, existing, manifest.get("case_id")),
            "semantic_review": "preserved from Agent when supplied; not performed by this script",
            "partial_saved": bool((errors or incomplete) and args.allow_partial),
        }
        write_json(output / "translation_review.json", report)
        if not args.finalize and (errors or incomplete) and stale_success_exists(output):
            validation = failure_finalization(args.manifest, output)
            report["finalizer_status"] = validation.get("status", "failed")
            report["stale_success_invalidated"] = True
            write_json(output / "translation_review.json", report)
        if args.finalize:
            final_draft = dict(draft)
            if errors or incomplete:
                final_draft["status"] = "partial" if args.allow_partial and draft.get("status") != "failed" else "failed"
                final_draft["uncertainties"] = list(draft.get("uncertainties", [])) + [
                    {
                        "field": "translation_coverage" if error.startswith(("coverage", "segments")) else "translation_review",
                        "reason": error,
                        "action": "Repair this specific source alignment, protected content, glossary or scope issue before claiming full translation.",
                    }
                    for error in errors
                ]
                if not errors and incomplete:
                    final_draft["uncertainties"] = list(draft.get("uncertainties", []))
            final_path = output / "semantic_draft.audited.json"
            write_json(final_path, final_draft)
            validation = finalize(Path(args.manifest), final_path, output)
            report["finalizer_status"] = validation["status"]
            write_json(output / "translation_review.json", report)
            if validation["status"] == "failed":
                return 2
        print(json.dumps({"status": report["status"], "errors": len(errors), "warnings": len(warnings)}, ensure_ascii=False))
        return 1 if errors or incomplete else 0
    except Exception as exc:
        # CLI input/audit failures must not traceback or leave a stale passing review.
        message = f"Cannot audit translation: {type(exc).__name__}: {exc}"
        try:
            if isinstance(segments, list) and segments and isinstance(manifest, dict):
                write_markdown(output / "translation.md", segments, source_map(manifest))
            elif not (output / "translation.md").exists():
                (output / "translation.md").write_text(
                    "# Translation unavailable\n\nStatus: `failed`. No valid Agent translation draft was readable.\n",
                    encoding="utf-8",
                )
            if not (output / "glossary.csv").exists():
                write_glossary(output / "glossary.csv", [])
            report = {
                "status": "failed", "draft_status": draft.get("status") if isinstance(draft, dict) else None,
                "case_id": manifest.get("case_id") if isinstance(manifest, dict) else None,
                "errors": [message], "warnings": [], "semantic_checks": semantic_checks_of(
                     draft, existing, manifest.get("case_id") if isinstance(manifest, dict) else None),
                "semantic_review": "not performed by this script", "partial_saved": bool(segments),
            }
            if args.finalize or stale_success_exists(output):
                validation = failure_finalization(args.manifest, output)
                report["finalizer_status"] = validation.get("status", "failed")
                report["stale_success_invalidated"] = True
            write_json(output / "translation_review.json", report)
        except Exception as write_exc:
            report = {"status": "failed", "errors": [message, f"Could not save partial artifacts: {type(write_exc).__name__}: {write_exc}"]}
            write_json(output / "translation_review.json", report)
        print(json.dumps(report, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
