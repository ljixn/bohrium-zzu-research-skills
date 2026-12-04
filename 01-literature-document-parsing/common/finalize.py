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
              "uncertainties", "change_log", "required_artifacts"}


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
    fields = []
    if isinstance(contract, dict):
        if isinstance(contract.get("required"), list):
            fields = contract["required"]
        else:
            for key in ("fields", "properties"):
                if isinstance(contract.get(key), dict):
                    fields = list(contract[key])
                    break
            if not fields and isinstance(contract.get("fields"), list):
                fields = contract["fields"]
    elif isinstance(contract, list):
        fields = contract
    normalized_fields = []
    for item in fields:
        value = item.get("name") if isinstance(item, dict) else item
        if isinstance(value, str) and value.strip() and value.strip() not in normalized_fields:
            normalized_fields.append(value.strip())
    return normalized_fields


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
    supplied = draft.get("result")
    if not isinstance(supplied, (dict, list)):
        errors.append("Draft result must be an object or array.")
    if isinstance(supplied, dict) and "case_id" in supplied and supplied.get("case_id") != expected_id:
        errors.append("Draft result.case_id does not equal the input case_id.")
    if isinstance(supplied, dict) and "status" in supplied and supplied.get("status") not in {"success", "partial", "failed"}:
        errors.append("Draft result.status must be exactly success, partial or failed when present.")
    official_fields = contract_fields(manifest.get("output_contract"))
    declared_fields = contract_fields(draft.get("contract_fields"))
    if official_fields and "contract_fields" in draft and set(declared_fields) != set(official_fields):
        errors.append("Draft contract_fields must exactly match the original output_contract fields.")
    if (official_fields or declared_fields) and not isinstance(supplied, dict):
        errors.append("A contracted draft result must be an object with named fields.")
    required_artifacts = draft.get("required_artifacts", [])
    if not isinstance(required_artifacts, list) or any(not isinstance(item, str) or not item.strip()
                                                       for item in required_artifacts):
        errors.append("Draft required_artifacts must be an array of non-empty relative paths.")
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
            continue
        if not quote_in_sources(item.get("quote"), {item["block_id"]: block}):
            errors.append(f"evidence[{index}] quote is not a whitespace-normalized substring of its cited block.")
        for field in ("source_file", "paragraph_id", "page", "document_id", "paper_id", "bbox"):
            if field not in item or item.get(field) is None:
                continue
            expected = block.get(field)
            if expected is None or str(item.get(field)) != str(expected):
                errors.append(f"evidence[{index}] {field} does not match its cited source block.")
        if item.get("source_id") is not None:
            allowed = {str(value) for value in (block.get("source_id"), block.get("document_id"),
                                                block.get("paper_id")) if value is not None}
            if str(item["source_id"]) not in allowed:
                errors.append(f"evidence[{index}] source_id does not match its cited source block or document.")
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
    supplied_fields = contract_fields(draft.get("contract_fields"))
    if official and "contract_fields" in draft and set(supplied_fields) != set(official):
        raise ValueError("Draft contract_fields do not match the actual output_contract")
    declared = official or supplied_fields
    if declared:
        if not isinstance(supplied, dict):
            raise ValueError("A contracted draft result must be an object.")
        missing = [field for field in declared if field != "case_id" and field not in supplied]
        if missing:
            raise ValueError("Draft result is missing original output_contract fields: " + ", ".join(missing))
        result = dict(supplied)
        result["case_id"] = manifest.get("case_id")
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
            def citation_signature(text):
                return [{key: value for key, value in citation.items() if key not in {"start", "end"}}
                        for citation in find_citations(text)]
            if citation_signature(original) != citation_signature(polished):
                errors.append(f"Edit {index} changes citation markers without explicit manual review.")
            for pattern, label in ((r"(?<!\w)[+\-−]?\d+(?:\.\d+)?(?:[eE][+\-−]?\d+)?%?(?!\w)", "numeric"),
                                   (r"\$[^$\n]+\$|\\(?:begin|end)\{[^}]+\}", "math delimiter")):
                if re.findall(pattern, original) != re.findall(pattern, polished):
                    errors.append(f"Edit {index} changes protected {label} content.")
    return errors


