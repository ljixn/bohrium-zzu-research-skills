---
name: literature-translation-coverage-workflow-v3
description: Translate real scientific literature into source-aligned bilingual output with a maintained glossary, protected technical content, and explicit review of uncertainty. Use when an Agent receives case.json, task.md, and literature materials and must produce a complete, verifiable translation rather than a summary or a prewritten sample answer.
---

# Evidence-Aligned Scientific Translation

## Scope

Translate the requested document, preserving its argument, qualifiers, paragraph
boundaries, terminology, formulas, numerical values, units, figure/table labels,
and citation markers. The source material, not a domain label or memory, is the
authority. Do not summarize, correct the science, or add explanatory claims.

The current Agent performs the translation. The bundled Python tools only prepare
source material and check the integration envelope; they do not translate text.

## Required workflow

### 1. Prepare the actual input

From this skill directory, run:

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

Read `/app/work/material_manifest.json`, `/app/work/source_blocks.json`, and the
original `/input/task.md`. Inspect `environment/resources.yaml` for the supplied
PDF, OCR, rendering, and scientific tools. Use those tools when the text layer
is missing, garbled, or inconsistent with the page image.

Immediately copy the required `output_contract` from the actual case/task into
your work notes. If it is absent, use the fallback envelope below and explicitly
record that the exact official field names were not available. Never substitute
the old challenge's field names for an unseen contract. If several independent
cases are supplied, follow task.md for each; never silently discard all but one.
Write an early partial draft and editable translation after the first verified
segment batch, then update them incrementally so an incomplete run never loses
all completed work.

### 2. Establish coverage and terminology

- Inventory every source block in scope, including titles, captions, table
  headings, footnotes, formulas, and reference markers requested by task.md.
- Build an explicit source-block to output-segment coverage ledger before
  translating. After writing, re-read the output and reconcile every source
  block as translated, intentionally excluded with a task-based reason, or
  unresolved; count mismatches and unexplained omissions are failures.
- For a scoped ledger, write `/app/work/coverage.json` as `{"blocks": [...]}`.
  Include **every** manifest block, with `block_id` and `disposition`:
  `translate`, `excluded`, or `unresolved`. Each exclusion needs `reason` and
  `task_basis` quoting or precisely identifying the actual task.md scope. An
  unresolved block needs its reason and makes the result partial. Never delete
  a block from the manifest to hide it, and do not exclude bibliography,
  captions, tables or other material merely for convenience.
- Keep each supplied `block_id`, `source_id`, `paragraph_id`, `segment_id`, and
  `page`. Generated `block_id` values are local pointers, not original IDs.
- Compare page images with extraction before joining cross-page or multi-column
  text. Keep a separate uncertainty for unreadable or disputed text.
- Build a glossary from source occurrences and any supplied terminology table.
  Record source term, preferred target term, context, first occurrence, and any
  genuine ambiguity. Do not translate established names or citation identifiers
  merely because they look translatable.

### 3. Translate and review in bounded passes

Carry the glossary and necessary adjacent context through each batch. Translate
every segment, including its negation, modality, conditions, comparisons, and
limitations. Keep scientific symbols and formulas verbatim unless task.md
explicitly asks for another representation. Preserve all numbers, signs,
decimal precision, units, ranges, percentages, references, and table/figure
numbers; then review them in both source and target.

Reconcile the glossary across title, abstract, body, captions, and conclusions.
Where task.md requires it, preserve the English terminology list and required
bilingual terminology fields rather than substituting a source/target glossary.
Do not blindly replace substrings inside formulas, URLs, author names, or
identifiers. For mixed-language text, state what remains untranslated and why.
Save an editable bilingual `/app/output/translation.md` with stable segment IDs
and source/target alignment. Preserve the requested editable source format or
paired editable output when specified; Markdown alone is not a replacement for
a required Word/Office artifact. Office deliverables need genuine rendered
PDF/PNG previews. In `/app/output/translation_review.json`, record
the actual coverage reconciliation and per-segment checks of negation,
qualifiers, numbers, units, formulas, citations and glossary consistency. A
prose assertion that content was reviewed is not a substitute for these checks;
mark only checks actually performed as passed. Do not count draft-only
`protected_content_check` text as machine verification of protected tokens.
The mechanical audit preserves Unicode minus, super/subscripts, Greek and math
symbols, delimited and plain equations, °C/℃ and common Unicode units. It also
rejects target-added numbers and numeric super/subscripts. Preserve these tokens
verbatim unless the actual task explicitly licenses a reviewed representation.

### 4. Write the semantic draft

Write `/app/work/semantic_draft.json` as valid UTF-8 JSON. It is new semantic
work, not an output copied from `examples/`.

Without a supplied output contract, use:

