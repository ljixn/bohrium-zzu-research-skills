#!/usr/bin/env python3
"""Validate and query an Agent-authored source-bound graph; never extract answers."""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import deque
from pathlib import Path


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def normalized(text):
    return re.sub(r"\s+", " ", str(text)).strip()


def graph_parts(graph):
    nodes = graph.get("nodes", graph.get("entities", []))
    edges = graph.get("edges", graph.get("relations", []))
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ValueError("Graph nodes/entities and edges/relations must be arrays.")
    return nodes, edges


def item_id(item, kind):
    return item.get("id", item.get("node_id" if kind == "node" else "edge_id",
                   item.get("entity_id" if kind == "node" else "relation_id")))


def endpoints(edge):
    source = edge.get("source", edge.get("subject_id", edge.get("source_id")))
    target = edge.get("target", edge.get("object_id", edge.get("target_id")))
    return source, target


def evidence_items(item):
    value = item.get("evidence", item.get("source_locations", item.get("source_location", [])))
    if isinstance(value, dict):
        value = [value]
    if isinstance(value, str):
        value = [{"block_id": value, "quote": item.get("quote", "")}]
    return value if isinstance(value, list) else []


def evidence_anchor(entry):
    """Return the complete paper/paragraph/file anchor, never a name-only alias."""
    if not isinstance(entry, dict):
        return None
    source = entry.get("source_id", entry.get("paper_id"))
    paragraph = entry.get("paragraph_id")
    source_file = entry.get("source_file", entry.get("file"))
    if not all(isinstance(value, str) and value.strip() for value in (source, paragraph, source_file)):
        return None
    return source, paragraph, source_file


def validate_evidence(item, identifier, kind, mapping=None):
    """Check evidence structure even when no source manifest was supplied.

    A missing manifest limits quote verification; it must not disable paper,
    paragraph and source-file validation on graph items.
    """
    errors = []
    evidence = evidence_items(item)
    if not evidence:
        return [f"{kind} {identifier}: missing independent source evidence."]
    for entry in evidence:
        if not isinstance(entry, dict):
            errors.append(f"{kind} {identifier}: evidence is not an object.")
            continue
        source = entry.get("source_id", entry.get("paper_id"))
        paragraph = entry.get("paragraph_id")
        block_id = entry.get("block_id")
        quote = entry.get("quote", item.get("quote"))
        source_file = entry.get("source_file", entry.get("file"))
        if not isinstance(source, str) or not source.strip():
            errors.append(f"{kind} {identifier}: each evidence item requires an independent paper source_id.")
        if not isinstance(paragraph, str) or not paragraph.strip():
            errors.append(f"{kind} {identifier}: each evidence item requires the original paragraph_id.")
        if not isinstance(source_file, str) or not source_file.strip():
            errors.append(f"{kind} {identifier}: each evidence item requires its actual source_file.")
        if not isinstance(block_id, str) or not block_id.strip():
            errors.append(f"{kind} {identifier}: each evidence item requires a prepared block_id.")
        if not isinstance(quote, str) or not normalized(quote):
            errors.append(f"{kind} {identifier}: missing verbatim short quote.")
        if entry.get("page") is not None or entry.get("pdf_page") is not None:
            errors.append(f"{kind} {identifier}: this two-paper JATS input has no original PDF page positions.")
        if mapping is None:
            continue
        block = mapping.get(block_id)
        if block is None:
            errors.append(f"{kind} {identifier}: evidence block_id {block_id!r} is not in prepared sources.")
            continue
        block_text = block.get("text")
        if not isinstance(quote, str) or not isinstance(block_text, str) or normalized(quote) not in normalized(block_text):
            errors.append(f"{kind} {identifier}: quote is not in cited source block.")
        if block.get("paragraph_id") and paragraph != block.get("paragraph_id"):
            errors.append(f"{kind} {identifier}: paragraph_id does not match the cited original JATS block.")
        paper_id = block.get("paper_id", block.get("document_id"))
        if paper_id and source != paper_id:
            errors.append(f"{kind} {identifier}: paper source_id does not match the cited source block.")
        if block.get("source_file") and source_file != block.get("source_file"):
            errors.append(f"{kind} {identifier}: source_file does not match the cited source block.")
    return errors


