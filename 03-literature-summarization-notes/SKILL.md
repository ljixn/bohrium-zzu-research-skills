---
name: literature-structured-notes-evidence-workflow
description: Convert actual scientific literature into chapter-aligned semantic summaries, comparable paper cards, searchable knowledge points, reusable Markdown notes, and precise source anchors. Use when an Agent must read supplied materials and produce reusable notes with evidence, limitations, and uncertainty instead of extractive keyword sentences or a generic abstract.
---

# Chapter-Aligned Literature Notes

## Objective

Preserve the paper's own structure and argument. Every major claim must be
traceable to the supplied document. Synthesis is allowed; new facts, inferred
numerical results, and universal research-question templates are not. Distinguish
reported findings from interpretation and retain conflicting evidence.

The Agent performs reading, chapter mapping, summarization, and semantic review.
Python only prepares source candidates, validates pointers, renders the Agent's
content, and checks artifact consistency. It never creates a scientific summary.

## Workflow

### 1. Prepare the real case and save an honest baseline

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

Read `/input/task.md`, `/app/work/material_manifest.json`,
`/app/work/source_blocks.json`, and `/app/work/notes_outline.json`. Follow the
actual `output_contract`; do not replace it with a historical field list. Handle
multiple cases exactly as task.md requires rather than silently selecting one.

The outline is a candidate, not a verified chapter structure. Correct its chapter
IDs, titles, order, and `source_block_ids` from the actual document, account for
unassigned blocks, and set `status` to `reviewed` only after checking the mapping.
A local `block_id` is only a pointer; preserve supplied `source_id`,
`paragraph_id`, page, figure/table, and document identifiers.

Inspect `environment/resources.yaml` for extraction/render tools. When PDF text is
empty, out of order, or visually doubtful, inspect real pages and OCR output
before summarizing. Do not claim OCR, visual review, or scientific verification
that was not performed.

### 2. Build the semantic coverage map

For each actual chapter, identify only the purposes, methods, evidence, findings,
and links to adjacent chapters that are present. Record separately:

- research question and study scope;
- datasets/materials, population/sample, and experimental conditions;
- methods, baselines, metrics, units, and time frame;
- main findings and the conditions under which they hold;
- limitations, conflicting evidence, and unresolved questions.

Preserve qualifiers and modality. Do not turn “may” into “proves”, an introductory
sentence into an unsupported research question, or an absent limitation into an
invented one. Use the contract's null/empty convention for unreported fields and
list them under uncertainties or `review_and_reuse.unresolved_fields`.

### 3. Write the Agent's semantic notes

Write `/app/work/semantic_draft.json` with the surrounding keys `case_id`,
`status`, `result`, `evidence`, `uncertainties`, and `change_log`. Unless the
actual contract prescribes another shape, `result` uses:

- `chapter_summaries`: objects with stable `chapter_id`, actual `chapter_title`,
  semantic `summary`, optional `key_points`, and `source_blocks`;
- `paper_card`: reported title/authors/publication details plus the explicit keys
  `research_question`, `data`, `methods`, `findings`, `limitations`, and
  `unresolved_questions`; use null rather than inventing an unreported value;
- `knowledge_points`: objects with stable `id`, `content`, `category`, optional
  paper-reported `aliases`, and `source_blocks`;
- `review_and_reuse`: `coverage`, `unresolved_fields`, and evidence-bounded
  `reuse` guidance.

Each `source_blocks` entry must be an existing local block ID. Every top-level
`evidence` item additionally needs a whitespace-normalized verbatim `quote` from
that block and a `supports` target. Summaries should be semantic paraphrases, not
concatenated keyword-selected sentences. Merge only genuinely equivalent
knowledge points; retain conflicting points separately with their own anchors.

If an output contract is supplied, its required fields take precedence. Do not
add unrequested fields merely to force this shape. When the contract shape differs
from the canonical notes above, write the same semantic content to
`/app/work/notes_content.json`, including the current `case_id` and the same
`uncertainties`, and pass it with `--notes` during rendering. Record the mapping
between canonical notes and contract fields in `notes_review.json`.

Exact canonical names in the contract (`chapter_summaries`, `paper_card`,
`knowledge_points`, `review_and_reuse`) define the required mechanical scope. For
a generic contract field such as `notes`, or an intentionally narrow focus, set
the same top-level `notes_scope` in the semantic draft and separate notes file to
a non-empty subset of those four names. Do not use scope to omit fields that the
actual contract requires. Out-of-scope review checks should record their checked
not-applicable reason rather than fabricating content.

### 4. Render reusable notes from the same semantic state

```bash
python /skills/weekly-skill/scripts/notes_workflow.py render \
  --manifest /app/work/material_manifest.json \
  --draft /app/work/semantic_draft.json \
  --outline /app/work/notes_outline.json \
  --output /app/output
```

Add `--notes /app/work/notes_content.json` when using that separate canonical
file. The renderer validates source pointers and writes:

- `notes.md`: readable, editable notes in the supplied chapter order;
- `notes_index.json`: the same chapter summaries, paper card, knowledge points,
  uncertainties, normalized source anchors, and cross-chapter anchor candidates;
- `notes_review.json`: an **incomplete** review bound to the current source,
  semantic content, reviewed outline, official draft result, evidence, Markdown,
  and index hashes.

Rendering never marks semantic review as performed. A failed render invalidates
the previous final status and means the current pointers or source binding must
be corrected; do not restore stale files from another case. If only partial content is available, keep `status=partial`,
render the real work, and proceed to finalization rather than inventing content.

### 5. Conduct the actual semantic audit

Reread the saved notes, index, outline, and cited source blocks. In
`/app/output/notes_review.json`, record the checks actually performed:

- `chapter_coverage.performed` and `source_order_checked`;
- `paper_card_fields.performed`;
- `anchor_review.performed`, including claim-to-anchor fit and chapter alignment;
- `numeric_qualifier_review.performed`, covering values, units, sample sizes,
  baselines, applicability conditions, and modality;
- `conflict_review.performed`, preserving rather than erasing disagreements;
- `reuse_review.performed`, `notes_md_reread`, and `index_checked`.

Set `status` to `review_complete` only when these checks are complete and every
mechanical completeness issue has been resolved or honestly retained as partial.
When `notes_index.json` contains `cross_chapter_anchors`, set
`anchor_review.cross_chapter_anchors_reviewed=true` only after checking those
links. Do not change recorded file hashes manually. If notes content changes,
rerender and repeat the affected review.

### 6. Finalize

```bash
python /skills/weekly-skill/scripts/run.py finalize \
  --work-dir /app/work \
  --draft /app/work/semantic_draft.json \
  --output /app/output
```

The finalizer validates case identity, the original contract, evidence quotes,
chapter/knowledge-point anchors, source and content hashes, review declarations,
and required artifacts. Full success requires `notes.md`, `notes_index.json`,
`notes_review.json`, `notes_gate.json`, `result.json`, `validation.json`, and
`run_log.txt`. A genuine partial keeps the editable notes and identifies concrete
limits and takeover actions. Missing or unsafe primary artifacts cannot be
represented by supporting JSON alone.

## Never do

- Do not call keyword extraction or sentence concatenation a semantic summary.
- Do not invent metadata, citations, limitations, findings, or future work.
- Do not truncate a quote with an ellipsis and claim it is exact.
- Do not mark an unperformed review as passed or reuse another case's review.
- Do not equate a passing local schema check with scientific correctness or an
  official evaluation score.
