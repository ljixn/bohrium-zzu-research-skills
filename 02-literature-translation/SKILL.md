---
name: literature-translation-resumable-alignment-v4
description: Translate real scientific literature with resumable semantic-boundary batches, maintained terminology, paragraph/sentence-source alignment, protected-content audits, and explicit Agent review of meaning and uncertainty. Use when an Agent receives case.json, task.md, and scientific materials and must produce a complete, editable, verifiable translation rather than a summary or prepared answer.
---

# Resumable Evidence-Aligned Scientific Translation

## Scope

Translate the scope in the actual `/input/task.md`. Preserve the argument,
qualifiers, negation, conditions, comparisons, causal/concessive relations,
terminology, formulas, numbers, units, citations, and figure/table labels. Do not
summarize, correct the science, or add unsupported explanations. The current
Agent performs all translation and semantic judgments; bundled scripts only
prepare candidates, maintain checkpoints, reconcile coverage, and audit output.

## Required workflow

### 1. Prepare and inspect the real input

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

Read `/input/task.md`, `/app/work/material_manifest.json`, and
`environment/resources.yaml`. Copy the actual `output_contract` into work notes.
Do not replace it with fields from another case. Several independent cases must
all follow their own task scope.

For a PDF, replace `/input/paper.pdf` below with the actual material path from
the manifest and run:

```bash
python /skills/weekly-skill/scripts/pdf_layout.py --pdf /input/paper.pdf --manifest /app/work/material_manifest.json --work-dir /app/work --output /app/output
```

Inspect every generated `/app/output/previews/page-*.png` relevant to disputed
text. Copy `layout_review.template.json` to `layout_review.json`, reconcile every
page and block ID, reorder blocks to match the actual page, and record any exact
text correction with its visual basis. Set `status` to `reviewed` only after this
inspection, then apply it before planning:

```bash
python /skills/weekly-skill/scripts/pdf_layout.py --apply-review /app/work/layout_review.json --manifest /app/work/material_manifest.json --work-dir /app/work --output /app/output
```

Required PDF blocks cannot finalize successfully while their reading order is
`unverified`. If the page image reveals wrong order, do not translate the known
wrong sequence and do not merely record that a preview was viewed. If reliable
order cannot be established, retain the affected blocks as unresolved/partial.

The layout tool uses real Poppler coordinates and PNGs, but reading order,
cross-column spans, captions, formulas, and repeated headers remain candidates.
It does not perform OCR or cross-page merging. If the text layer is sparse or
inconsistent with the image, use an actually supplied OCR tool or mark the
passage unresolved. If Poppler is unavailable, retain the original candidate
extraction and record the limitation; never claim visual review.

### 2. Build the resumable plan

```bash
python /skills/weekly-skill/scripts/translation_plan.py plan --manifest /app/work/material_manifest.json --work-dir /app/work
```

Read the compact `translation_plan.json`, then only the current file under
`batches/`; reading both the full manifest and duplicate `source_blocks.json`
is unnecessary. Defaults are 2,400 source characters per unit, 6,000 per batch,
and 12 units per batch. Adjust the CLI limits before planning when the real
response budget requires it. Once checkpoints exist, changing these parameters
requires a new work directory or explicit `--force`; forced replanning makes old
checkpoints stale through a separate `plan_fingerprint`.

Every `unit_id` is a local pointer bound to an original `block_id`, exact source
offsets, page/paragraph metadata, and candidate source sentence IDs. The plan
preserves source text exactly. `context_before` and `context_after` are for
understanding only and must not be translated again. A
`continuation_candidate_with` field requires source/page-image review; it is
not permission to merge or reorder text automatically.

Reconcile `/app/work/coverage.json` with task.md before translating. Every
source block must be `translate`, `excluded`, or `unresolved`. An exclusion
needs a reason and explicit `task_basis`; do not exclude captions, tables,
references, repeated-edge candidates, or other material merely for convenience.
Do not delete manifest blocks to conceal omissions.

### 3. Establish and maintain terminology

Edit `/app/work/glossary.json` from actual source occurrences and any supplied
terminology table:

```json
{
  "version": 1,
  "entries": [{
    "term_id": "T01",
    "term": "source term",
    "source_forms": ["reviewed plural or abbreviation"],
    "translation": "chosen target term",
    "basis": "source occurrence or supplied glossary",
    "variant_units": {},
    "variant_blocks": {}
  }]
}
```

The supplied glossary takes precedence. The Agent chooses new translations;
scripts do not invent them. Lock the glossary version during initial batches.
If a later passage requires a revision, save the previous file, increment
`version`, revise the entry, and run:

```bash
python /skills/weekly-skill/scripts/translation_plan.py glossary-impact --work-dir /app/work --previous-glossary /app/work/glossary.previous.json
```

Inspect the candidate impact list, review affected translations globally, and
update each batch's `glossary_version` only after reconciliation. A version
change makes old checkpoints stale. Never blindly replace substrings in names,
formulas, URLs, identifiers, or target prose. Every intentional variant needs a
unit/block-specific reason.

### 4. Translate one batch and checkpoint it

Read the current `batches/batch_NNN.json`, carrying its adjacent context and the
locked glossary. Write `translations/batch_NNN.json` in this form:

