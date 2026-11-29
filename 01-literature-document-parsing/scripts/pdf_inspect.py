#!/usr/bin/env python3
"""Small, source-faithful PDF inspection helpers for an Agent.

Coordinates use the top-left origin. Text spans keep their real PDF page and
bounding box. No layout claim is silently promoted to a verified claim.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path


def optional_fitz():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        try:
            import fitz
            return fitz
        except ImportError:
            return None


def inspect(pdf_path: Path, output_dir: Path, columns: int = 0):
    output_dir.mkdir(parents=True, exist_ok=True)
    warnings = []
    fitz = optional_fitz()
    if fitz is None:
        return {"status": "dependency_unavailable",
                "dependency": "PyMuPDF (fitz), or the environment-provided pdf-text-tool",
                "pages": [], "warnings": ["Install the environment-declared PDF tool; do not guess layout from text labels."]}
    document = fitz.open(pdf_path)
    pages = []
    for number, page in enumerate(document, 1):
        spans = []
        data = page.get_text("dict")
        for block in data.get("blocks", []):
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    text = span.get("text", "")
                    if text.strip():
                        spans.append({"text": text, "bbox": span["bbox"],
                                      "font": span.get("font"), "size": span.get("size")})
        spans.sort(key=lambda span: (round(span["bbox"][1], 1), span["bbox"][0]))
        candidate = list(spans)
        width = page.rect.width
        if columns == 2:
            left = [span for span in spans if (span["bbox"][0] + span["bbox"][2]) / 2 < width / 2]
            right = [span for span in spans if (span["bbox"][0] + span["bbox"][2]) / 2 >= width / 2]
            candidate = left + right
        elif columns not in {0, 1}:
            raise ValueError("columns must be 0 (probe), 1 or 2")
        pages.append({
            "page": number, "width": page.rect.width, "height": page.rect.height,
            "text": page.get_text(),
            "spans": spans,
            "candidate_reading_order": [span["text"] for span in candidate],
            "reading_order_status": "unverified_two_column_candidate" if columns == 2 else "unverified",
        })
    renderer = shutil.which("pdftoppm")
    if renderer:
        try:
            result = subprocess.run([renderer, "-png", "-r", "144", str(pdf_path), str(output_dir / "page")],
                                    capture_output=True, timeout=90, check=False)
            if result.returncode != 0 or not any(output_dir.glob("page-*.png")):
                warnings.append(f"pdftoppm did not produce a real page preview (exit code {result.returncode}).")
        except subprocess.TimeoutExpired:
            warnings.append("pdftoppm timed out; no complete visual preview is claimed.")
    else:
        warnings.append("pdftoppm unavailable; no visual preview was produced. Use the provided pdf-render-tool.")
    if any(len(page["text"].strip()) < 20 for page in pages):
        warnings.append("Sparse/empty text layer: render affected pages and use the environment-provided OCR; never fill gaps by inference.")
    if document.is_encrypted:
        warnings.append("PDF reports encryption; extraction may be incomplete.")
    return {"status": "candidate_extraction", "page_count": len(pages),
            "pages": pages, "warnings": warnings,
            "next_step": "Inspect page PNGs and correct reading order/columns using actual coordinates before drafting."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--columns", type=int, default=0, choices=[0, 1, 2])
    args = parser.parse_args()
    try:
        result = inspect(Path(args.pdf), Path(args.output), args.columns)
    except (OSError, RuntimeError, ValueError) as exc:
        Path(args.output).mkdir(parents=True, exist_ok=True)
        result = {"status": "failed", "error": f"{type(exc).__name__}: {exc}",
                  "pages": [], "warnings": ["PDF inspection failed; no extraction or preview is claimed."]}
    (Path(args.output) / "pdf_layout.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": result["status"], "pages": len(result["pages"]), "warnings": result["warnings"]}, ensure_ascii=False))
    return 2 if result["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
