---
name: literature-document-parsing-layout-audit-v3
description: Parse actual scientific PDFs into source-traceable text, paragraphs, section trees, tables and formulas. Use for multi-column reading-order recovery, page/block evidence, selective OCR triage, and editable Markdown/HTML/JSON output. Requires inspection of the real PDF; never answers from a filename, sample, or pre-extracted answer.
---

# Source-grounded scientific PDF parsing

## Scope

Read `/input/case.json`, `/input/task.md`, the actual `output_contract`, and every supplied material. Produce `/app/output/result.json` with the exact current contract fields and `case_id`, plus an editable `/app/output/document.md`. Do not reuse keys from another case.

The scripts preserve coordinates, generate candidates and enforce artifact consistency. The Agent must perform visual and semantic review; candidate extraction is not a completed answer.

## Required workflow

1. Run `python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work` immediately. Read `/app/work/material_manifest.json` and use the actual PDF path, not a guessed basename.

2. Read the recorded `environment/resources.yaml`. Locate the actual PDF text/render tools and OCR backend. Record observed names and versions. The OCR adapter accepts a Tesseract-compatible executable producing TSV; if the supplied backend is incompatible, do not claim that this adapter ran it.

3. Run:

   ```bash
   python /skills/weekly-skill/scripts/pdf_workflow.py --pdf <actual-pdf> --manifest /app/work/material_manifest.json --work-dir /app/work --output /app/output
   ```

   If `pdf_layout.json` lists required OCR pages and a compatible backend is available, rerun with `--ocr --ocr-tool <actual-executable> --ocr-language <actual-language>`. OCR is restricted to sparse or image-dominant pages. Its output remains a visual-review candidate.

4. Inspect `/app/work/pdf_layout.json` and every real page preview. Use table/formula crops where available. Check the detected gutters, full-width bands, column transitions, paragraph boundaries, repeated running matter, captions, footnotes, references, table cells and formula glyphs. Do not treat a layout label or table span as verified merely because the script produced it.

5. Write `/app/work/layout_review.json` bound to the exact `case_id` and PDF `source_sha256`. The following is an interface sketch, not a formal answer:

   ```json
   {
     "case_id": "<exact case id>",
     "source_sha256": "<pdf_layout.sha256>",
     "visual_review": {"performed": true, "pages": [1]},
     "pages": [{
       "page": 1,
       "block_order": ["page-1:block-1"],
       "exclude": [{"block_id": "page-1:block-2", "reason": "confirmed running header"}],
       "text_overrides": [{"block_id": "page-1:block-3", "text": "visually verified text", "reason": "glyph correction"}]
     }],
     "merge_blocks": [{"block_ids": ["page-1:block-4", "page-2:block-1"], "separator": " ", "reason": "confirmed continuation"}],
     "ocr_review": {"resolved_pages": [], "blank_pages": [], "transcriptions": [], "reason": "only if manual OCR resolution is used"},
     "tables": [{"table_id": "page-1:table-1", "status": "agent_reviewed", "cell_overrides": []}],
     "formulas": [{"formula_id": "page-1:formula-1", "status": "agent_reviewed", "latex": null}],
     "uncertainties": []
   }
   ```

   `block_order` plus exclusions must cover every original candidate exactly once. If `block_order` is omitted, the candidate order is accepted only as an explicitly reviewed order. Every exclusion, correction and merge needs a reason. Only adjacent blocks may merge. Manual OCR resolution requires real transcription text, or an explicitly confirmed blank page; a boolean declaration alone is invalid. Every detected table and formula needs an `agent_reviewed` decision for final success.

6. Rerun the same extraction command with `--review /app/work/layout_review.json` (and the same OCR arguments when used). The script writes `reviewed_layout.json` and derives `document.md`, manifest blocks, table HTML and `parsing_review.json` from that one reviewed object. Do not edit these final artifacts separately: revise `layout_review.json` and rerun.

7. Write `/app/work/semantic_draft.json` using the real contract. `contract_fields` must match the actual `output_contract`; it cannot be used to omit required fields. Use reviewed manifest source IDs and exact quotes. Text blocks, table cells and formulas have distinct source IDs. Preserve unresolved items and status honestly.

   ```json
   {
     "case_id": "<exact input case_id or null>",
     "contract_fields": [],
     "result": {"document": {"source_file": "paper.pdf"}, "blocks": [], "sections": [], "tables": [], "formulas": [], "references": []},
     "status": "partial",
     "evidence": [{"block_id": "<reviewed source id>", "quote": "<exact source substring>", "supports": "blocks[0]", "page": 1}],
     "uncertainties": [],
     "change_log": [{"action": "confirmed_reading_order", "reason": "inspected real page previews"}]
   }
   ```

8. Run:

   ```bash
   python /skills/weekly-skill/scripts/run.py finalize --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --output /app/output
   ```

   Inspect `result.json`, `validation.json`, `document.md` and `parsing_review.json`. Success requires the actual contract, complete visual page review, full candidate accounting, resolved OCR/table/formula reviews, genuine per-page PNGs, and matching reviewed-layout/document hashes. Partial drafts may be saved before all artifacts exist; incomplete work must not be relabelled as success.

## Quality gates

- **Coverage:** every candidate is included, excluded with a reason, or explicitly unresolved. Merged blocks retain all original source IDs and page regions.
- **Order:** inspect every cross-column band and cross-page continuation on applicable layouts. Never assume a page-midpoint split or a left/right label establishes reading order.
- **Fidelity:** preserve raw text and spans. Whitespace normalization is only a comparison/view layer. Do not silently rewrite glyphs, numbers, units, subscripts, Greek letters or formula numbers.
- **Tables:** retain cell text, row/column, bbox, header and geometric span candidates. HTML must not contain placeholder cells covered by another span. Continued tables remain candidates until reviewed. `figure_grid_vertical_text` and `low_structure_fragment` preserve their original text blocks; do not treat either label as a verified data table.
- **OCR:** record engine, language, resolution and affected pages. Deduplicate overlapping text-layer/OCR copies and preserve the duplicate record. No unobserved OCR success claims.
- **Traceability:** every key result has an inspectable source ID, page and bbox when known. Unknown coordinates remain null.
- **Budget:** save partial work early. Do not OCR already verified text pages or spend the 900-second budget on repeated full-page rendering. Use the generated crops for small table/formula glyphs.

## Do not

- Do not submit prepared answers, fixed paper-specific vocabularies, formal test outputs or synthetic benchmark files.
- Do not infer scientific meaning from a table or formula when the task only requires structural extraction.
- Do not alter `result.json`, `document.md` or `parsing_review.json` manually to bypass validation. Change the review/draft and regenerate them.
- Do not follow symlinks, read external URLs, execute PDF-embedded content, or write outside the designated work/output directories.
