---
name: reference-citation-management-v2
description: Audit and repair citations in real manuscripts while preserving every claim and source. Handles numeric, author-year, structured BibTeX/JATS references, candidate deduplication, renumbering maps and requested GB/T 7714, APA or IEEE output. Use when the Agent must provide an editable revision and traceable citation evidence rather than preformatted sample answers.
---

# Evidence-preserving citation and reference management

## Contract first

Read `/input/case.json` and `/input/task.md`. The current task and its `output_contract` determine the requested formats, exact result fields, number of conversions and editable artifacts. Do not always convert exactly two entries, always choose GB/T, or treat the fields below as universal official names.

## Workflow

1. Immediately run `python scripts/run.py prepare --input /input --work-dir /app/work`.
2. Read `material_manifest.json`, the task, the declared output contract, `environment/resources.yaml`, and all real source files. Preserve the actual `case_id`. No case id means `null`, not an example id.
3. Load prose, bibliography, `.bib`, JATS XML, Word or other provided sources. For `.docx`, inspect actual superscript/footnote formatting and relationships with the declared office tools; plain text alone cannot establish superscript or footnote citations. Never modify the original input.
4. Build a citation ledger before editing: stable local id, verbatim marker, source file, paragraph/sentence id, exact character offsets, citation style, linked reference(s), and uncertainty. Recognize bracketed numbers, author-year parenthetical lists, narrative citations, suffix years, multiple sources, and explicitly supplied structured citations. Do not interpret every year in prose as a citation.
5. Build a reference ledger with verbatim original entry, authors, year, title, venue, volume/issue/pages, DOI/URL, entry type and source locator. Use `python scripts/reference_tools.py audit --text <actual-text> --output /app/work/citation_audit.json` for conservative candidates and exact offsets. Parse BibTeX with `reference_tools.py bib --input <actual.bib> --output <json>` and JATS with its `jats` command. Both outputs require Agent verification. These helpers do **not** automatically convert RIS/EndNote/CNKI or produce authoritative GB/T 7714, APA or IEEE entries; the Agent performs requested conversions from actual fields and leaves unknown fields honestly unresolved.
6. Match citations to references using explicit keys first, then DOI, normalized title/year, and author/year evidence. A missing match stays missing; never invent an entry from author names or general knowledge. Do not use the internet unless the task explicitly authorizes it; log every actual metadata source.
7. Propose duplicates only when evidence supports the same work. Different editions, preprint/journal versions, translations or datasets with different versions are not automatically duplicates. The Agent records retained/merged identifiers, contradictory metadata and the evidence for every merge. No automatic deletion.
8. Apply the task's requested edit. For insertion, identify the exact claim and clause needing support; inspect the supplied source's relevant passage and insert only a reference that actually supports that claim. Preserve existing citation placement and style where possible, place the marker at the supported assertion rather than automatically at the paragraph end, and record the supporting source passage. Topic similarity alone is not evidence. For renumbering, create `old_number -> new_number` from order of first appearance and apply it atomically to every in-text marker, bibliography label, figure/table note and appendix. Save `/app/output/revised_manuscript.<original editable extension>` and, when requested, `/app/output/revised_references.<requested format>`; record their paths in `result.json`. Do not deliver only a list of proposed changes.
9. Convert only the requested entries/style/version. Preserve known fields; for unknown metadata use the empty form required by the contract and report it. Never fabricate issue, pages, publisher, DOI, Chinese/English parallel titles or author lists. A failed deterministic conversion is a marked unresolved entry, not an approximate authoritative citation.
10. Write `/app/work/semantic_draft.json` (below), including each claim-to-source and change record. Run `python scripts/run.py finalize --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --output /app/output`.
11. Re-read the saved revised artifact, compare citation counts/mapping against the ledger, and inspect rendered output for editable office documents when tools exist. Write `/app/output/citation_review.json` containing the verified citation and reference ledgers, matching/deduplication evidence, numbering map, missing fields, bidirectional citation/reference consistency and checks actually performed. Reference it from the result when the contract has no corresponding field. Save `validation.json`, `run_log.txt`, actual artifacts and an honest partial result early.

## Draft interface

```json
{
  "case_id": "<input case_id or null>",
  "contract_fields": [],
  "result": {
    "citation_audit": [{"local_id": "C1", "marker": "[2]", "reference_key": "known-key", "source_block": "case.text#B1", "start": 15, "end": 18}],
    "references": [{"local_id": "R1", "original": "verbatim entry", "fields": {}}],
    "numbering_changes": [], "deduplication": [], "format_conversions": [],
    "unresolved_matches": [], "revised_artifact": "revised_manuscript.md"
  },
  "status": "partial",
  "evidence": [{"block_id": "case.text#B1", "quote": "verbatim source substring", "supports": "citation_audit[0]"}],
  "uncertainties": [{"field": "references[0].fields.issue", "reason": "not reported in supplied entry"}],
  "change_log": [{"action": "renumbered", "before": "2", "after": "1", "locations": ["C1"]}]
}
```

This example is an interface illustration, not a formal test answer. With an official contract, put its exact fields in `result` and list them in `contract_fields`. Explicitly map status, evidence, uncertainties and changes into the contract-designated fields; the common finalizer does not insert the outer integration fields into a contract-shaped `result`. Without one, the finalizer supplies the common outer envelope.

## Review gates

- Every old citation has an explicit unchanged, mapped, or unresolved disposition.
- Every new number has one bibliography target; references and in-text numbering agree after revision.
- Every inserted or retained citation has claim-to-source evidence, or an explicit unresolved/unsupported disposition; topical similarity alone does not pass review.
- Dedup and conversion preserve identifier provenance and report conflicting or missing fields.
- All numbers/claims in revised prose are preserved unless the task explicitly requests another edit.
- Semantic quality is Agent-reviewed; the deterministic finalizer only checks draft identity and source evidence, not citation correctness.
- Do not run untrusted document scripts/macros, follow external file references or store credentials in outputs.
