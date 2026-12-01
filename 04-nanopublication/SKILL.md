---
name: nanopublication-evidence-audit-v3
description: Create machine-readable, atomic scientific assertions with minimally sufficient evidence and complete provenance from actual supplied literature. Use when an Agent must separate claims, bind each to genuine support, distinguish direct evidence from inference, and report conflicts rather than blindly splitting sentences.
---

# Evidence-Bound Nanopublication

## Purpose

Transform the requested research claims into small, independently assessable
assertions linked to exact evidence and provenance. Preserve the original
subject, relation direction, conditions, modality, and uncertainty. A sentence
fragment is not automatically an assertion, and co-occurrence is not evidence
of a causal relation.

The current Agent performs semantic decomposition and scientific review. The
scripts discover real materials and check the integration envelope; they do not
invent assertions, identifiers, or publication metadata.

## Workflow

### 1. Read the actual case and material

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

Read `/input/task.md`, `/app/work/material_manifest.json`, and
`/app/work/source_blocks.json`. Determine the exact `output_contract` from this
input. If absent, use the fallback envelope below and disclose that fact.
Never reuse a legacy field list as if it were official. Follow task.md for all
cases; do not silently discard multiple cases.

Use `environment/resources.yaml` to find available PDF/OCR/rendering tools.
Inspect page images for missing or scrambled text. Preserve real `source_id`,
`paragraph_id`, page, figure/table, DOI and version. A generated `block_id` is
only a local pointer.

### 2. Establish provenance before making claims

Record title, authors, venue, year, DOI or other identifiers, source version,
material file and its SHA-256 when supplied. The audit requires explicit `title`,
`authors`, `year`, `doi`, `version`, and `source_file` keys. Use null/not-reported
only when the source genuinely does not supply the value. `source_file` must
match each cited evidence document; available title/author metadata must agree
with that document. For multiple cited documents, use
`provenance.documents: [...]` with one complete record per `source_file`.
Do not fill metadata from memory, an assumed topic, or a plausible citation format.

### 3. Decompose semantically, not mechanically

For each requested result:

1. Identify the complete subject and predicate, including negation and hedging.
2. Split only when each resulting proposition can be judged independently.
   Do not split on every `and`, `but`, comma, or `while`.
3. Resolve pronouns from context, or leave the candidate unresolved with an
   explanation. Never create an assertion with an ambiguous substitute subject.
4. Retain experimental group, comparator, dose, time, sample, environmental
   conditions, numerical tolerance, and causal versus correlational language.
5. Give every assertion a stable local ID and an allowed type from the actual
   contract. Do not invent a globally meaningful identifier without a basis.
   Record the controlled-vocabulary mapping or state why no mapping is given.
   Do not infer a real-world predicate from a locally invented type name.

### 4. Bind minimal sufficient evidence

For every assertion, cite the smallest source excerpt(s) that support the whole
claim, not merely one keyword. If multiple passages or a table plus text are
needed, bind all of them and explain why. Record direct evidence separately from
indirect inference or background. Background-only evidence is never direct
support and prevents acceptance. An assertion with only indirect/inference
evidence must explicitly set `support_type: "inference"` (or an equivalent
inference marker); it must not be labelled a direct reported result. Unsupported
candidates stay out of the accepted assertion set and appear in
uncertainties/review notes.

Check subject swapping, relation reversal, numerical mismatch, lost qualifiers,
overly broad assertions, and evidence that actually contradicts the claim.
Do not fabricate RDF/Trusty URIs, nanopublication identifiers, signatures, or
serialization validation. If the task requests RDF, use only its stated syntax
and namespaces, and report any unavailable identifier-minting or signing step.

### 5. Write and finalize the draft

Write `/app/work/semantic_draft.json` with `case_id`, `status`, `result`,
`evidence`, `uncertainties`, and `change_log`. Without a supplied contract,
`result` may contain `assertions`, `evidence`, `provenance`, and `quality_check`.
Each assertion must include a faithful natural-language statement, non-empty
`subject`, `predicate`, and `object`, an explicit `qualifiers`/`conditions`/`scope`
field (empty only when no condition applies), type, evidence IDs, original source
anchors, and review status. Include an explanatory `confidence_rationale`; a bare
number or `high`/`low` rating is not a rationale. Each
`evidence` item must have a real `block_id`, exact `quote`, and `supports`
describing the assertion/evidence it supports. Prefer explicit `assertion_id`
and `evidence_id` on each evidence record; one evidence ID cannot be silently
reused by an unrelated assertion. An evidence ID in `result` must have its own
exact `quote`, not only an unlocated block ID. Record direct and inferred
evidence separately. Record real conflicts in `quality_check.conflicts` with
`assertion_ids`, relevant `evidence_ids`, and `description`; keep different
samples, sources and conditions distinct rather than merging their results.
Keep every rejected candidate with its original `statement` (or `candidate`) and
an explicit `reason`; do not discard rejected work from partial exports.
When both the draft envelope and `result.evidence` contain the same binding,
their block, exact quote and relation must agree; they need not duplicate the
record with different content. Evidence linked to an assertion through
`assertions-json` still needs an explicit `assertion_id` binding and exact quote.

With a supplied contract, use its exact fields and list them in
`contract_fields`. Status/evidence/change metadata belongs only in designated
result fields or separate supporting artifacts as task.md requires. Then run:

```bash
python /skills/weekly-skill/scripts/nanopub_audit.py --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --output /app/output --finalize
```

The finalizer checks case identity, source quotes and required field presence;
it cannot judge atomicity or scientific support. Perform that review yourself.
Use `partial` and actionable uncertainties for unreadable, conflicting, or
unresolved material. Do not mark a run successful solely because JSON parsed.
Save `/app/output/assertion_review.json` with actual atomicity, subject,
relation-direction, qualifier, evidence-sufficiency, provenance and conflict
checks, plus rejected candidates. Include confidence rationale for every
assertion, never a bare confidence number. If a machine-readable export beyond
JSON is requested, write and parse it with the tools actually available and
record the genuine validation outcome. Do not fabricate the 20-assertion sample
or claim that one was produced; when useful for public reuse, document only
actual synthetic interface examples in the README.

The audit also writes reusable `/app/output/nanopublications.json`, resolves
assertion evidence IDs to verbatim source quotes and actual locators, and rejects
unknown/missing evidence. It records confidence rationale and provenance gaps;
mechanical checks do not prove scientific atomicity. With a different official
field name, supply the actual assertion array through `--assertions-json` rather
than changing the official result schema. Likewise, use `--evidence-json`,
`--provenance-json`, `--quality-json` and `--rejected-json` when the actual
contract stores those records under different field names. These explicit
files supplement validation only; the original result must still retain every
contract-required field. Repair issues and rerun, or use `--allow-partial` to
preserve a clearly labelled partial result; errors still return nonzero and the
accepted count cannot remain successful. Missing/malformed drafts or auxiliary
audit JSON return exit 2, write failed `assertion_review.json` and
`nanopublications.json`, and invalidate an older successful final result instead
of tracing back or leaving stale success. Never use a passing local audit as
evidence of a validated RDF URI or Trusty signature.

## Output review

- Every accepted assertion is independently assessable and fully qualified.
- Evidence is exact, minimally sufficient, and genuinely supports the assertion.
- Provenance comes only from supplied materials; no invented authors or IDs.
- Direct reports, indirect inferences, rejected candidates, and conflicts differ.
- Machine-readable exports and claimed validations actually exist and are checked.
