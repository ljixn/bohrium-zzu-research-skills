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
JATS `sec/title` titles, nesting, order and section IDs are inherited. Plain/PDF
numbered, named, Markdown and TeX headings are conservative candidates only; they
do not establish semantic structure or multi-column reading order. Give every
`unassigned_blocks` object a reason and a final `frontmatter`, `references`,
`excluded`, or `unresolved` disposition for v1 full success; `requires_review`
keeps the result partial. Legacy `unassigned_block_ids` remains available.
A local `block_id` is only a pointer; preserve supplied `source_id`,
`paragraph_id`, page, figure/table, and document identifiers.

Inspect `environment/resources.yaml` for extraction/render tools. PDF extraction
falls back from failed/unavailable/empty `pdftotext` output to `pypdf` and `fitz`.
Check `needs_ocr`, `parse_status`, and `text_quality`. When PDF text is empty, out
of order, or visually doubtful, inspect real pages and OCR output before
summarizing. Do not claim OCR, visual review, column recovery, or scientific
verification that was not performed.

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
- `knowledge_points`: objects with stable `id`, `content`, `category` and
  `source_blocks`, plus the optional v1 fields documented below;
- `review_and_reuse`: `coverage`, `unresolved_fields`, and evidence-bounded
  `reuse` guidance.

Knowledge-point field dictionary:

| Field | Required type and boundary |
| --- | --- |
| `canonical_term` | Optional non-empty string containing the Agent-selected preferred term |
| `aliases` | Optional array of non-empty strings containing alternative names |
| `abbreviations` | Optional array of non-empty strings containing abbreviations |
| `conditions` | Optional string or null recording applicability conditions |
| `conflicts_with` | Optional array of non-empty KP ID strings; every referenced ID must exist |

Do not force old category values to change. For new notes prefer `concept`, `variable`,
`method`, `condition`, `finding`, `limitation`, `conflict`, or `other` when they fit;
legacy values such as `method_condition` remain valid. Normalization supports lookup,
not a scientific identity claim.

Each `source_blocks` entry must be an existing local block ID. Every top-level
`evidence` item additionally needs a whitespace-normalized verbatim `quote` from
that block and a `supports` target. Summaries should be semantic paraphrases, not
concatenated keyword-selected sentences. Merge only genuinely equivalent
knowledge points; retain conflicting points separately with their own anchors.

For explicit claim-level binding, set top-level `claim_evidence_version` to
`claim-evidence/v1` and add canonical `claims`. Each claim requires a unique
`claim_id`, real canonical `target`, non-empty `text`, `statement_type` of
`reported`, `agent_synthesis`, `conflict`, or `unresolved`, nullable `conditions`,
and `evidence_ids`. Each v1 evidence record requires a unique `evidence_id` and a
non-empty `supports` string or string array containing target paths such as
`paper_card.data` and/or `claim:<id>` links. Keep claim-to-evidence and
evidence-to-claim links reciprocal. Every chapter summary, knowledge point and
non-empty card core field (including non-empty `unresolved_questions`) needs a
corresponding claim for full success, and every claim needs evidence. Empty or
unreported fields remain null/empty with their unresolved/uncertainty explanation;
do not invent claims to fill them. Drafts without the version field keep legacy
behavior.

When v1 is enabled, `render` also writes two mechanical aids into
`notes_review.json`:

- `coverage_matrix`: every chapter, paper-card field and knowledge-point `target`
  with its `claim_ids`, `coverage` state (`covered`, `missing_claim`,
  `empty_field_no_claim_required`), claims lacking evidence, and an
  `unassigned_disposition` summary (counts by disposition plus remaining
  `requires_review` block IDs). It is bound by `coverage_matrix_sha256`; do not
  edit it after rendering.
- `semantic_audit_candidates`: for each claim, its `claim_text`, `conditions` and
  linked evidence quotes, plus candidate numeric values, percentages, scientific
  notation, common units, English and Chinese negation/modality/qualifier tokens
  and the token differences in both directions. Every entry carries
  `requires_agent_review: true` and `automatic_verdict:
  none_candidate_hints_only`. Token mismatches are **hints only, never automatic
  errors**: spelled-out numbers, paraphrase, synonyms and valid conditions must be
  judged by the Agent against the quoted source.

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

- `notes.md`: readable, editable notes in the supplied chapter order; v1 includes
  a Claims and evidence section with target, text, conditions, type, quotes and locations;
- `notes_index.json`: the same chapter summaries, paper card, knowledge points,
  uncertainties, normalized source anchors, and cross-chapter anchor candidates;
  v1 also retains complete claims and evidence records;
- `notes_review.json`: an **incomplete** review bound to the current source,
  semantic content, reviewed outline, official draft result, evidence, Markdown,
  and index hashes.

The index also contains `knowledge_point_audit` and `term_index`. Duplicate candidates
are pairs with identical case-folded/whitespace-normalized content or a shared canonical
term, alias, or abbreviation. Conflict candidates come only from explicit
`conflicts_with` declarations. Both are review hints: the renderer never merges,
deletes, or adjudicates knowledge points. The term index maps normalized terms to KP
IDs and retains original spellings/field occurrences. Finalization rejects a stale
term index or audit that no longer matches current content.

Search the existing records without creating scientific content:

```bash
python /skills/weekly-skill/scripts/notes_workflow.py search \
  --index /app/output/notes_index.json --query "calibration" --limit 50
```

