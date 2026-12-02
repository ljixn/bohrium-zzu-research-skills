#!/usr/bin/env python3
"""Create inspectable PDF layout candidates, real previews and audit artifacts.

Requires PyMuPDF for coordinates. No OCR, table or reading-order candidate is
silently promoted to verified semantic content.
"""
from __future__ import annotations

import argparse
import copy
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


def genuine_preview(path):
    """Only a real, non-symlink PNG with a PNG signature counts as a preview."""
    try:
        path = Path(path)
        if not path.is_file() or path.is_symlink() or path.stat().st_size <= 8:
            return False
        with path.open("rb") as handle:
            return handle.read(8) == b"\x89PNG\r\n\x1a\n"
    except OSError:
        return False


def first_value(mapping, names):
    for name in names:
        value = mapping.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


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
    output.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            raise RuntimeError("PyMuPDF is required for coordinates. Use environment/resources.yaml to provision it; do not claim layout extraction.")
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
        region_records = []
        for region_index, region in enumerate(layout["regions"], 1):
            region_id = f"page-{page['page']}:region-{region_index}"
            region_block_ids = []
            for line in region["lines"]:
                block_id = f"page-{page['page']}:block-{len(blocks) + 1}"
                center = (line["bbox"][0] + line["bbox"][2]) / 2
                column = "full_width" if line["full_width"] else ("left" if center < page["width"] / 2 else "right")
                block = {"block_id": block_id,
                         "page": page["page"], "bbox": line["bbox"], "text": line["text"],
                         "kind": line["kind"], "layout_region": region["kind"], "region_id": region_id,
                         "column": column, "reading_order_index": len(blocks) + 1,
                         "cross_column_candidate": bool(line.get("cross_column_candidate", False)),
                         "repeated_edge_candidate": line["repeated_edge_candidate"],
                         "source": "PDF span coordinates", "reading_order_status": "unverified"}
                blocks.append(block)
                region_block_ids.append(block_id)
            region_records.append({"region_id": region_id, "kind": region["kind"],
                                   "block_ids": region_block_ids})
        transitions = []
        for previous, current in zip(blocks, blocks[1:]):
            reason = ("region_transition" if previous["region_id"] != current["region_id"] else
                      "column_transition" if previous["column"] != current["column"] else "within_column")
            transitions.append({"from": previous["block_id"], "to": current["block_id"], "kind": reason})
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
                    formula_candidates=formula_candidates, text_layer_characters=len(page["raw_text"].strip()),
                    layout_regions=region_records,
                    reading_order={"block_ids": [block["block_id"] for block in blocks],
                                   "transitions": transitions, "status": "unverified_candidate"})
        if page["text_layer_characters"] < 20:
            warnings.append(f"Page {page['page']}: sparse/no text layer; OCR required before claiming extraction")
        all_blocks.extend(blocks)
        target = previews / f"page-{page['page']:03d}.png"
        rendered = False
        if target.exists():
            target.unlink()
        try:
            page_object.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False).save(target)
            rendered = genuine_preview(target)
        except (OSError, RuntimeError, ValueError) as exc:
            warnings.append(f"Page {page['page']}: PyMuPDF rendering failed: {type(exc).__name__}: {exc}")
        if not rendered:
            renderer = shutil.which("pdftoppm")
            if renderer:
                prefix = previews / f"page-{page['page']:03d}"
                try:
                    result = subprocess.run([renderer, "-png", "-r", "108", "-f", str(page["page"]),
                                             "-l", str(page["page"]), "-singlefile", str(pdf_path), str(prefix)],
                                            capture_output=True, timeout=60, check=False)
                    rendered = result.returncode == 0 and genuine_preview(target)
                    if result.returncode != 0:
                        warnings.append(f"Page {page['page']}: pdftoppm failed with exit code {result.returncode}")
                except (OSError, subprocess.SubprocessError) as exc:
                    warnings.append(f"Page {page['page']}: pdftoppm failed: {type(exc).__name__}: {exc}")
            else:
                warnings.append(f"Page {page['page']}: pdftoppm unavailable after PyMuPDF rendering failed")
        page["preview"] = str(target.relative_to(output)) if rendered else None
        if not rendered:
            warnings.append(f"Page {page['page']}: no real page preview produced")
    continuation_candidates = []
    for previous_page, next_page in zip(pages, pages[1:]):
        previous = [block for block in previous_page["blocks"]
                    if not block["repeated_edge_candidate"] and block["kind"] == "text"]
        following = [block for block in next_page["blocks"]
                     if not block["repeated_edge_candidate"]]
        if not previous or not following:
            continue
        last, first = previous[-1], following[0]
        last_text, first_text = last["text"].strip(), first["text"].strip()
        reasons = []
        if last_text.endswith(("-", "−")):
            reasons.append("terminal_hyphen")
        if not re.search(r"[.!?。！？;；:：]$", last_text):
            reasons.append("no_terminal_punctuation")
        if re.match(r"^[a-z]", first_text):
            reasons.append("lowercase_continuation")
        if reasons and first["kind"] != "heading_candidate":
            continuation_candidates.append({
                "from": last["block_id"], "to": first["block_id"],
                "from_page": previous_page["page"], "to_page": next_page["page"],
                "signals": reasons, "status": "candidate_requires_visual_review"})
    result = {"status": "candidate_extraction_requires_visual_review",
              "pdf": str(pdf_path), "sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
              "page_count": len(pages), "pages": pages, "warnings": warnings,
              "cross_page_candidates": continuation_candidates,
              "ocr": {"performed": False, "required_pages": [page["page"] for page in pages if page["text_layer_characters"] < 20]},
              "visual_review": {"performed_by_script": False, "agent_must_inspect": [page["preview"] for page in pages if page["preview"]]},
              "table_semantics": "candidates only; do not infer merged cells", "formula_semantics": "candidates only"}
    write_json(work / "pdf_layout.json", result)
    return result


