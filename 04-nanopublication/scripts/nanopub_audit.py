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

PROVENANCE_KEYS = ("title", "authors", "year", "doi", "version", "source_file")
INFERENCE_TYPES = {"inference", "inferred", "indirect", "indirect_inference", "derived_inference"}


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
        if not isinstance(evidence_id, str) or not evidence_id.strip():
            errors.append(f"result.evidence[{index}]: missing stable evidence_id")
            continue
        if evidence_id in indexed:
            errors.append(f"result.evidence: duplicate evidence_id {evidence_id!r}")
            continue
        indexed[evidence_id] = item
    return indexed


def nonempty(value):
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict, tuple, set)):
        return bool(value)
    return True


def normalized_path(value):
    if not isinstance(value, str):
        return None
    value = value.strip().replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value or None


def author_names(value):
    """Canonicalize only structure/whitespace; never invent or expand names."""
    if isinstance(value, list):
        names = []
        for item in value:
            names.extend(author_names(item))
        return tuple(names)
    if isinstance(value, dict):
        for key in ("name", "full_name", "fullName", "display_name"):
            if isinstance(value.get(key), str):
                return author_names(value[key])
        given = value.get("given_names", value.get("givenNames", value.get("given", "")))
        family = value.get("surname", value.get("family_name", value.get("familyName", value.get("family", ""))))
        return author_names(" ".join(str(part).strip() for part in (given, family) if str(part).strip()))
    if isinstance(value, str):
        parts = re.split(r"\n\s*\n", value.strip()) if re.search(r"\n\s*\n", value) else [value]
        return tuple(re.sub(r"\s+", " ", part).strip().casefold() for part in parts if part.strip())
    return tuple()


def metadata_text(value):
    if isinstance(value, str):
        return re.sub(r"\s+", " ", value).strip()
    if isinstance(value, list):
        return " ".join(filter(None, (metadata_text(item) for item in value)))
    return ""


def document_metadata(manifest):
    """Build expected metadata from the cited material/case, not from provenance itself."""
    documents = {}
    materials = [item for item in manifest.get("materials", []) if isinstance(item, dict)]
    paths = {normalized_path(item.get("path")) for item in materials if normalized_path(item.get("path"))}
    inline = [item for item in manifest.get("inline_blocks", []) if isinstance(item, dict)]

    def record(source_file):
        key = normalized_path(source_file)
        return documents.setdefault(key, {}) if key else None

    def assign(target, key, value):
        if target is not None and key in {"title", "authors", "year", "doi", "version"} and value is not None:
            target.setdefault(key, value)

    for material in materials:
        target = record(material.get("path"))
        for key in ("title", "authors", "year", "doi", "version"):
            assign(target, key, material.get(key))
        for block in material.get("blocks", []):
            if isinstance(block, dict) and block.get("kind") == "article-title":
                assign(target, "title", block.get("text"))

    for block in inline:
        match = re.search(r"\.(title|authors)(?:#B\d+)?$", str(block.get("block_id", "")))
        if match and block.get("kind") == "metadata":
            assign(record(block.get("source_file")), match.group(1), block.get("text"))

    def references_in(value):
        found = set()
        if isinstance(value, dict):
            for item in value.values():
                found.update(references_in(item))
        elif isinstance(value, list):
            for item in value:
                found.update(references_in(item))
        elif isinstance(value, str):
            path = normalized_path(value)
            if path in paths:
                found.add(path)
        return found

    def document_id(value):
        if not isinstance(value, dict):
            return None
        for key in ("document_id", "documentId", "paper_id", "paperId"):
            if value.get(key) is not None:
                return str(value[key])
        return None

    def walk(value):
        if isinstance(value, list):
            for item in value:
                walk(item)
            return
        if not isinstance(value, dict):
            return
        if "title" in value or "authors" in value:
            found = references_in(value)
            identifier = document_id(value)
            if identifier:
                for material in materials:
                    if material.get("document_id") == identifier:
                        found.add(normalized_path(material.get("path")))
                for block in inline:
                    if str(block.get("document_id")) == identifier:
                        found.add(normalized_path(block.get("source_file")))
            if not found and len(paths) == 1:
                found = set(paths)
            if not found and not paths:
                inline_sources = {normalized_path(block.get("source_file")) for block in inline}
                inline_sources.discard(None)
                if len(inline_sources) == 1:
                    found = inline_sources
            for source_file in found:
                target = record(source_file)
                assign(target, "title", value.get("title"))
                assign(target, "authors", value.get("authors"))
                assign(target, "year", value.get("year"))
                assign(target, "doi", value.get("doi"))
                assign(target, "version", value.get("version", value.get("source_version")))
        for item in value.values():
            if isinstance(item, (dict, list)):
                walk(item)

    walk(manifest.get("input_case"))
    return documents