```json
{
  "case_id": "the exact input case_id, or null",
  "status": "success",
  "semantic_checks": {
    "coverage": "every prepared block reconciled with the actual coverage ledger",
    "meaning": "Agent reviewed every translated segment against its source",
    "protected_content": "Agent reviewed numbers, formulas, units, citations and identifiers"
  },
  "result": {
    "source_language": "detected or supplied language",
    "target_language": "requested language",
    "segments": [{
      "block_id": "an actual manifest block_id",
      "source_id": "original ID or null",
      "paragraph_id": "original paragraph ID or null",
      "source_text": "verbatim source segment",
      "translation": "the new complete translation",
      "protected_content_check": "numbers, formulas, units and citations reviewed"
    }],
    "glossary": [{"term": "source term", "translation": "consistent target term",
                  "basis": "source occurrence or supplied glossary",
                  "variant_blocks": {"actual-source-block-id": "reason for a reviewed intentional exception, only if needed"}}],
    "review": {"untranslated_or_uncertain_segments": [],
               "coverage_review": "describe checked source coverage"}
  },
  "evidence": [{"block_id": "actual manifest block_id", "quote": "exact source excerpt",
               "supports": "segment identity and translation basis"}],
  "uncertainties": [],
  "change_log": [{"action": "translated_and_reviewed", "basis": "actual input blocks"}]
}
```

When an output contract exists, make `result` contain exactly its required
content fields and set `contract_fields` to the declared field list. Put `case_id`
first; the finalizer will preserve it. Put status, evidence, uncertainty and
change records only in contract-designated result fields or separate supporting
artifacts, as task.md requires. Do not invent extra contract keys.
Do not assume that the draft envelope is automatically preserved in a
contract-shaped result: explicitly map required status, sources, uncertainty
and changes to contract-designated fields, or retain the transparent envelope
and supporting artifacts when no exact mapping is given. Document this choice
in the review artifact.

### 5. Finalize and inspect

```bash
python /skills/weekly-skill/scripts/translation_audit.py --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --coverage-json /app/work/coverage.json --output /app/output --finalize
```

The audit covers **every source block in the prepared scope**, not only paragraphs
convenient for translation. It checks real block IDs, optional `source_text`
fidelity, duplicate/missing/empty translations, numbers, math, citations,
cross-references, units, URLs/DOIs, plus the glossary chosen form in each affected
segment. For a deliberate terminology variant, `variant_blocks` must name every
actual affected source block and explain its reviewed exception. Unexplained
glossary mismatches are blocking errors, not optional warnings. If a contract stores alignment in a different field, provide the same
array through `--segments-json /app/work/segments.json`; do not change official
result field names merely to use the fallback `segments` key. Never remove
intentional exclusions from the prepared source inventory. Supply the complete
ledger above using `--coverage-json /app/work/coverage.json`; without it every
prepared block is required. This lets a supplied glossary, existing reference
translation or other auxiliary metadata remain traceable without being
misreported as an omitted paragraph. Exclusion reasons still require Agent
review; the script cannot decide task scope or scientific fidelity.

Audit glossary data under the actual declared alias, including `glossary`,
`terminology`, `terminology_table`, `bilingual_terminology`, `term_mapping`, and
the other aliases accepted by the script. Parallel contract arrays
`english_terms`/`chinese_terms` or `source_terms`/`target_terms` are aligned by
index and must have equal lengths. Entry aliases include `english_term`,
`source_term`, `chinese_term`, `target_term`, and `preferred_translation`.
Matching is literal and case-insensitive with ASCII word edges, so glossary term
`cat` does not match `Catalyst`; Chinese phrases remain matchable in continuous
text. `translation_review.json` preserves Agent `semantic_checks` from the draft
or a pre-existing Agent review while replacing only the mechanical audit.

Read `result.json`, `validation.json`, and `run_log.txt`. The finalizer checks
case identity, evidence anchors, normalized source quotes, and declared fields.
It cannot judge translation fidelity: the Agent must reread every segment.
Use `partial` with actionable uncertainties if any requested passage remains
unreadable or unresolved. Never call a partial translation successful.

When the audit reports omissions, fix them and rerun. Only use `--allow-partial`
when saving genuinely incomplete work; it changes status to `partial` and adds
each limitation. Missing/malformed drafts, segment files or coverage ledgers
return exit 2 and write a failed review; with `--finalize`, or when an older
successful final result exists, they also invalidate that stale success. Other
blocking errors return nonzero; `--allow-partial` can retain a final `partial`
result but never turns it into success. The saved `translation.md`,
`glossary.csv`, and `translation_review.json` are actual output artifacts, not
optional narrative.
Localized citation punctuation and translated labels such as `Figure` → `图`
are warnings for Agent review rather than automatic failures; the Agent must
confirm their numeric keys and referents. Numbers, formulas, units and coverage
omissions remain blocking mechanical errors.

## Validation checklist

- Source and translation segment counts and identities cover the requested scope.
- No existing translation from an input example is passed off as new work.
- Technical content is checked token by token; omissions are listed, not hidden.
- Terminology is consistent, with intentional variants explained.
- Quotes used as evidence are exact substrings of the identified source blocks.
- Only real output artifacts and review records are claimed in `change_log`.
