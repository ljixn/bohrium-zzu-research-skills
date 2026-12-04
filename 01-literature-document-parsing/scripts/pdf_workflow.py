#!/usr/bin/env python3
"""Create inspectable PDF layout candidates, real previews and audit artifacts.

Requires PyMuPDF for coordinates. No OCR, table or reading-order candidate is
silently promoted to verified semantic content.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import html
import io
import json
import re
import shutil
import statistics
import subprocess
import sys
import zlib
from pathlib import Path

CAPTION = re.compile(r"^\s*(?:fig(?:ure)?|table|scheme|chart)\s*[.:]?\s*[A-Za-z]?\d+", re.I)
FORMULA = re.compile(r"(?:\(\d+(?:\.\d+)*\)\s*$|^[=+−-]|[=∑∫√±×÷≈≤≥])")


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def genuine_preview(path):
    path = Path(path)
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


def json_sha256(value):
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def bbox_union(boxes):
    return [min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes)]


def script_role(span, line_bbox, line_size):
    if span.get("flags", 0) & 1:
        return "superscript"
    span_size = span.get("size", line_size)
    if line_size and span_size < line_size * 0.86:
        height = max(line_bbox[3] - line_bbox[1], 1)
        if span["bbox"][3] > line_bbox[3] - height * 0.2:
            return "subscript_candidate"
        if span["bbox"][1] < line_bbox[1] + height * 0.45:
            return "superscript_candidate"
    return None


def span_is_bold(span):
    try:
        flagged = bool(int(span.get("flags") or 0) & 16)
    except (TypeError, ValueError):
        flagged = False
    font = str(span.get("font") or "").lower()
    return flagged or bool(re.search(r"(?:bold|semibold|demi|medi|heavy|black)", font))


def coalesce_line_fragments(lines):
    """Join same-baseline PDF fragments without crossing a plausible column gap."""
    merged = []
    for line in sorted(lines, key=lambda item: (round(item["bbox"][1], 2), item["bbox"][0])):
        if not merged:
            merged.append(copy.deepcopy(line))
            continue
        previous = merged[-1]
        size = max(previous.get("size", 0), line.get("size", 0), 1)
        gap = line["bbox"][0] - previous["bbox"][2]
        same_baseline = abs(line["bbox"][1] - previous["bbox"][1]) <= max(1.0, size * 0.15)
        similar_size = abs(line.get("size", 0) - previous.get("size", 0)) <= size * 0.12
        if (not previous.get("vertical", False) and not line.get("vertical", False)
                and same_baseline and similar_size and -2 <= gap <= size * 1.2):
            previous["text"] = previous["text"].rstrip() + " " + line["text"].lstrip()
            previous["bbox"] = bbox_union([previous["bbox"], line["bbox"]])
            previous["size"] = size
            previous["bold_all"] = previous.get("bold_all", previous.get("bold", False)) and line.get("bold_all", line.get("bold", False))
            previous["bold"] = previous.get("bold", False) or line.get("bold", False)
            for key in ("spans", "script_spans", "superscript_spans", "subscript_spans"):
                previous.setdefault(key, []).extend(copy.deepcopy(line.get(key, [])))
        else:
            merged.append(copy.deepcopy(line))
    return sorted(merged, key=lambda item: (round(item["bbox"][1], 2), item["bbox"][0]))


def lines_of(page):
    lines = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            spans = [span for span in line.get("spans", []) if span.get("text", "").strip()]
            if not spans:
                continue
            text = "".join(span["text"] for span in spans).strip()
            box = bbox_union([span["bbox"] for span in spans])
            size = max(span.get("size", 0) for span in spans)
            direction = list(line.get("dir") or [1, 0])
            vertical = abs(direction[1]) > abs(direction[0])
            serialized_spans = []
            script_spans = []
            for span in spans:
                role = script_role(span, box, size)
                item = {"text": span["text"], "bbox": span["bbox"],
                        "font": span.get("font"), "size": span.get("size"),
                        "flags": span.get("flags"), "script_role": role}
                serialized_spans.append(item)
                if role:
                    script_spans.append(item)
            lines.append({"text": text, "bbox": box, "size": size,
                          "direction": direction, "vertical": vertical,
                          "bold": any(span_is_bold(span) for span in spans),
                          "bold_all": all(span_is_bold(span) for span in spans),
                          "superscript_spans": [span for span in script_spans if span["script_role"].startswith("superscript")],
                          "subscript_spans": [span for span in script_spans if span["script_role"].startswith("subscript")],
                          "script_spans": script_spans, "spans": serialized_spans})
    return coalesce_line_fragments(lines)


def repeated_edge_lines(pages):
    """Find repeated running matter while allowing first-page/odd-even variation."""
    counts = {}
    for page in pages:
        for position in ("header", "footer"):
            for text in {line["text"] for line in page[position]}:
                counts.setdefault((position, re.sub(r"\d+", "#", text)), set()).add(page["page"])
    threshold = max(2, (len(pages) + 1) // 2)
    return {(position, text) for (position, text), numbers in counts.items()
            if len(numbers) >= threshold}


def _column_gutters(lines, width):
    """Locate up to two real whitespace gutters from span geometry.

    A small number of lines may cross a gutter; those lines later become
    full-width candidates instead of blocking column detection.
    """
    candidates = [line for line in lines if line["kind"] == "text"
                  and line["bbox"][2] - line["bbox"][0] <= width * 0.68]
    if len(candidates) < 4:
        return []

    def best_split(subset, left, right):
        if len(subset) < 4 or right - left < 100:
            return None
        allowed_crossings = max(1, len(subset) // 10)
        points = range(int(left + 30), int(right - 30), 2)
        coverage = []
        for x in points:
            crossing = [line for line in subset if line["bbox"][0] < x < line["bbox"][2]]
            coverage.append((x, len(crossing)))
        low = [x for x, count in coverage if count <= allowed_crossings]
        runs = []
        for x in low:
            if runs and x == runs[-1][-1] + 2:
                runs[-1].append(x)
            else:
                runs.append([x])
        best = None
        for run in runs:
            centre = (run[0] + run[-1]) / 2
            non_crossing = [line for line in subset
                            if not (line["bbox"][0] < centre < line["bbox"][2])]
            left_lines = [line for line in non_crossing
                          if (line["bbox"][0] + line["bbox"][2]) / 2 < centre]
            right_lines = [line for line in non_crossing
                           if (line["bbox"][0] + line["bbox"][2]) / 2 >= centre]
            if len(left_lines) < 2 or len(right_lines) < 2:
                continue
            if min(len(left_lines), len(right_lines)) < len(non_crossing) * 0.15:
                continue
            gap_width = run[-1] - run[0]
            if gap_width < 6:
                continue
            score = (gap_width, -abs(centre - (left + right) / 2))
            if best is None or score > best[0]:
                best = (score, centre, left_lines, right_lines)
        return best

    gutters = []

    def split(subset, left, right, depth=0):
        if depth >= 2:
            return
        best = best_split(subset, left, right)
        if best is None:
            return
        _, centre, left_lines, right_lines = best
        split(left_lines, left, centre, depth + 1)
        gutters.append(centre)
        split(right_lines, centre, right, depth + 1)

    split(candidates, 0, width)
    return sorted(gutters)


def dominant_body_size(lines, height=None):
    eligible = [line for line in lines
                if not (height is not None and line.get("bbox") and line["bbox"][1] > height * 0.78)]
    if not eligible:
        eligible = lines
    weighted = sorted((line["size"], max(1, len(line.get("text", "").strip())))
                      for line in eligible if line.get("size", 0) > 0)
    if not weighted:
        return 0
    midpoint = sum(weight for _, weight in weighted) / 2
    cumulative = 0
    for size, weight in weighted:
        cumulative += weight
        if cumulative >= midpoint:
            return size
    return weighted[-1][0]


def classify_lines(lines, width, height=None):
    if not lines:
        return {"layout": "empty", "regions": [], "column_gutters": []}
    body_size = dominant_body_size(lines, height)
    for line in lines:
        footnote = (height is not None and line["bbox"][1] > height * 0.82
                    and line["size"] < body_size * 0.95
                    and re.match(r"^\s*(?:\d+|[†‡*])\s+", line["text"]))
        numbered = re.match(r"^\s*\d+(?:\.\d+)*[.)]?\s+\S", line["text"])
        wholly_bold = line.get("bold") and line.get("bold_all", line.get("bold"))
        heading = (len(line["text"]) < 140 and
                   (line["size"] > body_size * 1.15 or
                    (wholly_bold and line["size"] >= body_size * 0.9 and
                     (numbered or len(line["text"]) <= 100))))
        line["kind"] = ("footnote" if footnote else "caption" if CAPTION.match(line["text"]) else
                        "heading_candidate" if heading else "text")
        line["full_width"] = line["bbox"][2] - line["bbox"][0] > width * 0.68
    gutters = _column_gutters(lines, width)
    if gutters:
        for line in lines:
            crosses = any(line["bbox"][0] < gutter - 2 and line["bbox"][2] > gutter + 2
                          for gutter in gutters)
            if crosses and not line["full_width"]:
                line["full_width"] = True
                line["cross_column_candidate"] = True
    narrow = [line for line in lines if not line["full_width"]]
    for line in lines:
        centre = (line["bbox"][0] + line["bbox"][2]) / 2
        line["column"] = sum(centre > gutter for gutter in gutters) if not line["full_width"] else None
    column_count = len(gutters) + 1
    if column_count == 1:
        for index, line in enumerate(sorted(lines, key=lambda item: (item["bbox"][1], item["bbox"][0])), 1):
            line["band"] = 0
            line["column"] = 0
            line["reading_order_index"] = index
        return {"layout": "single_column_candidate", "column_gutters": [],
                "regions": [{"kind": "single", "band": 0, "lines": sorted(lines, key=lambda item: (item["bbox"][1], item["bbox"][0]))}]}

    regions = []
    wide = sorted((line for line in lines if line["full_width"]), key=lambda line: line["bbox"][1])
    consumed = set()
    band = 0

    def add_columns(candidates, heading=None):
        nonlocal band
        if not candidates and heading is None:
            return
        ordered = [heading] if heading is not None else []
        for column in range(column_count):
            ordered.extend(sorted((line for line in candidates if line["column"] == column),
                                  key=lambda line: (line["bbox"][1], line["bbox"][0])))
        for line in ordered:
            line["band"] = band
        regions.append({"kind": "full_width_then_columns" if heading is not None else "columns",
                        "band": band, "lines": ordered})
        band += 1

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
            heading["band"] = band
            regions.append({"kind": "full_width_preserved", "band": band, "lines": [heading]})
            band += 1
    add_columns([line for line in narrow if id(line) not in consumed])
    regions.sort(key=lambda region: min(line["bbox"][1] for line in region["lines"]))
    for index, line in enumerate((line for region in regions for line in region["lines"]), 1):
        line["reading_order_index"] = index
    labels = {2: "two_column_candidate", 3: "three_column_candidate"}
    return {"layout": labels.get(column_count, "multi_column_candidate"),
            "column_gutters": gutters, "regions": regions}


def reading_order_inventory(blocks):
    identifiers = [block["block_id"] for block in blocks if block.get("block_id")]
    return {"status": "candidate_requires_visual_review",
            "transitions": [{"from": left, "to": right} for left, right in zip(identifiers, identifiers[1:])]}


def reconstruct_paragraphs(blocks):
    """Join adjacent lines into paragraphs while retaining every source line."""
    paragraphs = []
    current = []

    def flush():
        if not current:
            return
        first = current[0]
        pages = sorted({page for block in current for page in block.get("pages", [block.get("page")])
                        if page is not None})
        boxes = [block["bbox"] for block in current if block.get("bbox") is not None]
        source_ids = [source_id for block in current
                      for source_id in block.get("source_block_ids", [block["block_id"]])]
        source_regions = [region for block in current for region in block.get("source_regions", [])]
        paragraphs.append({
            "block_id": f"page-{first.get('page', 0)}:paragraph-{len(paragraphs) + 1}",
            "kind": first.get("kind", "text"),
            "text": "\n".join(block["text"] for block in current),
            "normalized_text": " ".join(block["text"] for block in current),
            "page": first.get("page"), "pages": pages,
            "bbox": bbox_union(boxes) if boxes else None,
            "source_regions": source_regions,
            "source_block_ids": source_ids,
            "size": max(block.get("size", 0) for block in current),
            "bold": any(block.get("bold", False) for block in current),
            "reading_order_status": first.get("reading_order_status", "unverified"),
        })

    for block in blocks:
        if not current:
            current = [block]
            continue
        previous = current[-1]
        same_region = (block.get("page") == previous.get("page")
                       and block.get("column") == previous.get("column")
                       and block.get("band") == previous.get("band")
                       and block.get("kind") == previous.get("kind") == "text")
        comparable = same_region and block.get("bbox") is not None and previous.get("bbox") is not None
        gap = block["bbox"][1] - previous["bbox"][3] if comparable else None
        size = max(block.get("size", 11), previous.get("size", 11), 1)
        new_indented_paragraph = (comparable and block["bbox"][0] - previous["bbox"][0] > size * 1.2
                                  and re.search(r"[.!?。！？]$", previous.get("text", "").strip()))
        if not comparable or gap > max(8, size * 1.8) or new_indented_paragraph:
            flush()
            current = [block]
        else:
            current.append(block)
    flush()
    return paragraphs


def build_section_tree(paragraphs):
    """Build a conservative hierarchy from explicit numbering and headings."""
    roots, stack = [], []
    for paragraph in paragraphs:
        if paragraph.get("kind") != "heading_candidate":
            if stack:
                stack[-1]["block_ids"].append(paragraph["block_id"])
            continue
        match = re.match(r"^\s*(\d+(?:\.\d+)*)[.)]?\s+\S", paragraph.get("text", ""))
        level = match.group(1).count(".") + 1 if match else 1
        normalized_title = re.sub(r"^\d+(?:\.\d+)*[.)]?\s*", "", paragraph.get("text", "")).strip().lower()
        section_type = ("references" if normalized_title in {"references", "bibliography"} else
                        "abstract" if normalized_title == "abstract" else "named_section")
        node = {"title": paragraph.get("text", ""), "level": level, "section_type": section_type,
                "block_id": paragraph["block_id"], "block_ids": [paragraph["block_id"]],
                "children": []}
        while stack and stack[-1]["level"] >= level:
            stack.pop()
        if stack:
            stack[-1]["children"].append(node)
        else:
            roots.append(node)
        stack.append(node)
    return roots


def classify_document_roles(paragraphs):
    in_references = False
    for paragraph in paragraphs:
        normalized = re.sub(r"^\d+(?:\.\d+)*[.)]?\s*", "", paragraph.get("text", "")).strip().lower()
        if paragraph.get("kind") == "heading_candidate":
            in_references = normalized in {"references", "bibliography"}
            continue
        if in_references and paragraph.get("kind") == "text":
            paragraph["kind"] = "reference_entry"
    return paragraphs


def structure_inventory(paragraphs):
    first_page = [paragraph for paragraph in paragraphs if paragraph.get("page") == 1]
    title = next((paragraph for paragraph in first_page if paragraph.get("kind") == "heading_candidate"), None)
    abstract = None
    for index, paragraph in enumerate(paragraphs):
        if paragraph.get("text", "").strip().lower() == "abstract":
            abstract = next((item for item in paragraphs[index + 1:] if item.get("kind") == "text"), None)
            break
    return {
        "front_matter": {
            "title_candidate": title,
            "abstract_candidate": abstract,
            "author_affiliation_candidates": [paragraph for paragraph in first_page
                                               if paragraph is not title and paragraph is not abstract][:3],
        },
        "references": [paragraph for paragraph in paragraphs if paragraph.get("kind") == "reference_entry"],
        "captions": [paragraph for paragraph in paragraphs if paragraph.get("kind") == "caption"],
        "footnotes": [paragraph for paragraph in paragraphs if paragraph.get("kind") == "footnote"],
    }


def serialize_table(table, page_number, table_number):
    matrix = table.extract()
    rows = list(getattr(table, "rows", []) or [])
    rectangles = [cell for row in rows for cell in getattr(row, "cells", []) if cell is not None]
    x_edges = sorted({round(float(value), 3) for cell in rectangles for value in (cell[0], cell[2])})
    y_edges = sorted({round(float(value), 3) for cell in rectangles for value in (cell[1], cell[3])})

    def edge_index(edges, value):
        return min(range(len(edges)), key=lambda index: abs(edges[index] - value)) if edges else 0

    records = []
    for row_index, row in enumerate(rows):
        cells = getattr(row, "cells", [])
        for column_index, cell in enumerate(cells):
            if cell is None:
                continue
            text = matrix[row_index][column_index] if row_index < len(matrix) and column_index < len(matrix[row_index]) else None
            record = {"cell_id": f"page-{page_number}:table-{table_number}:r{row_index + 1}c{column_index + 1}",
                      "row": row_index + 1, "column": column_index + 1,
                      "text": text, "bbox": list(cell) if cell is not None else None,
                      "rowspan": 1, "colspan": 1, "status": "geometry_candidate_requires_visual_review"}
            if cell is not None:
                column_span = edge_index(x_edges, cell[2]) - edge_index(x_edges, cell[0])
                row_span = edge_index(y_edges, cell[3]) - edge_index(y_edges, cell[1])
                record["colspan"] = max(1, column_span)
                record["rowspan"] = max(1, row_span)
            records.append(record)
    header = getattr(table, "header", None)
    return {"table_id": f"page-{page_number}:table-{table_number}", "page": page_number,
            "bbox": list(table.bbox), "cells": matrix, "cell_records": records,
            "row_count": getattr(table, "row_count", len(matrix)),
            "column_count": getattr(table, "col_count", max((len(row) for row in matrix), default=0)),
            "header": {"names": list(getattr(header, "names", []) or []),
                       "bbox": list(header.bbox) if header is not None and getattr(header, "bbox", None) is not None else None},
            "continuation": {"status": "unreviewed", "previous_table_id": None},
            "status": "candidate_requires_visual_review"}


def classify_table_candidate(table, lines):
    """Keep geometry candidates, but do not hide likely figure labels or fragments."""
    x0, y0, x1, y1 = table["bbox"]
    vertical = horizontal = 0
    for line in lines:
        box = line.get("bbox")
        if not box:
            continue
        centre_x, centre_y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        if x0 <= centre_x <= x1 and y0 <= centre_y <= y1:
            weight = len(line.get("text", "").strip())
            if line.get("vertical", False):
                vertical += weight
            else:
                horizontal += weight
    if vertical >= 20 and vertical > horizontal:
        table["candidate_kind"] = "figure_grid_vertical_text"
        table["preserve_text_blocks"] = True
    elif table["row_count"] < 2 or table["column_count"] < 2:
        table["candidate_kind"] = "low_structure_fragment"
        table["preserve_text_blocks"] = True
    else:
        table["candidate_kind"] = "table_geometry"
        table["preserve_text_blocks"] = False
    table["vertical_text_characters"] = vertical
    table["horizontal_text_characters"] = horizontal
    return table


def formula_candidate(line, page_number, formula_number):
    match = re.search(r"\((\d+(?:\.\d+)*)\)\s*$", line["text"])
    return {"formula_id": f"page-{page_number}:formula-{formula_number}",
            "page": page_number, "bbox": line["bbox"], "text": line["text"],
            "raw_spans": line.get("spans", []), "script_spans": line.get("script_spans", []),
            "formula_number": match.group(1) if match else None,
            "representation": "raw_pdf_spans", "latex": None,
            "status": "candidate_requires_visual_review"}


def link_table_continuations(pages):
    """Mark possible continued tables without silently merging their cells."""
    for previous_page, page in zip(pages, pages[1:]):
        if not previous_page["tables"] or not page["tables"]:
            continue
        previous = previous_page["tables"][-1]
        candidate = page["tables"][0]
        if (previous.get("candidate_kind", "table_geometry") != "table_geometry"
                or candidate.get("candidate_kind", "table_geometry") != "table_geometry"):
            continue
        previous_header = previous.get("header", {}).get("names", [])
        current_header = candidate.get("header", {}).get("names", [])
        repeated_header = bool(previous_header and previous_header == current_header)
        continued_label = any("continued" in block["text"].lower() for block in page["blocks"][:4])
        if candidate.get("column_count") == previous.get("column_count") and (repeated_header or continued_label):
            candidate["continuation"] = {"status": "candidate_requires_visual_review",
                                         "previous_table_id": previous["table_id"],
                                         "reason": "repeated_header" if repeated_header else "continued_label"}


def write_table_assets(output, report):
    table_dir = Path(output) / "tables"
    for page in report["pages"]:
        for table in page["tables"]:
            table_dir.mkdir(parents=True, exist_ok=True)
            chunks = ["<table>"]
            by_row = {}
            for cell in table.get("cell_records", []):
                by_row.setdefault(cell["row"], []).append(cell)
            for row_number in sorted(by_row):
                chunks.append("  <tr>")
                for cell in by_row[row_number]:
                    chunks.append(f'    <td id="{cell["cell_id"]}" rowspan="{cell["rowspan"]}" colspan="{cell["colspan"]}">'
                                  f'{html.escape(str(cell["text"] or ""))}</td>')
                chunks.append("  </tr>")
            chunks.append("</table>")
            target = table_dir / f'{table["table_id"]}.html'
            target.write_text("\n".join(chunks) + "\n", encoding="utf-8")
            table["html"] = str(target.relative_to(output))


def image_regions(page):
    try:
        return [list(item["bbox"]) for item in page.get_image_info() if item.get("bbox") is not None]
    except (AttributeError, RuntimeError, ValueError):
        return []


def page_requires_ocr(page):
    characters = page["text_layer_characters"]
    if characters == 0:
        return True
    image_ratio = page.get("image_area_ratio", 0)
    sparse_with_images = image_ratio >= 0.1 and characters < 20
    mostly_image = image_ratio >= 0.5 and characters < 200
    return sparse_with_images or mostly_image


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
        images = image_regions(page)
        image_area = sum(max(0, box[2] - box[0]) * max(0, box[3] - box[1]) for box in images)
        pages.append({"page": number, "width": page.rect.width, "height": page.rect.height,
                      "lines": lines, "header": [line for line in lines if line["bbox"][1] < page.rect.height * .08],
                      "footer": [line for line in lines if line["bbox"][3] > page.rect.height * .94],
                      "image_regions": images,
                      "image_area_ratio": min(1.0, image_area / max(page.rect.width * page.rect.height, 1)),
                      "raw_text": page.get_text()})
    repeated = repeated_edge_lines(pages)
    all_blocks = []
    for page in pages:
        lines = page.pop("lines")
        for line in lines:
            normalized = re.sub(r"\d+", "#", line["text"])
            position = "header" if line in page["header"] else "footer" if line in page["footer"] else None
            line["repeated_edge_candidate"] = bool(position and (position, normalized) in repeated)
        layout = classify_lines(lines, page["width"], page["height"])
        blocks = []
        for region in layout["regions"]:
            for line in region["lines"]:
                block = {"block_id": f"page-{page['page']}:block-{len(blocks) + 1}",
                         "page": page["page"], "bbox": line["bbox"], "text": line["text"],
                         "kind": line["kind"], "layout_region": region["kind"],
                         "column": line.get("column"), "band": line.get("band"),
                         "size": line.get("size", 0), "bold": line.get("bold", False),
                         "bold_all": line.get("bold_all", line.get("bold", False)),
                         "direction": line.get("direction", [1, 0]), "vertical": line.get("vertical", False),
                         "cross_column_candidate": line.get("cross_column_candidate", False),
                         "repeated_edge_candidate": line["repeated_edge_candidate"],
                         "source": "PDF span coordinates", "reading_order_status": "unverified"}
                blocks.append(block)
        table_candidates = []
        page_object = document[page["page"] - 1]
        try:
            finder = page_object.find_tables()
            for index, table in enumerate(finder.tables, 1):
                table_candidates.append(classify_table_candidate(serialize_table(table, page["page"], index), lines))
        except (AttributeError, ImportError, OSError, RuntimeError, ValueError) as exc:
            warnings.append(f"Page {page['page']}: table candidate extraction unavailable: {type(exc).__name__}")
        for table in table_candidates:
            if table.get("preserve_text_blocks"):
                continue
            x0, y0, x1, y1 = table["bbox"]
            for block in blocks:
                if block.get("bbox") is None:
                    continue
                bx0, by0, bx1, by1 = block["bbox"]
                centre_x, centre_y = (bx0 + bx1) / 2, (by0 + by1) / 2
                if x0 <= centre_x <= x1 and y0 <= centre_y <= y1:
                    block["kind"] = "table_text"
                    block["table_id"] = table["table_id"]
        formula_candidates = [formula_candidate(line, page["page"], index)
                              for index, line in enumerate((line for line in lines
                                                            if FORMULA.search(line["text"]) or line.get("script_spans")), 1)]
        page.update(layout=layout["layout"], column_gutters=layout.get("column_gutters", []),
                    blocks=blocks, tables=table_candidates, reading_order=reading_order_inventory(blocks),
                    formula_candidates=formula_candidates, text_layer_characters=len(page["raw_text"].strip()))
        if page_requires_ocr(page):
            warnings.append(f"Page {page['page']}: sparse text or dominant image content; OCR required before claiming extraction")
        all_blocks.extend(blocks)
        target = previews / f"page-{page['page']:03d}.png"
        rendered = False
        if target.exists():
            target.unlink()
        try:
            page_object.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False).save(target)
            rendered = genuine_preview(target)
        except (RuntimeError, ValueError) as exc:
            warnings.append(f"Page {page['page']}: PyMuPDF rendering failed: {type(exc).__name__}")
        if not rendered:
            renderer = shutil.which("pdftoppm")
            if renderer:
                prefix = previews / f"page-{page['page']:03d}"
                result = subprocess.run([renderer, "-png", "-r", "108", "-f", str(page["page"]),
                                         "-l", str(page["page"]), "-singlefile", str(pdf_path), str(prefix)],
                                        capture_output=True, timeout=60, check=False)
                rendered = result.returncode == 0 and genuine_preview(target)
                if result.returncode != 0:
                    warnings.append(f"Page {page['page']}: pdftoppm failed with exit code {result.returncode}")
        page["preview"] = str(target.relative_to(output)) if rendered else None
        for prefix, items, id_key in (("table", table_candidates, "table_id"),
                                      ("formula", formula_candidates, "formula_id")):
            for item in items:
                crop = previews / f"{prefix}-{item[id_key].replace(':', '-')}.png"
                try:
                    box = fitz.Rect(item["bbox"])
                    box = fitz.Rect(max(0, box.x0 - 6), max(0, box.y0 - 6),
                                    min(page_object.rect.width, box.x1 + 6),
                                    min(page_object.rect.height, box.y1 + 6))
                    page_object.get_pixmap(matrix=fitz.Matrix(3, 3), clip=box, alpha=False).save(crop)
                    item["preview"] = str(crop.relative_to(output)) if genuine_preview(crop) else None
                except (RuntimeError, ValueError):
                    item["preview"] = None
        if not rendered:
            warnings.append(f"Page {page['page']}: no real page preview produced")
    link_table_continuations(pages)
    all_paragraphs = []
    for page in pages:
        page["paragraphs"] = reconstruct_paragraphs(page["blocks"])
        all_paragraphs.extend(page["paragraphs"])
    classify_document_roles(all_paragraphs)
    result = {"status": "candidate_extraction_requires_visual_review",
              "pdf": str(pdf_path), "sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
              "page_count": len(pages), "pages": pages, "warnings": warnings,
              "paragraphs": all_paragraphs, "sections": build_section_tree(all_paragraphs),
              "structure": structure_inventory(all_paragraphs),
              "coverage": {"candidate_blocks": len(all_blocks), "included_blocks": len(all_blocks),
                           "excluded_blocks": 0, "unresolved_blocks": 0},
              "ocr": {"performed": False, "required_pages": [page["page"] for page in pages if page_requires_ocr(page)]},
              "visual_review": {"performed": False, "performed_by_script": False, "pages": [],
                                "agent_must_inspect": [page["preview"] for page in pages if page["preview"]]},
              "table_semantics": "candidates only; do not infer merged cells", "formula_semantics": "candidates only"}
    write_json(work / "pdf_layout.json", result)
    return result


def included_source_block_count(blocks):
    return sum(len(block.get("source_block_ids", [])) or 1 for block in blocks)


def rebuild_document_structure(report):
    all_paragraphs = []
    for page in report["pages"]:
        page["paragraphs"] = reconstruct_paragraphs(page["blocks"])
        all_paragraphs.extend(page["paragraphs"])
    classify_document_roles(all_paragraphs)
    report["paragraphs"] = all_paragraphs
    report["sections"] = build_section_tree(all_paragraphs)
    report["structure"] = structure_inventory(all_paragraphs)
    report["coverage"] = {"candidate_blocks": sum(len(page["blocks"]) + len(page.get("excluded_blocks", []))
                                                  for page in report["pages"]),
                          "included_blocks": sum(included_source_block_count(page["blocks"]) for page in report["pages"]),
                          "physical_blocks": sum(len(page["blocks"]) for page in report["pages"]),
                          "excluded_blocks": sum(len(page.get("excluded_blocks", [])) for page in report["pages"]),
                          "unresolved_blocks": len(report.get("uncertainties", []))}


def deduplicate_ocr_blocks(preserved, ocr_blocks):
    kept, duplicates = [], []
    def key(block):
        return re.sub(r"\s+", " ", block.get("text", "")).strip().casefold()
    def overlap(left, right):
        if left is None or right is None:
            return 0
        width = max(0, min(left[2], right[2]) - max(left[0], right[0]))
        height = max(0, min(left[3], right[3]) - max(left[1], right[1]))
        intersection = width * height
        smaller = min(max(1, (left[2] - left[0]) * (left[3] - left[1])),
                      max(1, (right[2] - right[0]) * (right[3] - right[1])))
        return intersection / smaller
    for ocr in ocr_blocks:
        match = None
        for source in preserved:
            if not key(ocr) or key(ocr) != key(source):
                continue
            if overlap(ocr.get("bbox"), source.get("bbox")) >= 0.2:
                match = source
                break
        if match is not None:
            duplicates.append({"ocr_block_id": ocr["block_id"], "source_block_id": match["block_id"],
                               "text": ocr["text"], "reason": "same_normalized_text_and_overlapping_region"})
        else:
            kept.append(ocr)
    return kept, duplicates


def perform_ocr(report, output, work, tool=None, language="eng", timeout=60):
    """Run a Tesseract-compatible backend only on pages that require OCR."""
    required = list(report.get("ocr", {}).get("required_pages", []))
    if not required:
        report["ocr"] = {"performed": False, "required_pages": [], "status": "not_required", "results": []}
        return report
    executable = Path(tool).resolve() if tool else shutil.which("tesseract")
    if not executable or not Path(executable).is_file():
        report["ocr"] = {"performed": False, "required_pages": required, "status": "backend_unavailable",
                         "engine": str(tool or "tesseract"), "results": []}
        report["warnings"].append("OCR backend unavailable; affected pages remain explicit unresolved candidates")
        return report
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    document = fitz.open(report["pdf"])
    results = []
    for number in required:
        page_report = report["pages"][number - 1]
        page = document[number - 1]
        preview = Path(output) / "previews" / f"page-{number:03d}-ocr.png"
        try:
            pixmap = page.get_pixmap(matrix=fitz.Matrix(300 / 72, 300 / 72), alpha=False)
            pixmap.save(preview)
            completed = subprocess.run([str(executable), str(preview), "stdout", "-l", language,
                                        "--psm", "3", "tsv"], capture_output=True, text=True,
                                       encoding="utf-8", errors="replace", timeout=timeout, check=False)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            results.append({"page": number, "status": "failed", "error": type(exc).__name__})
            report["warnings"].append(f"Page {number}: OCR execution failed: {type(exc).__name__}")
            continue
        if completed.returncode != 0:
            results.append({"page": number, "status": "failed", "error": completed.stderr[:500]})
            report["warnings"].append(f"Page {number}: OCR backend exited {completed.returncode}")
            continue
        groups = {}
        reader = csv.DictReader(io.StringIO(completed.stdout), delimiter="\t", quoting=csv.QUOTE_NONE)
        for row in reader:
            if row.get("level") != "5" or not (row.get("text") or "").strip():
                continue
            key = (row.get("block_num"), row.get("par_num"), row.get("line_num"))
            groups.setdefault(key, []).append(row)
        ocr_lines = []
        confidences = []
        scale_x, scale_y = pixmap.width / page.rect.width, pixmap.height / page.rect.height
        for words in groups.values():
            words.sort(key=lambda row: int(row.get("word_num") or 0))
            text = " ".join(row["text"].strip() for row in words if row["text"].strip())
            if not text:
                continue
            left = min(int(row["left"]) for row in words) / scale_x
            top = min(int(row["top"]) for row in words) / scale_y
            right = max(int(row["left"]) + int(row["width"]) for row in words) / scale_x
            bottom = max(int(row["top"]) + int(row["height"]) for row in words) / scale_y
            values = [float(row["conf"]) for row in words if float(row.get("conf", -1)) >= 0]
            confidence = sum(values) / len(values) if values else None
            if confidence is not None:
                confidences.append(confidence)
            ocr_lines.append({"text": text, "bbox": [left, top, right, bottom], "size": 11,
                              "bold": False, "spans": [], "superscript_spans": [], "subscript_spans": [],
                              "script_spans": [], "ocr_confidence": confidence})
        page_result = {"page": number, "engine": Path(executable).name, "language": language,
                       "resolution": 300, "preview": str(preview.relative_to(output)),
                       "confidence": sum(confidences) / len(confidences) if confidences else None,
                       "line_count": len(ocr_lines), "status": "completed_requires_visual_review" if ocr_lines else "empty"}
        results.append(page_result)
        if not ocr_lines:
            report["warnings"].append(f"Page {number}: OCR completed but returned no usable text")
            continue
        original_blocks = page_report.get("blocks", [])
        preserved = []
        for block in original_blocks:
            if block.get("bbox") is None:
                preserved.append(block)
                continue
            bx0, by0, bx1, by1 = block["bbox"]
            centre = ((bx0 + bx1) / 2, (by0 + by1) / 2)
            inside_image = any(box[0] <= centre[0] <= box[2] and box[1] <= centre[1] <= box[3]
                               for box in page_report.get("image_regions", []))
            if not inside_image:
                preserved.append(block)
        page_report["text_layer_blocks"] = copy.deepcopy(original_blocks)
        layout = classify_lines(ocr_lines, page.rect.width, page.rect.height)
        blocks = []
        for region in layout["regions"]:
            for line in region["lines"]:
                blocks.append({"block_id": f"page-{number}:ocr-block-{len(blocks) + 1}",
                               "page": number, "bbox": line["bbox"], "text": line["text"],
                               "kind": line["kind"], "layout_region": region["kind"],
                               "column": line.get("column"), "band": line.get("band"),
                               "ocr_confidence": line.get("ocr_confidence"),
                               "source": f"OCR {Path(executable).name} at 300 DPI",
                               "reading_order_status": "ocr_candidate_requires_visual_review"})
        blocks, duplicates = deduplicate_ocr_blocks(preserved, blocks)
        page_report["ocr_duplicates"] = duplicates
        page_report["blocks"] = preserved + blocks
        page_report["reading_order"] = reading_order_inventory(page_report["blocks"])
        page_report["layout"] = f"ocr_{layout['layout']}"
        page_report["column_gutters"] = layout.get("column_gutters", [])
        page_report["raw_text"] = "\n".join(line["text"] for line in ocr_lines)
        page_report["ocr_text_characters"] = len(page_report["raw_text"])
        existing_formulas = page_report.get("formula_candidates", [])
        start = len(existing_formulas) + 1
        page_report["formula_candidates"] = existing_formulas + [
            formula_candidate(line, number, index) for index, line in enumerate(
                (line for line in ocr_lines if FORMULA.search(line["text"]) or line.get("script_spans")), start)]
    report["ocr"] = {"performed": any(result.get("status") == "completed_requires_visual_review" for result in results),
                     "required_pages": required, "results": results,
                     "status": "completed_requires_visual_review" if any(result.get("line_count") for result in results) else "incomplete"}
    rebuild_document_structure(report)
    return report


def apply_review(report, review, output):
    """Apply an Agent's complete layout review and derive every final view."""
    if review.get("source_sha256") != report["sha256"]:
        raise ValueError("Review source_sha256 does not match the extracted PDF")
    if report.get("case_id") is not None and review.get("case_id") != report.get("case_id"):
        raise ValueError("Review case_id does not match the prepared case")
    reviewed = copy.deepcopy(report)
    visual = review.get("visual_review") or {}
    reviewed_pages = visual.get("pages") or []
    if not isinstance(reviewed_pages, list) or any(not isinstance(page, int) for page in reviewed_pages):
        raise ValueError("visual_review.pages must be a list of integer PDF pages")
    if len(set(reviewed_pages)) != len(reviewed_pages) or any(page < 1 or page > report["page_count"] for page in reviewed_pages):
        raise ValueError("visual_review.pages contains duplicate or out-of-range pages")
    if visual.get("performed") and set(reviewed_pages) != set(range(1, report["page_count"] + 1)):
        reviewed["warnings"].append("Visual review is marked performed but does not cover every page; status remains partial")
    for number in reviewed_pages:
        preview = output / reviewed["pages"][number - 1]["preview"] if reviewed["pages"][number - 1].get("preview") else None
        if preview is None or not genuine_preview(preview):
            raise ValueError(f"Page {number} review requires a genuine rendered PNG")
    raw_page_reviews = review.get("pages", [])
    if not isinstance(raw_page_reviews, list) or any(not isinstance(item, dict) for item in raw_page_reviews):
        raise ValueError("review.pages must be a list of objects")
    page_reviews = {item.get("page"): item for item in raw_page_reviews}
    ocr_review = review.get("ocr_review") or {}
    manually_resolved_ocr = set(ocr_review.get("resolved_pages", []))
    blank_ocr_pages = set(ocr_review.get("blank_pages", []))
    transcription_items = ocr_review.get("transcriptions", [])
    if not isinstance(transcription_items, list) or any(not isinstance(item, dict) for item in transcription_items):
        raise ValueError("ocr_review.transcriptions must be a list of objects")
    transcriptions = {item.get("page"): item for item in transcription_items}
    if (manually_resolved_ocr or blank_ocr_pages or transcriptions) and not ocr_review.get("reason"):
        raise ValueError("Manual OCR resolution requires a reason")
    completed_ocr_pages = {item.get("page") for item in report.get("ocr", {}).get("results", [])
                           if item.get("status") == "completed_requires_visual_review"}
    excluded_total = 0
    added_candidate_blocks = 0
    for page in reviewed["pages"]:
        number = page["page"]
        original = {block["block_id"]: block for block in page["blocks"]}
        page_review = page_reviews.get(number, {})
        exclusions = page_review.get("exclude", [])
        excluded_ids = {item.get("block_id") for item in exclusions}
        if len(excluded_ids) != len(exclusions) or not excluded_ids <= set(original):
            raise ValueError(f"Page {number} exclusions are duplicated or unknown")
        order = page_review.get("block_order")
        if order is None:
            order = [block["block_id"] for block in page["blocks"] if block["block_id"] not in excluded_ids]
        if len(order) != len(set(order)) or set(order) & excluded_ids or set(order) | excluded_ids != set(original):
            raise ValueError(f"Page {number} ordering plus exclusions must cover every candidate exactly once")
        overrides = {item.get("block_id"): item for item in page_review.get("text_overrides", [])}
        if not set(overrides) <= set(original):
            raise ValueError(f"Page {number} text override references an unknown block")
        blocks = []
        for block_id in order:
            block = original[block_id]
            if block_id in overrides:
                correction = overrides[block_id]
                if not correction.get("reason") or not isinstance(correction.get("text"), str) or not correction["text"].strip():
                    raise ValueError(f"Page {number} text corrections require text and a reason")
                block["original_text"] = block["text"]
                block["text"] = correction["text"]
                block["correction_reason"] = correction["reason"]
            block["reading_order_status"] = "agent_reviewed" if number in reviewed_pages else "unverified"
            blocks.append(block)
        if number in manually_resolved_ocr and number not in completed_ocr_pages:
            if number in blank_ocr_pages:
                page["visual_blank_confirmation"] = {"reason": ocr_review["reason"]}
                blocks = []
            else:
                transcription = transcriptions.get(number)
                if transcription is None or not str(transcription.get("text") or "").strip():
                    raise ValueError(f"Page {number} manual OCR resolution requires actual transcription text")
                source_ids = [source_id for block in blocks
                              for source_id in block.get("source_block_ids", [block["block_id"]])]
                if not source_ids:
                    added_candidate_blocks += 1
                page["pre_manual_ocr_blocks"] = copy.deepcopy(blocks)
                blocks = [{"block_id": f"page-{number}:visual-transcription-1", "page": number,
                           "bbox": None, "text": str(transcription["text"]).strip(), "kind": "text",
                           "layout_region": "visual_transcription", "column": 0, "band": 0,
                           "size": 0, "bold": False, "source_block_ids": source_ids,
                           "source": "Agent visual transcription", "transcription_reason": ocr_review["reason"],
                           "reading_order_status": "agent_reviewed"}]
        page["excluded_blocks"] = [{**copy.deepcopy(original[item["block_id"]]), "reason": item.get("reason")}
                                   for item in exclusions]
        if any(not item.get("reason") for item in exclusions):
            raise ValueError(f"Page {number} every exclusion requires a reason")
        excluded_total += len(exclusions)
        page["blocks"] = blocks
    used_block_ids = {block["block_id"] for page in reviewed["pages"] for block in page["blocks"]}
    for merge in review.get("merge_blocks", []):
        ids = merge.get("block_ids") or []
        if len(ids) < 2 or not merge.get("reason"):
            raise ValueError("Every merge needs at least two block_ids and a reason")
        flattened = [(page, index, block) for page in reviewed["pages"]
                     for index, block in enumerate(page["blocks"])]
        positions = {block["block_id"]: (page, index, block) for page, index, block in flattened}
        if any(block_id not in positions for block_id in ids):
            raise ValueError("Merge references an unknown or excluded block")
        sequence = [next(i for i, item in enumerate(flattened) if item[2]["block_id"] == block_id) for block_id in ids]
        if sequence != list(range(sequence[0], sequence[0] + len(sequence))):
            raise ValueError("Only adjacent blocks in the reviewed reading order may be merged")
        selected = [positions[block_id][2] for block_id in ids]
        first_page, first_index, _ = positions[ids[0]]
        merged = copy.deepcopy(selected[0])
        merged["original_text"] = [block["text"] for block in selected]
        separator = merge.get("separator") if isinstance(merge.get("separator"), str) else " "
        merged["text"] = separator.join(block["text"] for block in selected)
        merged["source_block_ids"] = [source_id for block in selected
                                      for source_id in block.get("source_block_ids", [block["block_id"]])]
        merged["source_blocks"] = copy.deepcopy(selected)
        merged["source_regions"] = [{"block_id": block["block_id"], "page": block["page"],
                                     "bbox": block.get("bbox")} for block in selected]
        merged["merge_reason"] = merge["reason"]
        merged["pages"] = sorted({block["page"] for block in selected})
        merged["merged_across_pages"] = len(merged["pages"]) > 1
        same_page_boxes = [block["bbox"] for block in selected
                           if block["page"] == selected[0]["page"] and block.get("bbox") is not None]
        merged["bbox"] = bbox_union(same_page_boxes) if same_page_boxes else None
        merged_id = merge.get("id") or f"reviewed-merge-{ids[0]}"
        if merged_id in used_block_ids - set(ids):
            raise ValueError(f"Merge id collides with an existing block: {merged_id}")
        merged["block_id"] = merged_id
        for block_id in reversed(ids):
            page, index, _ = positions[block_id]
            page["blocks"].pop(index)
        first_page["blocks"].insert(first_index, merged)
        used_block_ids.difference_update(ids)
        used_block_ids.add(merged_id)
    all_paragraphs = []
    for page in reviewed["pages"]:
        page["reading_order"] = reading_order_inventory(page["blocks"])
        page["reading_order"]["status"] = "agent_reviewed" if page["page"] in reviewed_pages else "unverified"
        page["paragraphs"] = reconstruct_paragraphs(page["blocks"])
        all_paragraphs.extend(page["paragraphs"])
    classify_document_roles(all_paragraphs)
    reviewed["paragraphs"] = all_paragraphs
    reviewed["sections"] = build_section_tree(all_paragraphs)
    reviewed["structure"] = structure_inventory(all_paragraphs)
    reviewed["uncertainties"] = review.get("uncertainties", [])
    reviewed["visual_review"] = {"performed": bool(visual.get("performed")), "performed_by_script": False,
                                 "pages": sorted(reviewed_pages),
                                 "agent_must_inspect": [page["preview"] for page in reviewed["pages"] if page.get("preview")]}
    required_ocr = set(report.get("ocr", {}).get("required_pages", []))
    completed_ocr = completed_ocr_pages
    manual_pages = manually_resolved_ocr | blank_ocr_pages | set(transcriptions)
    if not manual_pages <= required_ocr & set(reviewed_pages):
        raise ValueError("Manual OCR resolutions must be required pages that were also visually reviewed")
    if not blank_ocr_pages <= manually_resolved_ocr:
        raise ValueError("blank_ocr_pages must also be listed in resolved_pages")
    unresolved_ocr = required_ocr - completed_ocr - manual_pages
    table_reviews = {item.get("table_id"): item for item in review.get("tables", []) if isinstance(item, dict)}
    formula_reviews = {item.get("formula_id"): item for item in review.get("formulas", []) if isinstance(item, dict)}
    unreviewed_tables = unreviewed_formulas = 0
    for page in reviewed["pages"]:
        for table in page["tables"]:
            decision = table_reviews.get(table["table_id"])
            if not decision or decision.get("status") != "agent_reviewed":
                unreviewed_tables += 1
                continue
            for correction in decision.get("cell_overrides", []):
                target = next((cell for cell in table.get("cell_records", [])
                               if cell["cell_id"] == correction.get("cell_id")), None)
                if target is None or not correction.get("reason"):
                    raise ValueError("Table cell overrides require a valid cell_id and reason")
                target["original_text"] = target["text"]
                target["text"] = str(correction.get("text") or "")
                target["correction_reason"] = correction["reason"]
                row, column = target["row"] - 1, target["column"] - 1
                if row < len(table["cells"]) and column < len(table["cells"][row]):
                    table["cells"][row][column] = target["text"]
            table["status"] = "agent_reviewed"
            table["review_notes"] = decision.get("notes")
        for formula in page["formula_candidates"]:
            decision = formula_reviews.get(formula["formula_id"])
            if not decision or decision.get("status") != "agent_reviewed":
                unreviewed_formulas += 1
                continue
            if "text" in decision:
                if not decision.get("reason"):
                    raise ValueError("Formula text corrections require a reason")
                formula["original_text"] = formula["text"]
                formula["text"] = str(decision["text"])
                formula["correction_reason"] = decision["reason"]
            formula["latex"] = decision.get("latex")
            formula["status"] = "agent_reviewed"
    complete = (visual.get("performed") and set(reviewed_pages) == set(range(1, report["page_count"] + 1))
                and not reviewed["uncertainties"] and not unresolved_ocr
                and not unreviewed_tables and not unreviewed_formulas)
    reviewed["ocr"]["unresolved_pages"] = sorted(unresolved_ocr)
    reviewed["status"] = "agent_reviewed" if complete else "partial"
    reviewed["coverage"] = {"candidate_blocks": report["coverage"]["candidate_blocks"] + added_candidate_blocks,
                            "included_blocks": sum(included_source_block_count(page["blocks"]) for page in reviewed["pages"]),
                            "physical_blocks": sum(len(page["blocks"]) for page in reviewed["pages"]),
                            "excluded_blocks": excluded_total,
                            "unresolved_blocks": len(reviewed["uncertainties"]),
                            "unreviewed_tables": unreviewed_tables,
                            "unreviewed_formulas": unreviewed_formulas}
    return reviewed


