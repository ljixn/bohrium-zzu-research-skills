#!/usr/bin/env python3
"""Audit source-aligned Agent translations and save editable deliverables.

The Agent supplies translations and semantic judgments. This tool checks source
coverage, alignment and protected tokens; it never translates text or treats
mechanical matches as proof of meaning.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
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
ATOM = (
    r"(?:\\[A-Za-z]+(?:\{[^{}\n]*\})?|[A-Za-zΑ-Ωα-ωϐ-Ͽ]+|\d+(?:\.\d+)?)"
    r"(?:[_^](?:\{[^{}\n]*\}|\\?[A-Za-z0-9Α-Ωα-ω]+)|[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻₀-₉₊₋])*"
)
EQUATION = re.compile(
    rf"(?<![\w]){ATOM}(?:\s*(?:\+|−|\*|/|·|×)\s*{ATOM})*"
    rf"\s*(?:=|≈|≠|≤|≥|∝)\s*[+\-−]?\s*{ATOM}"
    rf"(?:\s*(?:\+|−|\*|/|·|×)\s*[+\-−]?\s*{ATOM})*"
)
GREEK_AND_MATH = re.compile(r"[Α-Ωα-ωϐ-Ͽℏℓ∞∂∆∇∑∏∫√±−×÷≈≠≤≥∝→←↔⇒⇔∈∉⊂⊆∪∩]")
CITATION = re.compile(r"[\[［【](?:\d+[-–,;\s]*)+[\]］】]|\([^()]*?\b(?:19|20)\d{2}[a-z]?\b[^()]*?\)")
REFERENCE = re.compile(r"\b(?:fig(?:ure)?s?|tables?|equations?|sections?)\s*\.?\s*[A-Za-z]?\d+[A-Za-z]?\b", re.I)
PERCENT_POINT = re.compile(r"(?<![A-Za-z0-9_])([+-]?(?:\d+(?:\.\d+)?))\s*%?\s*(?:point|points|个百分点)", re.I)
PERCENT_POINT_CONFLICT = re.compile(r"(?<![A-Za-z0-9_])[+-]?(?:\d+(?:\.\d+)?)\s*%\s*个百分点")
BASE_UNIT = (
    r"(?:°[CFK]|℃|℉|Å|Å|(?:m|k|M|G)?Ω|"
    r"(?:n|p|u|µ|μ|m|c|k)?(?:mol|g|L|m|s|Hz|Pa|eV|V|A|W|J|N|bar)|"
    r"min|h|Hz|kHz|MHz|GHz|Pa|kPa|MPa|eV|keV|MeV|K|V|mV|A|mA|W|kW|J|kJ)"
)
UNIT = re.compile(
    rf"(?:(?<![A-Za-z0-9_])|(?<=\d))(?:{BASE_UNIT})(?:\s*(?:/|·)\s*(?:{BASE_UNIT}))?"
    rf"(?:[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]+)?(?![A-Za-z0-9_])"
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
SEMANTIC_FIELDS = ("meaning", "negation", "qualifiers", "coreference", "logical_relations")
SEMANTIC_PASS = {"pass", "not_applicable"}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def tokens(pattern, text):
    return Counter(
        match.group(0).rstrip(".,;:!?。！？") if pattern is PROTECTED else match.group(0)
        for match in pattern.finditer(str(text))
    )


def normalize_percentage_points(text):
    """Treat '% point' and '个百分点' as the same numeric relation."""
    return PERCENT_POINT.sub(lambda match: match.group(1), str(text))


def unit_tokens(text):
    """Protect quantity units without treating an English article as ampere."""
    found = Counter()
    for match in UNIT.finditer(str(text)):
        token = match.group(0)
        if token in {"A", "K", "V", "W", "J", "N", "L", "m", "s", "g", "h"}:
            if not re.search(r"\d\s*$", str(text)[:match.start()]):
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
    """Reconcile every prepared source block without silently dropping material."""
    if coverage is None:
        return set(mapping), [], [], []
    entries = coverage.get("blocks", coverage.get("entries", coverage)) if isinstance(coverage, dict) else coverage
    errors, excluded, unresolved = [], [], []
    included, seen = set(), set()
    if not isinstance(entries, list):
        return set(), [], [], ["coverage ledger must be an array or an object containing blocks"]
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
        reason_value = entry.get("reason", "")
        task_basis_value = entry.get("task_basis", entry.get("task_reference", ""))
        reason = reason_value.strip() if isinstance(reason_value, str) else ""
        task_basis = task_basis_value.strip() if isinstance(task_basis_value, str) else ""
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
    return included, excluded, unresolved, errors


def term_pattern(term):
    """Match literal phrases with ASCII word edges and flexible whitespace."""
    term = str(term).strip()
    if not term:
        return None
    body = r"\s+".join(re.escape(part) for part in re.split(r"\s+", term))
    left = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", term[0]) else ""
    right = r"(?![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", term[-1]) else ""
    return re.compile(left + body + right, re.IGNORECASE)


def term_matches(term, text):
    pattern = term_pattern(term)
    return list(pattern.finditer(str(text))) if pattern else []


def term_occurs(term, text):
    return bool(term_matches(term, text))


def first_alias(item, aliases):
    for key in aliases:
        if key in item:
            return item[key]
    return ""


def glossary_items(manifest, draft, errors):
    """Read glossary data under a declared contract alias or the fallback key."""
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
                value = [{"source_term": source, "target_term": target} for source, target in value.items()]
        if not isinstance(value, list):
            errors.append(f"glossary field {key!r} must be an array or source-to-target object")
            continue
        for index, item in enumerate(value):
            if not isinstance(item, dict):
                errors.append(f"glossary {key}[{index}]: entry must be an object")
                continue
            entries.append((key, index, item))
    source_keys = [key for key in ("english_terms", "source_terms") if key in declared and key in result]
    target_keys = [key for key in ("chinese_terms", "target_terms") if key in declared and key in result]
    if source_keys or target_keys:
        if len(source_keys) != 1 or len(target_keys) != 1:
            errors.append("parallel contract terminology needs exactly one source and one target array")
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


def reviewed_exceptions(segment, code, source):
    """Return token-specific, source-grounded explanations for added content."""
    resolutions = []
    for item in segment.get("review_resolutions", []):
        if not isinstance(item, dict) or item.get("code") != code:
            continue
        reason = str(item.get("reason", "")).strip()
        quote = str(item.get("source_quote", "")).strip()
        tokens_value = item.get("tokens")
        if (reason and quote and normalized(quote) in normalized(source)
                and isinstance(tokens_value, list) and tokens_value
                and all(isinstance(token, str) and token for token in tokens_value)):
            resolutions.append({"code": code, "reason": reason, "source_quote": quote, "tokens": tokens_value})
    return resolutions


def semantic_status(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get("status")
    return None


def audit(manifest, draft, segments, coverage=None):
    mapping = source_map(manifest)
    included, excluded, unresolved, coverage_errors = coverage_of(coverage, mapping)
    errors, warnings, checks, review_items = list(coverage_errors), [], [], []
    for material in manifest.get("materials", []):
        if material.get("type") != "pdf":
            continue
        required_pdf_blocks = [block for block in material.get("blocks", [])
                               if block.get("block_id") in included]
        if required_pdf_blocks and any(block.get("reading_order_status") != "agent_reviewed"
                                       for block in required_pdf_blocks):
            review_items.append({
                "code": "pdf_layout_review_required", "source_file": material.get("path"),
                "action": "Inspect real page previews and apply a complete hash-bound Agent layout review before claiming success.",
            })
    ledger = {
        "scope_block_count": len(included), "excluded": excluded, "unresolved": unresolved,
        "translated_block_ids": [], "semantic_scope_review": "Agent reviews exclusion reasons",
        "approved_glossary_variants": [],
    }
    if not isinstance(segments, list):
        errors.append("segments must be an array of source-aligned objects")
        return errors, warnings, checks, [], ledger, review_items, {}
    seen_units, grouped = set(), defaultdict(list)
    valid_segments = []
    for index, segment in enumerate(segments):
        location = f"segments[{index}]"
        if not isinstance(segment, dict):
            errors.append(f"{location}: not an object")
            continue
        block_id = segment.get("block_id")
        block = mapping.get(block_id)
        if not isinstance(block_id, str) or block is None:
            errors.append(f"{location}: unknown block_id {block_id!r}")
            continue
        unit_id = str(segment.get("unit_id") or block_id)
        location = f"segments[{index}]({unit_id})"
        if unit_id in seen_units:
            errors.append(f"{location}: duplicate unit_id {unit_id!r}")
            continue
        seen_units.add(unit_id)
        if coverage is not None and block_id not in included:
            errors.append(f"{location}: translated block is not marked translate: {block_id}")
        grouped[block_id].append(segment)
        valid_segments.append(segment)
        source = segment.get("source_text", block.get("text", ""))
        target = segment.get("translation", segment.get("translated_text", ""))
        if not isinstance(source, str) or not isinstance(target, str):
            errors.append(f"{location}: source_text and translation must be strings")
            continue
        if not target.strip():
            errors.append(f"{location}: empty translation")
        start, end = segment.get("source_start"), segment.get("source_end")
        if start is not None or end is not None:
            if not isinstance(start, int) or not isinstance(end, int) or start < 0 or end < start or end > len(block.get("text", "")):
                errors.append(f"{location}: invalid source offsets")
            elif block.get("text", "")[start:end] != source:
                errors.append(f"{location}: source_text does not equal the exact source slice")
        elif normalized(source) != normalized(block.get("text", "")):
            errors.append(f"{location}: partial source_text needs exact source_start/source_end offsets")
        local_error_start = len(errors)
        number_source = normalize_percentage_points(source)
        number_target = normalize_percentage_points(target)
        omitted_numbers = missing(NUMBER, number_source, number_target)
        if omitted_numbers:
            errors.append(f"{location}: omitted numbers: {omitted_numbers}")
        if PERCENT_POINT_CONFLICT.search(target):
            errors.append(f"{location}: percentage sign and 个百分点 form an ambiguous compound unit")
        for name, pattern in (
            ("superscripts", SUPERSCRIPT), ("subscripts", SUBSCRIPT),
            ("math", MATH), ("equations", EQUATION), ("greek_and_math_symbols", GREEK_AND_MATH),
            ("identifiers_and_urls", PROTECTED),
        ):
            omitted = missing(pattern, source, target)
            if omitted:
                errors.append(f"{location}: omitted {name}: {omitted}")
        omitted_units = list((unit_tokens(source) - unit_tokens(target)).elements())
        if omitted_units:
            errors.append(f"{location}: omitted units: {omitted_units}")
        extra_numbers = added(NUMBER, number_source, number_target)
        reviewed = []
        if extra_numbers:
            resolutions = reviewed_exceptions(segment, "target_added_numbers", source)
            reviewed.extend(resolutions)
            allowed = Counter(token for item in resolutions for token in item["tokens"])
            unresolved_numbers = list((Counter(extra_numbers) - allowed).elements())
            if unresolved_numbers:
                review_items.append({
                    "code": "target_added_numbers", "unit_id": unit_id, "tokens": unresolved_numbers,
                    "action": "Remove unsupported numbers or add token-specific review_resolutions with reason and exact source_quote.",
                })
        for name, pattern in (("superscripts", SUPERSCRIPT), ("subscripts", SUBSCRIPT)):
            extra = added(pattern, source, target)
            if extra:
                code = f"target_added_{name}"
                resolutions = reviewed_exceptions(segment, code, source)
                reviewed.extend(resolutions)
                allowed = Counter(token for item in resolutions for token in item["tokens"])
                unresolved_tokens = list((Counter(extra) - allowed).elements())
                if unresolved_tokens:
                    review_items.append({
                        "code": code, "unit_id": unit_id, "tokens": unresolved_tokens,
                        "action": "Confirm the source basis with a token-specific resolution or restore the original notation.",
                    })
        for name, pattern in (("citations", CITATION), ("cross_references", REFERENCE)):
            omitted = missing(pattern, source, target)
            if omitted:
                warnings.append(f"{location}: localized or omitted {name} requires Agent review: {omitted}")
        untranslated_labels = [match.group(0) for match in REFERENCE.finditer(source)
                               if match.group(0) in target]
        if untranslated_labels:
            resolutions = reviewed_exceptions(segment, "untranslated_cross_reference_label", source)
            reviewed.extend(resolutions)
            allowed = Counter(token for item in resolutions for token in item["tokens"])
            unresolved_labels = list((Counter(untranslated_labels) - allowed).elements())
            if unresolved_labels:
                review_items.append({
                    "code": "untranslated_cross_reference_label", "unit_id": unit_id,
                    "tokens": unresolved_labels,
                    "action": "Translate the label while preserving its key, or justify intentional English retention with a token-specific source-bound resolution.",
                })
        if "unit_id" in segment or segment.get("require_semantic_review"):
            semantic = segment.get("semantic_checks")
            if not isinstance(semantic, dict):
                review_items.append({"code": "semantic_review_missing", "unit_id": unit_id,
                                     "action": "Supply Agent semantic_checks for every required relation field."})
            else:
                for field in SEMANTIC_FIELDS:
                    if field not in semantic:
                        review_items.append({"code": "semantic_check_missing", "unit_id": unit_id, "field": field,
                                             "action": "Record pass, not_applicable, issue or uncertain after source-target rereading."})
                    elif semantic_status(semantic[field]) not in SEMANTIC_PASS:
                        review_items.append({"code": "semantic_check_unresolved", "unit_id": unit_id, "field": field,
                                             "status": semantic_status(semantic[field]),
                                             "action": "Resolve the issue or retain it as an explicit uncertainty with partial status."})
        checks.append({
            "unit_id": unit_id, "block_id": block_id, "source_id": block.get("source_id"),
            "paragraph_id": block.get("paragraph_id"), "page": block.get("page"),
            "source_start": start, "source_end": end, "source_sentence_ids": segment.get("source_sentence_ids", []),
            "mechanical_token_check": "performed", "mechanical_errors": errors[local_error_start:],
            "reviewed_exceptions": reviewed, "semantic_checks": segment.get("semantic_checks"),
            "semantic_fidelity": "Agent-reviewed only when complete semantic_checks are supplied",
        })
    planned_unit_count = sum(isinstance(segment, dict) and "unit_id" in segment for segment in valid_segments)
    if planned_unit_count > 1:
        result_value = draft.get("result", {}) if isinstance(draft, dict) else {}
        global_review = draft.get("global_review")
        if global_review is None and isinstance(result_value, dict) and isinstance(result_value.get("review"), dict):
            global_review = result_value["review"].get("global_review")
        global_checks = global_review.get("checks") if isinstance(global_review, dict) else None
        if not isinstance(global_checks, dict):
            review_items.append({"code": "global_review_missing",
                                 "action": "Reread the complete output and record whole-document, source-order, continuity and terminology checks."})
        else:
            for field in ("whole_document_reread", "source_order", "cross_unit_continuity", "terminology_reconciled"):
                if semantic_status(global_checks.get(field)) not in SEMANTIC_PASS:
                    review_items.append({"code": "global_review_unresolved", "field": field,
                                         "status": semantic_status(global_checks.get(field))})
    covered_blocks = set()
    for block_id in included:
        block_segments = grouped.get(block_id, [])
        if not block_segments:
            errors.append(f"coverage: source block not translated or explicitly excluded: {block_id}")
            continue
        source = mapping[block_id].get("text", "")
        spans = []
        local_start = len(errors)
        for segment in block_segments:
            segment_source = segment.get("source_text", source)
            start, end = segment.get("source_start"), segment.get("source_end")
            if isinstance(start, int) and isinstance(end, int) and 0 <= start <= end <= len(source):
                spans.append((start, end))
            elif normalized(segment_source) == normalized(source):
                spans.append((0, len(source)))
            else:
                errors.append(f"coverage: {segment.get('unit_id', block_id)} lacks a valid full-block alignment")
        cursor = 0
        for start, end in sorted(spans):
            if start < cursor and source[start:cursor].strip():
                errors.append(f"coverage: overlapping translated source in block {block_id} at offsets {start}:{cursor}")
            if start > cursor and source[cursor:start].strip():
                errors.append(f"coverage: untranslated source gap in block {block_id} at offsets {cursor}:{start}")
            cursor = max(cursor, end)
        if cursor < len(source) and source[cursor:].strip():
            errors.append(f"coverage: untranslated source tail in block {block_id} at offsets {cursor}:{len(source)}")
        if len(errors) == local_start:
            covered_blocks.add(block_id)
    ledger["translated_block_ids"] = sorted(covered_blocks)
    glossary_rows, glossary_variants = [], []
    total_occurrences = consistent_occurrences = 0
    for field, index, item in glossary_items(manifest, draft, errors):
        term_value = first_alias(item, SOURCE_ALIASES)
        chosen_value = first_alias(item, TARGET_ALIASES)
        if not isinstance(term_value, str) or not isinstance(chosen_value, str) or not term_value.strip() or not chosen_value.strip():
            errors.append(f"glossary {field}[{index}]: non-empty source and target terms are required")
            continue
        term, chosen = term_value.strip(), chosen_value.strip()
        forms = item.get("source_forms", item.get("surface_forms", []))
        forms = [term] + ([forms] if isinstance(forms, str) else forms if isinstance(forms, list) else [])
        occurrence_by_unit = {}
        first_unit = None
        for segment in valid_segments:
            block_id = segment.get("block_id")
            if block_id not in included:
                continue
            source = mapping.get(block_id, {}).get("text", "")
            start = segment.get("source_start", 0)
            end = segment.get("source_end", len(source))
            if not isinstance(start, int) or not isinstance(end, int):
                start, end = 0, len(source)
            unit_source = source[start:end]
            spans = set()
            for form in forms:
                if isinstance(form, str):
                    spans.update((match.start(), match.end()) for match in term_matches(form, unit_source))
            if spans:
                unit_id = str(segment.get("unit_id") or block_id)
                occurrence_by_unit[unit_id] = (segment, len(spans))
                first_unit = first_unit or unit_id
        absent_units, term_consistent, term_variants = [], 0, 0
        for unit_id, (segment, count) in occurrence_by_unit.items():
            target = str(segment.get("translation", segment.get("translated_text", "")))
            target_count = len(term_matches(chosen, target))
            deficit = max(0, count - target_count)
            if not deficit:
                term_consistent += count
                continue
            block_id = segment.get("block_id")
            variants = item.get("variant_units", {})
            block_variants = item.get("variant_blocks", item.get("variants", {}))
            reason = variants.get(unit_id) if isinstance(variants, dict) else None
            reason = reason or (block_variants.get(block_id) if isinstance(block_variants, dict) else None)
            if str(reason or "").strip():
                term_consistent += count
                term_variants += deficit
                glossary_variants.append({"term": term, "chosen_target": chosen, "unit_id": unit_id,
                                          "block_id": block_id, "occurrences": deficit, "reason": reason})
            else:
                absent_units.append(unit_id)
                term_consistent += min(count, target_count)
                errors.append(f"glossary {term!r}: chosen form absent for {deficit} occurrence(s) in {unit_id}; "
                              "correct the translation or add a source-bound variant_units/variant_blocks reason")
        if not occurrence_by_unit:
            warnings.append(f"glossary {term!r}: no whole-term source occurrence in the translated scope; check spelling or provenance")
        total_occurrences += len(occurrence_by_unit) and sum(count for _, count in occurrence_by_unit.values())
        consistent_occurrences += term_consistent
        glossary_rows.append({
            "term_id": item.get("term_id", item.get("id")),
            "source_term": term, "chosen_target": chosen,
            "basis": item.get("basis", item.get("rationale", "")),
            "first_block_id": occurrence_by_unit[first_unit][0].get("block_id") if first_unit else None,
            "first_unit_id": first_unit, "variant_reason": item.get("variant_reason", ""),
            "occurrences": sum(count for _, count in occurrence_by_unit.values()),
            "consistent_occurrences": term_consistent, "approved_variant_occurrences": term_variants,
            "possible_variant_units": absent_units, "contract_field": field,
            "glossary_version": item.get("glossary_version"),
        })
    ledger["approved_glossary_variants"] = glossary_variants
    known_glossary_refs = {str(value).casefold() for row in glossary_rows for value in
                           (row.get("term_id"), row.get("source_term")) if value}
    for segment in valid_segments:
        refs = segment.get("glossary_refs")
        if refs is None:
            continue
        unit_id = str(segment.get("unit_id") or segment.get("block_id"))
        if not isinstance(refs, list) or not all(isinstance(ref, str) and ref.strip() for ref in refs):
            errors.append(f"glossary_refs for {unit_id} must be an array of non-empty term IDs or source terms")
            continue
        unknown = [ref for ref in refs if ref.strip().casefold() not in known_glossary_refs]
        if unknown:
            errors.append(f"glossary_refs for {unit_id} do not resolve to glossary entries: {unknown}")
    metrics = {
        "required_block_count": len(included), "covered_block_count": len(covered_blocks),
        "source_block_coverage_rate": len(covered_blocks) / len(included) if included else 1.0,
        "segment_record_count": len(segments), "unique_unit_count": len(seen_units),
        "glossary_occurrences": total_occurrences, "glossary_consistent_occurrences": consistent_occurrences,
        "glossary_consistency_rate": consistent_occurrences / total_occurrences if total_occurrences else None,
        "pending_review_count": len(review_items),
    }
    return errors, warnings, checks, glossary_rows, ledger, review_items, metrics


def write_markdown(path, segments, mapping):
    lines = [
        "# Source-aligned translation", "",
        "Generated from the Agent translation draft. Mechanical checks do not replace semantic review.", "",
    ]
    if not isinstance(segments, list):
        segments = []
    for index, segment in enumerate(segments, 1):
        if not isinstance(segment, dict):
            continue
        block = mapping.get(segment.get("block_id"), {})
        unit_id = segment.get("unit_id", segment.get("block_id", index))
        source = segment.get("source_text", block.get("text", ""))
        target = segment.get("translation", segment.get("translated_text", ""))
        lines.extend([
            f"## Unit {unit_id}", "",
            f"- Block: `{segment.get('block_id', '')}`",
            f"- Source ID: `{segment.get('source_id', block.get('source_id'))}`",
            f"- Paragraph ID: `{segment.get('paragraph_id', block.get('paragraph_id'))}`",
            f"- Page: `{segment.get('page', block.get('page'))}`",
            f"- Source sentences: `{', '.join(map(str, segment.get('source_sentence_ids', []))) or 'not supplied'}`",
            f"- Glossary refs: `{', '.join(map(str, segment.get('glossary_refs', []))) or 'none supplied'}`",
            "", "**Source**", "", str(source), "", "**Translation**", "",
            str(target) if isinstance(target, str) and target.strip() else "[UNTRANSLATED]", "",
        ])
        if segment.get("translation_basis"):
            lines.extend(["**Translation basis**", "", str(segment["translation_basis"]), ""])
    Path(path).write_text("\n".join(lines), encoding="utf-8", newline="\n")


def semantic_checks_of(draft, existing, case_id=None):
    result = draft.get("result", {}) if isinstance(draft, dict) else {}
    candidates = [
        draft.get("semantic_checks") if isinstance(draft, dict) else None,
        result.get("semantic_checks") if isinstance(result, dict) else None,
        result.get("review", {}).get("semantic_checks") if isinstance(result, dict) and isinstance(result.get("review"), dict) else None,
    ]
    if isinstance(existing, dict) and existing.get("case_id") == case_id:
        candidates.append(existing.get("semantic_checks"))
    return next((value for value in candidates if value is not None), None)


def write_glossary(path, rows):
    fields = [
        "term_id", "source_term", "chosen_target", "basis", "first_block_id", "first_unit_id", "variant_reason",
        "occurrences", "consistent_occurrences", "approved_variant_occurrences", "possible_variant_units",
        "contract_field", "glossary_version",
    ]
    with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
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
    try:
        return finalize(Path(manifest_path), None, output)
    except Exception as exc:
        failure = {
            "case_id": None, "status": "failed", "result": None, "sources": [],
            "uncertainties": [{"field": "manifest", "reason": f"{type(exc).__name__}: {exc}"}],
            "change_log": [{"action": "invalidate_stale_success"}],
        }
        write_json(output / "result.json", failure)
        write_json(output / "validation.json", {"status": "failed", "case_id": None, "errors": failure["uncertainties"]})
        return {"status": "failed"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--draft", required=True)
    parser.add_argument("--segments-json", help="Explicit segment array for contract-specific result fields")
    parser.add_argument("--coverage-json", help="Every source block marked translate, excluded or unresolved")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--finalize", action="store_true")
    args = parser.parse_args(argv)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    try:
        existing = read_json(output / "translation_review.json")
        if not isinstance(existing, dict):
            existing = {}
    except (OSError, UnicodeError, json.JSONDecodeError):
        existing = {}
    draft, manifest, segments = {}, {}, []
    try:
        manifest, draft = read_json(args.manifest), read_json(args.draft)
        if not isinstance(manifest, dict) or not isinstance(draft, dict):
            raise ValueError("manifest and draft must each be one JSON object")
        segments = segments_of(draft, args.segments_json)
        coverage = read_json(args.coverage_json) if args.coverage_json else None
        if coverage is not None:
            write_json(output / "coverage.json", coverage)
        errors, warnings, checks, glossary, ledger, review_items, metrics = audit(manifest, draft, segments, coverage)
        if draft.get("status") not in {"success", "partial", "failed"}:
            errors.append("draft status must be success, partial or failed")
        incomplete = draft.get("status") != "success" or bool(review_items)
        problems = bool(errors or incomplete)
        preserved = []
        if problems and not args.allow_partial and (output / "translation.md").exists():
            preserved.append("translation.md")
        else:
            write_markdown(output / "translation.md", segments, source_map(manifest))
        if problems and not args.allow_partial and (output / "glossary.csv").exists():
            preserved.append("glossary.csv")
        else:
            write_glossary(output / "glossary.csv", glossary)
        report = {
            "status": "issues_found" if errors else "review_required" if review_items else
                      "partial" if incomplete else "mechanical_checks_complete",
            "draft_status": draft.get("status"), "completion_status": draft.get("status"),
            "case_id": manifest.get("case_id"), "source_block_count": len(source_map(manifest)),
            "translated_block_count": ledger.get("covered_block_count", len(ledger.get("translated_block_ids", []))),
            "errors": errors, "warnings": warnings, "review_items": review_items,
            "coverage": ledger, "metrics": metrics, "segment_checks": checks,
            "semantic_checks": semantic_checks_of(draft, existing, manifest.get("case_id")),
            "semantic_review": "Agent judgments preserved; not performed by this script",
            "partial_saved": bool((errors or incomplete) and args.allow_partial),
            "editable_artifacts_preserved": preserved,
        }
        write_json(output / "translation_review.json", report)
        if args.finalize and (not problems or args.allow_partial):
            final_draft = dict(draft)
            if problems:
                final_draft["status"] = "partial" if draft.get("status") != "failed" else "failed"
                additions = [
                    {"field": "translation_coverage" if error.startswith(("coverage", "segments")) else "translation_review",
                     "reason": error, "action": "Repair this source alignment, protected content, glossary or scope issue."}
                    for error in errors
                ] + [
                    {"field": "translation_semantic_review", "reason": item,
                     "action": item.get("action", "Complete the identified review.")} for item in review_items
                ]
                final_draft["uncertainties"] = list(draft.get("uncertainties", [])) + additions
            final_path = output / "semantic_draft.audited.json"
            write_json(final_path, final_draft)
            validation = finalize(Path(args.manifest), final_path, output)
            report["finalizer_status"] = validation["status"]
            write_json(output / "translation_review.json", report)
            if validation["status"] == "failed":
                return 2
        elif problems and stale_success_exists(output):
            validation = failure_finalization(args.manifest, output)
            report["finalizer_status"] = validation.get("status", "failed")
            report["stale_success_invalidated"] = True
            write_json(output / "translation_review.json", report)
        print(json.dumps({"status": report["status"], "errors": len(errors), "review_items": len(review_items),
                          "warnings": len(warnings)}, ensure_ascii=False))
        return 1 if problems else 0
    except Exception as exc:
        message = f"Cannot audit translation: {type(exc).__name__}: {exc}"
        try:
            if (isinstance(segments, list) and segments and isinstance(manifest, dict)
                    and (args.allow_partial or not (output / "translation.md").exists())):
                write_markdown(output / "translation.md", segments, source_map(manifest))
            elif not (output / "translation.md").exists():
                (output / "translation.md").write_text("# Translation unavailable\n\nStatus: `failed`. No valid Agent draft was readable.\n", encoding="utf-8")
            if not (output / "glossary.csv").exists():
                write_glossary(output / "glossary.csv", [])
            report = {
                "status": "failed", "case_id": manifest.get("case_id") if isinstance(manifest, dict) else None,
                "errors": [message], "warnings": [], "review_items": [],
                "semantic_checks": semantic_checks_of(draft, existing, manifest.get("case_id") if isinstance(manifest, dict) else None),
                "semantic_review": "not performed by this script", "partial_saved": bool(segments),
            }
            if args.finalize or stale_success_exists(output):
                validation = failure_finalization(args.manifest, output)
                report["finalizer_status"] = validation.get("status", "failed")
                report["stale_success_invalidated"] = True
            write_json(output / "translation_review.json", report)
        except Exception as write_exc:
            write_json(output / "translation_review.json", {
                "status": "failed", "errors": [message, f"Could not save partial artifacts: {type(write_exc).__name__}: {write_exc}"],
            })
        print(json.dumps({"status": "failed", "error": message}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
