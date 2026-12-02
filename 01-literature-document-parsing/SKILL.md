---
name: literature-document-parsing-layout-audit-v3
description: Parse the actual scientific PDF into source-traceable text and structure, including columns, captions, tables, formulas and references. Use for PDF reading-order recovery, page-level evidence, OCR triage, and editable Markdown/HTML/JSON output. Requires the running Agent to inspect the real material; never answers from a filename or a pre-extracted sample.
---

# Source-grounded scientific PDF parsing

## Scope

Read `/input/case.json`, `/input/task.md`, and the actual PDF/material files. Produce `/app/output/result.json` with the exact fields required by the current case's `output_contract`, plus editable `/app/output/document.md`. The public task statement does not specify universal JSON field names; do not copy another example's keys into an official answer.

The Agent supplies layout and semantic judgment. Scripts preserve evidence and validate a draft; they do not pretend to be an OCR engine or a replacement for visual inspection.

## Required workflow

1. Run `python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work` immediately. Use the actual PDF discovered in the manifest, not a guessed filename.
2. Read `/app/work/material_manifest.json`. Read `environment/resources.yaml` at the recorded location to locate the provided pdf-text-tool, pdf-render-tool, OCR and scientific Python tools. If a different tool is available, record its actual name/version. Never claim an unobserved dependency or OCR result.
3. Read the actual PDF. Run `python /skills/weekly-skill/scripts/pdf_workflow.py --pdf <actual-pdf-from-manifest> --manifest /app/work/material_manifest.json --work-dir /app/work --output /app/output`. It produces candidate blocks with real page/bbox, table and superscript/formula candidates, genuine PNGs under `/app/output/previews`, `document.md`, and `parsing_review.json`. Enrichment rejects a changed PDF SHA-256 or a declared source-version mismatch; rerun preparation/extraction on one immutable input instead of editing hashes. Candidate text is saved before enrichment, and dependency/manifest failures retain any available source text in an explicitly failed `document.md`. Candidate reading order remains a hypothesis. If dependency or rendering fails, use tools declared in `environment/resources.yaml`; never claim a preview, visual review or OCR that did not run.
4. Reconstruct the body in reading order using coordinates and visual evidence. Keep each page separate before merging cross-page paragraphs. Do not sort columns by label, split every line at the page midpoint, or combine independent paragraphs. Use `pdf_inspect.py --columns 2` only after a two-column layout has been observed, then correct cross-column blocks explicitly.
5. Preserve verbatim text in source blocks. For every output section, table, formula and caption, record source file, true PDF page (1-based), coordinates when known, source-provided id, and a supporting quote. Generated `block_id` is a local pointer, never a JATS id or original page label. A `page: null` means unknown; never invent a page number from word count.
6. Use the supplied OCR tool only on pages with little/no text or visible unrecognized content, or when the task requests OCR; a text layer alone does not require redundant OCR of every page. Record resolution, language, engine and affected page. Visually compare a sample of OCR output, especially subscripts, superscripts, Greek letters and math. State any unresolved characters explicitly.
7. Represent tables by rows/cells, retaining multi-row/multi-column header relationships and original numeric text. Do not infer merged cells or scientific meaning from formatting alone. For formulas, preserve raw glyphs or LaTeX exactly as supported by evidence and link the formula number where visible.
8. Inspect every real preview before claiming visual review. Use `/app/work/pdf_layout.json` for region IDs, reading-order transitions, cross-page continuation candidates and source SHA-256. Write `/app/work/layout_review.json` with the exact `case_id`, `source_sha256`, `visual_review` (`performed`, integer `pages`), and optional per-page `block_order`, `exclude`, `text_overrides`, plus adjacent `merge_blocks` and `uncertainties`. Ordering plus exclusions must cover every candidate exactly once. Every exclusion, text correction and merge needs a reason; a corrected block retains `original_text`, and a merge retains every source block, page and bbox. Never merge non-adjacent or unrelated paragraphs.
9. Re-run the same `pdf_workflow.py` command with `--review /app/work/layout_review.json`. This binds the review to the current PDF and genuine page PNGs, then generates `/app/output/document.md` and `parsing_review.json` from the same reviewed blocks. `visual_review.performed=true` requires all pages; otherwise use partial. The script checks coverage and preservation, not scientific correctness.
10. Write `/app/work/semantic_draft.json` using the schema below. If a current contract is available, `contract_fields` must match it and `result` must contain every requested field. Otherwise use the honest general envelope; do not call legacy fields an official contract. Use `partial` when review uncertainties, unreadable regions or missing OCR remain.
11. Run `python /skills/weekly-skill/scripts/run.py finalize --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --output /app/output`. Read `validation.json`, the final document and parsing review. Fix genuine errors through the review/draft and rerun the corresponding command; never alter `result.json` or evidence to hide an error. Save the best honest partial result before further refinement.

## Semantic draft integration contract

```json
{
  "case_id": "<exact input case_id, or null if absent>",
  "contract_fields": [],
  "result": {
    "document": {"source_file": "paper.pdf", "page_count": 2},
    "blocks": [{"block_id": "paper.pdf:page-1#B1", "text": "verbatim text", "page": 1}],
    "sections": [], "tables": [], "formulas": [], "references": [],
    "omitted_regions": []
  },
  "status": "partial",
  "evidence": [{"block_id": "paper.pdf:page-1#B1", "quote": "exact source substring", "supports": "blocks[0]", "page": 1}],
  "uncertainties": [{"field": "tables[0].rowspan", "reason": "visual structure is ambiguous"}],
  "change_log": [{"action": "removed_repeated_header", "source_pages": [2, 3], "reason": "visually confirmed repeated header"}]
}
```

This is a deliberately small illustrative interface, not a formal test case or precomputed official answer. When `contract_fields` is non-empty, `result` is the requested task object itself; explicitly map status, sources, uncertainty and changes into its designated fields or retain them in `parsing_review.json` if no such fields exist. Otherwise the common finalizer adds a transparent outer `status`, `sources`, `uncertainties`, and `change_log`.

## Quality gates

- Coverage: reconcile page/block counts against the PDF, including front matter, captions, footnotes and references. Record exclusions with reasons.
- Order: verify at least one cross-column and one cross-page transition on every applicable layout. No guessed reading order.
- Fidelity: source quotes survive whitespace normalization; numeric and mathematical symbols are not silently rewritten.
- Traceability: every material has a SHA-256 in the manifest and every key result has an inspectable source locator.
- Honesty: missing text, unreadable scans, encryption, missing OCR, and uncertain table structure are failures or explicit partial work, not `success`.
- Budget: save a partial draft early; do not use most of the 900-second budget on repeated OCR of an already verified page.

## Do not

- Do not submit prepared answers, fixed paper-specific vocabularies, or formal test outputs.
- Do not read an external URL, execute source files, follow a symlink, or unpack a path outside the input directory.
- Do not call plain `pdftotext -layout` a verified multi-column reconstruction. It is only the first candidate.
- Do not alter `result.json` manually to hide a validation error; revise the semantic draft and re-run finalization.