`--index` is required. Supply a non-empty `--query` or at least one of `--category`,
`--claim-id`, `--chapter-id`, and `--source-file`. Query performs case-folded substring
matching over KP content/canonical terms/aliases/abbreviations, claim text, and chapter
title/summary/key points. The named filters are case-folded exact matches and can be
combined. `--limit` defaults to 50 and must be positive. Each result contains existing
`type`, `id`, `text`, category or target, evidence IDs, source block IDs and any existing
locations. No match prints `[]` and exits 0; malformed indexes, nonpositive limits, or
missing filters exit 2.

The development-only fair comparison protocol and tools live outside this package in
`../benchmark/`. They separate note quality from end-to-end parsing and require the same
paper/frozen extracted text, model/decoding/budget, and at least three repetitions.
`compare.py` computes structural deltas and declared run metadata only; use the blank
human assessment template for actual anchor fit and numeric/qualifier errors. It does
not assess semantic correctness or promise an official score. A formal clean package
omits `benchmark/`, `tests/`, and `runs/`.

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

For v1 drafts, `notes_review.json` also opens an empty `claim_reviews` array that
the Agent must fill, one entry per claim, with `claim_id`, `status`
(`reviewed` or `issue_retained`), `evidence_fit` (`supported`, `partial`,
`unsupported`), `numeric_qualifier_checked` (bool), `conditions_checked` (bool)
and an `issues` array. A draft claiming `status=success` finalizes only when every
claim has exactly one review (no missing, duplicate or unknown `claim_id`) with
`status=reviewed`, `evidence_fit=supported`, and both checked flags true. Missing
entries, unknown IDs or honestly retained issues lower the result to `partial`; a
structurally broken `claim_reviews` value (not an array, non-object entries,
missing `claim_id`, non-array `issues`) is fatal. Legacy drafts without the
version field are not subject to this gate. Record issues that remain open instead
of pretending they do not exist; after fixing content, rerender and redo the
affected claim reviews.

### 5b. Long documents: batches and shard merging

Use the source-only batching helpers when one context cannot hold the whole
document. `batches` requires `outline.status=reviewed` with matching `case_id` and
source hash, follows outline plus source order, splits a chapter across several
batches when needed (default `--max-blocks 12`), never repeats a block ID, and
writes `notes_batches/batch_plan.json` plus `batch_001.json`… containing complete
source blocks and batch metadata. It never produces a scientific summary.

```bash
python /skills/weekly-skill/scripts/notes_workflow.py batches \
  --manifest /app/work/material_manifest.json \
  --outline /app/work/notes_outline.json \
  --work-dir /app/work --max-blocks 12
```

The Agent reads each batch and writes `batch_NNN.shard.json` next to the plan
(matching `case_id`, `source_blocks_sha256`, `outline_sha256`, `batch_id`; content
in `result.chapter_summaries` / `result.claims`, optional
`result.knowledge_points`, optional top-level `evidence` / `uncertainties` /
`change_log`). Then merge:

```bash
python /skills/weekly-skill/scripts/notes_workflow.py merge-shards \
  --skeleton /app/work/semantic_draft.json \
  --batch-plan /app/work/notes_batches/batch_plan.json \
  --output /app/work/semantic_draft.merged.json
```

Merging is concatenation only. It deep-copies the skeleton, preserves the
skeleton's `paper_card`, `review_and_reuse`, `notes_scope`, `contract_fields`,
`claim_evidence_version` and contract shape, appends shard collections in plan
order, and fails on duplicate `chapter_id`/`claim_id`/`evidence_id`/knowledge-point
IDs or shard case/hash/batch mismatches. Missing shards still yield the real
merged content but force `status=partial` with a `missing_batch_ids` uncertainty;
a complete merge keeps the skeleton status and never promotes it to `success`.
After merging, render, perform the actual Agent review (including v1
`claim_reviews`) and finalize as usual. If the official output contract differs
from the canonical draft shape, merge into a canonical draft and adapt the
contract fields yourself, or supply the canonical file with `--notes`; do not
fabricate compatibility.

Under a limited window (for example about 900 seconds with at most 24 internal
model requests), first write and finalize an honest `status=partial` checkpoint,
then run batches, read the shards, merge, and finally render plus complete the
real claim-by-claim review before finalizing again. Keep concrete gaps
(documented `missing_batch_ids`, retained claim issues, unfinished checks) rather
than inventing reviews or promoting status.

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
the v1 per-claim `claim_reviews` gate, and required artifacts. Full success requires `notes.md`, `notes_index.json`,
`notes_review.json`, `notes_gate.json`, `result.json`, `validation.json`, and
`run_log.txt`. A genuine partial keeps the editable notes and identifies concrete
limits and takeover actions. Missing or unsafe primary artifacts cannot be
represented by supporting JSON alone.

## Never do

- Do not call keyword extraction or sentence concatenation a semantic summary.
- Do not invent metadata, citations, limitations, findings, or future work.
- Do not truncate a quote with an ellipsis and claim it is exact.
- Do not mark an unperformed review as passed or reuse another case's review.
- Do not treat semantic audit token candidates as automatic errors, or fill
  `claim_reviews` without actually checking each claim's evidence, numbers,
  units, qualifiers, modality and conditions.
- Do not treat `merge-shards` as summarization or as review: merging never
  changes the skeleton status into `success` and never replaces rendering and
  semantic review.
- Do not equate a passing local schema check with scientific correctness or an
  official evaluation score.