def valid_png(path):
    """Validate PNG chunks, CRCs and compressed image data, not only IEND."""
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
            if (zlib.crc32(kind + payload) & 0xffffffff) != expected_crc:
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


def check_pdf_task_gate(gate, draft, manifest, output, manifest_path):
    """Bind final success to the reviewed PDF artifacts, not prose claims."""
    if draft.get("status") != "success":
        return []
    errors = []
    review_path = output / "parsing_review.json"
    document_path = output / "document.md"
    if not review_path.is_file() or not document_path.is_file():
        return errors
    try:
        review = load_json(review_path)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        return [f"Task gate: parsing_review.json is unreadable: {type(exc).__name__}: {exc}"]
    if review.get("case_id") != manifest.get("case_id"):
        errors.append("Task gate: parsing review case_id does not match the input")
    matching_sources = [material for material in manifest.get("materials", [])
                        if material.get("type") == "pdf" and material.get("sha256") == review.get("source_sha256")]
    if gate.get("require_source_and_document_hash", True) and len(matching_sources) != 1:
        errors.append("Task gate: parsing review must identify exactly one input PDF by SHA-256")
    if review.get("status") != gate.get("success_review_status", "agent_reviewed"):
        errors.append("Task gate: success requires an agent-reviewed layout")
    visual = review.get("visual_review") or {}
    page_count = review.get("page_count", 0)
    if gate.get("require_visual_review") and not visual.get("performed"):
        errors.append("Task gate: success requires actual visual review")
    if set(visual.get("pages", [])) != set(range(1, page_count + 1)):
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
    pages = review.get("pages", [])
    if not isinstance(pages, list) or {page.get("page") for page in pages if isinstance(page, dict)} != set(range(1, page_count + 1)):
        errors.append("Task gate: reviewed page inventory does not cover every PDF page")
        pages = []
    if "previews/" in gate.get("success_artifacts", []):
        for page in pages:
            preview = page.get("preview")
            relative = Path(preview) if isinstance(preview, str) else None
            if (relative is None or relative.is_absolute() or ".." in relative.parts
                    or not valid_png(output / relative)):
                errors.append(f"Task gate: page {page.get('page')} lacks a safe, complete genuine PNG preview")
    return errors


def task_gate():
    """Load optional package-local artifact declarations, never task answers."""
    path = Path(__file__).resolve().parent.parent / "task_gate.json"
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(value, dict):
            return value
    except (OSError, UnicodeError, json.JSONDecodeError):
        pass
    return {"required_artifacts": ["__invalid_task_gate_configuration__"]}


def task_required_artifacts(gate=None):
    gate = task_gate() if gate is None else gate
    fields = gate.get("required_artifacts", [])
    if isinstance(fields, list) and all(isinstance(item, str) and item.strip() for item in fields):
        return list(dict.fromkeys(fields))
    return ["__invalid_task_gate_configuration__"]


def check_required_artifacts(draft, output):
    errors = []
    for raw in draft.get("required_artifacts", []) if isinstance(draft, dict) else []:
        relative = Path(raw)
        if relative.is_absolute() or ".." in relative.parts:
            errors.append(f"Required artifact has an unsafe path: {raw}")
            continue
        is_pattern = any(char in raw for char in "*?[")
        targets = list(output.glob(raw)) if is_pattern else [output / relative]
        if not targets:
            errors.append(f"Required artifact is missing: {raw}")
            continue
        valid = []
        issued = False
        for target in targets:
            try:
                contained = target.resolve().is_relative_to(output.resolve())
            except OSError:
                contained = False
            if not contained or target.is_symlink():
                errors.append(f"Required artifact has an unsafe path: {raw}")
                issued = True
                continue
            if not target.exists():
                errors.append(f"Required artifact is missing: {raw}")
                issued = True
                continue
            if target.is_file() and target.stat().st_size > 0:
                valid.append(target)
            elif (target.is_dir() and not relative.suffix
                  and any(path.is_file() and not path.is_symlink() and path.stat().st_size > 0
                          for path in target.rglob("*"))):
                valid.append(target)
        if not valid and not issued:
            errors.append(f"Required artifact is empty or has the wrong type: {raw}")
    return errors


