#!/usr/bin/env python3
"""Create inspectable PDF reading-order candidates using Poppler only.

Coordinates come from pdftotext -bbox-layout and previews from pdftoppm. No OCR,
visual review, cross-page merge or table semantics are claimed by this script.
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
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "common"))
from materials import dump_json, load_json

CAPTION = re.compile(r"^\s*(?:fig(?:ure)?|table|scheme|chart)\s*[.:]?\s*[A-Za-z]?\d+", re.I)
HEADING = re.compile(r"^\s*(?:\d+(?:\.\d+)*\s+\S+|abstract\b|introduction\b|conclusions?\b|references\b)", re.I)
FORMULA = re.compile(r"(?:\(\d+(?:\.\d+)*\)\s*$|^[=+−-]|[=∑∫√±×÷≈≤≥])")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def write_json(path, value):
    dump_json(Path(path), value)


def bbox_union(boxes):
    return [min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes)]


def number(element, name):
    return float(element.attrib[name])


def descendants(element, name):
    """Match XHTML names independently of its default namespace."""
    return (item for item in element.iter() if item.tag.rsplit("}", 1)[-1] == name)


def is_heading_text(text):
    value = text.strip()
    if HEADING.match(value) or re.fullmatch(r"\d+(?:\.\d+)*", value):
        return True
    return (len(value) <= 90 and not value.endswith((".", "!", "?"))
            and all(word[0].isupper() or word.lower() in {"a", "an", "and", "for", "of", "the"}
                    for word in value.split()))


def bbox_lines(page):
    lines = []
    for line_index, element in enumerate(descendants(page, "line"), 1):
        words = []
        for word in descendants(element, "word"):
            text = "".join(word.itertext()).strip()
            if text:
                words.append({"text": text, "bbox": [number(word, key) for key in ("xMin", "yMin", "xMax", "yMax")]})
        if not words:
            continue
        box = bbox_union([word["bbox"] for word in words])
        lines.append({
            "line_id": f"line-{line_index}", "text": " ".join(word["text"] for word in words),
            "bbox": box, "words": words, "height": box[3] - box[1],
            "kind": "caption" if CAPTION.match(" ".join(word["text"] for word in words)) else
                    "heading_candidate" if is_heading_text(" ".join(word["text"] for word in words)) else "text",
            "formula_candidate": bool(FORMULA.search(" ".join(word["text"] for word in words))),
        })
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
    """Infer columns conservatively; wide scientific prose defaults to single."""
    if not lines:
        return {"layout": "empty", "regions": []}
    for line in lines:
        line_width = line["bbox"][2] - line["bbox"][0]
        line_height = line["bbox"][3] - line["bbox"][1]
        line["vertical_candidate"] = line_height > max(50, line_width * 2)
        line["full_width"] = not line["vertical_candidate"] and line_width > width * 0.68
        line["cross_column_candidate"] = False
    body_lines = [line for line in lines if not line["vertical_candidate"]
                  and line["kind"] == "text" and len(line["text"]) >= 40]
    wide_body = [line for line in body_lines
                 if len(line["text"]) >= 60 and line["bbox"][2] - line["bbox"][0] > width * 0.48]
    # A title/author grid can contain many left/right midpoints. Repeated wide
    # prose lines are stronger evidence of a single-column scientific page.
    force_single = len(wide_body) >= 3 and len(wide_body) >= len(body_lines) * 0.20
    eligible = [line for line in lines if not line["vertical_candidate"]]
    left = [line for line in eligible if not line["full_width"] and (line["bbox"][0] + line["bbox"][2]) / 2 < width / 2]
    right = [line for line in eligible if not line["full_width"] and (line["bbox"][0] + line["bbox"][2]) / 2 >= width / 2]
    two_column = (not force_single and len(left) >= 2 and len(right) >= 2
                  and min(len(left), len(right)) >= len(eligible) * 0.2)
    if two_column:
        left_body = [line for line in left if line["kind"] == "text"]
        right_body = [line for line in right if line["kind"] == "text"]
        left_edges = sorted(line["bbox"][2] for line in left_body or left)
        right_edges = sorted(line["bbox"][0] for line in right_body or right)
        left_edge = left_edges[len(left_edges) // 2]
        right_edge = right_edges[len(right_edges) // 2]
        if left_edge < right_edge:
            for line in eligible:
                if not line["full_width"] and line["bbox"][0] < left_edge and line["bbox"][2] > right_edge:
                    line["full_width"] = True
                    line["cross_column_candidate"] = True
            left = [line for line in eligible if not line["full_width"] and (line["bbox"][0] + line["bbox"][2]) / 2 < width / 2]
            right = [line for line in eligible if not line["full_width"] and (line["bbox"][0] + line["bbox"][2]) / 2 >= width / 2]
    if not two_column:
        for line in lines:
            line["column"] = "single"
        return {"layout": "single_column_candidate", "regions": [{"kind": "single", "lines": lines}]}
    split = width / 2
    for line in lines:
        line["column"] = "full" if line["full_width"] else "left" if (line["bbox"][0] + line["bbox"][2]) / 2 < split else "right"
    regions = []
    wide = sorted((line for line in lines if line["full_width"]), key=lambda line: line["bbox"][1])
    narrow = [line for line in lines if not line["full_width"]]
    consumed = set()

    def add_columns(candidates, heading=None):
        if not candidates and heading is None:
            return
        left_lines = sorted((line for line in candidates if line["column"] == "left"), key=lambda line: line["bbox"][1])
        right_lines = sorted((line for line in candidates if line["column"] == "right"), key=lambda line: line["bbox"][1])
        ordered = ([heading] if heading is not None else []) + left_lines + right_lines
        if ordered:
            regions.append({"kind": "full_width_then_columns" if heading is not None else "columns", "lines": ordered})

    for index, heading in enumerate(wide):
        before = [line for line in narrow if id(line) not in consumed and (
            line["bbox"][1] < heading["bbox"][1]
            or (line["bbox"][1] < heading["bbox"][3] and line["bbox"][3] > heading["bbox"][1]
                and line["bbox"][0] < heading["bbox"][0])
        )]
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


def merge_section_number_lines(lines):
    """Join an extracted standalone section number to its adjacent heading."""
    merged = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if (re.fullmatch(r"\d+(?:\.\d+)*", line["text"].strip())
                and index + 1 < len(lines) and lines[index + 1]["kind"] == "heading_candidate"):
            following = lines[index + 1]
            combined = dict(line)
            combined.update({
                "text": f"{line['text'].strip()} {following['text']}",
                "bbox": bbox_union([line["bbox"], following["bbox"]]),
                "words": line.get("words", []) + following.get("words", []),
                "height": max(line["height"], following["height"]),
                "kind": "heading_candidate", "column": following.get("column", line.get("column")),
                "formula_candidate": line["formula_candidate"] or following["formula_candidate"],
                "repeated_edge_candidate": line["repeated_edge_candidate"] or following["repeated_edge_candidate"],
                "cross_column_candidate": line["cross_column_candidate"] or following["cross_column_candidate"],
                "merged_line_ids": [line["line_id"], following["line_id"]],
            })
            merged.append(combined)
            index += 2
        else:
            merged.append(line)
            index += 1
    return merged


def merge_section_number_blocks(blocks):
    merged = []
    index = 0
    while index < len(blocks):
        block = blocks[index]
        if (re.fullmatch(r"\d+(?:\.\d+)*", block["text"].strip())
                and index + 1 < len(blocks) and blocks[index + 1]["kind"] == "heading_candidate"
                and blocks[index + 1]["page"] == block["page"]):
            following = blocks[index + 1]
            combined = dict(following)
            combined.update({
                "text": f"{block['text'].strip()} {following['text']}",
                "bbox": bbox_union([block["bbox"], following["bbox"]]),
                "line_ids": block["line_ids"] + following["line_ids"],
                "formula_candidate": block["formula_candidate"] or following["formula_candidate"],
                "repeated_edge_candidate": block["repeated_edge_candidate"] or following["repeated_edge_candidate"],
                "cross_column_candidate": block["cross_column_candidate"] or following["cross_column_candidate"],
            })
            merged.append(combined)
            index += 2
        else:
            merged.append(block)
            index += 1
    for index, block in enumerate(merged, 1):
        block["block_id"] = f"page-{block['page']}:block-{index}"
    return merged


def paragraph_blocks(page, layout):
    """Group adjacent lines without dehyphenating or changing source characters."""
    heights = [line["height"] for region in layout["regions"] for line in region["lines"] if line["height"] > 0]
    typical = statistics.median(heights) if heights else 12
    blocks = []
    for region in layout["regions"]:
        region = {**region, "lines": merge_section_number_lines(region["lines"])}
        group = []
        def flush():
            if not group:
                return
            text = "\n".join(line["text"] for line in group)
            blocks.append({
                "block_id": f"page-{page['page']}:block-{len(blocks) + 1}",
                "page": page["page"], "bbox": bbox_union([line["bbox"] for line in group]),
                "text": text, "kind": group[0]["kind"] if len(group) == 1 else "text",
                "layout_region": region["kind"], "column": group[0].get("column"),
                "line_ids": [line_id for line in group
                             for line_id in line.get("merged_line_ids", [line["line_id"]])],
                "repeated_edge_candidate": any(line["repeated_edge_candidate"] for line in group),
                "cross_column_candidate": any(line["cross_column_candidate"] for line in group),
                "formula_candidate": any(line["formula_candidate"] for line in group),
                "reading_order_status": "unverified",
                "source": "pdftotext -bbox-layout candidate",
            })
        previous = None
        for line in region["lines"]:
            separate = (line["kind"] != "text" or line["repeated_edge_candidate"] or line["formula_candidate"])
            if previous is not None and group:
                vertical_gap = line["bbox"][1] - previous["bbox"][3]
                column_changed = line.get("column") != previous.get("column")
                if vertical_gap > typical * 1.8 or vertical_gap < -typical or column_changed or separate:
                    flush()
                    group = []
            if separate and group:
                flush()
                group = []
            group.append(line)
            if separate:
                flush()
                group = []
            previous = line
        flush()
    return merge_section_number_blocks(blocks)


def command(command_line, cwd):
    return subprocess.run(command_line, cwd=cwd, capture_output=True, timeout=60, check=False)


def inspect(pdf_path, output, work):
    pdf_path = pdf_path.resolve()
    extractor, renderer = shutil.which("pdftotext"), shutil.which("pdftoppm")
    if not extractor:
        raise RuntimeError("pdftotext is unavailable; use environment/resources.yaml and retain the original extraction as unverified")
    if not renderer:
        raise RuntimeError("pdftoppm is unavailable; no visual preview can be claimed")
    output.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    previews = output / "previews"
    previews.mkdir(exist_ok=True)
    bbox_path = work / f"{pdf_path.stem}.bbox.xhtml"
    result = command([extractor, "-bbox-layout", "-enc", "UTF-8", str(pdf_path), str(bbox_path)], work)
    if result.returncode != 0 or not bbox_path.is_file():
        raise RuntimeError("pdftotext -bbox-layout failed: " + result.stderr.decode("utf-8", "replace")[:500])
    root = ET.parse(bbox_path).getroot()
    pages = []
    for page_index, element in enumerate(descendants(root, "page"), 1):
        width, height = number(element, "width"), number(element, "height")
        lines = bbox_lines(element)
        pages.append({
            "page": page_index, "width": width, "height": height, "lines": lines,
            "header": [line for line in lines if line["bbox"][1] < height * 0.08],
            "footer": [line for line in lines if line["bbox"][3] > height * 0.94],
        })
    if not pages:
        raise ValueError("The PDF bbox extraction contains no pages")
    repeated = repeated_edge_lines(pages)
    warnings = []
    for page in pages:
        lines = page.pop("lines")
        for line in lines:
            normalized = re.sub(r"\d+", "#", line["text"])
            position = "header" if line in page["header"] else "footer" if line in page["footer"] else None
            line["repeated_edge_candidate"] = bool(position and (position, normalized) in repeated)
        layout = classify_lines(lines, page["width"])
        blocks = paragraph_blocks(page, layout)
        page.update(layout=layout["layout"], blocks=blocks,
                    text_layer_characters=sum(len(line["text"].strip()) for line in lines))
        if page["text_layer_characters"] < 20:
            warnings.append(f"Page {page['page']}: sparse/no text layer; OCR is required before claiming extraction")
        target = previews / f"page-{page['page']:03d}.png"
        temporary_prefix = previews / f".page-{page['page']:03d}.new"
        temporary = previews / f".page-{page['page']:03d}.new.png"
        temporary.unlink(missing_ok=True)
        rendered = command([renderer, "-png", "-r", "108", "-f", str(page["page"]), "-l", str(page["page"]),
                            "-singlefile", str(pdf_path), str(temporary_prefix)], work)
        genuine = (rendered.returncode == 0 and temporary.is_file()
                   and temporary.stat().st_size > len(PNG_SIGNATURE))
        if genuine:
            with temporary.open("rb") as handle:
                genuine = handle.read(len(PNG_SIGNATURE)) == PNG_SIGNATURE
        if genuine:
            temporary.replace(target)
        else:
            temporary.unlink(missing_ok=True)
            warnings.append(f"Page {page['page']}: no genuine PNG preview produced; pdftoppm exit={rendered.returncode}")
        # A previous run's PNG is never promoted as evidence for this run.
        page["preview"] = str(target.relative_to(output)) if genuine else None
    report = {
        "status": "candidate_extraction_requires_visual_review", "pdf": str(pdf_path),
        "sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(), "page_count": len(pages),
        "pages": pages, "warnings": warnings,
        "ocr": {"performed": False, "required_pages": [page["page"] for page in pages if page["text_layer_characters"] < 20]},
        "visual_review": {"performed_by_script": False,
                          "agent_must_inspect": [page["preview"] for page in pages if page["preview"]]},
        "reading_order": "Candidates only; inspect page images before accepting column order or continuation.",
        "cross_page_merge": "Not performed; translation_plan marks continuation candidates only.",
        "table_semantics": "Not inferred", "formula_semantics": "Candidates only",
    }
    write_json(work / "pdf_layout.json", report)
    write_json(work / "layout_review.template.json", {
        "pdf_sha256": report["sha256"], "status": "pending",
        "pages": [{"page": page["page"],
                   "block_order": [block["block_id"] for block in page["blocks"]],
                   "notes": "Inspect the real page image; reorder if needed and supply exact IDs."}
                  for page in report["pages"]],
        "text_corrections": [],
        "instructions": "Set status=reviewed only after actual Agent visual review. Include every page and every block exactly once.",
    })
    return report


def enrich_manifest(manifest_path, report):
    manifest = load_json(manifest_path)
    pdf_path = Path(report["pdf"]).resolve()
    case_path = Path(manifest.get("task_path") or "").parent
    path_matches, hash_matches = [], []
    for material in manifest.get("materials", []):
        if material.get("type") != "pdf":
            continue
        if material.get("sha256") == report["sha256"]:
            hash_matches.append(material)
        candidate = (case_path / material.get("path", "")).resolve()
        if candidate == pdf_path:
            path_matches.append(material)
    matches = path_matches if len(path_matches) == 1 else hash_matches
    if len(matches) != 1:
        raise ValueError("PDF must match exactly one manifest material by resolved path or SHA-256")
    material = matches[0]
    if material.get("sha256") != report["sha256"]:
        raise ValueError("PDF SHA-256 differs from the prepared manifest material")
    material.setdefault("candidate_original_blocks", material.get("blocks", []))
    material["blocks"] = [{
        "block_id": f"{material['path']}:{block['block_id']}",
        "source_id": None, "paragraph_id": None, "kind": block["kind"],
        "text": block["text"], "page": block["page"], "bbox": block["bbox"],
        "layout_region": block["layout_region"], "column": block["column"],
        "line_ids": block["line_ids"], "repeated_edge_candidate": block["repeated_edge_candidate"],
        "cross_column_candidate": block["cross_column_candidate"], "formula_candidate": block["formula_candidate"],
        "reading_order_status": "unverified",
    } for page in report["pages"] for block in page["blocks"]]
    material["layout_report"] = "pdf_layout.json"
    manifest.setdefault("warnings", []).extend(report.get("warnings", []))
    write_json(manifest_path, manifest)


def apply_review(manifest_path, work, review_path, output):
    """Apply an Agent's hash-bound, complete per-page block-order review."""
    manifest = load_json(manifest_path)
    report = load_json(work / "pdf_layout.json")
    review = load_json(review_path)
    if not isinstance(review, dict) or review.get("status") != "reviewed":
        raise ValueError("Layout review must be an object with status='reviewed' after actual Agent visual inspection")
    if review.get("pdf_sha256") != report.get("sha256"):
        raise ValueError("Layout review PDF SHA-256 does not match the layout report")
    matches = [material for material in manifest.get("materials", [])
               if material.get("type") == "pdf" and material.get("sha256") == report.get("sha256")]
    if len(matches) != 1:
        raise ValueError("Reviewed PDF must match exactly one manifest material by SHA-256")
    material = matches[0]
    prefix = material["path"] + ":"
    current = {block["block_id"].removeprefix(prefix): dict(block)
               for block in material.get("blocks", [])}
    report_ids = {block["block_id"] for page in report.get("pages", []) for block in page.get("blocks", [])}
    if set(current) != report_ids:
        raise ValueError("Manifest PDF blocks no longer match the layout report")
    pages = review.get("pages")
    expected_pages = [page["page"] for page in report.get("pages", [])]
    if not isinstance(pages, list) or [page.get("page") for page in pages if isinstance(page, dict)] != expected_pages:
        raise ValueError("Layout review must contain every report page in original page order")
    corrections = {}
    for item in review.get("text_corrections", []):
        if not isinstance(item, dict) or item.get("block_id") not in report_ids:
            raise ValueError("Text correction has an unknown block_id")
        if not isinstance(item.get("text"), str) or not item["text"].strip() or not str(item.get("reason", "")).strip():
            raise ValueError("Text correction needs non-empty text and a visual-review reason")
        if item["block_id"] in corrections:
            raise ValueError("Duplicate text correction for a block")
        corrections[item["block_id"]] = item
    ordered, seen = [], set()
    applied_pages = []
    for review_page, report_page in zip(pages, report["pages"]):
        order = review_page.get("block_order")
        expected = {block["block_id"] for block in report_page.get("blocks", [])}
        if not isinstance(order, list) or len(order) != len(expected) or set(order) != expected or len(set(order)) != len(order):
            raise ValueError(f"Page {report_page['page']} block_order must contain every original block exactly once")
        for block_id in order:
            if block_id in seen:
                raise ValueError("A PDF block appears on more than one reviewed page")
            seen.add(block_id)
            block = current[block_id]
            if block_id in corrections:
                correction = corrections[block_id]
                block["candidate_text_before_visual_correction"] = block["text"]
                block["text"] = correction["text"]
                block["visual_correction_reason"] = correction["reason"]
            block["reading_order_status"] = "agent_reviewed"
            ordered.append(block)
        applied_pages.append({"page": report_page["page"], "block_order": order,
                              "notes": review_page.get("notes", "")})
    if seen != report_ids or set(corrections) - seen:
        raise ValueError("Layout review does not reconcile every PDF block and correction")
    material.setdefault("candidate_pre_review_blocks", material.get("blocks", []))
    material["blocks"] = ordered
    material["layout_review_status"] = "agent_reviewed"
    write_json(manifest_path, manifest)
    result = {
        "status": "agent_reviewed", "pdf_sha256": report["sha256"],
        "case_id": manifest.get("case_id"), "pages": applied_pages,
        "text_correction_count": len(corrections),
        "evidence_boundary": "The Agent supplied this review; the script validates completeness and identity, not visual truth.",
    }
    write_json(output / "layout_review_applied.json", result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf")
    parser.add_argument("--apply-review", help="Apply an Agent-authored layout_review.json to an enriched manifest")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work-dir", default="/app/work")
    parser.add_argument("--manifest", help="Prepared manifest to enrich after successful extraction")
    args = parser.parse_args(argv)
    output, work = Path(args.output), Path(args.work_dir)
    try:
        if args.apply_review:
            if not args.manifest:
                raise ValueError("--apply-review requires --manifest")
            applied = apply_review(Path(args.manifest), work, Path(args.apply_review), output)
            print(json.dumps(applied, ensure_ascii=False))
            return 0
        if not args.pdf:
            raise ValueError("--pdf is required unless --apply-review is used")
        report = inspect(Path(args.pdf), output, work)
        if args.manifest:
            enrich_manifest(Path(args.manifest), report)
        review = {key: report[key] for key in (
            "status", "pdf", "sha256", "page_count", "warnings", "ocr", "visual_review",
            "reading_order", "cross_page_merge", "table_semantics", "formula_semantics",
        )}
        review["pages"] = [{
            "page": page["page"], "layout": page["layout"], "preview": page["preview"],
            "text_layer_characters": page["text_layer_characters"], "block_count": len(page["blocks"]),
        } for page in report["pages"]]
        write_json(output / "translation_layout_review.json", review)
        print(json.dumps({"status": report["status"], "pages": report["page_count"],
                          "warnings": len(report["warnings"])}, ensure_ascii=False))
        return 0
    except (OSError, RuntimeError, ValueError, ET.ParseError, subprocess.SubprocessError) as exc:
        failure = {"status": "failed", "error": f"{type(exc).__name__}: {exc}",
                   "previews": [], "visual_review": "not performed", "ocr": {"performed": False}}
        write_json(output / "translation_layout_review.json", failure)
        print(json.dumps(failure, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
