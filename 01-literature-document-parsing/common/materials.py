#!/usr/bin/env python3
"""Discover real case materials without inventing content or IDs.

Python 3.10+ standard library. Optional external extractors are probed, never
silently installed. A generated block/paragraph id is only a local pointer;
source_id and paragraph_id always preserve identifiers supplied by the source.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TEXT_CHARS = 1_500_000
TEXT_SUFFIXES = {".txt", ".md", ".tex", ".bib", ".json", ".xml", ".csv", ".tsv",
                 ".yaml", ".yml", ".toml", ".ini", ".cfg", ".log",
                 ".py", ".r", ".jl", ".java", ".c", ".cc", ".cpp", ".h", ".hpp",
                 ".js", ".ts", ".sh", ".sql"}
SKIP_NAMES = {"case.json", "task.md", "semantic_draft.json", "result.json",
              "validation.json", "run_log.txt", "material_manifest.json"}
INLINE_CONTAINERS = {"materials", "files", "items", "documents", "papers",
                     "references", "resources", "inputs", "attachments"}
METADATA_FIELDS = ("title", "authors")
DOCUMENT_KEYS = ("document_id", "documentId", "paper_id", "paperId")


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def dump_json(path: Path, value: object) -> None:
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def reject_json_constant(value):
    raise ValueError(f"Non-finite JSON number is not allowed: {value}")


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=reject_json_constant)


def text_value(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n\n".join(filter(None, (text_value(item) for item in value)))
    if isinstance(value, dict):
        for key in ("text", "content", "source_text", "body", "value",
                    "full_text", "document_text", "paper_text"):
            if key in value:
                found = text_value(value[key])
                if found:
                    return found
    return ""


def case_id_of(value):
    if isinstance(value, list):
        for item in value:
            found = case_id_of(item)
            if found is not None:
                return found
        return None
    if isinstance(value, dict):
        if isinstance(value.get("case"), (dict, list)):
            nested = case_id_of(value["case"])
            if nested is not None:
                return nested
        for key in ("case_id", "caseId", "id"):
            if isinstance(value.get(key), (str, int)) and str(value[key]).strip():
                return str(value[key]).strip()
    return None


def resolve_case(root: Path):
    path = root if root.is_file() else root / "case.json"
    if not path.is_file():
        return None, None, [f"Input case not found: {path}"]
    try:
        case = load_json(path)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        return None, path, [f"Cannot read case.json: {type(exc).__name__}: {exc}"]
    while isinstance(case, list) and len(case) == 1:
        case = case[0]
    resolved = case["case"] if isinstance(case, dict) and "case" in case else case
    if isinstance(resolved, list) and len(resolved) == 1:
        resolved = resolved[0]
    if not isinstance(resolved, dict):
        return case, path, ["The case is not one JSON object. Follow task.md for a multi-case run; do not silently select the first item."]
    return case, path, []


def case_layers(case):
    """Keep both an outer transport envelope and its inner case object."""
    layers = []

    def visit(value, label):
        if id(value) in {id(item[0]) for item in layers}:
            return
        layers.append((value, label))
        if isinstance(value, list):
            visit(value[0], label + "[0]")
        elif isinstance(value, dict) and isinstance(value.get("case"), (dict, list)):
            visit(value["case"], label + ".case")

    if isinstance(case, dict) and isinstance(case.get("case"), list):
        visit(case["case"], "case.case")
        visit(case, "case")
    else:
        visit(case, "case")
    return layers


def document_id_of(value):
    if isinstance(value, dict):
        for key in DOCUMENT_KEYS:
            if isinstance(value.get(key), (str, int)) and str(value[key]).strip():
                return str(value[key]).strip()
    return None


def iter_references(value, prefix="case"):
    """Yield JSON paths that plausibly point to a material, not arbitrary labels."""
    if isinstance(value, dict):
        for key, item in value.items():
            path = f"{prefix}.{key}"
            normalized = key.lower().replace("-", "_")
            inline_object = normalized == "path" and any(
                field in value for field in ("text", "content", "source_text", "body",
                                             "full_text", "document_text", "paper_text"))
            if not inline_object and normalized in {"path", "file", "filename", "file_path", "source_file",
                              "material", "manifest", "pdf", "xml", "bib",
                              "files", "materials", "documents", "papers", "references",
                              "paper", "document"} and isinstance(item, str):
                yield path, item
            else:
                yield from iter_references(item, path)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from iter_references(item, f"{prefix}[{index}]")


def referenced_paths(case, input_dir: Path):
    paths = set()
    for _, value in iter_references(case):
        candidate = Path(value)
        if candidate.is_absolute():
            continue
        if any(part in {"", ".", ".."} for part in candidate.parts):
            continue
        if candidate.suffix.lower() not in TEXT_SUFFIXES | {".pdf"}:
            continue
        for root in (input_dir, input_dir / "materials", input_dir / "resources"):
            resolved = root / candidate
            if resolved.is_file():
                paths.add(resolved)
                break
    return paths


def expand_manifest_references(paths: set[Path]):
    """Recursively resolve local JSON manifests with a bounded visited set."""
    visited = set()
    while True:
        pending = [path for path in paths
                   if path.suffix.lower() == ".json" and path not in visited]
        if not pending or len(visited) >= 100:
            break
        for path in pending:
            visited.add(path)
            try:
                paths.update(referenced_paths(load_json(path), path.parent))
            except (OSError, UnicodeError, json.JSONDecodeError):
                continue
    return paths


def local_name(element):
    return element.tag.rsplit("}", 1)[-1]


def paragraph_id(element, fallback):
    return (element.get("id") or element.get("xml:id")
            or element.get("{http://www.w3.org/XML/1998/namespace}id") or fallback)


def xml_blocks(path: Path):
    root = ET.parse(path).getroot()
    blocks = []
    parents = {child: parent for parent in root.iter() for child in parent}
    for index, element in enumerate(root.iter(), 1):
        name = local_name(element)
        if name not in {"p", "caption", "table-wrap", "fig",
                        "disp-formula", "ref", "abstract", "article-title"}:
            continue
        parent = parents.get(element)
        ancestors = []
        while parent is not None:
            ancestors.append(local_name(parent))
            parent = parents.get(parent)
        if any(item in {"p", "caption", "ref", "table-wrap", "fig", "abstract"}
               for item in ancestors):
            continue
        text = " ".join("".join(element.itertext()).split())
        if not text:
            continue
        blocks.append({
            "block_id": f"{path.name}#B{len(blocks) + 1}",
            "source_id": paragraph_id(element, None),
            "paragraph_id": paragraph_id(element, None) if name == "p" else None,
            "kind": name,
            "text": text,
            "page": None,
            "bbox": None,
        })
    return blocks


def nested_blocks(value, label, inherited=None):
    """Preserve supplied paragraph/segment identifiers through nested objects."""
    inherited = dict(inherited or {})
    if isinstance(value, str):
        if value.strip():
            block_id = label if label.endswith("#B1") else label + "#B1"
            return [{"block_id": block_id, "text": value, **inherited}]
        return []
    if isinstance(value, list):
        result = []
        for index, item in enumerate(value, 1):
            result.extend(nested_blocks(item, f"{label}.{index}", inherited))
        return result
    if not isinstance(value, dict):
        return []
    own = dict(inherited)
    own.pop("paragraph_id", None)
    for key, destination in (("paragraph_id", "paragraph_id"), ("source_id", "source_id"),
                             ("page_number", "page"), ("page", "page"), ("bbox", "bbox"),
                             ("section", "section"), ("chapter", "chapter"),
                             ("document_id", "document_id"), ("documentId", "document_id"),
                             ("paper_id", "paper_id"), ("paperId", "paper_id"),
                             ("source_file", "source_file")):
        if key in value and value[key] is not None:
            if destination == "source_file" and not isinstance(value[key], str):
                continue
            own[destination] = value[key]
    for key in ("id", "segment_id", "chunk_id"):
        if key in value and isinstance(value[key], (str, int)):
            own["source_id"] = str(value[key])
            if key in {"id", "segment_id"} and "paragraph_id" not in own:
                own["paragraph_id"] = str(value[key])
    for key in ("path", "file", "filename", "file_path"):
        if isinstance(value.get(key), str) and any(
                field in value for field in ("text", "content", "source_text", "body")):
            own["source_file"] = value[key]
            own["inline_file_label"] = value[key]
            break
    if "inline_file_label" in inherited and own.get("source_file") == label:
        own["source_file"] = inherited["inline_file_label"]
    result = []
    for key in (*INLINE_CONTAINERS, "pages", "paragraphs", "paras", "segments", "chunks",
                "sections", "chapters", "children"):
        if key in value and isinstance(value[key], (list, dict)):
            children = value[key] if isinstance(value[key], list) else [value[key]]
            for index, item in enumerate(children, 1):
                result.extend(nested_blocks(item, f"{label}.{key}.{index}", own))
    for key in ("text", "source_text", "body", "full_text", "document_text", "paper_text",
                "content", "manuscript", "latex"):
        if isinstance(value.get(key), (str, list, dict)):
            if key in {"manuscript", "latex"} and isinstance(value[key], dict) and not any(
                    field in value[key] for field in ("text", "content", "source_text", "body")):
                continue
            result.extend(nested_blocks(value[key], f"{label}.{key}", own))
    if result:
        for block in result:
            if own.get("inline_file_label"):
                block["source_file"] = own["inline_file_label"]
                block.pop("inline_file_label", None)
        return result
    for key in METADATA_FIELDS:
        if key in value:
            text = text_value(value[key])
            if text.strip():
                result.append({"block_id": f"{label}.{key}", "text": text,
                               "kind": "metadata", **own})
    return result


def text_blocks(text, label, origin=None, synthetic_pages=False):
    blocks = []
    normalized_text = text.replace("\r\n", "\n")
    cursor = 0
    for index, part in enumerate(re.split(r"\n\s*\n", normalized_text), 1):
        part = part.strip()
        if part:
            start = normalized_text.find(part, cursor)
            cursor = start + len(part)
            block = {"block_id": f"{label}#B{len(blocks) + 1}",
                     "source_id": None, "paragraph_id": None,
                     "kind": "text_block", "text": part,
                     "page": None, "bbox": None,
                     "line_start": normalized_text[:start].count("\n") + 1,
                     "line_end": normalized_text[:start].count("\n") + part.count("\n") + 1}
            if origin:
                block.update(origin)
            blocks.append(block)
    return blocks


def command_output(command, cwd, timeout=60):
    completed = subprocess.run(command, cwd=cwd, capture_output=True,
                               timeout=timeout, check=False)
    return completed.returncode, completed.stdout, completed.stderr


def pdf_blocks(path: Path, work_dir: Path, warnings: list[str]):
    tool = shutil.which("pdftotext")
    if not tool:
        for module in ("pypdf", "fitz"):
            try:
                imported = __import__(module)
                if module == "fitz":
                    pages = [page.get_text() for page in imported.open(path)]
                else:
                    pages = [page.extract_text() or "" for page in imported.PdfReader(str(path)).pages]
                return [{"page": number, "text": text, "extraction": module}
                        for number, text in enumerate(pages, 1)]
            except Exception as exc:
                warnings.append(f"PDF fallback {module} failed for {path.name}: {type(exc).__name__}")
        warnings.append(f"No PDF text extractor available for {path.name}; inspect environment/resources.yaml and use the provided pdf-text-tool.")
        return []
    target = work_dir / (path.stem + ".pdftotext.txt")
    code, _, error = command_output([tool, "-layout", "-enc", "UTF-8", str(path), str(target)], work_dir)
    if code != 0 or not target.is_file():
        warnings.append(f"pdftotext failed for {path.name}: {error.decode('utf-8', 'replace')[:500]}")
        return []
    text = target.read_text(encoding="utf-8", errors="replace")
    return [{"page": number, "text": page, "extraction": "pdftotext -layout (candidate; visually verify columns)"}
            for number, page in enumerate(text.split("\f")) if page.strip()]


def read_material(path: Path, root: Path, work_dir: Path, warnings):
    relative = path.relative_to(root).as_posix()
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        pages = pdf_blocks(path, work_dir, warnings)
        blocks = []
        for page in pages:
            blocks.extend(text_blocks(page["text"], f"{relative}:page-{page['page']}", {
                "page": page["page"], "extraction": page["extraction"]}))
        return {"path": relative, "type": "pdf", "pages": pages, "blocks": blocks}
    raw = path.read_text(encoding="utf-8-sig")
    if len(raw) > MAX_TEXT_CHARS:
        warnings.append(f"Material exceeds {MAX_TEXT_CHARS} characters: {relative}; split it before semantic processing.")
    if suffix == ".json":
        data = json.loads(raw)
        origin = {"source_file": relative}
        document_id = document_id_of(data)
        if document_id:
            origin["document_id"] = document_id
        blocks = nested_blocks(data, relative, origin)
    elif suffix == ".xml":
        blocks = xml_blocks(path)
    elif suffix in {".csv", ".tsv"}:
        rows = list(csv.reader(raw.splitlines(), delimiter="\t" if suffix == ".tsv" else ","))
        blocks = [{"block_id": f"{relative}#R{index}", "kind": "table_row",
                   "source_id": None, "paragraph_id": None, "page": None,
                   "text": " | ".join(row), "cells": row}
                  for index, row in enumerate(rows, 1)]
    else:
        blocks = text_blocks(raw, relative)
    return {"path": relative, "type": suffix.lstrip("."), "blocks": blocks}


def discover_environment(input_dir: Path):
    candidates = [input_dir.parent / "environment" / "resources.yaml",
                  input_dir / "environment" / "resources.yaml",
                  Path("/app/work/environment/resources.yaml"),
                  Path("/environment/resources.yaml")]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8", errors="replace"), str(candidate)
    return "", None


def prepare(input_dir: Path, work_dir: Path):
    work_dir.mkdir(parents=True, exist_ok=True)
    case, case_path, warnings = resolve_case(input_dir)
    input_dir = case_path.parent if case_path else input_dir
    task_path = input_dir / "task.md"
    task = task_path.read_text(encoding="utf-8-sig") if task_path.is_file() else ""
    if not task:
        warnings.append("task.md not found; cannot claim that output fields are verified.")
    environment, environment_path = discover_environment(input_dir)
    materials = []
    layers = case_layers(case)
    files = set()
    for layer, _ in layers:
        if isinstance(layer, dict):
            files.update(referenced_paths(layer, input_dir))
    files = expand_manifest_references(files)
    supported_suffixes = TEXT_SUFFIXES | {".pdf"}
    files.update(path for path in input_dir.rglob("*")
                 if path.is_file() and path.name not in SKIP_NAMES
                 and path.suffix.lower() in supported_suffixes)
    if not files:
        for directory in (input_dir / "materials", input_dir / "resources"):
            if directory.is_dir():
                files.update(path for path in directory.rglob("*")
                             if path.is_file() and path.suffix.lower() in supported_suffixes)
    for path in sorted(files):
        if path.is_symlink() or not path.is_relative_to(input_dir):
            warnings.append(f"Skipped unsafe material path: {path}")
            continue
        if path.stat().st_size > MAX_FILE_BYTES:
            warnings.append(f"Skipped oversized material: {path.name}")
            continue
        try:
            item = read_material(path, input_dir, work_dir, warnings)
            item["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            item["bytes"] = path.stat().st_size
            materials.append(item)
        except Exception as exc:
            warnings.append(f"Could not read {path.name}: {type(exc).__name__}: {exc}")
    if not materials:
        pdfs = [path for path in input_dir.iterdir() if path.is_file() and path.suffix.lower() == ".pdf"] if input_dir.is_dir() else []
        if len(pdfs) == 1:
            try:
                item = read_material(pdfs[0], input_dir, work_dir, warnings)
                item["sha256"] = hashlib.sha256(pdfs[0].read_bytes()).hexdigest()
                item["bytes"] = pdfs[0].stat().st_size
                item["discovery"] = "sole_pdf_in_input_directory"
                materials.append(item)
            except Exception as exc:
                warnings.append(f"Could not read {pdfs[0].name}: {type(exc).__name__}: {exc}")
    inline = []
    for layer, layer_label in layers:
        if not isinstance(layer, dict):
            continue
        layer_origin = {"source_file": layer_label}
        layer_document_id = document_id_of(layer)
        if layer_document_id:
            layer_origin["document_id"] = layer_document_id
        for key in ("text", "full_text", "content", "document_text", "paper_text",
                    "paragraphs", "pages", "segments", "chapters", "sections",
                    *INLINE_CONTAINERS, *METADATA_FIELDS):
            if key in layer:
                inline.extend(nested_blocks(layer[key], f"{layer_label}.{key}", layer_origin))
    seen_blocks = {}
    for block in inline:
        block_id = block["block_id"]
        if block_id in seen_blocks:
            previous = seen_blocks[block_id]
            if (previous.get("text"), previous.get("source_file")) != (block.get("text"), block.get("source_file")):
                warnings.append(f"Duplicate inline block_id requires review: {block_id}")
            continue
        seen_blocks[block_id] = block
    inline = list(seen_blocks.values())
    contract = None
    for layer, _ in reversed(layers):
        if not isinstance(layer, dict):
            continue
        for key in ("output_contract", "outputContract", "outputs", "output_schema"):
            if key in layer:
                contract = layer[key]
                break
        if contract is not None:
            break
    manifest = {
        "manifest_version": "2.0", "case_id": case_id_of(case),
        "case_id_status": "from_input" if case_id_of(case) else "missing",
        "task_md": task, "task_path": str(task_path) if task_path.is_file() else None,
        "output_contract": contract,
        "output_contract_status": "present_read_task_for_details" if contract is not None else "not_supplied_do_not_invent",
        "input_case": case, "materials": materials, "inline_blocks": inline,
        "environment_resources_path": environment_path,
        "environment_resources": environment, "warnings": warnings,
        "instructions_for_agent": [
            "Read task.md and output_contract before selecting result fields.",
            "Use only input_case, materials and inline_blocks as factual evidence.",
            "Preserve supplied source_id/paragraph_id/page; generated block_id is only a local pointer.",
            "Write a JSON semantic_draft under work_dir; never copy inline example answers.",
            "Finalize with scripts/run.py finalize --manifest PATH --draft PATH --output /app/output.",
        ],
    }
    if manifest["case_id"] is None:
        warnings.append("No case_id in input; result will use null and request review, never reuse an example id.")
    dump_json(work_dir / "material_manifest.json", manifest)
    dump_json(work_dir / "source_blocks.json", {
        "case_id": manifest["case_id"], "materials": materials, "inline_blocks": inline})
    atomic_write(work_dir / "run_log.txt", "Prepared material manifest; semantic work is still required.\n" +
                 "\n".join("WARNING: " + warning for warning in warnings) + "\n")
    return manifest


def flatten_text(manifest):
    chunks = [block.get("text", "") for block in manifest.get("inline_blocks", [])]
    for material in manifest.get("materials", []):
        chunks.extend(block.get("text", "") for block in material.get("blocks", []))
    return "\n\n".join(chunk for chunk in chunks if chunk)


def source_map(manifest):
    mapping = {}
    for block in manifest.get("inline_blocks", []):
        mapping[block["block_id"]] = block
    for material in manifest.get("materials", []):
        for block in material.get("blocks", []):
            source = {**block, "source_file": material["path"]}
            if material.get("document_id"):
                source["document_id"] = material["document_id"]
            mapping[block["block_id"]] = source
        for table in material.get("tables", []):
            for cell in table.get("cell_records", []):
                if cell.get("text"):
                    mapping[f"{material['path']}:{cell['cell_id']}"] = {
                        **cell, "kind": "table_cell", "source_file": material["path"],
                        "table_id": table["table_id"]}
        for formula in material.get("formulas", []):
            if formula.get("text"):
                mapping[f"{material['path']}:{formula['formula_id']}"] = {
                    **formula, "kind": "formula", "source_file": material["path"]}
    return mapping


def normalized(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def quote_in_sources(quote, mapping):
    needle = normalized(quote)
    if not needle:
        return False
    return any(needle in normalized(block.get("text", "")) for block in mapping.values())


def common_main():
    parser = argparse.ArgumentParser(description="Prepare a verifiable material manifest for an Agent.")
    parser.add_argument("command", choices=["prepare"])
    parser.add_argument("--input", default="/input")
    parser.add_argument("--work-dir", default="/app/work")
    args = parser.parse_args()
    try:
        manifest = prepare(Path(args.input), Path(args.work_dir))
        print(json.dumps({"status": "prepared", "case_id": manifest["case_id"],
                          "materials": len(manifest["materials"]),
                          "warnings": manifest["warnings"]}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(f"Preparation failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(common_main())