def nested_value(value, path):
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def directory_hashes(directory):
    if not directory.is_dir() or directory.is_symlink():
        return None
    hashes = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            return None
        if path.is_file():
            hashes[path.relative_to(directory).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def check_task_gate(gate, draft, manifest, output):
    """Validate review status, case identity and declared hashes for this run."""
    errors = []
    success = isinstance(draft, dict) and draft.get("status") == "success"
    declared = draft.get("required_artifacts", []) if isinstance(draft, dict) else []
    required = list(declared) if isinstance(declared, list) else []
    required.extend(task_required_artifacts(gate))
    if success:
        extra = gate.get("success_artifacts", [])
        if not isinstance(extra, list) or any(not isinstance(item, str) for item in extra):
            errors.append("Task gate success_artifacts must be an array of paths.")
        else:
            required.extend(extra)
    gate_draft = dict(draft) if isinstance(draft, dict) else {"required_artifacts": []}
    gate_draft["required_artifacts"] = list(dict.fromkeys(required))
    errors.extend(check_required_artifacts(gate_draft, output))
    rules = gate.get("json_rules", [])
    if not isinstance(rules, list):
        return errors + ["Task gate json_rules must be an array."]
    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("path"), str):
            errors.append("Each task gate JSON rule requires a literal relative path.")
            continue
        relative = Path(rule["path"])
        target = output / relative
        if relative.is_absolute() or ".." in relative.parts or target.is_symlink():
            errors.append(f"Task gate JSON artifact is unsafe: {rule['path']}")
            continue
        if not target.is_file():
            errors.append(f"Task gate JSON artifact is missing or not a file: {rule['path']}")
            continue
        try:
            payload = json.loads(target.read_text(encoding="utf-8-sig"))
            if not isinstance(payload, dict):
                raise ValueError("review artifact must contain one JSON object")
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"Task gate JSON artifact {rule['path']} is invalid: {type(exc).__name__}: {exc}")
            continue
        if rule.get("case_id") is True and payload.get("case_id") != manifest.get("case_id"):
            errors.append(f"Task gate artifact {rule['path']} belongs to another case or lacks the current case_id.")
        if not success:
            continue
        status_in = rule.get("status_in")
        if isinstance(status_in, list) and payload.get("status") not in status_in:
            errors.append(f"Task gate artifact {rule['path']} has non-success status {payload.get('status')!r}.")
        for field in rule.get("forbid_status", []):
            if payload.get("status") == field:
                errors.append(f"Task gate artifact {rule['path']} has forbidden status {field!r}.")
        for path in rule.get("required_true", []):
            if nested_value(payload, path) is not True:
                errors.append(f"Task gate artifact {rule['path']} requires true {path}.")
        for path in rule.get("required_nonempty", []):
            value = nested_value(payload, path)
            if value is None or value == "" or value == [] or value == {}:
                errors.append(f"Task gate artifact {rule['path']} requires non-empty {path}.")
        for path, expected in rule.get("equals", {}).items():
            if nested_value(payload, path) != expected:
                errors.append(f"Task gate artifact {rule['path']} does not satisfy {path}={expected!r}.")
        for field, artifact in rule.get("hash_targets", {}).items():
            if not isinstance(artifact, str):
                errors.append(f"Task gate artifact {rule['path']} has an invalid hash target.")
                continue
            candidate = output / artifact
            relative_target = Path(artifact)
            if (relative_target.is_absolute() or ".." in relative_target.parts
                    or not candidate.is_file() or candidate.is_symlink()
                    or payload.get(field) != hashlib.sha256(candidate.read_bytes()).hexdigest()):
                errors.append(f"Task gate artifact {rule['path']} has missing/stale hash binding for {artifact}.")
        for tree_rule in rule.get("hash_trees", []):
            if not isinstance(tree_rule, dict):
                errors.append(f"Task gate artifact {rule['path']} has an invalid tree hash rule.")
                continue
            field = tree_rule.get("field")
            directory_name = tree_rule.get("directory")
            if not isinstance(field, str) or not isinstance(directory_name, str):
                errors.append(f"Task gate artifact {rule['path']} has an incomplete tree hash rule.")
                continue
            directory_relative = Path(directory_name)
            if directory_relative.is_absolute() or ".." in directory_relative.parts:
                errors.append(f"Task gate artifact {rule['path']} has an unsafe tree hash directory.")
                continue
            actual = directory_hashes(output / directory_relative)
            expected = nested_value(payload, field)
            if not isinstance(expected, dict) or not expected or expected != actual:
                errors.append(f"Task gate artifact {rule['path']} has missing/stale tree hash binding for {directory_name}.")
    return errors