```json
{
  "case_id": "exact input case_id",
  "input_fingerprint": "value from the batch",
  "plan_fingerprint": "value from the batch",
  "batch_id": "batch_001",
  "glossary_version": 1,
  "status": "success",
  "units": [{
    "unit_id": "actual planned unit_id",
    "translation": "new complete Agent translation",
    "glossary_refs": ["T01"],
    "semantic_checks": {
      "meaning": {"status": "pass"},
      "negation": {"status": "pass"},
      "qualifiers": {"status": "pass"},
      "coreference": {"status": "pass"},
      "logical_relations": {"status": "pass"}
    },
    "translation_basis": "only needed for a nonliteral, ambiguous or disputed choice",
    "review_resolutions": []
  }]
}
```

Translate every required unit, including titles, captions, table headings,
footnotes, formulas, and references requested by task.md. Preserve technical
notation verbatim unless the task explicitly permits conversion. Use
`not_applicable` only after inspecting the source. `issue` or `uncertain` makes
the result incomplete until resolved or disclosed. The audit validates review
records; it cannot establish semantic correctness.

After the first verified batch, save partial work:

```bash
python /skills/weekly-skill/scripts/translation_plan.py merge --manifest /app/work/material_manifest.json --work-dir /app/work --source-language English --target-language Chinese
```

Use the actual languages. Merge returns 1 while required batches are missing,
stale, or incomplete. Then run:

```bash
python /skills/weekly-skill/scripts/translation_audit.py --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --coverage-json /app/work/coverage.json --output /app/output --allow-partial --finalize
```

This preserves editable partial output and returns nonzero. Continue with the
next planned batch; do not treat a partial checkpoint as a completed answer.

### 5. Reconcile, audit, and finalize

After all required batches, reread the **complete output in its actual array
order**, reconstructing cross-unit sentences and comparing source order,
continuity, and terminology with the original. Write
`/app/work/global_review.json`:

```json
{
  "case_id": "exact input case_id",
  "input_fingerprint": "value from translation_plan.input_fingerprint",
  "status": "reviewed",
  "checks": {
    "whole_document_reread": {"status": "pass"},
    "source_order": {"status": "pass"},
    "cross_unit_continuity": {"status": "pass"},
    "terminology_reconciled": {"status": "pass"}
  },
  "notes": "specific reviewed joins, corrections, or residual uncertainty"
}
```

For multi-unit output, merge and audit require these checks. A `pass` is an Agent
judgment, not machine proof; known order or continuity defects must be fixed or
marked unresolved. Then rerun `merge`, followed by:

```bash
python /skills/weekly-skill/scripts/translation_audit.py --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --coverage-json /app/work/coverage.json --output /app/output --finalize
```

If the contract uses an unsupported alignment field, map the actual field in
the draft and provide the same array with `--segments-json
/app/work/segments.json`; never rename official keys merely to use the fallback.
Unmapped required contract fields make the merged draft partial. `case_id` and
official required fields are enforced by the finalizer.

The audit checks exact source slices, ordered non-overlapping block coverage,
missing/duplicate/empty units, glossary references and occurrence-level target
forms, numbers, Unicode signs and scripts, math, units, identifiers, citations,
and cross-references. It also checks that planned units carry complete Agent
semantic review. Localized citations and labels require review but need not
retain English punctuation. Retaining an entire English `Figure`/`Table`/`section`
label requires a token-specific reviewed reason; otherwise translate the label
and preserve its key. The audit equates `% point` with `个百分点` for numeric
review, but rejects compounds such as `7.7% 个百分点`.

Omitted protected source tokens are blocking. A target-added number or numeric
script requires either correction or a token-specific resolution:

```json
{"code": "target_added_numbers", "tokens": ["2"],
 "reason": "The source spells out the quantity in words.",
 "source_quote": "two samples"}
```

A resolution cannot hide other added tokens. Review-required or unresolved
items cannot be called complete. Use `--allow-partial` only for genuinely
incomplete work and provide actionable uncertainties. Malformed inputs return
2; stale successful final results are invalidated rather than retained.

Inspect `result.json`, `validation.json`, `translation.md`, `glossary.csv`,
`coverage.json`, `translation_review.json`, and `run_log.txt`. The editable
Markdown retains block/unit/paragraph/page/sentence locators, source and target
text, glossary references, and any supplied translation basis. Office output
and genuine rendered previews are additionally required only when the actual
task contract requests them.

## Reuse and comparison

`translation_review.json` contains measured source coverage and glossary
consistency. For two actual runs of the same case, compare them with:

```bash
python /skills/weekly-skill/scripts/translation_compare.py --baseline /path/baseline/translation_review.json --candidate /path/candidate/translation_review.json --output /app/work/translation_ab.json
```

Optional `--baseline-stats` and `--candidate-stats` may contain measured
`wall_seconds`, `model_requests`, token counts, manual corrections, or documented
human accuracy values. Missing values stay missing. Mechanical agreement is not
proof of meaning, and this comparison is not an official score.

## Final checklist

- The actual task scope and every official output field are satisfied.
- Required source blocks are covered without substantive gaps, overlap, or duplication.
- Titles, body, captions, tables, conclusions, formulas, and citations are handled as requested.
- Terminology changes have been reconciled globally; variants have explicit reasons.
- Every planned unit has Agent source-target semantic review; uncertainties remain visible.
- Partial work is labeled partial, and no mechanical check is described as semantic proof.
