#!/usr/bin/env python3
"""Create inspectable PDF layout candidates, real previews and audit artifacts.

Requires PyMuPDF for coordinates. No OCR, table or reading-order candidate is
silently promoted to verified semantic content.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

CAPTION = re.compile(r"^\s*(?:fig(?:ure)?|table|scheme|chart)\s*[.:]?\s*[A-Za-z]?\d+", re.I)
FORMULA = re.compile(r"(?:\(\d+(?:\.\d+)*\)\s*$|^[=+−-]|[=∑∫√±×÷≈≤≥])")


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def bbox_union(boxes):
    return [min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes)]


def lines_of(page):
    lines = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            spans = [span for span in line.get("spans", []) if span.get("text", "").strip()]
            if not spans:
                continue
            text = "".join(span["text"] for span in spans).strip()
            lines.append({"text": text, "bbox": bbox_union([span["bbox"] for span in spans]),
                          "size": max(span.get("size", 0) for span in spans),
                          "bold": any("bold" in span.get("font", "").lower() for span in spans),
                          "superscript_spans": [{"text": span["text"], "bbox": span["bbox"]}
                                               for span in spans if span.get("flags", 0) & 1],
                          "spans": [{"text": span["text"], "bbox": span["bbox"],
                                     "font": span.get("font"), "size": span.get("size"),
                                     "flags": span.get("flags")} for span in spans]})
    return sorted(lines, key=lambda line: (round(line["bbox"][1], 2), line["bbox"][0]))


def repeated_edge_lines(pages):
    counts = {}
    for page in pages:
        for position in ("header", "footer"):
            for text in {line["text"] for line in page[position]}:
                counts.setdefault((position, re.sub(r"\d+", "#", text)), set()).add(page["page"])
    return {(position, text) for (position, text), numbers in counts.items()
            if len(numbers) >= 2 and len(numbers) == len(pages)}


def classify_lines(lines, width):
    if not lines:
        return {"layout": "empty", "regions": []}
    sizes = [line["size"] for line in lines if line["size"] > 0]
    median_size = statistics.median(sizes) if sizes else 0
    for line in lines:
        line["kind"] = "caption" if CAPTION.match(line["text"]) else (
            "heading_candidate" if len(line["text"]) < 140 and (line["bold"] or line["size"] > median_size * 1.15) else "text")
        line["full_width"] = line["bbox"][2] - line["bbox"][0] > width * 0.68
    left = [line for line in lines if not line["full_width"] and (line["bbox"][0] + line["bbox"][2]) / 2 < width / 2]
    right = [line for line in lines if not line["full_width"] and (line["bbox"][0] + line["bbox"][2]) / 2 >= width / 2]
    two_column = len(left) >= 2 and len(right) >= 2 and min(len(left), len(right)) >= len(lines) * 0.2
    if two_column:
        left_body = [line for line in left if line["kind"] == "text"]
        right_body = [line for line in right if line["kind"] == "text"]
        left_edges = sorted(line["bbox"][2] for line in left_body or left)
        right_edges = sorted(line["bbox"][0] for line in right_body or right)
        # A centred section heading may be shorter than 68% of the page yet
        # genuinely span both occupied columns. Infer this from column bounds,
        # not its midpoint or a page-wide proportion alone.
        left_edge = left_edges[len(left_edges) // 2]
        right_edge = right_edges[len(right_edges) // 2]
        if left_edge < right_edge:
            for line in lines:
                if not line["full_width"] and line["bbox"][0] < left_edge and line["bbox"][2] > right_edge:
                    line["full_width"] = True
                    line["cross_column_candidate"] = True
            left = [line for line in lines if not line["full_width"] and (line["bbox"][0] + line["bbox"][2]) / 2 < width / 2]
            right = [line for line in lines if not line["full_width"] and (line["bbox"][0] + line["bbox"][2]) / 2 >= width / 2]
    if not two_column:
        return {"layout": "single_column_candidate", "regions": [{"kind": "single", "lines": lines}]}
    split = width / 2
    regions = []
    wide = sorted((line for line in lines if line["full_width"]), key=lambda line: line["bbox"][1])
    narrow = [line for line in lines if not line["full_width"]]
    consumed = set()

    def add_columns(candidates, heading=None):
        if not candidates and heading is None:
            return
        left_lines = sorted((line for line in candidates if (line["bbox"][0] + line["bbox"][2]) / 2 < split), key=lambda line: line["bbox"][1])
        right_lines = sorted((line for line in candidates if (line["bbox"][0] + line["bbox"][2]) / 2 >= split), key=lambda line: line["bbox"][1])
        kind = "full_width_then_columns" if heading is not None else "columns"
        ordered = ([heading] if heading is not None else []) + left_lines + right_lines
        if ordered:
            regions.append({"kind": kind, "lines": ordered})

    for index, heading in enumerate(wide):
        before = [line for line in narrow if id(line) not in consumed and line["bbox"][1] < heading["bbox"][1]]
        add_columns(before)
        consumed.update(id(line) for line in before)
        next_top = wide[index + 1]["bbox"][1] if index + 1 < len(wide) else float("inf")
        following = [line for line in narrow if id(line) not in consumed and heading["bbox"][3] <= line["bbox"][1] < next_top]
        if following:
            add_columns(following, heading)
            consumed.update(id(line) for line in following)
        else:
            regions.append({"kind": "full_width_preserved", "lines": [heading]})
    add_columns([line for line in narrow if id(line) not in consumed])
    regions.sort(key=lambda region: min(line["bbox"][1] for line in region["lines"]))
    return {"layout": "two_column_candidate", "regions": regions}


def inspect(pdf_path: Path, output: Path, work: Path):
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            raise RuntimeError("PyMuPDF is required for coordinates. Use environment/resources.yaml to provision it; do not claim layout extraction.")
    output.mkdir(parents=True, exist_ok=True)
    previews = output / "previews"
    previews.mkdir(exist_ok=True)
    document = fitz.open(pdf_path)
    pages, warnings = [], []
    for number, page in enumerate(document, 1):
        lines = lines_of(page)
        pages.append({"page": number, "width": page.rect.width, "height": page.rect.height,
                      "lines": lines, "header": [line for line in lines if line["bbox"][1] < page.rect.height * .08],
                      "footer": [line for line in lines if line["bbox"][3] > page.rect.height * .94],
                      "raw_text": page.get_text()})
    repeated = repeated_edge_lines(pages)
    all_blocks = []
    for page in pages:
        lines = page.pop("lines")
        for line in lines:
            normalized = re.sub(r"\d+", "#", line["text"])
            position = "header" if line in page["header"] else "footer" if line in page["footer"] else None
            line["repeated_edge_candidate"] = bool(position and (position, normalized) in repeated)
        layout = classify_lines(lines, page["width"])
        blocks = []
        for region in layout["regions"]:
            for line in region["lines"]:
                block = {"block_id": f"page-{page['page']}:block-{len(blocks) + 1}",
                         "page": page["page"], "bbox": line["bbox"], "text": line["text"],
                         "kind": line["kind"], "layout_region": region["kind"],
                         "repeated_edge_candidate": line["repeated_edge_candidate"],
                         "source": "PDF span coordinates", "reading_order_status": "unverified"}
                blocks.append(block)
        table_candidates = []
        page_object = document[page["page"] - 1]
        try:
            finder = page_object.find_tables()
            for index, table in enumerate(finder.tables, 1):
                table_candidates.append({"table_id": f"page-{page['page']}:table-{index}",
                                         "page": page["page"], "bbox": list(table.bbox),
                                         "cells": table.extract(), "status": "candidate_requires_visual_review"})
        except (AttributeError, ImportError, OSError, RuntimeError, ValueError) as exc:
            warnings.append(f"Page {page['page']}: table candidate extraction unavailable: {type(exc).__name__}")
        formula_candidates = [{"page": page["page"], "bbox": line["bbox"], "text": line["text"],
                               "superscript_spans": line["superscript_spans"],
                               "status": "candidate_requires_visual_review"}
                              for line in lines if FORMULA.search(line["text"]) or line["superscript_spans"]]
        page.update(layout=layout["layout"], blocks=blocks, tables=table_candidates,
                    formula_candidates=formula_candidates, text_layer_characters=len(page["raw_text"].strip()))
        if page["text_layer_characters"] < 20:
            warnings.append(f"Page {page['page']}: sparse/no text layer; OCR required before claiming extraction")
        all_blocks.extend(blocks)
        target = previews / f"page-{page['page']:03d}.png"
        rendered = False
        if target.exists():
            target.unlink()
        try:
            page_object.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False).save(target)
            rendered = target.is_file() and target.stat().st_size > 0
        except (RuntimeError, ValueError) as exc:
            warnings.append(f"Page {page['page']}: PyMuPDF rendering failed: {type(exc).__name__}")
        if not rendered:
            renderer = shutil.which("pdftoppm")
            if renderer:
                prefix = previews / f"page-{page['page']:03d}"
                result = subprocess.run([renderer, "-png", "-r", "108", "-f", str(page["page"]),
                                         "-l", str(page["page"]), "-singlefile", str(pdf_path), str(prefix)],
                                        capture_output=True, timeout=60, check=False)
                rendered = result.returncode == 0 and target.is_file() and target.stat().st_size > 0
                if result.returncode != 0:
                    warnings.append(f"Page {page['page']}: pdftoppm failed with exit code {result.returncode}")
        page["preview"] = str(target.relative_to(output)) if rendered else None
        if not rendered:
            warnings.append(f"Page {page['page']}: no real page preview produced")
    result = {"status": "candidate_extraction_requires_visual_review",
              "pdf": str(pdf_path), "sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
              "page_count": len(pages), "pages": pages, "warnings": warnings,
              "ocr": {"performed": False, "required_pages": [page["page"] for page in pages if page["text_layer_characters"] < 20]},
              "visual_review": {"performed_by_script": False, "agent_must_inspect": [page["preview"] for page in pages if page["preview"]]},
              "table_semantics": "candidates only; do not infer merged cells", "formula_semantics": "candidates only"}
    write_json(work / "pdf_layout.json", result)
    return result


def write_markdown(path, report):
    lines = ["# Candidate PDF reconstruction", "",
             "Reading order, headings, formulas and tables remain subject to visual review.", ""]
    for page in report["pages"]:
        lines.extend([f"## PDF page {page['page']}", "",
                      f"Layout: `{page['layout']}`; preview: `{page['preview']}`", ""])
        for block in page["blocks"]:
            marker = " [repeated edge candidate]" if block["repeated_edge_candidate"] else ""
            lines.append(f"<!-- {block['block_id']} bbox={block['bbox']} region={block['layout_region']} -->")
            lines.extend([f"{block['text']}{marker}", ""])
        for table in page["tables"]:
            lines.extend([f"### {table['table_id']} (unverified candidate)", ""])
            for row in table["cells"]:
                lines.append("| " + " | ".join(str(cell or "") for cell in row) + " |")
            lines.append("")
    Path(path).write_text("\n".join(lines), encoding="utf-8", newline="\n")


def enrich_manifest(manifest_path, report):
    if not manifest_path:
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    pdf_path = Path(report["pdf"]).resolve()
    case_path = Path(manifest.get("task_path") or "").parent
    if not case_path.is_absolute():
        for base in (Path.cwd(), manifest_path.resolve().parent, manifest_path.resolve().parent.parent):
            if (base / case_path).is_dir():
                case_path = base / case_path
                break
    matches = []
    for material in manifest.get("materials", []):
        if material.get("type") != "pdf":
            continue
        candidate = (case_path / material.get("path", "")).resolve()
        if candidate == pdf_path:
            matches.append(material)
    if len(matches) != 1:
        raise ValueError("PDF must match exactly one manifest material by resolved path; basename matching is unsafe")
    for material in matches:
        if material.get("type") == "pdf":
            material["candidate_original_blocks"] = material.get("blocks", [])
            material["blocks"] = [{"block_id": f"{material['path']}:{block['block_id']}",
                                   "source_id": None, "paragraph_id": None,
                                   "kind": block["kind"], "text": block["text"],
                                   "page": block["page"], "bbox": block["bbox"],
                                   "reading_order_status": "unverified"}
                                  for page in report["pages"] for block in page["blocks"]]
            material["layout_report"] = "pdf_layout.json"
    manifest.setdefault("warnings", []).extend(report.get("warnings", []))
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work-dir", default="/app/work")
    parser.add_argument("--manifest", help="Prepared manifest to enrich with candidate blocks, preserving original candidates")
    args = parser.parse_args()
    try:
        report = inspect(Path(args.pdf), Path(args.output), Path(args.work_dir))
        if args.manifest:
            enrich_manifest(Path(args.manifest), report)
        write_markdown(Path(args.output) / "document.md", report)
        review = {key: report[key] for key in ("status", "pdf", "sha256", "page_count", "warnings", "ocr", "visual_review", "table_semantics", "formula_semantics")}
        review["pages"] = [{key: page[key] for key in ("page", "layout", "preview", "text_layer_characters")} |
                           {"block_count": len(page["blocks"]), "table_candidate_count": len(page["tables"]),
                            "formula_candidate_count": len(page["formula_candidates"])} for page in report["pages"]]
        write_json(Path(args.output) / "parsing_review.json", review)
        print(json.dumps({"status": report["status"], "pages": report["page_count"], "warnings": len(report["warnings"])}, ensure_ascii=False))
        return 0
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        failure = {"status": "failed", "error": f"{type(exc).__name__}: {exc}",
                   "previews": [], "visual_review": "not performed"}
        write_json(Path(args.output) / "parsing_review.json", failure)
        print(json.dumps(failure, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