def any_required_artifact_present(draft, output):
    for raw in draft.get("required_artifacts", []) if isinstance(draft, dict) else []:
        single = dict(draft)
        single["required_artifacts"] = [raw]
        if not check_required_artifacts(single, output):
            return True
    return False


def preserve_failed_draft(result, draft, case_id, errors):
    """Retain real work without presenting an invalid draft as successful."""
    if isinstance(draft, dict) and nonfinite_paths(draft):
        result["preserved_draft_status"] = "rejected_nonfinite_json"
        return result
    if not isinstance(draft, dict) or not isinstance(draft.get("result"), (dict, list)):
        return result
    reason = "Semantic draft failed validation: " + " | ".join(errors)
    preserved = failure_result(case_id, reason)
    if draft.get("status") in {"partial", "failed"}:
        preserved["result"] = draft.get("result")
    else:
        preserved["unvalidated_result"] = draft.get("result")
    preserved["candidate_sources_unvalidated"] = draft.get("evidence", [])
    uncertainties = draft.get("uncertainties", [])
    preserved["uncertainties"] = (uncertainties if isinstance(uncertainties, list) else []) + [
        {"field": "validation", "reason": error} for error in errors]
    preserved["change_log"] = draft.get("change_log", []) if isinstance(draft.get("change_log", []), list) else []
    preserved["preserved_draft_status"] = draft.get("status")
    return preserved


