#!/usr/bin/env python3
"""Validate a real Agent draft and atomically write honest deliverables.

The draft is an integration contract, not an answer template. The current Agent
performs semantic work; this module never calls an LLM or substitutes examples.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from materials import (atomic_write, dump_json, flatten_text, load_json,
                       normalized, quote_in_sources, source_map)
from citations import find_citations

DRAFT_KEYS = {"case_id", "contract_fields", "result", "status", "evidence",
              "uncertainties", "change_log"}


def failure_result(case_id, reason):
    return {
        "case_id": case_id,
        "status": "failed",
        "result": None,
        "sources": [],
        "uncertainties": [{"field": "result", "reason": reason,
                           "action": "Inspect validation.json and complete the semantic draft from the actual input."}],
        "change_log": [{"action": "preserve_failure_instead_of_fabricating",
                        "evidence": "validation.json"}],
    }


def contract_fields(contract):
    if isinstance(contract, dict):
        if isinstance(contract.get("required"), list):
            return [item for item in contract["required"] if isinstance(item, str)]
        for key in ("fields", "properties"):
            if isinstance(contract.get(key), dict):
                return list(contract[key])
        if isinstance(contract.get("fields"), list):
            return [item.get("name") if isinstance(item, dict) else item
                    for item in contract["fields"]]
    if isinstance(contract, list):
        return [item.get("name") if isinstance(item, dict) else item for item in contract]
    return []


def validate_draft(draft, manifest):
    errors, warnings = [], []
    if not isinstance(draft, dict):
        return ["Draft must be one JSON object."], warnings
    expected_id = manifest.get("case_id")
    if expected_id is not None and draft.get("case_id") != expected_id:
        errors.append("Draft case_id does not equal the input case_id.")
    if expected_id is None and draft.get("case_id") is not None:
        errors.append("Input has no case_id; a draft may not invent one.")
    if not isinstance(draft.get("result"), (dict, list)):
        errors.append("Draft result must be an object or array.")
    evidence = draft.get("evidence", [])
    if not isinstance(evidence, list):
        errors.append("Draft evidence must be an array.")
        evidence = []
    mapping = source_map(manifest)
    for index, item in enumerate(evidence, 1):
        if not isinstance(item, dict):
            errors.append(f"evidence[{index}] is not an object.")
            continue
        block = mapping.get(item.get("block_id"))
        if block is None:
            errors.append(f"evidence[{index}] has an unknown block_id.")
        elif not quote_in_sources(item.get("quote"), {item["block_id"]: block}):
            errors.append(f"evidence[{index}] quote is not a whitespace-normalized substring of its cited block.")
        if not item.get("supports"):
            warnings.append(f"evidence[{index}] should name the claim it supports.")
    for key in ("uncertainties", "change_log"):
        if not isinstance(draft.get(key, []), list):
            errors.append(f"Draft {key} must be an array.")
    status = draft.get("status")
    if status not in {"success", "partial", "failed"}:
        errors.append("Draft status must be success, partial or failed.")
    if status == "success" and not evidence:
        errors.append("Success requires at least one source evidence entry; put it in evidence (not an unvalidated sources alias).")
    if status == "partial" and not draft.get("uncertainties"):
        warnings.append("Partial status should explain unfinished or unsupported work.")
    return errors, warnings


def make_result(draft, manifest):
    supplied = draft.get("result")
    official_fields = contract_fields(manifest.get("output_contract"))
    draft_fields = draft.get("contract_fields")
    if draft_fields is not None and (not isinstance(draft_fields, list)
                                     or not all(isinstance(field, str) for field in draft_fields)):
        raise ValueError("Draft contract_fields must be an array of field names.")
    declared = official_fields or draft_fields or []
    if official_fields and draft_fields:
        if draft_fields != official_fields:
            raise ValueError("Draft contract_fields must exactly match the official output_contract fields.")
    if declared:
        missing = [field for field in declared if field != "case_id" and field not in supplied]
        if missing:
            raise ValueError("Draft result is missing declared output_contract fields: " + ", ".join(missing))
        result = dict(supplied)
        # The input case identity is authoritative and cannot be overridden by
        # a result field supplied by the Agent.
        result = {**result, "case_id": manifest.get("case_id")}
        return result
    return {
        "case_id": manifest.get("case_id"),
        "status": draft["status"],
        "result": supplied,
        "sources": draft.get("evidence", []),
        "uncertainties": draft.get("uncertainties", []),
        "change_log": draft.get("change_log", []),
    }


def check_edit_protection(draft, manifest):
    """Optional checks used when a draft declares polishing edits."""
    result = draft.get("result", {})
    if not isinstance(result, dict):
        return []
    edits = result.get("edits", result.get("polishing"))
    if not isinstance(edits, list):
        return []
    mapping = source_map(manifest)
    errors = []
    for index, edit in enumerate(edits, 1):
        if not isinstance(edit, dict):
            continue
        original = edit.get("original_text", edit.get("original"))
        polished = edit.get("polished_text", edit.get("polished"))
        block = mapping.get(edit.get("block_id"))
        if block is not None and isinstance(original, str) and normalized(original) not in normalized(block.get("text", "")):
            errors.append(f"Edit {index} original_text is not present in the cited source block.")
        if isinstance(original, str) and isinstance(polished, str):
            if find_citations(original) != find_citations(polished):
                errors.append(f"Edit {index} changes citation markers without explicit manual review.")
            for pattern, label in ((r"(?<!\w)[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?%?(?!\w)", "numeric"),
                                   (r"\$[^$\n]+\$|\\(?:begin|end)\{[^}]+\}", "math delimiter")):
                if re.findall(pattern, original) != re.findall(pattern, polished):
                    errors.append(f"Edit {index} changes protected {label} content.")
    return errors


def finalize(manifest_path: Path, draft_path: Path | None, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    manifest = load_json(manifest_path)
    case_id = manifest.get("case_id")
    errors = []
    warnings = list(manifest.get("warnings", []))
    final_status = "failed"
    result = failure_result(case_id, "No semantic draft was finalized. Preparation alone is not a completed answer.")
    if draft_path is not None:
        try:
            draft = load_json(draft_path)
            errors, draft_warnings = validate_draft(draft, manifest)
            errors.extend(check_edit_protection(draft, manifest))
            warnings.extend(draft_warnings)
            if not errors:
                candidate = make_result(draft, manifest)
                declared = contract_fields(manifest.get("output_contract")) or draft.get("contract_fields") or []
                if "status" in declared and candidate.get("status") != draft["status"]:
                    errors.append("Contract status must exactly match the authoritative draft status.")
                elif draft["status"] != "success":
                    if candidate.get("status") not in (None, "success", draft["status"]):
                        errors.append("Draft status conflicts with the status stored in result.")
                    candidate["status"] = draft["status"]
                elif candidate.get("status") in {"partial", "failed"}:
                    errors.append("Draft status conflicts with the status stored in result.")
                if not errors:
                    result = candidate
                    final_status = draft["status"]
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
            errors.append(f"Cannot finalize semantic draft: {type(exc).__name__}: {exc}")
    else:
        errors.append("Semantic draft missing; an Agent must read the sources and write it.")
    checks = [
        {"name": "input_case_id_preserved", "passed": result.get("case_id") == case_id},
        {"name": "result_is_valid_json", "passed": True},
        {"name": "semantic_draft_validated", "passed": not errors},
        {"name": "source_quotes_checked", "passed": not any("quote" in error or "block_id" in error for error in errors)},
    ]
    validation = {
        "schema_version": "2.0",
        "status": "failed" if errors else ("partial" if final_status == "partial" else final_status),
        "case_id": case_id,
        "official_contract_status": manifest.get("output_contract_status"),
        "checks": checks, "errors": errors, "warnings": warnings,
        "evidence_count": len(result.get("sources", [])) if isinstance(result, dict) else 0,
        "notes": ["Local checks do not prove semantic correctness or official evaluation success.",
                  "PDF text is a candidate extraction; visual review and OCR are required when needed."],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    dump_json(output / "result.json", result)
    dump_json(output / "validation.json", validation)
    atomic_write(output / "run_log.txt", "\n".join([
        "Second-version Agent-assisted workflow.",
        f"Manifest: {manifest_path}", f"Draft: {draft_path}",
        f"Validation: {validation['status']}",
        *["ERROR: " + error for error in errors],
        *["WARNING: " + warning for warning in warnings],
    ]) + "\n")
    return validation