def apply_review(report, review, output):
    """Apply an Agent's source-bound layout decisions without inventing text.

    Ordering and exclusions must cover every candidate block exactly once. Merge
    operations may only join adjacent retained blocks and concatenate their real
    text with an explicit separator; original text and coordinates stay nested
    in ``source_blocks``. A visual-review declaration is accepted only for pages
    with genuine preview files and is never described as script verification.
    """
    if not isinstance(review, dict):
        raise ValueError("Layout review must be one JSON object.")
    if review.get("source_sha256") != report.get("sha256"):
        raise ValueError("Layout review source_sha256 does not match the extracted PDF.")
    visual = review.get("visual_review", {})
    if not isinstance(visual, dict):
        raise ValueError("visual_review must be an object.")
    performed = visual.get("performed") is True
    reviewed_pages = visual.get("pages", [])
    if (not isinstance(reviewed_pages, list)
            or any(isinstance(page, bool) or not isinstance(page, int) for page in reviewed_pages)):
        raise ValueError("visual_review.pages must be an array of integer PDF pages.")
    reviewed_pages = set(reviewed_pages)
    expected_pages = {page["page"] for page in report.get("pages", [])}
    if not reviewed_pages.issubset(expected_pages):
        raise ValueError("visual_review.pages contains a page absent from the PDF.")
    if performed and reviewed_pages != expected_pages:
        raise ValueError("visual_review.performed=true requires every PDF page in visual_review.pages.")
    for page in report.get("pages", []):
        if page["page"] in reviewed_pages:
            preview = page.get("preview")
            if not preview or not genuine_preview(Path(output) / preview):
                raise ValueError(f"Page {page['page']}: visual review requires its genuine preview PNG.")

    reviewed = copy.deepcopy(report)
    page_specs = review.get("pages", [])
    if not isinstance(page_specs, list):
        raise ValueError("Layout review pages must be an array.")
    page_specs = {item.get("page"): item for item in page_specs if isinstance(item, dict)}
    if len(page_specs) != len(review.get("pages", [])) or None in page_specs:
        raise ValueError("Layout review pages require unique integer page numbers and objects.")
    if not set(page_specs).issubset(expected_pages):
        raise ValueError("Layout review contains a page absent from the PDF.")
    excluded_records, text_corrections = [], []
    for page in reviewed.get("pages", []):
        number = page["page"]
        spec = page_specs.get(number, {})
        original = page["blocks"]
        by_id = {block["block_id"]: block for block in original}
        if len(by_id) != len(original):
            raise ValueError(f"Page {number}: candidate block IDs are not unique.")
        exclusions = spec.get("exclude", [])
        if not isinstance(exclusions, list):
            raise ValueError(f"Page {number}: exclude must be an array.")
        excluded = set()
        for item in exclusions:
            if not isinstance(item, dict) or not item.get("block_id") or not str(item.get("reason", "")).strip():
                raise ValueError(f"Page {number}: every exclusion requires block_id and a substantive reason.")
            block_id = item["block_id"]
            if block_id not in by_id or block_id in excluded:
                raise ValueError(f"Page {number}: invalid or duplicate excluded block {block_id!r}.")
            excluded.add(block_id)
            excluded_records.append({"block_id": block_id, "page": number,
                                     "bbox": by_id[block_id]["bbox"], "text": by_id[block_id]["text"],
                                     "reason": item["reason"].strip()})
        default_order = [block["block_id"] for block in original if block["block_id"] not in excluded]
        order = spec.get("block_order", default_order)
        if not isinstance(order, list) or any(not isinstance(block_id, str) for block_id in order):
            raise ValueError(f"Page {number}: block_order must be an array of block IDs.")
        if len(order) != len(set(order)) or set(order) & excluded or set(order) | excluded != set(by_id):
            raise ValueError(f"Page {number}: block_order plus exclusions must cover every candidate exactly once.")
        changed = "block_order" in spec or bool(exclusions)
        if changed and number not in reviewed_pages:
            raise ValueError(f"Page {number}: ordering/exclusion changes require declared visual review of this page.")
        reordered = []
        for index, block_id in enumerate(order, 1):
            block = copy.deepcopy(by_id[block_id])
            block["reading_order_index"] = index
            block["reading_order_status"] = "agent_reviewed" if number in reviewed_pages else "unverified"
            reordered.append(block)
        overrides = spec.get("text_overrides", [])
        if not isinstance(overrides, list):
            raise ValueError(f"Page {number}: text_overrides must be an array.")
        retained = {block["block_id"]: block for block in reordered}
        for item in overrides:
            if (not isinstance(item, dict) or item.get("block_id") not in retained
                    or not isinstance(item.get("text"), str) or not item["text"].strip()
                    or not str(item.get("reason", "")).strip()):
                raise ValueError(f"Page {number}: every text override requires a retained block_id, non-empty text and reason.")
            if number not in reviewed_pages:
                raise ValueError(f"Page {number}: text corrections require declared visual review of this page.")
            block = retained[item["block_id"]]
            if "original_text" in block:
                raise ValueError(f"Page {number}: duplicate text override for {block['block_id']!r}.")
            block["original_text"] = block["text"]
            block["text"] = item["text"]
            block["text_review"] = {"status": "agent_corrected", "reason": item["reason"].strip()}
            text_corrections.append({"block_id": block["block_id"], "page": number,
                                     "original_text": block["original_text"], "text": block["text"],
                                     "reason": item["reason"].strip()})
        page["blocks"] = reordered
        page["reading_order"] = {"block_ids": order, "status": "agent_reviewed" if number in reviewed_pages else "unverified_candidate",
                                 "transitions": [{"from": left, "to": right, "kind": "agent_reviewed_sequence"}
                                                 for left, right in zip(order, order[1:])]}

    merges = review.get("merge_blocks", [])
    if not isinstance(merges, list):
        raise ValueError("merge_blocks must be an array.")
    flattened = [block for page in reviewed["pages"] for block in page["blocks"]]
    positions = {block["block_id"]: index for index, block in enumerate(flattened)}
    merge_by_first, consumed, merge_records = {}, set(), []
    merge_used = set()
    for merge_index, item in enumerate(merges):
        identifier = item.get("id", f"merge[{merge_index}]") if isinstance(item, dict) else f"merge[{merge_index}]"
        if not isinstance(item, dict):
            raise ValueError(f"{identifier}: merge must be an object.")
        block_ids = item.get("block_ids")
        reason = str(item.get("reason", "")).strip()
        separator = item.get("separator", " ")
        if (not isinstance(block_ids, list) or len(block_ids) < 2
                or any(not isinstance(block_id, str) for block_id in block_ids)
                or len(set(block_ids)) != len(block_ids) or not reason
                or separator not in {"", " ", "\n"}):
            raise ValueError(f"{identifier}: provide unique block_ids, a reason and separator '', ' ' or newline.")
        if any(block_id not in positions or block_id in merge_used for block_id in block_ids):
            raise ValueError(f"{identifier}: merge members must be retained, existing and not already merged.")
        indices = [positions[block_id] for block_id in block_ids]
        if indices != list(range(indices[0], indices[0] + len(indices))):
            raise ValueError(f"{identifier}: only adjacent blocks after ordering/exclusion may be merged.")
        members = [flattened[index] for index in indices]
        if any(member["page"] not in reviewed_pages for member in members):
            raise ValueError(f"{identifier}: every merged source page requires declared visual review.")
        merged = copy.deepcopy(members[0])
        merged["source_block_ids"] = list(block_ids)
        merged["source_blocks"] = [{"block_id": member["block_id"], "page": member["page"],
                                    "bbox": member["bbox"], "text": member["text"],
                                    "original_text": member.get("original_text", member["text"])} for member in members]
        merged["text"] = separator.join(member["text"] for member in members)
        merged["merge_reason"] = reason
        merged["merged_across_pages"] = len({member["page"] for member in members}) > 1
        merged["reading_order_status"] = "agent_reviewed"
        merge_by_first[block_ids[0]] = merged
        merge_used.update(block_ids)
        consumed.update(block_ids[1:])
        merge_records.append({"id": identifier, "block_ids": list(block_ids), "separator": separator,
                              "reason": reason, "merged_across_pages": merged["merged_across_pages"]})
    for page in reviewed["pages"]:
        updated = []
        for block in page["blocks"]:
            block_id = block["block_id"]
            if block_id in consumed:
                continue
            updated.append(merge_by_first.get(block_id, block))
        page["blocks"] = updated
        updated_ids = [block["block_id"] for block in updated]
        page["reading_order"]["block_ids"] = updated_ids
        page["reading_order"]["transitions"] = [{"from": left, "to": right, "kind": "agent_reviewed_sequence"}
                                                for left, right in zip(updated_ids, updated_ids[1:])]
    uncertainties = review.get("uncertainties", [])
    if not isinstance(uncertainties, list):
        raise ValueError("Layout review uncertainties must be an array.")
    reviewed["excluded_blocks"] = excluded_records
    reviewed["merge_review"] = merge_records
    reviewed["text_corrections"] = text_corrections
    reviewed["uncertainties"] = uncertainties
    reviewed["visual_review"] = {
        "performed": performed, "performed_by_script": False,
        "reviewed_pages": sorted(reviewed_pages),
        "agent_must_inspect": [page["preview"] for page in report["pages"]
                               if page["page"] not in reviewed_pages and page.get("preview")],
        "evidence": "Agent declaration checked for page coverage and genuine preview files; semantic fidelity still requires Agent review."}
    reviewed["reading_order_review"] = {
        "status": "passed" if performed and not uncertainties else "partial",
        "candidate_block_count": sum(len(page["blocks"]) for page in report["pages"]),
        "retained_output_block_count": sum(len(page["blocks"]) for page in reviewed["pages"]),
        "excluded_count": len(excluded_records), "merge_count": len(merge_records),
        "text_correction_count": len(text_corrections),
        "source_text_preserved": True, "semantic_correctness_claimed": False}
    reviewed["status"] = "agent_reviewed" if performed and not uncertainties else "partial"
    return reviewed


