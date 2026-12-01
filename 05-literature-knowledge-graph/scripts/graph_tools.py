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


def validate_graph(graph, manifest=None):
    errors, warnings = [], []
    mapping = None
    duplicate_blocks = set()
    if manifest is not None:
        mapping = {}
        for material in manifest.get("materials", []):
            for block in material.get("blocks", []):
                enriched = {**block, "source_file": material.get("path")}
                if material.get("document_id"):
                    enriched["document_id"] = material["document_id"]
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
            if re.fullmatch(r"(?:same[- ](?:name|label)|lexical(?:[- ]only|[- ]match)?|同名|名称相同)", rationale.casefold()):
                errors.append(f"accepted alignment {alignment_id}: same-name/lexical match alone is not merge evidence.")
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
    summary = graph.get("graph_summary", {})
    if isinstance(summary, dict):
        for field, actual in (("accepted_entity_count", len(nodes)), ("accepted_relation_count", len(edges))):
            if field in summary and summary[field] != actual:
                errors.append(f"graph_summary.{field}={summary[field]} but actual count is {actual}.")
    return {"status": "passed" if not errors else "failed", "errors": errors, "warnings": warnings,
            "node_count": len(nodes), "edge_count": len(edges),
            "checks": {"unique_node_ids": not any("duplicate node" in error for error in errors),
                       "unique_edge_ids": not any("duplicate edge" in error for error in errors),
                       "directed_endpoints_exist": not any("endpoints" in error for error in errors),
                       "source_evidence_validated": bool(mapping) and not any("quote" in error or "evidence" in error or "paragraph_id" in error for error in errors),
                       "count_consistency": not any("graph_summary" in error for error in errors),
                       "semantic_correctness_claimed": False}}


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
            if field == "id":
                actual = item_id(item, "edge" if kind in {"edges", "relations"} else "node")
            elif field in {"source", "target"} and item in edges:
                actual = endpoints(item)[0 if field == "source" else 1]
            else:
                actual = item.get(field)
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
                matched = matched and actual in expected
            else:
                matched = matched and actual == expected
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


def execute_queries(graph, queries, minimum=3):
    if isinstance(queries, dict):
        queries = queries.get("queries", [])
    if not isinstance(queries, list):
        raise ValueError("queries.json must be a list or {queries: [...]} object.")
    nodes, edges = graph_parts(graph)
    output = []
    for index, spec in enumerate(queries):
        if not isinstance(spec, dict):
            raise ValueError(f"query {index} is not a declarative object.")
        query_id = str(spec.get("id", f"q{index + 1}"))
        operation = spec.get("op", spec.get("operation", spec.get("type")))
        try:
            if operation == "filter":
                result = query_filter(nodes, edges, spec)
            elif operation == "traverse":
                result = query_traverse(nodes, edges, spec)
            elif operation == "path":
                result = query_path(nodes, edges, spec)
            else:
                raise ValueError("op must be filter, traverse, or path.")
            output.append({"query_id": query_id, "description": spec.get("description"), "declaration": spec,
                           "status": "executed", "result": result, "result_count": len(result) if isinstance(result, list) else None,
                           "evidence": result_evidence(result)})
        except (ValueError, TypeError) as exc:
            output.append({"query_id": query_id, "description": spec.get("description"), "declaration": spec,
                           "status": "failed", "result": None, "error": str(exc)})
    status = "passed" if len(output) >= minimum and all(item["status"] == "executed" for item in output) else "failed"
    return {"status": status, "query_count": len(output), "minimum_required": minimum,
            "queries": output, "note": "Executed against graph.json only; semantic extraction correctness still requires Agent review."}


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
