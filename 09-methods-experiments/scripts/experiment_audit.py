#!/usr/bin/env python3
"""Generate source candidates and validate Agent-authored experimental audits.

This utility never interprets a scalar as a scientific fact or runs an experiment.
The Agent supplies scopes, six-element sections and semantic manuscript claims.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

SCOPE_KEYS = ("experiment", "model", "dataset", "stage")
COVERAGE_KEYS = ("steps", "setup", "parameters", "datasets", "controls", "reproducibility_limitations")
SETUP_KEYS = ("hardware", "software", "seed", "repeats")
NUMBER = re.compile(r"(?<![\w.])[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?%?(?![\w.])")


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def normalized(text):
    return re.sub(r"\s+", " ", str(text)).strip()


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def config_candidates(value, source, scope=None):
    """Conservatively flatten every scalar with its exact nested key path."""
    scope = dict(scope or {})
    output = []

    def visit(item, path, inherited_scope):
        local_scope = dict(inherited_scope)
        if isinstance(item, dict):
            for key, child in item.items():
                if key in SCOPE_KEYS and isinstance(child, (str, int)):
                    local_scope[key] = str(child)
                visit(child, path + [str(key)], local_scope)
        elif isinstance(item, list):
            for index, child in enumerate(item):
                visit(child, path + [str(index)], local_scope)
        elif item is None or isinstance(item, (str, int, float, bool)):
            key_path = ""
            for component in path:
                key_path += f"[{component}]" if component.isdigit() else ("." if key_path else "") + component
            output.append({"candidate_id": f"{source}:{key_path}", "name": path[-1] if path else "value",
                           "key_path": key_path, "value": item, "unit": None, "scope": local_scope,
                           "source": {"file": source, "key_path": key_path},
                           "status": "candidate_requires_agent_review"})
        else:
            raise ValueError(f"Unsupported config value at {path}: {type(item).__name__}")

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
            output.append({"candidate_id": f"{path.as_posix()}:R{row_index}C{column_index}",
                           "name": header, "value": cell, "unit": None, "scope": {},
                           "source": {"file": path.as_posix(), "row": row_index, "column": column_index,
                                      "column_name": header, "headers": headers, "row_values": row, "cell": cell},
                           "status": "candidate_requires_agent_review"})
    return output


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
    for index, item in enumerate(parameters):
        identifier = item.get("id", f"parameter[{index}]")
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
        if candidates and pointer.get("key_path") and any(
                source_pointer(candidate).get("file") == pointer.get("file") for candidate in candidates) and not any(
                source_pointer(candidate).get("file") == pointer.get("file")
                and source_pointer(candidate).get("key_path") == pointer.get("key_path")
                for candidate in candidates):
            errors.append(f"{identifier}: config key path is absent from supplied candidates.")
        for candidate in candidates or []:
            source = candidate.get("source", {})
            matches = (pointer.get("key_path") and (pointer.get("file"), pointer.get("key_path")) == (source.get("file"), source.get("key_path")))
            matches = matches or (pointer.get("cell") is not None
                                  and (pointer.get("file"), pointer.get("row"), pointer.get("column"))
                                  == (source.get("file"), source.get("row"), source.get("column")))
            if matches:
                pointer_matched = True
            if matches and exact_value(candidate.get("value")) != exact_value(item.get("value")):
                errors.append(f"{identifier}: value differs from its matched config/table candidate at {pointer.get('key_path', pointer.get('cell'))}.")
            if matches and pointer.get("cell") is not None:
                for key in ("column_name", "headers", "row_values", "cell"):
                    if pointer.get(key) != source.get(key):
                        errors.append(f"{identifier}: table locator {key} differs from its matched source cell.")
        if candidates and pointer.get("cell") is not None and not pointer_matched:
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
    if not isinstance(setup, list) or not setup:
        return ["setup_inventory must be a non-empty array of scoped experiment inventories."], [{"field": "setup", "question": "What hardware, software, random seeds and repeat count were used?"}]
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
                if value in (None, "", [], {}) or (isinstance(value, dict) and value.get("status") in {"not_reported", "missing", "unknown"}):
                    missing.append({"field": f"{identifier}.{field}", "scope": item.get("scope"),
                                    "question": f"Which {field} applies specifically to this experimental scope?",
                                    "reason": "Required to reproduce this scope; do not transfer a value from another experiment."})
    return errors, missing


def coverage_matrix(inventory):
    matrix = {}
    for key in COVERAGE_KEYS:
        value = inventory.get("parameters" if key == "parameters" else key, [])
        items = value if isinstance(value, list) else [value]
        substantive = []
        for item in items:
            if isinstance(item, dict):
                state = item.get("status")
                if state in {"covered", "reported", "present"} or (item.get("content") and item.get("source")):
                    substantive.append(item)
            elif item not in (None, "", "not reported"):
                substantive.append(item)
        matrix[key] = {"status": "covered" if substantive else "missing_or_not_reported", "item_count": len(substantive)}
    return matrix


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
    known_cells = {(candidate.get("source", {}).get("file"), candidate.get("source", {}).get("row"),
                    candidate.get("source", {}).get("column")): candidate.get("source", {})
                   for candidate in candidates or [] if candidate.get("source", {}).get("cell") is not None}
    for index, claim in enumerate(claims):
        pointer = source_pointer(claim)
        if pointer.get("cell") is not None:
            key = (pointer.get("file"), pointer.get("row"), pointer.get("column"))
            source = known_cells.get(key)
            if source is None:
                errors.append(f"claim[{index}]: table source cell is absent from supplied candidates.")
            elif any(pointer.get(field) != source.get(field) for field in ("column_name", "headers", "row_values", "cell")):
                errors.append(f"claim[{index}]: table source locator/content differs from its supplied candidate.")
        if pointer.get("key_path") and candidates and any(source_pointer(candidate).get("file") == pointer.get("file") for candidate in candidates):
            matched = next((candidate for candidate in candidates
                            if source_pointer(candidate).get("file") == pointer.get("file")
                            and source_pointer(candidate).get("key_path") == pointer.get("key_path")), None)
            if matched is None:
                errors.append(f"claim[{index}]: config source pointer is absent from supplied candidates.")
            elif claim.get("value") is not None and exact_value(claim.get("value")) != exact_value(matched.get("value")):
                errors.append(f"claim[{index}]: manuscript value differs from its cited config candidate.")
    return errors, warnings


def validate_inventory(inventory, candidates=None):
    errors, warnings = [], []
    parameter_errors, parameter_warnings, conflicts = validate_parameters(inventory.get("parameters", []), candidates)
    setup_errors, missing = validate_setup(inventory.get("setup_inventory", []))
    claim_errors, claim_warnings = validate_manuscript(inventory, candidates)
    errors.extend(parameter_errors + setup_errors + claim_errors)
    warnings.extend(parameter_warnings + claim_warnings)
    supplied_conflicts = inventory.get("conflicts", [])
    for conflict in supplied_conflicts:
        if not conflict.get("claims") or conflict.get("resolution") not in {"unresolved", "author_resolved"}:
            errors.append("Each declared conflict requires claims and unresolved/author_resolved resolution.")
    for item in inventory.get("missing_information", []):
        if not item.get("question") or not item.get("field"):
            errors.append("Each missing-information item requires field and actionable question.")
    matrix = coverage_matrix(inventory)
    if any(value["status"] != "covered" for value in matrix.values()):
        warnings.append("One or more of the six required elements is missing/not reported; retain an actionable author question and honest partial status.")
    return {"status": "passed" if not errors else "failed", "errors": errors, "warnings": warnings,
            "six_element_coverage": matrix, "setup_missing_information": missing,
            "detected_conflicts": conflicts + list(supplied_conflicts),
            "checks": {"nested_key_paths_preserved": all("key_path" in source_pointer(item) or "cell" in source_pointer(item) or "block_id" in source_pointer(item) for item in inventory.get("parameters", [])),
                       "scope_keys_valid": not any("scope" in error for error in errors),
                       "table_cell_locators_present": all(all(key in source_pointer(item) for key in ("row", "column", "column_name", "headers", "row_values")) for item in inventory.get("parameters", []) if "cell" in source_pointer(item)),
                       "setup_inventory_independent": not setup_errors,
                       "manuscript_alignment_checked": not claim_errors,
                       "experiments_run_by_this_tool": False,
                       "semantic_correctness_claimed": False}}


def export_artifacts(inventory, output, review):
    """Write required editable artifacts from explicit content, never from fixed prose."""
    for name in ("methods_text", "experiments_text"):
        if not isinstance(inventory.get(name), str) or not inventory[name].strip():
            raise ValueError(f"{name} must contain complete editable prose; audit cannot invent it.")
    output.mkdir(parents=True, exist_ok=True)
    (output / "methods.md").write_text(inventory["methods_text"], encoding="utf-8")
    (output / "experiments.md").write_text(inventory["experiments_text"], encoding="utf-8")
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
    dump(output / "reproducibility_audit.json", {**review, "conflicts": review["detected_conflicts"],
             "missing_information": review["setup_missing_information"] + list(inventory.get("missing_information", [])),
             "setup_inventory": inventory.get("setup_inventory", []), "manuscript_claims": inventory.get("manuscript_claims", [])})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["candidates", "validate"])
    parser.add_argument("--input", help="Config JSON for candidates")
    parser.add_argument("--table", action="append", default=[], help="CSV/TSV table to index; repeatable")
    parser.add_argument("--inventory", help="Agent-authored experiment_inventory.json")
    parser.add_argument("--candidates", help="Previously generated candidate JSON")
    parser.add_argument("--output", default="/app/output")
    args = parser.parse_args()
    output = Path(args.output)
    if args.command == "candidates":
        candidates = config_candidates(load(args.input), Path(args.input).name) if args.input else []
        for table in args.table:
            candidates.extend(table_candidates(table))
        result = {"status": "candidates_require_agent_review", "candidates": candidates}
        dump(output / "experiment_candidates.json", result)
    else:
        if not args.inventory:
            raise ValueError("validate requires --inventory")
        inventory = load(args.inventory)
        candidates = load(args.candidates).get("candidates", []) if args.candidates else []
        review = validate_inventory(inventory, candidates)
        dump(output / "experiment_validation.json", review)
        export_artifacts(inventory, output, review)
        result = review
    print(json.dumps({"status": result["status"]}, ensure_ascii=False))
    return 0 if result["status"] not in {"failed"} else 2


if __name__ == "__main__":
    sys.exit(main())