def validate_provenance(manifest, provenance, cited_files, errors, warnings):
    start = len(errors)
    if not isinstance(provenance, dict):
        errors.append("result.provenance is missing; use explicit null/not-reported fields rather than omitting provenance")
        return
    if "documents" in provenance:
        supplied = provenance.get("documents")
        if not isinstance(supplied, list) or not supplied:
            errors.append("provenance.documents must be a non-empty array for multi-document evidence")
            return
    else:
        supplied = [provenance]
    records = {}
    for index, item in enumerate(supplied):
        location = f"provenance[{index}]" if "documents" in provenance else "provenance"
        if not isinstance(item, dict):
            errors.append(f"{location}: not an object")
            continue
        for key in PROVENANCE_KEYS:
            if key not in item:
                errors.append(f"{location}.{key} absent; add null/not reported when unavailable")
        source_file = normalized_path(item.get("source_file"))
        if cited_files and not source_file:
            errors.append(f"{location}.source_file must identify the cited evidence document")
            continue
        if source_file:
            if source_file in records:
                errors.append(f"provenance: duplicate source_file record {source_file!r}")
            records[source_file] = item
    expected_documents = document_metadata(manifest)
    for source_file in sorted(cited_files):
        item = records.get(source_file)
        if item is None:
            errors.append(f"provenance does not describe cited evidence document {source_file!r}")
            continue
        expected = expected_documents.get(source_file, {})
        for key in ("title", "authors", "year", "doi", "version"):
            if key not in item:
                continue
            expected_value = expected.get(key)
            supplied_value = item.get(key)
            if expected_value is None:
                if nonempty(supplied_value) and key in {"title", "authors"}:
                    warnings.append(f"provenance.{key} for {source_file!r} has no extracted metadata control; Agent must verify it against the document")
                continue
            if key == "authors":
                matches = author_names(supplied_value) == author_names(expected_value)
            elif key == "title":
                matches = metadata_text(supplied_value).casefold() == metadata_text(expected_value).casefold()
            else:
                matches = str(supplied_value).strip() == str(expected_value).strip()
            if not matches:
                errors.append(
                    f"provenance.{key} is inconsistent with cited evidence document {source_file!r}: "
                    f"expected {expected_value!r}, supplied {supplied_value!r}"
                )
    if len(errors) > start:
        return


def bare_confidence(value):
    text = str(value or "").strip().casefold()
    return bool(re.fullmatch(r"(?:\d+(?:\.\d+)?%?|low|medium|high|低|中|高)", text))


def rejected_candidates_of(result, rejected, errors):
    if rejected is not None:
        candidates = rejected
    elif isinstance(result, dict):
        candidates = (
            list_field(result.get("quality_check", {}), "rejected_inferences")
            + list_field(result.get("quality_check", {}), "rejected_candidates")
            + list_field(result, "rejected_candidates")
        )
    else:
        candidates = []
    if not isinstance(candidates, list):
        errors.append("rejected_candidates must be an array")
        return []
    for index, item in enumerate(candidates):
        if not isinstance(item, dict):
            errors.append(f"rejected_candidates[{index}]: not an object")
            continue
        statement = item.get("statement", item.get("assertion", item.get("candidate", item.get("content"))))
        if not nonempty(statement):
            errors.append(f"rejected_candidates[{index}]: preserve the rejected candidate statement")
        if not nonempty(item.get("reason", item.get("rejection_reason"))):
            errors.append(f"rejected_candidates[{index}]: an explicit rejection reason is required")
    return candidates