def write_markdown(path, report, failure=None):
    lines = ["# Candidate PDF reconstruction", "",
             f"Status: `{failure or report.get('status', 'partial')}`; no OCR or visual review is claimed by this script.",
             "Reading order, headings, formulas and tables remain subject to visual review.", ""]
    if failure:
        lines.extend([f"**Failure:** {failure}", "",
                      "Text below is preserved candidate/source text, not a verified reconstruction.", ""])
    for page in report.get("pages", []):
        lines.extend([f"## PDF page {page['page']}", "",
                      f"Layout: `{page['layout']}`; preview: `{page['preview']}`", ""])
        for block in page["blocks"]:
            marker = " [repeated edge candidate]" if block["repeated_edge_candidate"] else ""
            source_ids = block.get("source_block_ids", [block["block_id"]])
            lines.append(f"<!-- {block['block_id']} source_blocks={source_ids} bbox={block['bbox']} region={block['layout_region']} -->")
            lines.extend([f"{block['text']}{marker}", ""])
        for table in page["tables"]:
            lines.extend([f"### {table['table_id']} (unverified candidate)", ""])
            for row in table["cells"]:
                lines.append("| " + " | ".join(str(cell or "") for cell in row) + " |")
            lines.append("")
    Path(path).write_text("\n".join(lines), encoding="utf-8", newline="\n")