def write_markdown(path, report):
    reviewed = report.get("status") == "agent_reviewed"
    lines = ["# PDF reconstruction" if reviewed else "# Candidate PDF reconstruction", "",
             f"Status: `{report['status']}`. All text remains bound to the source block IDs below.", ""]
    for page in report["pages"]:
        lines.extend([f"## PDF page {page['page']}", "",
                      f"Layout: `{page['layout']}`; preview: `{page['preview']}`", ""])
        for paragraph in page.get("paragraphs", []):
            if paragraph["kind"] == "table_text":
                continue
            source_ids = ",".join(paragraph["source_block_ids"])
            lines.append(f"<!-- {paragraph['block_id']} sources={source_ids} pages={paragraph['pages']} bbox={paragraph['bbox']} -->")
            if paragraph["kind"] == "heading_candidate":
                lines.extend([f"### {paragraph['text']}", ""])
            else:
                lines.extend([paragraph["text"], ""])
        for excluded in page.get("excluded_blocks", []):
            lines.append(f"<!-- excluded {excluded['block_id']} page={page['page']} reason={excluded['reason']} -->")
        for table in page["tables"]:
            lines.extend([f"### {table['table_id']} ({table.get('status', 'unverified candidate')})", "",
                          f"Source bbox: `{table['bbox']}`; structured HTML: `{table.get('html')}`", ""])
            for row_index, row in enumerate(table["cells"]):
                lines.append("| " + " | ".join(str(cell or "").replace("|", "\\|").replace("\n", "<br>") for cell in row) + " |")
                if row_index == 0:
                    lines.append("| " + " | ".join("---" for _ in row) + " |")
            lines.append("")
    Path(path).write_text("\n".join(lines), encoding="utf-8", newline="\n")


