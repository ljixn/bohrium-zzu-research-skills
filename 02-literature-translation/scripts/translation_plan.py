#!/usr/bin/env python3
"""Plan, resume and merge Agent-translated scientific text batches.

This tool deterministically plans source units and validates checkpoints. The
Agent must supply every translation and semantic review; no text is translated
here. Existing source IDs remain attached to all generated local unit IDs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "common"))
from finalize import contract_fields
from materials import dump_json, load_json, source_map

SEGMENT_FIELDS = ("segments", "translation_segments", "translations", "bilingual_segments")
GLOSSARY_FIELDS = ("glossary", "terminology", "terminology_table", "bilingual_terminology", "term_mapping")
TERMINAL = re.compile(r"[.!?。！？][\"'’”)\]]*\s*$")
SENTENCE_BOUNDARY = re.compile(r"[.!?。！？]+[\"'’”)\]]*\s+")


def read_json(path):
    return load_json(Path(path))


def write_json(path, value):
    dump_json(Path(path), value)


def manifest_fingerprint(manifest):
    mapping = source_map(manifest)
    payload = {
        "case_id": manifest.get("case_id"),
        "output_contract": manifest.get("output_contract"),
        "blocks": [{key: block.get(key) for key in (
            "block_id", "source_id", "paragraph_id", "source_file", "document_id",
            "page", "bbox", "section", "chapter", "kind", "text",
        )} for block in mapping.values()],
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def planning_fingerprint(input_fingerprint, config):
    encoded = json.dumps({"input_fingerprint": input_fingerprint, "config": config},
                         sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def sentence_spans(text):
    """Return contiguous candidate sentence spans without losing source text."""
    spans, start = [], 0
    for match in SENTENCE_BOUNDARY.finditer(text):
        if match.end() > start:
            spans.append((start, match.end()))
        start = match.end()
    if start < len(text) or not spans:
        spans.append((start, len(text)))
    return spans


def hard_split(text, start, end, max_chars):
    spans = []
    cursor = start
    while end - cursor > max_chars:
        ideal = cursor + max_chars
        cut = text.rfind(" ", cursor + max_chars // 2, ideal)
        if cut >= cursor:
            cut += 1
        else:
            following = text.find(" ", ideal, end)
            cut = following + 1 if following >= 0 else ideal
        if cut <= cursor or cut >= end:
            cut = ideal
        spans.append((cursor, cut))
        cursor = cut
    if cursor < end:
        spans.append((cursor, end))
    return spans


def split_source(text, max_chars):
    if len(text) <= max_chars:
        return [(0, len(text))]
    pieces = []
    for start, end in sentence_spans(text):
        if end - start > max_chars:
            pieces.extend(hard_split(text, start, end, max_chars))
        else:
            pieces.append((start, end))
    packed = []
    current_start, current_end = None, None
    for start, end in pieces:
        if current_start is None:
            current_start, current_end = start, end
        elif end - current_start <= max_chars:
            current_end = end
        else:
            packed.append((current_start, current_end))
            current_start, current_end = start, end
    if current_start is not None:
        packed.append((current_start, current_end))
    return packed


def context_view(unit):
    return {key: unit.get(key) for key in (
        "unit_id", "block_id", "source_id", "paragraph_id", "page", "kind", "source_text",
    )}


def make_units(manifest, max_unit_chars):
    units = []
    for block in source_map(manifest).values():
        text = str(block.get("text", ""))
        spans = split_source(text, max_unit_chars)
        for index, (start, end) in enumerate(spans, 1):
            unit_id = f"{block['block_id']}#U{index:03d}"
            unit_text = text[start:end]
            sentences = []
            for sentence_index, (local_start, local_end) in enumerate(sentence_spans(unit_text), 1):
                sentences.append({
                    "sentence_id": f"{unit_id}#S{sentence_index:02d}",
                    "source_start": start + local_start,
                    "source_end": start + local_end,
                })
            unit = {key: block.get(key) for key in (
                "source_id", "paragraph_id", "segment_id", "source_file", "document_id",
                "page", "bbox", "section", "chapter", "kind", "reading_order_status",
            ) if block.get(key) is not None}
            unit.update({
                "unit_id": unit_id, "block_id": block["block_id"],
                "unit_index": index, "block_unit_count": len(spans),
                "source_text": unit_text, "source_start": start, "source_end": end,
                "source_sentences": sentences,
            })
            units.append(unit)
    # Cross-block continuation is only a review candidate, never an auto-merge.
    for previous, current in zip(units, units[1:]):
        if previous["block_id"] == current["block_id"]:
            continue
        if previous.get("source_file") != current.get("source_file"):
            continue
        previous_text = previous["source_text"].rstrip()
        current_text = current["source_text"].lstrip()
        page_pair = (previous.get("page"), current.get("page"))
        adjacent_page = not all(isinstance(page, (int, float)) for page in page_pair) or page_pair[1] == page_pair[0] + 1
        if (previous_text and current_text and not TERMINAL.search(previous_text)
                and adjacent_page and re.match(r"[a-z(,;]", current_text)):
            current["continuation_candidate_with"] = previous["unit_id"]
            current["continuation_status"] = "requires_source_or_page_image_review"
    return units


def glossary_template():
    return {"version": 1, "entries": []}


def glossary_version(glossary):
    return glossary.get("version", 1) if isinstance(glossary, dict) else 1


def semantic_status(value):
    return value.get("status") if isinstance(value, dict) else value if isinstance(value, str) else None


def glossary_entries(glossary):
    if isinstance(glossary, list):
        return glossary
    if isinstance(glossary, dict):
        entries = glossary.get("entries", glossary.get("terms", []))
        return entries if isinstance(entries, list) else []
    return []


def plan(manifest_path, work_dir, max_unit_chars=2400, max_batch_chars=6000, max_batch_units=12, force=False):
    manifest = read_json(manifest_path)
    work_dir.mkdir(parents=True, exist_ok=True)
    fingerprint = manifest_fingerprint(manifest)
    plan_path = work_dir / "translation_plan.json"
    translations_dir = work_dir / "translations"
    if max_unit_chars < 200 or max_batch_chars < max_unit_chars or max_batch_units < 1:
        raise ValueError("Require max_unit_chars >= 200, max_batch_chars >= max_unit_chars, and max_batch_units >= 1")
    config = {"max_unit_chars": max_unit_chars, "max_batch_chars": max_batch_chars,
              "max_batch_units": max_batch_units}
    plan_fingerprint = planning_fingerprint(fingerprint, config)
    if plan_path.is_file() and not force:
        try:
            previous = read_json(plan_path)
            checkpoints_exist = any(translations_dir.glob("*.json"))
            if previous.get("input_fingerprint") != fingerprint and checkpoints_exist:
                raise ValueError("Input changed while translation checkpoints exist; use a new work directory or explicitly force a new plan.")
            if previous.get("config") != config and checkpoints_exist:
                raise ValueError("Planning parameters changed while translation checkpoints exist; use a new work directory or explicitly force a new plan.")
        except json.JSONDecodeError as exc:
            raise ValueError(f"Existing translation plan is malformed: {exc}") from exc
    glossary_path = work_dir / "glossary.json"
    if not glossary_path.is_file():
        write_json(glossary_path, glossary_template())
    glossary = read_json(glossary_path)
    version = glossary_version(glossary)
    units = make_units(manifest, max_unit_chars)
    if not units:
        raise ValueError("No source blocks are available for translation planning")
    batches_dir = work_dir / "batches"
    translations_dir.mkdir(parents=True, exist_ok=True)
    batches = []
    current, current_chars = [], 0
    for unit in units:
        if current and (len(current) >= max_batch_units or current_chars + len(unit["source_text"]) > max_batch_chars):
            batches.append(current)
            current, current_chars = [], 0
        current.append(unit)
        current_chars += len(unit["source_text"])
    if current:
        batches.append(current)
    batch_records = []
    unit_position = {unit["unit_id"]: index for index, unit in enumerate(units)}
    for index, batch_units in enumerate(batches, 1):
        batch_id = f"batch_{index:03d}"
        first, last = batch_units[0], batch_units[-1]
        before = units[unit_position[first["unit_id"]] - 1] if unit_position[first["unit_id"]] > 0 else None
        after_position = unit_position[last["unit_id"]] + 1
        after = units[after_position] if after_position < len(units) else None
        record = {
            "batch_id": batch_id, "case_id": manifest.get("case_id"), "input_fingerprint": fingerprint,
            "plan_fingerprint": plan_fingerprint,
            "glossary_version": version, "status": "planned",
            "source_character_count": sum(len(unit["source_text"]) for unit in batch_units),
            "translation_output": f"translations/{batch_id}.json",
            "instructions": [
                "Translate only units; context_before/context_after are for understanding and must not be retranslated.",
                "Return every unit_id with translation and complete Agent semantic_checks.",
                "Preserve source offsets and glossary_refs when constructing the checkpoint; merge restores them from the plan.",
            ],
            "context_before": context_view(before) if before else None,
            "context_after": context_view(after) if after else None,
            "units": batch_units,
        }
        write_json(batches_dir / f"{batch_id}.json", record)
        batch_records.append({key: record[key] for key in (
            "batch_id", "status", "source_character_count", "translation_output",
        )} | {"unit_count": len(batch_units), "unit_ids": [unit["unit_id"] for unit in batch_units]})
    coverage_path = work_dir / "coverage.json"
    coverage_existing = None
    if coverage_path.is_file():
        try:
            candidate = read_json(coverage_path)
            if candidate.get("input_fingerprint") == fingerprint:
                coverage_existing = candidate
        except (json.JSONDecodeError, AttributeError):
            coverage_existing = None
    if coverage_existing is None:
        coverage = {
            "case_id": manifest.get("case_id"), "input_fingerprint": fingerprint,
            "blocks": [{"block_id": block_id, "disposition": "translate"} for block_id in source_map(manifest)],
            "scope_review": "Agent must reconcile this ledger with the actual task.md before translating.",
        }
        write_json(coverage_path, coverage)
    compact_units = [{key: unit.get(key) for key in (
        "unit_id", "block_id", "source_id", "paragraph_id", "page", "kind",
        "source_start", "source_end", "continuation_candidate_with",
    )} for unit in units]
    write_json(work_dir / "translation_units.json", {
        "case_id": manifest.get("case_id"), "input_fingerprint": fingerprint, "units": compact_units,
    })
    result = {
        "schema_version": "translation-plan/v1", "case_id": manifest.get("case_id"),
        "input_fingerprint": fingerprint, "plan_fingerprint": plan_fingerprint, "status": "planned",
        "config": config,
        "unit_count": len(units), "source_block_count": len(source_map(manifest)),
        "source_character_count": sum(len(unit["source_text"]) for unit in units),
        "continuation_candidate_count": sum("continuation_candidate_with" in unit for unit in units),
        "glossary_version": version, "coverage": "coverage.json", "glossary": "glossary.json",
        "batches": batch_records,
        "resume": "Write each translations/batch_NNN.json, then run merge; missing or stale batches remain partial.",
        "semantic_output_fields": ["meaning", "negation", "qualifiers", "coreference", "logical_relations"],
    }
    write_json(plan_path, result)
    return result


GLOBAL_REVIEW_FIELDS = ("whole_document_reread", "source_order", "cross_unit_continuity", "terminology_reconciled")


def global_review(work_dir, case_id, fingerprint, required=True):
    path = work_dir / "global_review.json"
    if not path.is_file():
        return None, [{"code": "global_review_missing", "action": "Reread the complete output in source order and write global_review.json."}] if required else []
    try:
        review = read_json(path)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, [{"code": "global_review_malformed", "reason": f"{type(exc).__name__}: {exc}"}]
    if not isinstance(review, dict):
        return None, [{"code": "global_review_malformed", "reason": "global review must be an object"}]
    problems = []
    if review.get("case_id") != case_id or review.get("input_fingerprint") != fingerprint:
        problems.append({"code": "global_review_stale", "action": "Bind global review to the current case and input fingerprint."})
    checks = review.get("checks")
    if not isinstance(checks, dict):
        problems.append({"code": "global_review_checks_missing"})
    else:
        for field in GLOBAL_REVIEW_FIELDS:
            if semantic_status(checks.get(field)) not in {"pass", "not_applicable"}:
                problems.append({"code": "global_review_unresolved", "field": field,
                                 "status": semantic_status(checks.get(field))})
    return review, problems


def coverage_dispositions(coverage, mapping):
    """Validate the complete ledger before it can define the required scope."""
    entries = coverage.get("blocks", []) if isinstance(coverage, dict) else []
    dispositions, problems, seen = {}, [], set()
    if not isinstance(entries, list):
        return {}, [{"code": "coverage_malformed", "reason": "blocks must be an array"}]
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            problems.append({"code": "coverage_entry_malformed", "index": index})
            continue
        block_id = entry.get("block_id")
        disposition = entry.get("disposition", entry.get("status"))
        if block_id not in mapping or block_id in seen:
            problems.append({"code": "coverage_unknown_or_duplicate_block", "index": index, "block_id": block_id})
            continue
        seen.add(block_id)
        if disposition not in {"translate", "excluded", "exclude", "unresolved", "partial"}:
            problems.append({"code": "coverage_disposition_invalid", "block_id": block_id,
                             "disposition": disposition})
            continue
        reason = entry.get("reason")
        task_basis = entry.get("task_basis", entry.get("task_reference"))
        if disposition in {"excluded", "exclude"}:
            if not isinstance(reason, str) or not reason.strip() or not isinstance(task_basis, str) or not task_basis.strip():
                problems.append({"code": "coverage_exclusion_unsupported", "block_id": block_id})
                continue
            dispositions[block_id] = "excluded"
        elif disposition in {"unresolved", "partial"}:
            dispositions[block_id] = "unresolved"
            problems.append({"code": "coverage_block_unresolved", "block_id": block_id,
                             "reason": reason if isinstance(reason, str) else None})
        else:
            dispositions[block_id] = "translate"
    for block_id in mapping:
        if block_id not in seen:
            problems.append({"code": "coverage_block_missing", "block_id": block_id})
    return dispositions, problems


def unit_lookup(work_dir, plan_record):
    # Planned batch files retain the full exact source text and offsets.
    units = {}
    for batch in plan_record.get("batches", []):
        record = read_json(work_dir / "batches" / f"{batch['batch_id']}.json")
        for unit in record.get("units", []):
            units[unit["unit_id"]] = unit
    return units


def checkpoint_segments(work_dir, plan_record, units, required_ids, current_version):
    segments, problems, merged_batches = [], [], []
    seen = set()
    for batch in plan_record.get("batches", []):
        batch_id = batch["batch_id"]
        planned_batch = read_json(work_dir / "batches" / f"{batch_id}.json")
        planned_units = planned_batch["units"]
        planned_unit_ids = {unit["unit_id"] for unit in planned_units}
        expected_ids = {unit["unit_id"] for unit in planned_units if unit["unit_id"] in required_ids}
        # A batch containing only task-excluded material needs no checkpoint.
        if not expected_ids:
            continue
        path = work_dir / batch["translation_output"]
        if not path.is_file():
            problems.append({"code": "batch_missing", "batch_id": batch_id, "path": str(path)})
            continue
        try:
            checkpoint = read_json(path)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            problems.append({"code": "batch_malformed", "batch_id": batch_id, "reason": f"{type(exc).__name__}: {exc}"})
            continue
        for key, expected in (("case_id", plan_record.get("case_id")),
                              ("input_fingerprint", plan_record.get("input_fingerprint")),
                              ("plan_fingerprint", plan_record.get("plan_fingerprint")),
                              ("batch_id", batch_id), ("glossary_version", current_version)):
            if checkpoint.get(key) != expected:
                problems.append({"code": "stale_or_mismatched_batch", "batch_id": batch_id,
                                 "field": key, "expected": expected, "actual": checkpoint.get(key)})
        translated_ids = set()
        values = checkpoint.get("units")
        if not isinstance(values, list):
            problems.append({"code": "batch_units_missing", "batch_id": batch_id})
            continue
        for value in values:
            if not isinstance(value, dict):
                problems.append({"code": "invalid_translation_unit", "batch_id": batch_id})
                continue
            unit_id = value.get("unit_id")
            if unit_id not in units or unit_id not in planned_unit_ids:
                problems.append({"code": "unknown_or_wrong_batch_unit", "batch_id": batch_id, "unit_id": unit_id})
                continue
            if unit_id not in required_ids:
                continue
            if unit_id in seen:
                problems.append({"code": "duplicate_translation_unit", "batch_id": batch_id, "unit_id": unit_id})
                continue
            seen.add(unit_id)
            translated_ids.add(unit_id)
            source = units[unit_id]
            segment = {key: source.get(key) for key in (
                "unit_id", "block_id", "source_id", "paragraph_id", "page", "source_text",
                "source_start", "source_end",
            )}
            segment["source_sentence_ids"] = [item["sentence_id"] for item in source.get("source_sentences", [])]
            for key in ("translation", "translated_text", "semantic_checks", "glossary_refs",
                        "review_resolutions", "uncertainties", "continuation_status", "translation_basis"):
                if key in value:
                    segment[key] = value[key]
            translated_text = segment.get("translation", segment.get("translated_text"))
            if not isinstance(translated_text, str) or not translated_text.strip():
                problems.append({"code": "translation_empty", "batch_id": batch_id, "unit_id": unit_id})
            semantic = segment.get("semantic_checks")
            if not isinstance(semantic, dict):
                problems.append({"code": "semantic_review_missing", "batch_id": batch_id, "unit_id": unit_id})
            else:
                for field in plan_record["semantic_output_fields"]:
                    if semantic_status(semantic.get(field)) not in {"pass", "not_applicable"}:
                        problems.append({"code": "semantic_check_unresolved", "batch_id": batch_id,
                                         "unit_id": unit_id, "field": field,
                                         "status": semantic_status(semantic.get(field))})
            segments.append(segment)
        expected_ids = {unit["unit_id"] for unit in planned_units if unit["unit_id"] in required_ids}
        for unit_id in sorted(expected_ids - translated_ids):
            problems.append({"code": "translation_unit_missing", "batch_id": batch_id, "unit_id": unit_id})
        if checkpoint.get("status") != "success":
            problems.append({"code": "batch_not_successful", "batch_id": batch_id,
                             "status": checkpoint.get("status")})
        merged_batches.append(batch_id)
    order = {unit_id: index for index, unit_id in enumerate(units)}
    segments.sort(key=lambda item: order[item["unit_id"]])
    for unit_id in sorted(required_ids - seen):
        if not any(problem.get("unit_id") == unit_id for problem in problems):
            problems.append({"code": "required_unit_untranslated", "unit_id": unit_id})
    return segments, problems, merged_batches


def contract_result(manifest, draft_status, segments, glossary, evidence, uncertainties, changes, review, args):
    declared = contract_fields(manifest.get("output_contract"))
    entries = glossary_entries(glossary)
    base = {
        "source_language": args.source_language, "target_language": args.target_language,
        "segments": segments, "glossary": entries, "review": review,
    }
    if not declared:
        return base, []
    result, unmapped = {}, []
    for field in declared:
        if field == "case_id":
            continue
        if field in SEGMENT_FIELDS:
            result[field] = segments
        elif field in GLOSSARY_FIELDS:
            result[field] = entries
        elif field in {"english_terms", "source_terms"}:
            result[field] = [item.get("term", item.get("source_term", item.get("english_term"))) for item in entries]
        elif field in {"chinese_terms", "target_terms"}:
            result[field] = [item.get("translation", item.get("target_term", item.get("chinese_term"))) for item in entries]
        elif field in {"source_language", "target_language"}:
            result[field] = base[field]
        elif field == "status":
            result[field] = draft_status
        elif field in {"sources", "evidence"}:
            result[field] = evidence
        elif field in {"uncertainties", "uncertainty"}:
            result[field] = uncertainties
        elif field in {"change_log", "changes"}:
            result[field] = changes
        elif field == "review":
            result[field] = review
        else:
            unmapped.append(field)
    return result, unmapped


def merge(manifest_path, work_dir, draft_path=None, source_language=None, target_language=None):
    manifest = read_json(manifest_path)
    plan_record = read_json(work_dir / "translation_plan.json")
    fingerprint = manifest_fingerprint(manifest)
    if plan_record.get("input_fingerprint") != fingerprint:
        raise ValueError("Manifest fingerprint differs from the translation plan")
    expected_plan_fingerprint = planning_fingerprint(fingerprint, plan_record.get("config", {}))
    if plan_record.get("plan_fingerprint") != expected_plan_fingerprint:
        raise ValueError("Translation plan configuration fingerprint is invalid")
    coverage = read_json(work_dir / "coverage.json")
    if not isinstance(coverage, dict):
        raise ValueError("Coverage ledger must be a JSON object with an input_fingerprint and blocks array")
    if coverage.get("input_fingerprint") != fingerprint:
        raise ValueError("Coverage ledger belongs to a different input")
    glossary = read_json(work_dir / "glossary.json")
    current_version = glossary_version(glossary)
    units = unit_lookup(work_dir, plan_record)
    dispositions, coverage_problems = coverage_dispositions(coverage, source_map(manifest))
    required_ids = {unit_id for unit_id, unit in units.items() if dispositions.get(unit["block_id"]) == "translate"}
    segments, checkpoint_problems, merged_batches = checkpoint_segments(
        work_dir, plan_record, units, required_ids, current_version
    )
    problems = coverage_problems + checkpoint_problems
    global_review_record, global_review_problems = global_review(
        work_dir, manifest.get("case_id"), fingerprint, required=len(required_ids) > 1
    )
    problems += global_review_problems
    by_block = defaultdict(list)
    for segment in segments:
        by_block[segment["block_id"]].append(segment["unit_id"])
    evidence = []
    for block_id, unit_ids in by_block.items():
        first = next(item for item in segments if item["block_id"] == block_id)
        quote = first["source_text"].strip()[:300]
        if quote:
            evidence.append({"block_id": block_id, "quote": quote, "supports": unit_ids})
    draft_status = "success" if not problems and len(segments) == len(required_ids) else "partial"
    uncertainties = list(problems)
    review = {
        "coverage_review": "Deterministic source-unit reconciliation; exclusions still require Agent task-scope review.",
        "global_review": global_review_record,
        "untranslated_or_uncertain_segments": [item for item in problems if item.get("unit_id")],
        "semantic_checks": {
            "agent_declared_complete_unit_count": sum(
                isinstance(segment.get("semantic_checks"), dict) and
                all(segment["semantic_checks"].get(field) is not None for field in plan_record["semantic_output_fields"])
                for segment in segments
            ),
            "translated_unit_count": len(segments), "required_unit_count": len(required_ids),
        },
    }
    changes = [{"action": "merged_agent_translation_checkpoint", "batch_id": batch_id} for batch_id in merged_batches]
    args = argparse.Namespace(source_language=source_language, target_language=target_language)
    result, unmapped = contract_result(manifest, draft_status, segments, glossary, evidence, uncertainties, changes, review, args)
    if unmapped:
        problem = {"code": "unmapped_contract_fields", "fields": unmapped,
                   "action": "Map these actual output_contract fields before finalization; do not invent replacement keys."}
        problems.append(problem)
        uncertainties.append(problem)
        draft_status = "partial"
        if "status" in result:
            result["status"] = "partial"
    draft = {
        "case_id": manifest.get("case_id"), "contract_fields": contract_fields(manifest.get("output_contract")) or None,
        "status": draft_status, "result": result,
        "global_review": global_review_record,
        "semantic_checks": review["semantic_checks"], "evidence": evidence,
        "uncertainties": uncertainties, "change_log": changes,
    }
    if draft.get("contract_fields") is None:
        draft.pop("contract_fields")
    draft_path = draft_path or work_dir / "semantic_draft.json"
    write_json(draft_path, draft)
    report = {
        "status": draft_status, "case_id": manifest.get("case_id"),
        "required_unit_count": len(required_ids), "translated_unit_count": len(segments),
        "merged_batch_count": len(merged_batches), "problems": problems,
        "unmapped_contract_fields": unmapped, "draft": str(draft_path),
    }
    write_json(work_dir / "merge_report.json", report)
    return report


def glossary_impact(work_dir, previous_path):
    previous = read_json(previous_path)
    current = read_json(work_dir / "glossary.json")
    def keyed(glossary):
        result = {}
        for item in glossary_entries(glossary):
            if isinstance(item, dict):
                term = item.get("term", item.get("source_term", item.get("english_term")))
                if isinstance(term, str) and term.strip():
                    result[term.casefold()] = item
        return result
    old, new = keyed(previous), keyed(current)
    changed = [key for key in new.keys() | old.keys() if old.get(key) != new.get(key)]
    units = unit_lookup(work_dir, read_json(work_dir / "translation_plan.json"))
    impacts = []
    for key in sorted(changed):
        item = new.get(key, old.get(key))
        forms = [item.get("term", item.get("source_term", item.get("english_term", "")))]
        extra = item.get("source_forms", item.get("surface_forms", []))
        forms += [extra] if isinstance(extra, str) else extra if isinstance(extra, list) else []
        affected = []
        for unit in units.values():
            text = unit["source_text"].casefold()
            if any(isinstance(form, str) and form.strip() and form.strip().casefold() in text for form in forms):
                affected.append(unit["unit_id"])
        impacts.append({"term": forms[0], "previous": old.get(key), "current": new.get(key),
                        "affected_unit_ids": affected})
    report = {
        "case_id": read_json(work_dir / "translation_plan.json").get("case_id"),
        "previous_version": glossary_version(previous), "current_version": glossary_version(current),
        "changed_terms": impacts,
        "required_action": "Review affected translations and update each batch glossary_version only after the global reconciliation is complete.",
        "matching": "Candidate substring impact list; Agent must verify whole-term occurrences and context.",
    }
    write_json(work_dir / "glossary_impact.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    plan_parser = subparsers.add_parser("plan")
    plan_parser.add_argument("--manifest", default="/app/work/material_manifest.json")
    plan_parser.add_argument("--work-dir", default="/app/work")
    plan_parser.add_argument("--max-unit-chars", type=int, default=2400)
    plan_parser.add_argument("--max-batch-chars", type=int, default=6000)
    plan_parser.add_argument("--max-batch-units", type=int, default=12)
    plan_parser.add_argument("--force", action="store_true")
    merge_parser = subparsers.add_parser("merge")
    merge_parser.add_argument("--manifest", default="/app/work/material_manifest.json")
    merge_parser.add_argument("--work-dir", default="/app/work")
    merge_parser.add_argument("--draft")
    merge_parser.add_argument("--source-language")
    merge_parser.add_argument("--target-language")
    impact_parser = subparsers.add_parser("glossary-impact")
    impact_parser.add_argument("--work-dir", default="/app/work")
    impact_parser.add_argument("--previous-glossary", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            report = plan(Path(args.manifest), Path(args.work_dir), args.max_unit_chars,
                          args.max_batch_chars, args.max_batch_units, args.force)
            code = 0
        elif args.command == "merge":
            report = merge(Path(args.manifest), Path(args.work_dir),
                           Path(args.draft) if args.draft else None,
                           args.source_language, args.target_language)
            code = 0 if report["status"] == "success" else 1
        else:
            report = glossary_impact(Path(args.work_dir), Path(args.previous_glossary))
            code = 0
        print(json.dumps(report, ensure_ascii=False))
        return code
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, KeyError, TypeError) as exc:
        failure = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(failure, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