def audit(manifest, draft, assertions, evidence_path=None, provenance=None, quality=None, rejected=None):
    mapping = source_map(manifest)
    errors, warnings, records = [], [], []
    pool = evidence_pool(draft, errors, evidence_path)
    bindings = {}
    outer_evidence = draft.get("evidence", [])
    if not isinstance(outer_evidence, list):
        errors.append("draft.evidence must be an array")
        outer_evidence = []

    def bind(assertion_id, evidence_id, item):
        if not isinstance(assertion_id, str) or not isinstance(evidence_id, str):
            errors.append("Evidence binding assertion_id and evidence_id must be strings")
            return
        key = (assertion_id, evidence_id)
        if evidence_id in pool:
            source = pool[evidence_id]
            if item.get("block_id") and source.get("block_id") != item.get("block_id"):
                errors.append(f"Evidence {evidence_id!r} has inconsistent source block bindings")
            item = {**item, **source}
        signature = (item.get("block_id"), item.get("quote"), item.get("evidence_relation", item.get("relation")))
        if key in bindings and bindings[key][0] != signature:
            errors.append(f"Evidence {evidence_id!r} has conflicting bindings for assertion {assertion_id!r}")
        if key not in bindings or (not bindings[key][0][1] and signature[1]):
            bindings[key] = (signature, item)

    for item in outer_evidence:
        if not isinstance(item, dict):
            errors.append("draft.evidence entries must be objects")
            continue
        assertion_ids = item.get("assertion_ids", item.get("assertion_id"))
        if assertion_ids is None:
            assertion_ids = re.findall(r"\b[A-Za-z][\w.-]*\d+\b", str(item.get("supports", "")))
        for assertion_id in values_of(assertion_ids):
            for evidence_id in values_of(item.get("evidence_ids", item.get("evidence_id"))):
                bind(assertion_id, evidence_id, item)
    for evidence_id, item in pool.items():
        for assertion_id in values_of(item.get("assertion_ids", item.get("assertion_id"))):
            bind(assertion_id, evidence_id, item)
        if item.get("assertion_id") is None and item.get("assertion_ids") is None:
            for outer in outer_evidence:
                if not isinstance(outer, dict):
                    continue
                linked_assertions = values_of(outer.get("assertion_ids", outer.get("assertion_id"))) or re.findall(
                    r"\b[A-Za-z][\w.-]*\d+\b", str(outer.get("supports", ""))
                )
                for assertion_id in linked_assertions:
                    if re.search(rf"(?<![\w.-]){re.escape(str(evidence_id))}(?![\w.-])", str(outer.get("supports", ""))):
                        bind(assertion_id, evidence_id, {**outer, **item})

    if not isinstance(assertions, list):
        errors.append("assertions must be an array")
        assertions = []
    ids = {
        assertion.get("assertion_id", assertion.get("local_id", assertion.get("id")))
        for assertion in assertions if isinstance(assertion, dict)
    }
    seen_ids = set()
    if not assertions:
        errors.append("No assertions supplied; a reading-only or unsupported result must be explicitly partial.")
    cited_files = set()
    for index, assertion in enumerate(assertions):
        location = f"assertions[{index}]"
        local_error_start = len(errors)
        if not isinstance(assertion, dict):
            errors.append(f"{location}: not an object")
            continue
        local_id = assertion.get("assertion_id", assertion.get("local_id", assertion.get("id")))
        statement = assertion.get("assertion", assertion.get("statement", assertion.get("content", "")))
        if not isinstance(local_id, str) or not local_id.strip() or local_id in seen_ids:
            errors.append(f"{location}: missing or duplicate local assertion ID")
        if isinstance(local_id, str):
            seen_ids.add(local_id)
        if not isinstance(statement, str) or not statement.strip():
            errors.append(f"{location}: empty assertion statement")
        if not assertion.get("type"):
            warnings.append(f"{location}: missing local assertion type or controlled-vocabulary mapping")
        evidence_ids = assertion.get("evidence_ids", assertion.get("evidence", []))
        if isinstance(evidence_ids, str):
            evidence_ids = [evidence_ids]
        if not isinstance(evidence_ids, list) or not evidence_ids:
            errors.append(f"{location}: no evidence IDs bound")
            evidence_ids = []
        linked, bound = [], set()
        for evidence_id in evidence_ids:
            if not isinstance(evidence_id, str):
                errors.append(f"{location}: evidence ID must be a string")
                continue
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
                errors.append(f"{location}/{evidence_id}: declare direct, indirect/inference or background evidence")
            source_file = normalized_path(block.get("source_file"))
            if source_file:
                cited_files.add(source_file)
            linked.append({
                "evidence_id": evidence_id, "block_id": item.get("block_id"),
                "source_file": source_file, "document_id": block.get("document_id"),
                "source_id": block.get("source_id"), "paragraph_id": block.get("paragraph_id"),
                "page": block.get("page"), "line_start": block.get("line_start"),
                "quote": quote, "relation": relation,
                "binding": item.get("binding_basis", item.get("supports", "explicit assertion_id/evidence_id")),
            })
        non_background = [item for item in linked if item["relation"] in {"direct", "indirect", "inference"}]
        if linked and not non_background:
            errors.append(f"{location}: background-only evidence cannot support an accepted assertion")
        support_type = assertion.get(
            "support_type", assertion.get("claim_type", assertion.get("reasoning_type", assertion.get("evidence_relation")))
        )
        assertion_type = str(assertion.get("type", "")).strip().casefold()
        is_inference = (
            assertion.get("is_inference") is True
            or str(support_type or "").strip().casefold() in INFERENCE_TYPES
            or assertion_type in INFERENCE_TYPES
        )
        if non_background and not any(item["relation"] == "direct" for item in non_background) and not is_inference:
            errors.append(f"{location}: no direct support; explicitly mark an indirect/inference assertion or reject it")
        confidence = assertion.get("confidence_rationale", assertion.get("confidence_basis"))
        if not confidence:
            confidence = assertion.get("confidence") if isinstance(assertion.get("confidence"), str) else None
        if not str(confidence or "").strip() or bare_confidence(confidence):
            errors.append(f"{location}: missing confidence rationale; add an explanation, not a bare score/rating")
        for key in ("subject", "predicate", "object"):
            if not nonempty(assertion.get(key)):
                errors.append(f"{location}: fully qualified {key} is required")
        if not any(key in assertion for key in ("qualifiers", "conditions", "scope")):
            errors.append(f"{location}: qualifiers/conditions/scope must be explicit (use an empty value only when none apply)")
        records.append({
            "local_id": local_id, "statement": statement,
            "subject": assertion.get("subject"), "predicate": assertion.get("predicate"),
            "object": assertion.get("object"),
            "qualifiers": assertion.get("qualifiers", assertion.get("conditions", assertion.get("scope"))),
            "type": assertion.get("type"), "evidence": linked,
            "support_type": "inference" if is_inference else "direct" if any(item["relation"] == "direct" for item in linked) else "unresolved",
            "controlled_vocabulary_mapping": assertion.get("controlled_vocabulary_mapping"),
            "confidence_rationale": confidence,
            "conditions": assertion.get("conditions", assertion.get("scope")),
            "review_status": assertion.get("review_status", "requires Agent semantic review"),
            "semantic_atomicity": "requires Agent review",
            "mechanical_errors": errors[local_error_start:],
        })

    result = draft.get("result", {})
    quality = quality if quality is not None else result.get("quality_check", {}) if isinstance(result, dict) else {}
    if not isinstance(quality, dict):
        errors.append("quality_check must be an object")
        quality = {}
    conflicts = quality.get("conflicts", quality.get("source_conflicts", []))
    if not isinstance(conflicts, list):
        errors.append("quality_check.conflicts must be an array")
        conflicts = []
    for index, conflict in enumerate(conflicts):
        if not isinstance(conflict, dict):
            errors.append(f"quality_check.conflicts[{index}]: not an object")
            continue
        related = values_of(conflict.get("assertion_ids", conflict.get("assertions", [])))
        if not related or any(identifier not in ids for identifier in related):
            errors.append(f"quality_check.conflicts[{index}]: conflict must name actual assertion_ids")
        for evidence_id in values_of(conflict.get("evidence_ids", [])):
            if evidence_id not in pool:
                errors.append(f"quality_check.conflicts[{index}]: unknown evidence ID {evidence_id!r}")
            else:
                block = mapping.get(pool[evidence_id].get("block_id"))
                if block and normalized_path(block.get("source_file")):
                    cited_files.add(normalized_path(block.get("source_file")))
        if not str(conflict.get("description", conflict.get("reason", ""))).strip():
            errors.append(f"quality_check.conflicts[{index}]: describe the conflict; do not silently merge it")
    provenance = provenance if provenance is not None else result.get("provenance") if isinstance(result, dict) else None
    provenance_error_start = len(errors)
    validate_provenance(manifest, provenance, cited_files, errors, warnings)
    provenance_failed = len(errors) > provenance_error_start
    rejected_candidates = rejected_candidates_of(result, rejected, errors)
    for record in records:
        record["mechanical_status"] = (
            "accepted_candidate" if not record["mechanical_errors"] and not provenance_failed else "rejected_or_partial"
        )
    return errors, warnings, records, conflicts, rejected_candidates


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
        validation = {"status": "failed", "case_id": None, "errors": failure["uncertainties"]}
        write_json(output / "validation.json", validation)
        return validation