def write_failure_markdown(path, manifest_path, error):
    lines = ["# PDF extraction failed", "", f"Status: `failed`", "", f"Error: `{error}`", ""]
    if manifest_path and Path(manifest_path).is_file():
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8-sig"))
        for material in manifest.get("materials", []):
            blocks = material.get("candidate_original_blocks") or material.get("blocks", [])
            for block in blocks:
                if block.get("text"):
                    lines.extend([block["text"], ""])
    Path(path).write_text("\n".join(lines), encoding="utf-8", newline="\n")


def enrich_manifest(manifest_path, report):
    if not manifest_path:
        return
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    updated = copy.deepcopy(manifest)
    pdf_path = Path(report["pdf"]).resolve()
    actual_sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    if report.get("sha256") != actual_sha:
        raise ValueError("Extraction SHA-256 does not match current PDF bytes")
    case_path = Path(manifest.get("task_path") or "").parent
    if not case_path.is_absolute():
        for base in (Path.cwd(), manifest_path.resolve().parent, manifest_path.resolve().parent.parent):
            if (base / case_path).is_dir():
                case_path = base / case_path
                break
    matches = []
    for material in updated.get("materials", []):
        if material.get("type") != "pdf":
            continue
        candidate = (case_path / material.get("path", "")).resolve()
        if candidate == pdf_path:
            matches.append(material)
    if len(matches) != 1:
        raise ValueError("PDF must match exactly one manifest material by resolved path; basename matching is unsafe")
    material = matches[0]
    if material.get("sha256") and material["sha256"] != actual_sha:
        raise ValueError("PDF bytes do not match the manifest material SHA-256")
    version_names = ("source_version", "document_version", "version", "pdf_version")
    expected_version = next((material[name] for name in version_names if material.get(name) is not None), None)
    report_version = next((report[name] for name in version_names if report.get(name) is not None), None)
    if expected_version is not None and report_version is not None and expected_version != report_version:
        raise ValueError(f"PDF source version mismatch: manifest={expected_version!r}, extraction={report_version!r}")
    if expected_version is not None and report_version is None:
        updated.setdefault("warnings", []).append(
            f"Source version {expected_version!r} is bound by SHA-256 but was not independently present in the extraction report")
    material["source_version_check"] = ("matched" if expected_version is not None and report_version is not None
                                         else "not_declared_in_extraction" if expected_version is not None
                                         else "not_declared_in_manifest")
    material["candidate_original_blocks"] = material.get("candidate_original_blocks", material.get("blocks", []))
    material["blocks"] = [{"block_id": f"{material['path']}:{block['block_id']}",
                           "source_id": None, "paragraph_id": None,
                           "kind": block["kind"], "text": block["text"],
                           "page": block["page"], "bbox": block["bbox"],
                           "column": block.get("column"), "band": block.get("band"),
                           "cross_column_candidate": block.get("cross_column_candidate", False),
                           "pages": block.get("pages", [block.get("page")]),
                           "source_block_ids": block.get("source_block_ids", []),
                           "source_blocks": block.get("source_blocks", []),
                           "source_regions": block.get("source_regions", []),
                           "table_id": block.get("table_id"),
                           "reading_order_status": block.get("reading_order_status", "unverified")}
                          for page in report["pages"] for block in page["blocks"]]
    material["tables"] = [copy.deepcopy(table) for page in report["pages"] for table in page["tables"]]
    material["formulas"] = [copy.deepcopy(formula) for page in report["pages"] for formula in page["formula_candidates"]]
    material["layout_report"] = "reviewed_layout.json" if report.get("reviewed") else "pdf_layout.json"
    material["sha256_verified_against_extraction"] = True
    updated["pdf_review"] = {"source_sha256": actual_sha, "status": report["status"],
                             "coverage": report.get("coverage", {})}
    updated.setdefault("warnings", []).extend(report.get("warnings", []))
    manifest_path.write_text(json.dumps(updated, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work-dir", default="/app/work")
    parser.add_argument("--manifest", help="Prepared manifest to enrich with reviewed blocks, preserving original candidates")
    parser.add_argument("--review", help="Agent-authored layout_review.json bound to this PDF and case")
    parser.add_argument("--ocr", action="store_true", help="Run the declared Tesseract-compatible OCR backend only on sparse pages")
    parser.add_argument("--ocr-tool", help="Actual environment-provided Tesseract-compatible executable")
    parser.add_argument("--ocr-language", default="eng")
    args = parser.parse_args(argv)
    output, work = Path(args.output), Path(args.work_dir)
    output.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    try:
        report = inspect(Path(args.pdf), output, work)
        if args.ocr:
            report = perform_ocr(report, output, work, args.ocr_tool, args.ocr_language)
            write_json(work / "pdf_layout.json", report)
        if args.manifest:
            prepared = json.loads(Path(args.manifest).read_text(encoding="utf-8-sig"))
            report["case_id"] = prepared.get("case_id")
        if args.review:
            review_input = json.loads(Path(args.review).read_text(encoding="utf-8-sig"))
            report = apply_review(report, review_input, output)
            report["reviewed"] = True
        if args.manifest:
            enrich_manifest(Path(args.manifest), report)
        document_path = output / "document.md"
        write_table_assets(output, report)
        write_markdown(document_path, report)
        if args.review:
            write_json(work / "reviewed_layout.json", report)
        review = {key: report.get(key) for key in ("case_id", "status", "pdf", "sha256", "page_count", "warnings", "coverage", "ocr", "visual_review", "table_semantics", "formula_semantics")}
        review["source_sha256"] = report["sha256"]
        review["document_sha256"] = hashlib.sha256(document_path.read_bytes()).hexdigest()
        review["reviewed_layout_sha256"] = (hashlib.sha256((work / "reviewed_layout.json").read_bytes()).hexdigest()
                                             if args.review else None)
        review["sections"] = report.get("sections", [])
        review["structure"] = report.get("structure", {})
        review["pages"] = [{key: page[key] for key in ("page", "layout", "preview", "text_layer_characters")} |
                           {"block_count": len(page["blocks"]), "paragraph_count": len(page.get("paragraphs", [])),
                            "excluded_block_count": len(page.get("excluded_blocks", [])),
                            "table_candidate_count": len(page["tables"]),
                            "formula_candidate_count": len(page["formula_candidates"])} for page in report["pages"]]
        write_json(output / "parsing_review.json", review)
        print(json.dumps({"status": report["status"], "pages": report["page_count"], "warnings": len(report["warnings"])}, ensure_ascii=False))
        return 0
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError, KeyError,
            subprocess.SubprocessError, json.JSONDecodeError, csv.Error) as exc:
        source_text_preserved = False
        if args.manifest and Path(args.manifest).is_file():
            try:
                prepared = json.loads(Path(args.manifest).read_text(encoding="utf-8-sig"))
                source_text_preserved = any(block.get("text") for material in prepared.get("materials", [])
                                            for block in material.get("candidate_original_blocks", material.get("blocks", [])))
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
                source_text_preserved = False
        failure = {"status": "failed", "error": f"{type(exc).__name__}: {exc}",
                   "previews": [], "visual_review": {"performed": False},
                   "source_text_preserved": source_text_preserved,
                   "ocr": {"performed": False, "success_claimed": False}}
        write_json(output / "parsing_review.json", failure)
        write_failure_markdown(output / "document.md", args.manifest, failure["error"])
        print(json.dumps(failure, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