def write_failure_markdown(path, pdf_path, manifest_path, error):
    """Keep any already extracted source text editable after a workflow failure."""
    lines = ["# Partial PDF source text", "", f"Status: `failed`; error: {error}", "",
             "No visual review, OCR, layout verification or complete reconstruction is claimed.", ""]
    blocks = []
    if manifest_path:
        try:
            manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8-sig"))
            wanted = Path(pdf_path).resolve()
            task_path = Path(manifest.get("task_path") or "")
            base = task_path.parent if str(task_path) else Path(manifest_path).resolve().parent
            if not base.is_absolute():
                base = Path(manifest_path).resolve().parent / base
            for material in manifest.get("materials", []):
                if not isinstance(material, dict) or material.get("type") != "pdf":
                    continue
                if (base / material.get("path", "")).resolve() != wanted:
                    continue
                candidates = material.get("candidate_original_blocks") or material.get("blocks") or []
                blocks.extend(item for item in candidates if isinstance(item, dict) and str(item.get("text", "")).strip())
        except (OSError, UnicodeError, ValueError, TypeError):
            # The original exception remains authoritative; no fallback text is invented.
            pass
    if blocks:
        for block in blocks:
            locator = f"page={block.get('page')} bbox={block.get('bbox')}"
            lines.extend([f"<!-- preserved source block {block.get('block_id')} {locator} -->",
                          str(block["text"]), ""])
    else:
        lines.extend(["No source text was available to preserve. Inspect the PDF with the declared tools;",
                      "this file is an explicit partial artifact, not extracted content.", ""])
    Path(path).write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return bool(blocks)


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
    material = matches[0]
    actual_sha256 = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    report_sha256 = str(report.get("sha256") or "").lower()
    expected_sha256 = str(material.get("sha256") or "").lower()
    if report_sha256 != actual_sha256:
        raise ValueError("PDF SHA-256 mismatch between the extraction report and the current file; rerun extraction on one immutable source")
    if expected_sha256 and expected_sha256 != actual_sha256:
        raise ValueError("PDF SHA-256 mismatch between the manifest material and the extraction source")
    version_names = ("source_version", "document_version", "version", "pdf_version")
    expected_version = first_value(material, version_names)
    report_version = first_value(report, version_names)
    if expected_version and report_version and expected_version != report_version:
        raise ValueError(f"PDF source version mismatch: manifest={expected_version!r}, extraction={report_version!r}")
    if expected_version and not report_version:
        manifest.setdefault("warnings", []).append(
            f"Source version {expected_version!r} is bound by SHA-256 but was not independently present in the extraction report")
    material["candidate_original_blocks"] = material.get("blocks", [])
    material["blocks"] = [{"block_id": f"{material['path']}:{block['block_id']}",
                           "source_id": None, "paragraph_id": None,
                           "kind": block["kind"], "text": block["text"],
                           "page": block["page"], "bbox": block["bbox"],
                           "cross_column_candidate": block.get("cross_column_candidate", False),
                           "reading_order_status": "unverified"}
                          for page in report["pages"] for block in page["blocks"]]
    material["layout_report"] = "pdf_layout.json"
    material["sha256_verified_against_extraction"] = True
    material["source_version_check"] = ("matched" if expected_version and report_version else
                                         "not_declared_in_extraction" if expected_version else
                                         "not_declared_in_manifest")
    manifest.setdefault("warnings", []).extend(report.get("warnings", []))
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work-dir", default="/app/work")
    parser.add_argument("--manifest", help="Prepared manifest to enrich with candidate blocks, preserving original candidates")
    parser.add_argument("--review", help="Optional Agent-authored layout_review.json bound to this PDF SHA-256")
    args = parser.parse_args(argv)
    output = Path(args.output)
    work = Path(args.work_dir)
    report = None
    case_id = None
    if args.manifest:
        try:
            manifest_value = json.loads(Path(args.manifest).read_text(encoding="utf-8-sig"))
            case_id = manifest_value.get("case_id") if isinstance(manifest_value, dict) else None
        except (OSError, UnicodeError, json.JSONDecodeError):
            case_id = None
    try:
        output.mkdir(parents=True, exist_ok=True)
        work.mkdir(parents=True, exist_ok=True)
        report = inspect(Path(args.pdf), output, work)
        # Save editable candidate text before enrichment/review, so a later error
        # cannot discard text that was genuinely extracted.
        write_markdown(output / "document.md", report)
        if args.manifest:
            enrich_manifest(Path(args.manifest), report)
        if args.review:
            review_value = json.loads(Path(args.review).read_text(encoding="utf-8-sig"))
            if not isinstance(review_value, dict) or review_value.get("case_id") != case_id:
                raise ValueError("Layout review case_id must exactly match the prepared manifest case_id.")
            report = apply_review(report, review_value, output)
            report["case_id"] = case_id
            write_json(work / "reviewed_layout.json", report)
            write_markdown(output / "document.md", report)
        review = {key: report[key] for key in ("status", "pdf", "sha256", "page_count", "warnings", "ocr", "visual_review", "table_semantics", "formula_semantics")}
        if args.review:
            review["status"] = report["reading_order_review"]["status"]
            for key in ("cross_page_candidates", "excluded_blocks", "merge_review", "text_corrections", "uncertainties", "reading_order_review"):
                review[key] = report.get(key, [] if key in {"cross_page_candidates", "excluded_blocks", "merge_review", "text_corrections", "uncertainties"} else {})
        review["pages"] = [{key: page[key] for key in ("page", "layout", "preview", "text_layer_characters")} |
                           {"block_count": len(page["blocks"]), "table_candidate_count": len(page["tables"]),
                            "formula_candidate_count": len(page["formula_candidates"]),
                            "reading_order_status": page["reading_order"]["status"]} for page in report["pages"]]
        review["editable_document"] = "document.md"
        review["case_id"] = case_id
        write_json(output / "parsing_review.json", review)
        print(json.dumps({"status": report["status"], "pages": report["page_count"], "warnings": len(report["warnings"])}, ensure_ascii=False))
        return 0
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        message = f"{type(exc).__name__}: {exc}"
        try:
            output.mkdir(parents=True, exist_ok=True)
            if report is not None:
                write_markdown(output / "document.md", report, failure=message)
                preserved = any(block.get("text", "").strip() for page in report.get("pages", [])
                                for block in page.get("blocks", []))
            else:
                preserved = write_failure_markdown(output / "document.md", Path(args.pdf), args.manifest, message)
            failure = {"status": "failed", "case_id": case_id, "error": message,
                       "editable_document": "document.md", "source_text_preserved": bool(preserved),
                       "previews": [], "visual_review": {"performed": False},
                       "ocr": {"performed": False, "success_claimed": False}}
            write_json(output / "parsing_review.json", failure)
        except OSError as write_error:
            failure = {"status": "failed", "error": message,
                       "artifact_error": f"{type(write_error).__name__}: {write_error}"}
        print(json.dumps(failure, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
