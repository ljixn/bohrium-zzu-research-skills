#!/usr/bin/env python3
"""Generate source candidates and validate Agent-authored experimental audits.

This utility never interprets a scalar as a scientific fact or runs an experiment.
The Agent supplies scopes, six-element sections and semantic manuscript claims.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

SCOPE_KEYS = ("experiment", "model", "dataset", "stage")
COVERAGE_KEYS = ("steps", "setup", "parameters", "datasets", "controls", "reproducibility_limitations")
SETUP_KEYS = ("hardware", "software", "seed", "repeats")
NUMBER = re.compile(r"(?<![\w.])[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?%?(?![\w]|\.\d)")


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def normalized(text):
    return re.sub(r"\s+", " ", str(text)).strip()


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def stable_candidate_id(kind, source, locator, value):
    """Stable content observation ID; different files/values cannot collide silently."""
    payload = json.dumps([kind, source, locator, value], ensure_ascii=False, sort_keys=True,
                         separators=(",", ":")).encode("utf-8")
    return kind + "-" + hashlib.sha256(payload).hexdigest()[:24]


def format_key_path(path):
    """Encode dictionary keys unambiguously, including dots, brackets and digits.

    Identifier-like keys retain the readable dotted form. Every other mapping
    key uses a JSON string in brackets; list indexes alone use decimal brackets.
    The root scalar is ``$``. Thus ``a.b`` and the literal key ``"a.b"`` differ.
    """
    if not path:
        return "$"
    result = ""
    for component, is_index in path:
        if is_index:
            result += f"[{component}]"
        elif component.isidentifier() and not component.isdigit():
            result += ("." if result else "") + component
        else:
            result += "[" + json.dumps(component, ensure_ascii=False) + "]"
    return result


def config_candidates(value, source, scope=None):
    """Conservatively flatten every scalar with its exact escaped nested path."""
    scope = dict(scope or {})
    output = []

    def visit(item, path, inherited_scope):
        local_scope = dict(inherited_scope)
        if isinstance(item, dict):
            for key, child in item.items():
                if key in SCOPE_KEYS and isinstance(child, (str, int)) and not isinstance(child, bool):
                    local_scope[key] = str(child)
                visit(child, path + [(str(key), False)], local_scope)
        elif isinstance(item, list):
            for index, child in enumerate(item):
                visit(child, path + [(str(index), True)], local_scope)
        elif item is None or isinstance(item, (str, int, float, bool)):
            key_path = format_key_path(path)
            name = path[-1][0] if path else "value"
            output.append({"candidate_id": stable_candidate_id("config", source, key_path, item),
                           "name": name, "key_path": key_path, "value": item, "unit": None,
                           "scope": local_scope, "source": {"file": source, "key_path": key_path},
                           "status": "candidate_requires_agent_review"})
        else:
            raise ValueError(f"Unsupported config value at {format_key_path(path)}: {type(item).__name__}")

    visit(value, [], scope)
    return output


def table_candidates(path, delimiter=None):
    """Retain headers, row numbers, column names and individual cell locators."""
    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle, delimiter=delimiter or ("\t" if path.suffix.lower() == ".tsv" else ",")))
    if not rows:
        return []
    headers = rows[0]
    output = []
    for row_index, row in enumerate(rows[1:], 2):
        for column_index, cell in enumerate(row, 1):
            header = headers[column_index - 1] if column_index <= len(headers) else f"column_{column_index}"
            locator = f"R{row_index}C{column_index}"
            source_name = path.as_posix()
            output.append({"candidate_id": stable_candidate_id("table", source_name, locator, [headers, row, cell]),
                           "name": header, "value": cell, "unit": None, "scope": {},
                           "source": {"file": path.as_posix(), "row": row_index, "column": column_index,
                                      "column_name": header, "headers": headers, "row_values": row, "cell": cell},
                           "status": "candidate_requires_agent_review"})
    return output


def merge_candidates(earlier, newer):
    """Append new observations without replacing earlier config/table evidence."""
    merged, seen = [], set()
    for item in list(earlier) + list(newer):
        if not isinstance(item, dict) or not item.get("candidate_id"):
            raise ValueError("Every merged candidate requires a stable candidate_id.")
        identity = (item["candidate_id"], json.dumps(item, ensure_ascii=False, sort_keys=True))
        if identity not in seen:
            seen.add(identity)
            merged.append(item)
    identifiers = [item["candidate_id"] for item in merged]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("A stable candidate_id refers to different observations; regenerate candidates.")
    return merged


def source_pointer(item):
    source = item.get("source", item.get("source_location", {}))
    return source if isinstance(source, dict) else {}


def validate_scope(scope):
    if not isinstance(scope, dict):
        return ["scope must be an object with experiment/model/dataset/stage keys."]
    return [f"unknown scope key: {key}" for key in scope if key not in SCOPE_KEYS]


def exact_value(value):
    if isinstance(value, bool) or value is None:
        return str(value).casefold()
    return normalized(value)


def validate_parameters(parameters, candidates=None):
    errors, warnings = [], []
    by_scope = defaultdict(list)
    supplied = candidates if candidates is not None else []
    has_config_candidates = any(source_pointer(candidate).get("key_path") for candidate in supplied)
    has_table_candidates = any(source_pointer(candidate).get("cell") is not None for candidate in supplied)
    seen_ids = set()
    for index, item in enumerate(parameters):
        identifier = item.get("id", f"parameter[{index}]")
        if identifier in seen_ids:
            errors.append(f"{identifier}: duplicate parameter ID.")
        seen_ids.add(identifier)
        errors.extend(f"{identifier}: {error}" for error in validate_scope(item.get("scope")))
        if not item.get("name") or "value" not in item:
            errors.append(f"{identifier}: name and exact value are required.")
        pointer = source_pointer(item)
        if not pointer.get("file") or not (pointer.get("key_path") or pointer.get("cell") is not None or pointer.get("block_id")):
            errors.append(f"{identifier}: source must include file plus key_path, cell or block_id.")
        if pointer.get("cell") is not None and not all(key in pointer for key in ("row", "column", "column_name", "headers", "row_values")):
            errors.append(f"{identifier}: table source requires row, column, column_name, headers and row_values.")
        key = (item.get("name"), tuple((scope, normalized(item.get("scope", {}).get(scope, ""))) for scope in SCOPE_KEYS))
        by_scope[key].append(item)
        pointer_matched = False
        if has_config_candidates and pointer.get("key_path") and not any(
                source_pointer(candidate).get("file") == pointer.get("file")
                and source_pointer(candidate).get("key_path") == pointer.get("key_path")
                for candidate in supplied):
            errors.append(f"{identifier}: config source file/key path is absent from supplied candidates.")
        matched_candidates = []
        for candidate in supplied:
            source = source_pointer(candidate)
            matches = (pointer.get("key_path") and (pointer.get("file"), pointer.get("key_path")) == (source.get("file"), source.get("key_path")))
            matches = matches or (pointer.get("cell") is not None
                                  and (pointer.get("file"), pointer.get("row"), pointer.get("column"))
                                  == (source.get("file"), source.get("row"), source.get("column")))
            if matches:
                pointer_matched = True
                matched_candidates.append(candidate)
        if matched_candidates:
            value_matches = [candidate for candidate in matched_candidates
                             if exact_value(candidate.get("value")) == exact_value(item.get("value"))]
            if not value_matches:
                errors.append(f"{identifier}: value differs from every matched config/table observation at {pointer.get('key_path', pointer.get('cell'))}.")
            elif len({exact_value(candidate.get("value")) for candidate in matched_candidates}) > 1:
                warnings.append(f"{identifier}: multiple historical values exist at this source locator; review recency/scope and retain conflicts.")
            if pointer.get("cell") is not None:
                locator_fields = ("column_name", "headers", "row_values", "cell")
                if value_matches and not any(all(pointer.get(key) == source_pointer(candidate).get(key)
                                                 for key in locator_fields) for candidate in value_matches):
                    errors.append(f"{identifier}: table locator/content does not match the observation with the claimed value.")
        if has_table_candidates and pointer.get("cell") is not None and not pointer_matched:
            errors.append(f"{identifier}: table source file/row/column is absent from supplied candidates.")
    conflicts = []
    for (name, scope), claims in by_scope.items():
        distinct = {exact_value(claim.get("value")) for claim in claims}
        if len(distinct) > 1:
            conflict = {"name": name, "scope": dict(scope), "claims": claims, "resolution": "unresolved"}
            conflicts.append(conflict)
            if not any(claim.get("conflict_acknowledged") for claim in claims):
                errors.append(f"Same-name parameter {name!r} has conflicting values within one scope; retain both and request author resolution.")
        elif len(claims) > 1 and len({json.dumps(source_pointer(claim), sort_keys=True) for claim in claims}) > 1:
            warnings.append(f"Repeated parameter {name!r} has corroborating values from multiple sources; verify recency and applicability.")
    return errors, warnings, conflicts


def validate_setup(setup):
    errors, missing = [], []
    if not isinstance(setup, list):
        return ["setup_inventory must be an array of scoped experiment inventories."], []
    if not setup:
        return [], [{"field": "setup", "scope": {},
                     "question": "For each experiment/model/dataset/stage, which hardware, software versions, random seeds and repeat counts were used?",
                     "reason": "No scoped setup inventory was supplied; these values must not be inferred or transferred from another scope."}]
    seen = set()
    for index, item in enumerate(setup):
        identifier = item.get("id", f"setup[{index}]")
        errors.extend(f"{identifier}: {error}" for error in validate_scope(item.get("scope")))
        scope_key = json.dumps(item.get("scope", {}), ensure_ascii=False, sort_keys=True)
        if scope_key in seen:
            errors.append(f"{identifier}: duplicate setup inventory for the same experiment/model/dataset/stage scope.")
        seen.add(scope_key)
        for field in SETUP_KEYS:
            entry = item.get(field)
            values = entry if isinstance(entry, list) else [entry]
            for value in values:
                absent = value is None or value == "" or value == [] or value == {}
                not_reported = isinstance(value, dict) and value.get("status") in {"not_reported", "missing", "unknown"}
                if isinstance(value, dict) and not not_reported and value.get("value") in (None, "", [], {}):
                    absent = True
                if absent or not_reported:
                    missing.append({"field": f"{identifier}.{field}", "scope": item.get("scope"),
                                    "question": f"Which {field} applies specifically to this experimental scope?",
                                    "reason": "Required to reproduce this scope; do not transfer a value from another experiment."})
                    continue
                pointer = source_pointer(value) if isinstance(value, dict) else {}
                if not isinstance(value, dict) or "value" not in value or not (pointer.get("file") or pointer.get("block_id")):
                    errors.append(f"{identifier}.{field}: every reported setup value needs a value and source file or block_id; bare scalars are insufficient.")
    return errors, missing


def coverage_matrix(inventory):
    """Count sourced substantive content, never a bare ``status=covered`` flag."""
    matrix = {}
    metadata = {"id", "status", "source", "source_location", "scope", "evidence", "evidence_block_ids"}
    for key in COVERAGE_KEYS:
        value = inventory.get("parameters" if key == "parameters" else key, [])
        items = value if isinstance(value, list) else [value]
        substantive = []
        for item in items:
            if not isinstance(item, dict):
                continue
            pointer = source_pointer(item)
            sourced = bool(pointer.get("file") or pointer.get("block_id") or item.get("evidence_block_ids") or item.get("evidence"))
            if key == "parameters":
                valid = (bool(item.get("name")) and "value" in item and item.get("value") not in (None, "")
                         and isinstance(item.get("scope"), dict) and sourced)
            else:
                payload = [field_value for field, field_value in item.items()
                           if field not in metadata and field_value not in (None, "", [], {})
                           and not (isinstance(field_value, dict) and field_value.get("status") in {"not_reported", "missing", "unknown"})]
                valid = bool(payload and sourced)
            if valid:
                substantive.append(item)
        matrix[key] = {"status": "covered" if substantive else "missing_or_not_reported",
                       "item_count": len(substantive),
                       "rule": "sourced normal parameter" if key == "parameters" else "sourced substantive content; status alone ignored"}
    return matrix


def coverage_missing_information(matrix):
    """Turn each absent six-element class into a concrete, scoped author request."""
    questions = {
        "steps": "What are the ordered input–operation–output steps, including decision conditions and the separation of training, validation and testing?",
        "setup": "Which hardware, software versions, seeds and repeat counts apply to each experiment/model/dataset/stage scope?",
        "parameters": "Which parameter names, exact values, units and experiment/model/dataset/stage scopes were actually used?",
        "datasets": "Which dataset names, versions, preprocessing steps, split counts/proportions and subset purposes were used?",
        "controls": "Which baseline/control and experimental groups were compared, under which shared conditions, changed factor, metrics and reported results?",
        "reproducibility_limitations": "Which commands, code/data versions, access conditions, unresolved conflicts and concrete failure scenarios limit reproduction?",
    }
    return [{"field": key, "question": questions[key],
             "reason": "This required element has no sourced substantive inventory item; leave it not reported rather than inventing content."}
            for key in COVERAGE_KEYS if matrix.get(key, {}).get("status") != "covered"]


def conflict_questions(conflicts):
    output = []
    for index, conflict in enumerate(conflicts):
        if not isinstance(conflict, dict) or conflict.get("resolution") != "unresolved":
            continue
        field = conflict.get("field", conflict.get("name", f"conflict[{index}]"))
        output.append({"field": field,
                       "question": f"Which reported value or condition for {field!r} applies to each declared scope, and which source governs the current manuscript?",
                       "reason": "Conflicting source records remain unresolved; do not silently choose, average or combine them."})
    return output


def validate_manuscript(inventory, candidates=None):
    errors, warnings = [], []
    claims = inventory.get("manuscript_claims", [])
    if not isinstance(claims, list):
        return ["manuscript_claims must be an array."], warnings
    parameters = inventory.get("parameters", [])
    parameter_values = defaultdict(set)
    for parameter in parameters:
        parameter_values[str(parameter.get("name"))].add(exact_value(parameter.get("value")))
    for index, claim in enumerate(claims):
        identifier = claim.get("id", f"claim[{index}]")
        text = claim.get("text", "")
        pointer = source_pointer(claim)
        if not pointer.get("file") and not pointer.get("block_id"):
            errors.append(f"{identifier}: numeric/parameter manuscript claim needs a source pointer.")
        name = claim.get("parameter_name")
        if name:
            value = exact_value(claim.get("value"))
            scoped = [parameter for parameter in parameters if parameter.get("name") == name and parameter.get("scope") == claim.get("scope")]
            if not scoped:
                errors.append(f"{identifier}: manuscript parameter {name!r} has no matching scoped parameter inventory entry.")
            elif value not in {exact_value(parameter.get("value")) for parameter in scoped}:
                errors.append(f"{identifier}: manuscript value differs from the parameter inventory for the same scope.")
            if pointer.get("key_path") and not any(source_pointer(parameter).get("key_path") == pointer.get("key_path")
                                                   and source_pointer(parameter).get("file") == pointer.get("file")
                                                   and parameter.get("scope") == claim.get("scope") for parameter in scoped):
                errors.append(f"{identifier}: manuscript source pointer does not match the parameter inventory in the same scope.")
        for number in NUMBER.findall(str(text)):
            if number not in {exact_value(claim.get("value")), *map(str, claim.get("source_numbers", []))}:
                warnings.append(f"{identifier}: verify manuscript number {number!r} against its cited source; numeric similarity alone is not semantic validation.")
    supplied = candidates if candidates is not None else []
    has_config_candidates = any(source_pointer(candidate).get("key_path") for candidate in supplied)
    has_table_candidates = any(source_pointer(candidate).get("cell") is not None for candidate in supplied)
    known_cells = defaultdict(list)
    for candidate in supplied:
        source = source_pointer(candidate)
        if source.get("cell") is not None:
            known_cells[(source.get("file"), source.get("row"), source.get("column"))].append(candidate)
    for index, claim in enumerate(claims):
        identifier = claim.get("id", f"claim[{index}]")
        pointer = source_pointer(claim)
        if has_table_candidates and pointer.get("cell") is not None:
            key = (pointer.get("file"), pointer.get("row"), pointer.get("column"))
            matched_cells = known_cells.get(key, [])
            if not matched_cells:
                errors.append(f"{identifier}: table source file/row/column is absent from supplied candidates.")
            else:
                locator_fields = ("column_name", "headers", "row_values", "cell")
                compatible = [candidate for candidate in matched_cells
                              if all(pointer.get(field) == source_pointer(candidate).get(field) for field in locator_fields)]
                if not compatible:
                    errors.append(f"{identifier}: table source locator/content differs from every supplied observation.")
                elif "value" not in claim or not any(exact_value(claim.get("value")) == exact_value(source_pointer(candidate).get("cell"))
                                                     for candidate in compatible):
                    errors.append(f"{identifier}: manuscript value must equal the actual cited table cell value.")
        if pointer.get("key_path") and has_config_candidates:
            matched = [candidate for candidate in supplied
                       if source_pointer(candidate).get("file") == pointer.get("file")
                       and source_pointer(candidate).get("key_path") == pointer.get("key_path")]
            if not matched:
                errors.append(f"{identifier}: config source file/key path is absent from supplied candidates.")
            elif "value" not in claim or not any(exact_value(claim.get("value")) == exact_value(candidate.get("value"))
                                                  for candidate in matched):
                errors.append(f"{identifier}: manuscript value differs from every cited config observation.")
    return errors, warnings


def exported_numeric_audit(inventory):
    """Account for every number written to methods.md or experiments.md.

    A claim covers an exact exported quote (``exported_quote`` or ``text``).
    Non-claim numbers need an exact, reasoned, explicitly audited exclusion.
    """
    artifacts = (("methods.md", inventory.get("methods_text", "")),
                 ("experiments.md", inventory.get("experiments_text", "")))
    occurrences = []
    for artifact, text in artifacts:
        if not isinstance(text, str):
            continue
        for match in NUMBER.finditer(text):
            occurrences.append({"artifact": artifact, "offset": match.start(), "number": match.group(0),
                                "line": text.count("\n", 0, match.start()) + 1,
                                "context": text.splitlines()[text.count("\n", 0, match.start())][:1000],
                                "coverage": "uncovered"})
    invalid = []
    claims = inventory.get("manuscript_claims", [])
    for index, claim in enumerate(claims if isinstance(claims, list) else []):
        if not isinstance(claim, dict):
            continue
        quote = claim.get("exported_quote", claim.get("text", ""))
        if not isinstance(quote, str) or not quote:
            continue
        for artifact, text in artifacts:
            start = 0
            while True:
                offset = text.find(quote, start)
                if offset < 0:
                    break
                end = offset + len(quote)
                for occurrence in occurrences:
                    if occurrence["artifact"] == artifact and offset <= occurrence["offset"] < end:
                        occurrence["coverage"] = "claim"
                        occurrence["claim_id"] = claim.get("id", f"claim[{index}]")
                start = offset + max(1, len(quote))
    exclusions = inventory.get("manuscript_numeric_exclusions", inventory.get("numeric_claim_exclusions", []))
    if exclusions is None:
        exclusions = []
    if not isinstance(exclusions, list):
        exclusions = []
        invalid.append("manuscript_numeric_exclusions must be an array.")
    for index, exclusion in enumerate(exclusions):
        identifier = exclusion.get("id", f"exclusion[{index}]") if isinstance(exclusion, dict) else f"exclusion[{index}]"
        if not isinstance(exclusion, dict) or exclusion.get("audited") is not True:
            invalid.append(f"{identifier}: explicit numeric exclusion requires audited=true.")
            continue
        artifact, quote = exclusion.get("artifact"), exclusion.get("quote")
        reason = normalized(exclusion.get("reason", ""))
        if artifact not in {"methods.md", "experiments.md"} or not isinstance(quote, str) or not quote or not reason:
            invalid.append(f"{identifier}: exclusion requires artifact, exact quote and substantive reason.")
            continue
        text = dict(artifacts)[artifact]
        spans, start = [], 0
        while True:
            offset = text.find(quote, start)
            if offset < 0:
                break
            spans.append((offset, offset + len(quote)))
            start = offset + max(1, len(quote))
        if not spans:
            invalid.append(f"{identifier}: exclusion quote is absent from {artifact}.")
            continue
        selected = exclusion.get("numbers", [exclusion.get("number")] if "number" in exclusion else [])
        selected = [str(value) for value in selected]
        matched = False
        for occurrence in occurrences:
            if occurrence["artifact"] != artifact or occurrence["coverage"] != "uncovered":
                continue
            if any(start <= occurrence["offset"] < end for start, end in spans) and (
                    not selected or occurrence["number"] in selected):
                occurrence["coverage"] = "excluded"
                occurrence["exclusion_id"] = identifier
                occurrence["exclusion_reason"] = reason
                matched = True
        if not matched:
            invalid.append(f"{identifier}: exclusion did not match any uncovered exported number.")
    uncovered = [{key: value for key, value in item.items() if key != "coverage"}
                 for item in occurrences if item["coverage"] == "uncovered"]
    return {"status": "passed" if not uncovered and not invalid else "failed",
            "exported_numeric_count": len(occurrences),
            "covered_count": sum(item["coverage"] == "claim" for item in occurrences),
            "excluded_count": sum(item["coverage"] == "excluded" for item in occurrences),
            "occurrences": occurrences, "uncovered": uncovered, "invalid_exclusions": invalid}


def validate_inventory(inventory, candidates=None):
    errors, warnings = [], []
    for field in ("methods_text", "experiments_text"):
        if not isinstance(inventory.get(field), str) or not inventory[field].strip():
            errors.append(f"{field} must contain editable prose; an explicit partial artifact will be preserved without claiming completion.")
    parameter_errors, parameter_warnings, conflicts = validate_parameters(inventory.get("parameters", []), candidates)
    setup_errors, missing = validate_setup(inventory.get("setup_inventory", []))
    claim_errors, claim_warnings = validate_manuscript(inventory, candidates)
    numeric_audit = exported_numeric_audit(inventory)
    numeric_errors = [f"Exported manuscript number {item['number']!r} at {item['artifact']}:{item['line']} lacks a source-bound claim or audited exclusion."
                      for item in numeric_audit["uncovered"]] + numeric_audit["invalid_exclusions"]
    errors.extend(parameter_errors + setup_errors + claim_errors + numeric_errors)
    warnings.extend(parameter_warnings + claim_warnings)
    supplied_conflicts = inventory.get("conflicts", [])
    for conflict in supplied_conflicts:
        if not conflict.get("claims") or conflict.get("resolution") not in {"unresolved", "author_resolved"}:
            errors.append("Each declared conflict requires claims and unresolved/author_resolved resolution.")
    for item in inventory.get("missing_information", []):
        if not item.get("question") or not item.get("field"):
            errors.append("Each missing-information item requires field and actionable question.")
    matrix = coverage_matrix(inventory)
    six_complete = all(value["status"] == "covered" for value in matrix.values())
    if not six_complete:
        warnings.append("One or more of the six required elements is missing/not reported; completion_status cannot be complete.")
    all_conflicts = conflicts + list(supplied_conflicts)
    unresolved = any(conflict.get("resolution") == "unresolved" for conflict in all_conflicts)
    coverage_missing = coverage_missing_information(matrix)
    conflict_missing = conflict_questions(all_conflicts)
    full_success = not errors and six_complete and not missing and not unresolved
    completion_status = "failed" if errors else ("complete" if full_success else "partial")
    return {"status": "passed" if not errors else "failed", "completion_status": completion_status,
            "case_id": inventory.get("case_id"),
            "full_success": full_success, "errors": errors, "warnings": warnings,
            "six_element_coverage": matrix, "setup_missing_information": missing,
            "coverage_missing_information": coverage_missing,
            "conflict_questions": conflict_missing,
            "detected_conflicts": all_conflicts, "exported_numeric_claims": numeric_audit,
            "checks": {"nested_key_paths_preserved": all("key_path" in source_pointer(item) or "cell" in source_pointer(item) or "block_id" in source_pointer(item) for item in inventory.get("parameters", [])),
                       "scope_keys_valid": not any("scope" in error for error in errors),
                       "table_cell_locators_present": all(all(key in source_pointer(item) for key in ("row", "column", "column_name", "headers", "row_values")) for item in inventory.get("parameters", []) if "cell" in source_pointer(item)),
                       "setup_inventory_independent": not setup_errors,
                       "setup_values_sourced": not any("setup value" in error for error in setup_errors),
                       "six_element_complete": six_complete,
                       "exported_numeric_claims_accounted": numeric_audit["status"] == "passed",
                       "manuscript_alignment_checked": not claim_errors and not numeric_errors,
                       "experiments_run_by_this_tool": False,
                       "semantic_correctness_claimed": False}}


def export_artifacts(inventory, output, review):
    """Write editable artifacts and preserve explicit partial placeholders on failure.

    Placeholder text declares the missing Agent-authored prose; it is never counted
    as substantive coverage or successful chapter generation.
    """
    output.mkdir(parents=True, exist_ok=True)
    artifact_status = {}
    for field, filename, title in (("methods_text", "methods.md", "Methods"),
                                   ("experiments_text", "experiments.md", "Experiments")):
        value = inventory.get(field)
        complete = isinstance(value, str) and bool(value.strip())
        text = value if complete else (
            f"# {title}\n\nStatus: `failed`; the Agent did not supply editable {field}. "
            "This placeholder preserves the artifact boundary and is not a completed chapter.\n")
        (output / filename).write_text(text, encoding="utf-8")
        artifact_status[filename] = "agent_authored" if complete else "explicit_placeholder_incomplete"
    fields = ["id", "name", "value", "unit", "experiment", "model", "dataset", "stage", "source_file", "source_key_path", "source_row", "source_column", "source_column_name", "source_block_id"]
    with (output / "parameter_table.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in inventory.get("parameters", []):
            pointer = source_pointer(item)
            row = {key: item.get(key, "") for key in fields}
            row.update({key: item.get("scope", {}).get(key, "") for key in SCOPE_KEYS})
            row.update({"source_file": pointer.get("file", ""), "source_key_path": pointer.get("key_path", ""),
                        "source_row": pointer.get("row", ""), "source_column": pointer.get("column", ""),
                        "source_column_name": pointer.get("column_name", ""), "source_block_id": pointer.get("block_id", "")})
            writer.writerow(row)
    missing_information = (review["setup_missing_information"] + review["coverage_missing_information"]
                           + review["conflict_questions"] + list(inventory.get("missing_information", [])))
    unique_missing = {}
    for item in missing_information:
        if isinstance(item, dict):
            unique_missing[(item.get("field"), item.get("question"))] = item
    review["editable_artifact_status"] = artifact_status
    dump(output / "reproducibility_audit.json", {**review, "conflicts": review["detected_conflicts"],
             "missing_information": list(unique_missing.values()),
             "setup_inventory": inventory.get("setup_inventory", []), "manuscript_claims": inventory.get("manuscript_claims", [])})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["candidates", "validate"])
    parser.add_argument("--input", action="append", default=[], help="Config JSON for candidates; repeatable and merged across runs")
    parser.add_argument("--table", action="append", default=[], help="CSV/TSV table to index; repeatable")
    parser.add_argument("--inventory", help="Agent-authored experiment_inventory.json")
    parser.add_argument("--candidates", help="Previously generated candidate JSON")
    parser.add_argument("--output", default="/app/output")
    args = parser.parse_args()
    output = Path(args.output)
    if args.command == "candidates":
        candidate_path = output / "experiment_candidates.json"
        earlier = []
        if candidate_path.is_file():
            earlier_payload = load(candidate_path)
            earlier = earlier_payload.get("candidates", [])
            if not isinstance(earlier, list):
                raise ValueError("Existing experiment_candidates.json has no candidate array; refusing to overwrite it.")
        new = []
        for raw in args.input:
            path = Path(raw).resolve()
            source = path.as_posix()  # resolved identity avoids same-basename collisions
            new.extend(config_candidates(load(path), source))
        for raw in args.table:
            new.extend(table_candidates(Path(raw).resolve()))
        candidates = merge_candidates(earlier, new)
        result = {"status": "candidates_require_agent_review", "candidates": candidates,
                  "previous_candidate_count": len(earlier), "new_candidate_count": len(new),
                  "candidate_count": len(candidates)}
        dump(candidate_path, result)
    else:
        if not args.inventory:
            raise ValueError("validate requires --inventory")
        inventory = load(args.inventory)
        candidates = load(args.candidates).get("candidates", []) if args.candidates else None
        review = validate_inventory(inventory, candidates)
        export_artifacts(inventory, output, review)
        dump(output / "experiment_validation.json", review)
        result = review
    print(json.dumps({"status": result["status"], "completion_status": result.get("completion_status")}, ensure_ascii=False))
    if result["status"] == "failed":
        return 2
    if result.get("completion_status") == "partial":
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