def finalize(manifest_path: Path, draft_path: Path | None, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    errors = []
    warnings = []
    final_status = "failed"
    artifact_issues = []
    gate = task_gate()
    draft = None
    try:
        manifest = load_json(manifest_path)
        if not isinstance(manifest, dict):
            raise ValueError("Material manifest must be one JSON object.")
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
        manifest = {"case_id": None, "warnings": [], "output_contract": None,
                    "output_contract_status": "manifest_unavailable"}
        errors.append(f"Cannot load material manifest: {type(exc).__name__}: {exc}")
    case_id = manifest.get("case_id")
    manifest_warnings = manifest.get("warnings", [])
    if isinstance(manifest_warnings, list):
        warnings.extend(manifest_warnings)
    else:
        errors.append("Material manifest warnings must be an array.")
    result = failure_result(case_id, "No valid semantic draft was finalized. Preparation alone is not a completed answer.")
    if not errors and draft_path is not None:
        try:
            draft = load_json(draft_path)
            package_artifacts = task_required_artifacts(gate)
            if isinstance(draft, dict) and package_artifacts:
                declared_artifacts = draft.get("required_artifacts", [])
                if isinstance(declared_artifacts, list):
                    draft = dict(draft)
                    draft["required_artifacts"] = list(dict.fromkeys(package_artifacts + declared_artifacts))
            draft_errors, draft_warnings = validate_draft(draft, manifest)
            errors.extend(draft_errors)
            if isinstance(draft, dict):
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
                artifact_issues = check_task_gate(gate, draft, manifest, output)
                artifact_issues.extend(check_pdf_task_gate(gate, draft, manifest, output, manifest_path))
                primary = gate.get("primary_artifacts", draft.get("required_artifacts", []))
                primary_draft = dict(draft)
                primary_draft["required_artifacts"] = primary if isinstance(primary, list) else []
                fatal_artifact_issues = [issue for issue in artifact_issues
                                         if "another case" in issue or "unsafe" in issue]
                primary_present = any_required_artifact_present(primary_draft, output)
                early_partial = (draft["status"] == "partial" and gate.get("allow_partial_before_artifacts") is True
                                 and not primary_present)
                if artifact_issues and draft["status"] == "partial" and (primary_present or early_partial):
                    errors.extend(fatal_artifact_issues)
                    warnings.extend("Partial artifact limitation: " + issue for issue in artifact_issues
                                    if issue not in fatal_artifact_issues)
                else:
                    errors.extend(artifact_issues)
                final_status = draft["status"]
        except Exception as exc:
            # The finalization boundary must invalidate stale success even for a
            # malformed internal manifest shape or a validator programming error.
            errors.append(f"Cannot finalize semantic draft: {type(exc).__name__}: {exc}")
    elif not errors:
        errors.append("Semantic draft missing; an Agent must read the sources and write it.")
    if not isinstance(result, dict) or result.get("case_id") != case_id:
        errors.append("Final result case_id does not equal the input case_id.")
    if errors:
        result = preserve_failed_draft(result, draft, case_id, errors)
        final_status = "failed"
    evidence = draft.get("evidence", []) if isinstance(draft, dict) else []
    evidence_count = len(evidence) if isinstance(evidence, list) else 0
    checks = [
        {"name": "input_case_id_preserved", "passed": result.get("case_id") == case_id},
        {"name": "result_is_valid_json", "passed": True},
        {"name": "semantic_draft_validated", "passed": not errors},
        {"name": "source_quotes_checked", "passed": not any("quote" in error or "block_id" in error for error in errors)},
        {"name": "required_artifacts_present", "passed": not artifact_issues},
    ]
    validation = {
        "schema_version": "2.1",
        "status": "failed" if errors else final_status,
        "case_id": case_id,
        "official_contract_status": manifest.get("output_contract_status"),
        "checks": checks, "errors": errors, "warnings": warnings,
        "evidence_count": evidence_count,
        "notes": ["Local checks do not prove semantic correctness or official evaluation success.",
                  "PDF text is a candidate extraction; visual review and OCR are required when needed."],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    dump_json(output / "agent_review.json", {
        "case_id": case_id, "draft_status": draft.get("status") if isinstance(draft, dict) else None,
        "validation_status": validation["status"],
        "evidence": evidence,
        "evidence_status": "validated" if not errors else "not_fully_validated",
        "uncertainties": draft.get("uncertainties", []) if isinstance(draft, dict) else [],
        "change_log": draft.get("change_log", []) if isinstance(draft, dict) else [],
        "required_artifacts": draft.get("required_artifacts", []) if isinstance(draft, dict) else [],
    })
    dump_json(output / "result.json", result)
    dump_json(output / "validation.json", validation)
    atomic_write(output / "run_log.txt", "\n".join([
        "Third-version Agent-assisted workflow.",
        f"Manifest: {manifest_path}", f"Draft: {draft_path}",
        f"Validation: {validation['status']}",
        *["ERROR: " + error for error in errors],
        *["WARNING: " + warning for warning in warnings],
    ]) + "\n")
    return validation
