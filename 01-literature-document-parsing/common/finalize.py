#!/usr/bin/env python3
"""Validate a real Agent draft and atomically write honest deliverables.

The draft is an integration contract, not an answer template. The current Agent
performs semantic work; this module never calls an LLM or substitutes examples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import zlib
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


def nonfinite_paths(value, path="$"):
    if isinstance(value, float) and not math.isfinite(value):
        return [path]
    if isinstance(value, dict):
        return [found for key, item in value.items() for found in nonfinite_paths(item, f"{path}.{key}")]
    if isinstance(value, list):
        return [found for index, item in enumerate(value) for found in nonfinite_paths(item, f"{path}[{index}]")]
    return []


def validate_draft(draft, manifest):
    errors, warnings = [], []
    if not isinstance(draft, dict):
        return ["Draft must be one JSON object."], warnings
    invalid_numbers = nonfinite_paths(draft)
    if invalid_numbers:
        errors.append("Draft contains non-finite numbers: " + ", ".join(invalid_numbers[:10]))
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
    official = contract_fields(manifest.get("output_contract"))
    supplied_fields = draft.get("contract_fields") or []
    if official and supplied_fields and set(supplied_fields) != set(official):
        raise ValueError("Draft contract_fields do not match the actual output_contract")
    declared = official or supplied_fields
    if declared:
        missing = [field for field in declared if field != "case_id" and field not in supplied]
        if missing:
            raise ValueError("Draft result is missing declared output_contract fields: " + ", ".join(missing))
        result = dict(supplied)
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


def valid_png(path):
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size < 45:
            return False
        data = path.read_bytes()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            return False
        offset = 8
        idat = []
        header = ended = False
        while offset < len(data):
            length = int.from_bytes(data[offset:offset + 4], "big")
            kind = data[offset + 4:offset + 8]
            start, end = offset + 8, offset + 8 + length
            if end + 4 > len(data):
                return False
            payload = data[start:end]
            expected_crc = int.from_bytes(data[end:end + 4], "big")
            if zlib.crc32(kind + payload) & 0xffffffff != expected_crc:
                return False
            if not header:
                if kind != b"IHDR" or length != 13:
                    return False
                header = True
                if int.from_bytes(payload[:4], "big") == 0 or int.from_bytes(payload[4:8], "big") == 0:
                    return False
            elif kind == b"IHDR":
                return False
            if kind == b"IDAT":
                idat.append(payload)
            offset = end + 4
            if kind == b"IEND":
                ended = length == 0 and offset == len(data)
                break
        if not header or not idat or not ended:
            return False
        zlib.decompress(b"".join(idat))
        return True
    except (OSError, ValueError, IndexError, zlib.error):
        return False


def check_pdf_task_gate(draft, manifest, output, manifest_path):
    """Bind final success to the reviewed PDF artifacts, not prose claims."""
    gate_path = Path(__file__).resolve().parents[1] / "task_gate.json"
    if not gate_path.is_file() or draft.get("status") != "success":
        return []
    gate = json.loads(gate_path.read_text(encoding="utf-8"))
    errors = []
    for relative in gate.get("required_artifacts", []):
        if not (output / relative).is_file():
            errors.append(f"Task gate: required artifact is missing: {relative}")
    review_path = output / "parsing_review.json"
    document_path = output / "document.md"
    if not review_path.is_file() or not document_path.is_file():
        return errors
    try:
        review = json.loads(review_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return errors + [f"Task gate: parsing_review.json is unreadable: {type(exc).__name__}"]
    if review.get("case_id") != manifest.get("case_id"):
        errors.append("Task gate: parsing review case_id does not match the input")
    matching_sources = [material for material in manifest.get("materials", [])
                        if material.get("type") == "pdf" and material.get("sha256") == review.get("source_sha256")]
    if gate.get("require_source_and_document_hash", True) and len(matching_sources) != 1:
        errors.append("Task gate: parsing review must identify exactly one input PDF by SHA-256")
    if review.get("status") != gate.get("success_review_status", "agent_reviewed"):
        errors.append("Task gate: success requires an agent-reviewed layout")
    visual = review.get("visual_review") or {}
    if gate.get("require_visual_review") and not visual.get("performed"):
        errors.append("Task gate: success requires actual visual review")
    if set(visual.get("pages", [])) != set(range(1, review.get("page_count", 0) + 1)):
        errors.append("Task gate: visual review does not cover every PDF page")
    coverage = review.get("coverage") or {}
    if (coverage.get("unresolved_blocks") or coverage.get("unreviewed_tables")
            or coverage.get("unreviewed_formulas") or (review.get("ocr") or {}).get("unresolved_pages")):
        errors.append("Task gate: unresolved blocks, OCR pages, tables or formulas remain")
    if coverage.get("candidate_blocks") != coverage.get("included_blocks", 0) + coverage.get("excluded_blocks", 0):
        errors.append("Task gate: candidate coverage accounting is inconsistent")
    reviewed_layout = manifest_path.parent / "reviewed_layout.json"
    if not reviewed_layout.is_file():
        errors.append("Task gate: reviewed_layout.json is missing")
    elif gate.get("require_source_and_document_hash", True):
        actual = hashlib.sha256(reviewed_layout.read_bytes()).hexdigest()
        if review.get("reviewed_layout_sha256") != actual:
            errors.append("Task gate: reviewed_layout.json hash does not match parsing_review.json")
    if gate.get("require_source_and_document_hash", True):
        actual_document_hash = hashlib.sha256(document_path.read_bytes()).hexdigest()
        if review.get("document_sha256") != actual_document_hash:
            errors.append("Task gate: document.md changed after the reviewed artifacts were generated")
    for relative in gate.get("success_artifacts", []):
        if relative != "previews/" and not (output / relative).exists():
            errors.append(f"Task gate: success artifact is missing: {relative}")
    if "previews/" in gate.get("success_artifacts", []):
        for page in review.get("pages", []):
            preview = page.get("preview")
            if not preview or not valid_png(output / preview):
                errors.append(f"Task gate: page {page.get('page')} lacks a complete genuine PNG preview")
    return errors


def finalize(manifest_path: Path, draft_path: Path | None, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    manifest = load_json(manifest_path)
    case_id = manifest.get("case_id")
    errors = []
    warnings = list(manifest.get("warnings", []))
    final_status = "failed"
    result = failure_result(case_id, "No semantic draft was finalized. Preparation alone is not a completed answer.")
    draft = None
    if draft_path is not None:
        try:
            draft = load_json(draft_path)
            errors, draft_warnings = validate_draft(draft, manifest)
            errors.extend(check_edit_protection(draft, manifest))
            warnings.extend(draft_warnings)
            if not errors:
                result = make_result(draft, manifest)
                if draft["status"] != "success":
                    if result.get("status") not in (None, "success", draft["status"]):
                        errors.append("Draft status conflicts with the status stored in result.")
                    result["status"] = draft["status"]
                elif result.get("status") in {"partial", "failed"}:
                    errors.append("Draft status conflicts with the status stored in result.")
                errors.extend(check_pdf_task_gate(draft, manifest, output, manifest_path))
                final_status = "failed" if errors else draft["status"]
                if errors and isinstance(result, dict):
                    result["status"] = "failed"
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
            errors.append(f"Cannot finalize semantic draft: {type(exc).__name__}: {exc}")
    else:
        errors.append("Semantic draft missing; an Agent must read the sources and write it.")
    checks = [
        {"name": "input_case_id_preserved", "passed": result.get("case_id") == case_id},
        {"name": "result_is_valid_json", "passed": True},
        {"name": "semantic_draft_validated", "passed": not errors},
        {"name": "source_quotes_checked", "passed": not any("quote" in error or "block_id" in error for error in errors)},
        {"name": "task_artifact_gate_passed", "passed": not any(error.startswith("Task gate:") for error in errors)},
    ]
    validation = {
        "schema_version": "2.0",
        "status": "failed" if errors else ("partial" if final_status == "partial" else final_status),
        "case_id": case_id,
        "official_contract_status": manifest.get("output_contract_status"),
        "checks": checks, "errors": errors, "warnings": warnings,
        "evidence_count": len(draft.get("evidence", [])) if isinstance(draft, dict) else 0,
        "notes": ["Local checks do not prove semantic correctness or official evaluation success.",
                  "PDF text is a candidate extraction; visual review and OCR are required when needed."],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    dump_json(output / "result.json", result)
    dump_json(output / "validation.json", validation)
    atomic_write(output / "run_log.txt", "\n".join([
        "Task 01 reviewed-layout Agent-assisted workflow.",
        f"Manifest: {manifest_path}", f"Draft: {draft_path}",
        f"Validation: {validation['status']}",
        *["ERROR: " + error for error in errors],
        *["WARNING: " + warning for warning in warnings],
    ]) + "\n")
    return validation