def main(argv=None):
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
    args = parser.parse_args(argv)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    manifest, draft = {}, {}
    try:
        manifest = read_json(args.manifest)
        draft = read_json(args.draft)
        if not isinstance(manifest, dict) or not isinstance(draft, dict):
            raise ValueError("manifest and draft must each be one JSON object")
        assertions = assertions_of(draft, args.assertions_json)
        provenance = optional_json(args.provenance_json, None)
        quality = optional_json(args.quality_json, None)
        rejected = optional_json(args.rejected_json, None)
        errors, warnings, records, conflicts, rejected_candidates = audit(
            manifest, draft, assertions, args.evidence_json, provenance, quality, rejected
        )
        if draft.get("status") not in {"success", "partial", "failed"}:
            errors.append("draft status must be success, partial or failed")
        result = draft.get("result", {})
        incomplete = draft.get("status") != "success"
        accepted_count = sum(record["mechanical_status"] == "accepted_candidate" for record in records) if not errors else 0
        review = {
            "status": "issues_found" if errors else "partial" if incomplete else "mechanical_checks_complete",
            "draft_status": draft.get("status"), "case_id": manifest.get("case_id"),
            "assertion_record_count": len(records), "accepted_assertion_count": accepted_count,
            "errors": errors, "warnings": warnings, "assertions": records,
            "rejected_candidates": rejected_candidates, "conflicts": conflicts,
            "semantic_atomicity_and_evidence_sufficiency": "not performed by this script",
            "rdf_uri_or_signature_validation": "not claimed",
        }
        export = {
            "case_id": manifest.get("case_id"),
            "status": "failed" if draft.get("status") == "failed" else "partial" if errors or incomplete else "mechanical_checks_complete_semantic_review_required",
            "draft_status": draft.get("status"), "assertions": records,
            "provenance": provenance if provenance is not None else result.get("provenance") if isinstance(result, dict) else None,
            "conflicts": conflicts, "rejected_candidates": rejected_candidates,
            "uncertainties": draft.get("uncertainties", []), "change_log": draft.get("change_log", []),
        }
        write_json(output / "nanopublications.json", export)
        write_json(output / "assertion_review.json", review)
        if not args.finalize and (errors or incomplete) and stale_success_exists(output):
            validation = failure_finalization(args.manifest, output)
            review["finalizer_status"] = validation.get("status", "failed")
            review["stale_success_invalidated"] = True
            write_json(output / "assertion_review.json", review)
        if args.finalize:
            final_draft = dict(draft)
            if errors or incomplete:
                final_draft["status"] = "partial" if args.allow_partial and draft.get("status") != "failed" else "failed"
                final_draft["uncertainties"] = list(draft.get("uncertainties", [])) + [
                    {
                        "field": "assertion_evidence_binding", "reason": error,
                        "action": "Reject or repair this assertion before claiming success.",
                    }
                    for error in errors
                ]
            path = output / "semantic_draft.audited.json"
            write_json(path, final_draft)
            validation = finalize(Path(args.manifest), path, output)
            review["finalizer_status"] = validation["status"]
            write_json(output / "assertion_review.json", review)
            if validation["status"] == "failed":
                return 2
        print(json.dumps({
            "status": review["status"], "assertions": len(records),
            "accepted": accepted_count, "errors": len(errors), "warnings": len(warnings),
        }, ensure_ascii=False))
        return 1 if errors or incomplete else 0
    except Exception as exc:
        message = f"Cannot audit nanopublications: {type(exc).__name__}: {exc}"
        review = {
            "status": "failed", "draft_status": draft.get("status") if isinstance(draft, dict) else None,
            "case_id": manifest.get("case_id") if isinstance(manifest, dict) else None,
            "assertion_record_count": 0, "accepted_assertion_count": 0,
            "errors": [message], "warnings": [], "assertions": [], "conflicts": [],
            "rejected_candidates": [], "rdf_uri_or_signature_validation": "not claimed",
        }
        export = {
            "case_id": review["case_id"], "status": "failed", "assertions": [],
            "provenance": None, "conflicts": [], "rejected_candidates": [],
            "uncertainties": [{"field": "draft", "reason": message}],
        }
        if args.finalize or stale_success_exists(output):
            validation = failure_finalization(args.manifest, output)
            review["finalizer_status"] = validation.get("status", "failed")
            review["stale_success_invalidated"] = True
        write_json(output / "nanopublications.json", export)
        write_json(output / "assertion_review.json", review)
        print(json.dumps(review, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