def manifest_document_registry(manifest):
    """Resolve explicit paper IDs to real local content files, never by title similarity.

    Corpus/material JSON may bind a paper ID to publisher XML through relative
    references. Only explicit document/paper IDs are inherited at that same JSON
    object; root primary-paper metadata is never copied to secondary references.
    """
    registry = {}
    if not isinstance(manifest, dict):
        return registry

    def record(source, source_file, binding=False):
        if not isinstance(source, str) or not source.strip():
            return
        source = source.strip()
        item = registry.setdefault(source, {"source_id": source, "source_files": set(), "binding_files": set()})
        if isinstance(source_file, str) and source_file.strip():
            normalized_file = source_file.strip().replace("\\", "/").removeprefix("./")
            item["source_files"].add(normalized_file)
            if binding:
                item["binding_files"].add(normalized_file)

    materials = [material for material in manifest.get("materials", []) if isinstance(material, dict)]
    for material in materials:
        material_source = material.get("document_id", material.get("paper_id"))
        for block in material.get("blocks", []):
            if not isinstance(block, dict):
                continue
            source = block.get("paper_id", block.get("document_id", material_source))
            record(source, material.get("path"), binding=True)
    task_path = manifest.get("task_path")
    if not isinstance(task_path, str) or not task_path.strip():
        return registry
    input_root = Path(task_path).resolve().parent
    known_files = {}
    for material in materials:
        raw = material.get("path")
        if not isinstance(raw, str) or not raw.strip():
            continue
        candidate = (input_root / raw).resolve()
        try:
            candidate.relative_to(input_root)
        except ValueError:
            continue
        known_files[candidate] = raw.replace("\\", "/").removeprefix("./")
    reference_keys = {"path", "file", "filename", "file_path", "source_file", "material",
                      "manifest", "xml", "pdf", "paper", "document", "primary_material",
                      "secondary_material", "primary-material", "secondary-material"}

    def visit(value, json_path, depth=0):
        if depth > 20:
            return
        if isinstance(value, list):
            for child in value:
                visit(child, json_path, depth + 1)
            return
        if not isinstance(value, dict):
            return
        source = next((str(value[key]).strip() for key in ("document_id", "documentId", "paper_id", "paperId")
                       if isinstance(value.get(key), (str, int)) and str(value[key]).strip()), None)
        references = [(key, item) for key, item in value.items()
                      if key in reference_keys and isinstance(item, str) and item.strip()]
        if source is None and references and ("doi" in value or "title" in value):
            candidate = value.get("source_id")
            if isinstance(candidate, (str, int)) and str(candidate).strip():
                source = str(candidate).strip()
        if source:
            for _, raw in references:
                for base in (json_path.parent, input_root):
                    resolved = (base / raw).resolve()
                    if resolved in known_files:
                        record(source, known_files[resolved], binding=True)
                        break
        for child in value.values():
            visit(child, json_path, depth + 1)

    for material in materials:
        raw = material.get("path")
        if not isinstance(raw, str) or not raw.lower().endswith(".json"):
            continue
        resolved = (input_root / raw).resolve()
        if resolved not in known_files:
            continue
        try:
            value = json.loads(resolved.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        visit(value, resolved)
    return registry


def alignment_basis(alignment, rationale):
    """Require an explicit non-lexical basis for every accepted entity merge."""
    explicit = normalized(alignment.get("basis", alignment.get("evidence_type", ""))).casefold()
    lexical = {"same_name", "same-name", "same name", "same_label", "lexical", "lexical_only", "同名", "名称相同"}
    if explicit in lexical:
        return None
    allowed = {"stable_identifier", "explicit_abbreviation", "explicit_equivalence", "contextual_equivalence"}
    if explicit in allowed:
        return explicit
    if re.search(r"stable[ -]identifier|shared (?:stable )?identifier|相同(?:稳定)?标识符", rationale, re.I):
        return "stable_identifier"
    if re.search(r"abbreviation|full[ -]name|缩写|全称", rationale, re.I):
        return "explicit_abbreviation"
    if re.search(r"explicit(?:ly)? (?:states?|declares?|equivalent|equivalence)|明确(?:说明|声明|等同)", rationale, re.I):
        return "explicit_equivalence"
    if re.search(r"contextual equivalence|上下文等价", rationale, re.I):
        return "contextual_equivalence"
    return None


def validate_graph(graph, manifest=None):
    errors, warnings = [], []
    mapping = None
    registry = manifest_document_registry(manifest)
    duplicate_blocks = set()
    if manifest is not None:
        mapping = {}
        for material in manifest.get("materials", []):
            for block in material.get("blocks", []):
                enriched = {**block, "source_file": material.get("path")}
                if material.get("document_id"):
                    enriched["document_id"] = material["document_id"]
                if material.get("paper_id"):
                    enriched["paper_id"] = material["paper_id"]
                if block.get("block_id") in mapping:
                    duplicate_blocks.add(block.get("block_id"))
                mapping[block.get("block_id")] = enriched
        for block in manifest.get("inline_blocks", []):
            if block.get("block_id") in mapping:
                duplicate_blocks.add(block.get("block_id"))
            mapping[block.get("block_id")] = block
    if duplicate_blocks:
        errors.append("Prepared source block IDs are ambiguous across files: " + ", ".join(sorted(duplicate_blocks)))
    nodes, edges = graph_parts(graph)
    ids = {}
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            errors.append(f"node {index}: not an object.")
            continue
        identifier = item_id(node, "node")
        if not identifier:
            errors.append(f"node {index}: missing id/entity_id.")
            continue
        if identifier in ids:
            errors.append(f"duplicate node id: {identifier}")
        ids[identifier] = node
        errors.extend(validate_evidence(node, identifier, "node", mapping))
    edge_ids, directed_pairs = set(), {}
    for index, edge in enumerate(edges):
        if not isinstance(edge, dict):
            errors.append(f"edge {index}: not an object.")
            continue
        identifier = item_id(edge, "edge") or f"edge[{index}]"
        if identifier in edge_ids:
            errors.append(f"duplicate edge id: {identifier}")
        edge_ids.add(identifier)
        source, target = endpoints(edge)
        if not source or not target or source not in ids or target not in ids:
            errors.append(f"edge {identifier}: endpoints must reference existing nodes: {source!r} -> {target!r}.")
        if source and target and source == target:
            warnings.append(f"edge {identifier}: self-loop requires explicit semantic review.")
        if edge.get("directed") is False:
            errors.append(f"edge {identifier}: scientific claims must retain their stated directed subject/object.")
        relation = edge.get("type", edge.get("relation", edge.get("predicate")))
        if not relation:
            errors.append(f"edge {identifier}: missing relation type/predicate.")
        pair = (source, target, relation)
        if pair in directed_pairs:
            errors.append(f"duplicate directed relation: {pair}")
        directed_pairs[pair] = identifier
        errors.extend(validate_evidence(edge, identifier, "edge", mapping))
    alignment_reviews = []
    for alignment_index, alignment in enumerate(graph.get("alignments", graph.get("entity_alignment", []))):
        if not isinstance(alignment, dict):
            errors.append("alignment is not an object.")
            continue
        alignment_id = alignment.get("id", f"alignment[{alignment_index}]")
        status = alignment.get("status", "accepted")
        rationale = normalized(alignment.get("rationale", alignment.get("reason", "")))
        members = alignment.get("entity_ids", alignment.get("members", []))
        if not isinstance(members, list):
            errors.append(f"alignment {alignment_id}: entity_ids/members must be an array.")
            members = []
        if any(member not in ids for member in members):
            errors.append(f"alignment {alignment_id}: references an unknown node ID.")
        if len(set(members)) < 2:
            errors.append(f"alignment {alignment_id}: at least two distinct existing nodes are required.")
        if status in {"accepted", "merged", "merge"}:
            if not rationale or not evidence_items(alignment):
                errors.append(f"accepted alignment {alignment_id}: explicit rationale and independent source evidence are required.")
            basis = alignment_basis(alignment, rationale)
            if not basis:
                errors.append(f"accepted alignment {alignment_id}: same-name/lexical similarity is insufficient; declare stable_identifier, explicit_abbreviation, explicit_equivalence or contextual_equivalence with evidence.")
            else:
                alignment_reviews.append({"id": alignment_id, "status": status, "basis": basis,
                                          "member_count": len(set(members))})
                if basis == "contextual_equivalence":
                    warnings.append(f"accepted alignment {alignment_id}: contextual equivalence requires explicit Agent semantic review.")
            errors.extend(validate_evidence(alignment, alignment_id, "alignment", mapping))
            alignment_anchors = {anchor for anchor in map(evidence_anchor, evidence_items(alignment)) if anchor}
            for member in members:
                if member not in ids:
                    continue
                member_anchors = {anchor for anchor in map(evidence_anchor, evidence_items(ids[member])) if anchor}
                if not member_anchors or not member_anchors.intersection(alignment_anchors):
                    errors.append(f"accepted alignment {alignment_id}: evidence must cover member {member!r} at its own source_id, paragraph_id and source_file.")
            member_sources = {anchor[0] for member in members if member in ids
                              for anchor in map(evidence_anchor, evidence_items(ids[member])) if anchor}
            if len(member_sources) > 1 and len({anchor[0] for anchor in alignment_anchors}) < 2:
                errors.append(f"accepted cross-paper alignment {alignment_id}: single-paper evidence cannot establish identity.")
        elif status in {"rejected", "kept_distinct", "distinct", "conflict", "conflicting"}:
            if not rationale:
                errors.append(f"alignment {alignment_id}: distinct/conflicting decision requires a rationale.")
        else:
            errors.append(f"unknown alignment status: {status}")
    used_sources = set()
    for kind, items in (("node", nodes), ("edge", edges)):
        for item_index, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            identifier = item_id(item, kind) or f"{kind}[{item_index}]"
            for entry in evidence_items(item):
                if not isinstance(entry, dict):
                    continue
                source = entry.get("source_id", entry.get("paper_id"))
                if isinstance(source, str) and source.strip():
                    used_sources.add(source)
                    if registry and source not in registry:
                        errors.append(f"{kind} {identifier}: evidence source_id {source!r} is absent from the prepared document registry.")
                    elif source in registry and registry[source]["binding_files"]:
                        source_file = entry.get("source_file", entry.get("file"))
                        normalized_file = (source_file.strip().replace("\\", "/").removeprefix("./")
                                           if isinstance(source_file, str) else "")
                        if normalized_file not in registry[source]["binding_files"]:
                            errors.append(f"{kind} {identifier}: source_file {source_file!r} is not bound to paper source_id {source!r} in the corpus/material metadata.")
    expected_sources = set(registry)
    missing_sources = sorted(expected_sources - used_sources)
    if missing_sources:
        warnings.append("No accepted node/edge evidence currently covers prepared papers: " + ", ".join(missing_sources))
    if manifest is not None and len(expected_sources) < 2:
        warnings.append("Fewer than two independent paper identities were resolved; different formats of one paper do not satisfy the two-paper task.")
    coverage = []
    for source in sorted(expected_sources):
        coverage.append({"source_id": source,
                         "source_files": sorted(registry[source]["source_files"]),
                         "covered_by_accepted_items": source in used_sources})
    coverage_complete = len(expected_sources) >= 2 and not missing_sources
    summary = graph.get("graph_summary", {})
    if isinstance(summary, dict):
        for field, actual in (("accepted_entity_count", len(nodes)), ("accepted_relation_count", len(edges))):
            if field in summary and summary[field] != actual:
                errors.append(f"graph_summary.{field}={summary[field]} but actual count is {actual}.")
    return {"status": "passed" if not errors else "failed",
            "completion_status": "failed" if errors else ("complete" if coverage_complete else "partial"),
            "errors": errors, "warnings": warnings,
            "node_count": len(nodes), "edge_count": len(edges),
            "independent_paper_count": len(expected_sources), "used_paper_count": len(used_sources & expected_sources),
            "document_coverage": coverage, "alignment_reviews": alignment_reviews,
            "checks": {"unique_node_ids": not any("duplicate node" in error for error in errors),
                       "unique_edge_ids": not any("duplicate edge" in error for error in errors),
                       "directed_endpoints_exist": not any("endpoints" in error for error in errors),
                       "source_evidence_validated": bool(mapping) and not any("quote" in error or "evidence" in error or "paragraph_id" in error for error in errors),
                       "two_independent_papers_covered": coverage_complete,
                       "count_consistency": not any("graph_summary" in error for error in errors),
                       "semantic_correctness_claimed": False}}


def query_field(item, kind, field):
    """Resolve ordinary fields and explicit evidence.* filters for paper-aware queries."""
    if field == "id":
        return item_id(item, "edge" if kind in {"edges", "relations"} else "node")
    if field in {"source", "target"} and kind in {"edges", "relations"}:
        return endpoints(item)[0 if field == "source" else 1]
    if field.startswith("evidence."):
        name = field.split(".", 1)[1]
        values = []
        for entry in evidence_items(item):
            if not isinstance(entry, dict):
                continue
            value = entry.get(name)
            if name == "source_id":
                value = entry.get("source_id", entry.get("paper_id"))
            elif name == "source_file":
                value = entry.get("source_file", entry.get("file"))
            if value is not None:
                values.append(value)
        return values
    return item.get(field)


def query_filter(nodes, edges, spec):
    kind = spec.get("kind", "nodes")
    items = edges if kind in {"edges", "relations"} else nodes
    fields = spec.get("where", {})
    if not isinstance(fields, dict) or not fields:
        raise ValueError("filter query requires a non-empty object 'where'.")
    results = []
    for item in items:
        matched = True
        for field, expected in fields.items():
            actual = query_field(item, kind, field)
            multi_value = field.startswith("evidence.")
            if isinstance(expected, dict) and "contains" in expected:
                needle = expected["contains"]
                # Missing and explicit null are not the string "None" and can
                # never satisfy a contains predicate.
                if actual is None or needle is None:
                    matched = False
                elif isinstance(actual, (list, tuple, set)):
                    matched = any(value is not None and str(needle).casefold() in str(value).casefold()
                                  for value in actual)
                else:
                    matched = str(needle).casefold() in str(actual).casefold()
            elif isinstance(expected, list):
                matched = matched and (any(value in expected for value in actual) if multi_value else actual in expected)
            else:
                matched = matched and (expected in actual if multi_value else actual == expected)
        if matched:
            results.append(item)
    return results


def query_traverse(nodes, edges, spec):
    index = {item_id(node, "node"): node for node in nodes}
    start = spec.get("start")
    if start not in index:
        raise ValueError(f"traverse start node does not exist: {start!r}")
    adjacency = {}
    for edge in edges:
        source, target = endpoints(edge)
        adjacency.setdefault(source, []).append((target, edge))
        if spec.get("follow") == "undirected":
            adjacency.setdefault(target, []).append((source, edge))
    maximum = int(spec.get("max_depth", 1))
    if maximum < 1 or maximum > 10:
        raise ValueError("max_depth must be between 1 and 10.")
    queue, visited, selected_edges = deque([(start, 0)]), {start}, []
    while queue:
        node, depth = queue.popleft()
        if depth >= maximum:
            continue
        for neighbor, edge in adjacency.get(node, []):
            selected_edges.append(edge)
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append((neighbor, depth + 1))
    return {"nodes": [index[node] for node in sorted(visited)], "edges": selected_edges}


def query_path(nodes, edges, spec):
    start, goal = spec.get("start"), spec.get("end", spec.get("goal"))
    if start not in {item_id(node, "node") for node in nodes} or goal not in {item_id(node, "node") for node in nodes}:
        raise ValueError("path start/end must both be existing node IDs.")
    adjacency = {}
    for edge in edges:
        source, target = endpoints(edge)
        adjacency.setdefault(source, []).append((target, edge))
        if spec.get("follow") == "undirected":
            adjacency.setdefault(target, []).append((source, edge))
    queue, visited = deque([(start, [], [])]), {start}
    while queue:
        current, path_nodes, path_edges = queue.popleft()
        if current == goal:
            return {"node_ids": path_nodes + [current], "edges": path_edges}
        if len(path_nodes) >= int(spec.get("max_depth", 8)):
            continue
        for neighbor, edge in adjacency.get(current, []):
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append((neighbor, path_nodes + [current], path_edges + [edge]))
    return {"node_ids": [], "edges": [], "reason": "no directed path found within max_depth"}


def result_evidence(result):
    found = []
    def walk(value):
        if isinstance(value, dict):
            found.extend(entry for entry in evidence_items(value) if isinstance(entry, dict))
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    walk(result)
    unique = {}
    for entry in found:
        unique[(entry.get("block_id"), entry.get("source_id"), entry.get("paragraph_id"),
                entry.get("source_file", entry.get("file")), entry.get("quote"))] = entry
    return list(unique.values())


def query_result_summary(operation, result):
    """Make empty, no-path and evidence-bearing results explicit and countable."""
    if isinstance(result, list):
        return {"item_count": len(result), "answer_status": "answered" if result else "empty"}
    if not isinstance(result, dict):
        return {"item_count": 0, "answer_status": "empty"}
    nodes = result.get("nodes", [])
    edges = result.get("edges", [])
    node_ids = result.get("node_ids")
    if operation == "path":
        found = bool(node_ids)
        return {"item_count": len(node_ids or []), "node_count": len(node_ids or []),
                "edge_count": len(edges), "answer_status": "answered" if found else "no_path"}
    return {"item_count": len(nodes) + len(edges), "node_count": len(nodes), "edge_count": len(edges),
            "answer_status": "answered" if nodes or edges else "empty"}


def execute_queries(graph, queries, minimum=3):
    if isinstance(queries, dict):
        queries = queries.get("queries", [])
    if not isinstance(queries, list):
        raise ValueError("queries.json must be a list or {queries: [...]} object.")
    nodes, edges = graph_parts(graph)
    output = []
    seen_ids = set()
    for index, spec in enumerate(queries):
        if not isinstance(spec, dict):
            raise ValueError(f"query {index} is not a declarative object.")
        query_id = str(spec.get("id", f"q{index + 1}"))
        operation = spec.get("op", spec.get("operation", spec.get("type")))
        try:
            if query_id in seen_ids:
                raise ValueError(f"duplicate query id: {query_id}")
            seen_ids.add(query_id)
            if operation == "filter":
                result = query_filter(nodes, edges, spec)
            elif operation == "traverse":
                result = query_traverse(nodes, edges, spec)
            elif operation == "path":
                result = query_path(nodes, edges, spec)
            else:
                raise ValueError("op must be filter, traverse, or path.")
            result_summary = query_result_summary(operation, result)
            output.append({"query_id": query_id, "description": spec.get("description"), "declaration": spec,
                           "status": "executed", "result": result,
                           "result_count": len(result) if isinstance(result, list) else None,
                           "result_summary": result_summary,
                           "answer_status": result_summary["answer_status"],
                           "evidence": result_evidence(result)})
        except (ValueError, TypeError) as exc:
            output.append({"query_id": query_id, "description": spec.get("description"), "declaration": spec,
                           "status": "failed", "result": None, "error": str(exc)})
    status = "passed" if len(output) >= minimum and all(item["status"] == "executed" for item in output) else "failed"
    return {"status": status, "query_count": len(output), "unique_query_id_count": len(seen_ids),
            "minimum_required": minimum, "queries": output,
            "note": "Executed against graph.json only; empty/no-path results are retained honestly and semantic extraction correctness still requires Agent review."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["lint", "query", "audit"])
    parser.add_argument("--graph", required=True)
    parser.add_argument("--queries")
    parser.add_argument("--manifest")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--minimum-queries", type=int, default=3)
    args = parser.parse_args()
    graph = json.loads(Path(args.graph).read_text(encoding="utf-8-sig"))
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8-sig")) if args.manifest else None
    review = validate_graph(graph, manifest)
    case_id = manifest.get("case_id") if isinstance(manifest, dict) else None
    review["case_id"] = case_id
    output = Path(args.output)
    dump(output / "graph.json", graph)
    dump(output / "graph_review.json", review)
    query_report = None
    if args.command in {"query", "audit"}:
        if not args.queries:
            raise ValueError("query/audit requires --queries with actual declarative queries.")
        queries = json.loads(Path(args.queries).read_text(encoding="utf-8-sig"))
        query_report = execute_queries(graph, queries, args.minimum_queries)
        query_report["case_id"] = case_id
        dump(output / "query_results.json", query_report)
    print(json.dumps({"graph_status": review["status"], "query_status": query_report["status"] if query_report else "not_run"}, ensure_ascii=False))
    return 0 if review["status"] == "passed" and (query_report is None or query_report["status"] == "passed") else 2


if __name__ == "__main__":
    sys.exit(main())
