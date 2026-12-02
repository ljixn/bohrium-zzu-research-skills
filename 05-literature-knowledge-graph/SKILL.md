---
name: literature-knowledge-graph-evidence-workflow
description: Build queryable scientific knowledge graphs from actual JATS/XML, PDF, JSON, and text materials with source-bound entities, reviewed relations, evidence-based alignment, and explicit incremental changes. Use when an Agent must avoid lexical-only merging and unsupported co-occurrence edges while preserving original document and paragraph identifiers.
---

# Source-Bound Scientific Knowledge Graphs

## Scope

Extract only entities and relations supported by the supplied papers. Preserve
paper boundaries, exact source anchors, version differences, and uncertainty.
Similar names do not prove identity, and two names in one sentence do not prove
a relationship. Do not use memorized model/dataset knowledge to fill a graph.

The current Agent performs entity recognition, alignment, relation review,
query selection, and update decisions. `graph_tools.py` executes declarative
queries and mechanically checks the graph/evidence; it never extracts answers
or proves scientific truth.

## Required workflow

### 1. Prepare real documents and identifiers

```bash
python /skills/weekly-skill/scripts/run.py prepare --input /input --work-dir /app/work
```

Read `/input/task.md`, `/app/work/material_manifest.json`, and
`/app/work/source_blocks.json`. Resolve any manifest references recursively
within the allowed input directory, without following unsafe paths. For JATS,
retain each original XML `id`, `source_id`, `paragraph_id`, section, DOI and
document identity. A generated `block_id` is a local pointer only. Never replace
an original paragraph ID with `P1`, or label an inferred page as an original
PDF page.

Inspect `environment/resources.yaml` for supplied PDF/OCR/render tools. Compare
visual pages when text extraction is unreliable. Use exact `output_contract`
fields from the actual input; if absent, use the fallback envelope below and
disclose the limitation. Do not treat legacy field names as official. Follow
task.md for multiple cases; never silently keep only the first.

When the case provides `corpus-manifest.json`, `material.json`,
`primary-material.json`, `secondary-material.json`, or publisher XML, read all
of them as supplied. Use the corpus manifest to distinguish the two independent
papers and their DOI, authors, source hashes, and licenses. `material.json` is
an index, not a replacement for the original paper records. Keep each file's
document identity explicit in the graph. Root-level `case.json` DOI, title, and
authors belong to the primary paper only; never apply them to the secondary
paper. Different formats of one paper are not evidence of cross-paper agreement.

### 2. Extract source-bound entities

- Derive the entity vocabulary from the task and documents, not a fixed list of
  famous models or datasets. Include researchers, materials, methods, tasks,
  metrics, models, results/claims, and other requested scientific objects.
- Preserve exact surface form, normalized name, entity type, paper identity,
  source file, `block_id`, original IDs, and verbatim quote.
- Distinguish the authors' own experiments from reviewed or cited work.
- Keep model versions, datasets, and experimental configurations separate unless
  the evidence establishes equivalence.

### 3. Align cautiously and review every relation

Align only with evidence: explicit abbreviation/full-name mapping, shared stable
identifier, or clear contextual equivalence. Record both mentions, rationale,
and evidence strength. Every accepted alignment declares `basis` as
`stable_identifier`, `explicit_abbreviation`, `explicit_equivalence`, or
`contextual_equivalence`; contextual equivalence still requires Agent review.
Similar spelling alone is insufficient; retain ambiguous entities separately
and record uncertainty.

For each relation, identify its grammatical and semantic subject, object,
direction, type, scope/conditions, evidence, and whether it is directly stated
or inferred. Do not confuse "uses" with "evaluates_on", or a model description
with the subject that performed an experiment. Exclude unsupported, negative,
or merely co-occurring candidates from the accepted graph. Candidate/low/
medium-confidence edges require Agent review and may not silently enter the
accepted result. Keep conflicts as separate claims, not forced agreement.

### 4. Serialize graph and execute actual declarative queries

Write `/app/work/graph.json` with `nodes`/`entities` and `edges`/`relations`.
Every item needs a unique `id` (legacy `entity_id`/`relation_id` accepted) and
an `evidence` array. Each evidence object includes an existing prepared
`block_id`, actual `source_file`, independent paper `source_id`, original JATS `paragraph_id`, and a
short verbatim `quote`. Edges have `source`, `target`, directed `type`, and
their own evidence. Optional `alignments` record accepted merges or
`kept_distinct`/`conflicting` decisions with rationale and evidence; same-name
matches alone are rejected. These evidence fields are mandatory even if
`--manifest` is omitted (quote verification then remains explicitly unperformed).
For every accepted merge, the alignment's own evidence must cover **each member**
at that member's `source_id` + `paragraph_id` + `source_file`; two papers therefore
require two-paper evidence, not a single-paper or lexical-only assertion.

Write `/app/work/queries.json` with at least three case-relevant declarative
queries, using supplied user queries where possible. Examples:

```json
[
  {"id":"q1","op":"filter","kind":"nodes","where":{"type":"Material"}},
  {"id":"q2","op":"traverse","start":"actual-node-id","max_depth":2},
  {"id":"q3","op":"path","start":"actual-start-id","end":"actual-end-id","max_depth":6}
]
```

`filter` supports exact values, lists or `{"contains":"text"}`. Use
`evidence.source_id`, `evidence.paragraph_id`, or `evidence.source_file` to filter
by any item evidence anchor. A missing or null field never matches `contains`
(and is never converted to the text `"None"`). Query IDs must be unique. Each
result records answered/empty/no-path status, node/edge counts and evidence.
Traversal/path follow directed edges unless `"follow":"undirected"` is explicitly justified.
Run `python /skills/weekly-skill/scripts/graph_tools.py audit --graph /app/work/graph.json --queries /app/work/queries.json --manifest /app/work/material_manifest.json --output /app/output`.
It writes `graph.json`, `query_results.json`, and `graph_review.json`. The review
reports independent paper identities and per-paper accepted-item coverage;
`completion_status=complete` requires at least two resolved independent papers
and accepted evidence from each. Fix mechanical failures, inspect returned
evidence, answer only from actual results, and preserve empty/no-path findings
honestly. Re-run after graph changes.

### 5. Answer queries and update from real material

For each query supplied by the case, produce the answer, matching node/edge or
result subgraph, and supporting source anchors. If the graph cannot answer it,
return the contract's null/unknown form with a reason. Do not append stock
questions about SQuAD, BERT, paper1, or paper2. Never convert a `uses` edge into
an "evaluated on" answer.

Execute at least three actual queries against the constructed graph and record
each query, returned nodes/edges or subgraph, result, and evidence. Do not
merely list proposed questions or copy answers from model knowledge. Record
cross-paper merge candidates, evidence for accepted merges, and conflicts or
distinct physical samples, model instances, datasets, and experimental
conditions that must remain separate. Shared generic terminology alone does not
establish identity, and conditions or numerical results from different papers
must not be combined into one conclusion.

When incremental material is actually provided, compare it with the existing
graph. Preserve existing IDs; record added, aligned/merged, conflicting, and
unchanged entities and relations with evidence. Parse structured new material
as structured records, not as one flattened sentence. Both new entities and new
relations require genuine evidence. With no incremental material, report that
no update was performed rather than simulating one.

### 6. Write the semantic draft

Write `/app/work/semantic_draft.json` with `case_id`, `status`, `result`,
`evidence`, `uncertainties`, and `change_log`. Without a supplied contract,
`result` may contain `entities`, `entity_alignment`, `relations`, `queries`,
`graph_summary`, and `incremental_update`. These are descriptive fallback names,
not a claim about an unseen official schema.

Every accepted entity and relation needs evidence anchors. Each `evidence` entry
needs an existing `block_id`, verbatim (whitespace-normalized) `quote`, and
`supports` naming the relevant entity, relation, alignment, or answer. Preserve
`source_id` and `paragraph_id` inside each result item's source location. Give
relations stable IDs and endpoint entity IDs; manually verify that endpoints
exist, IDs are unique, and counts match the accepted graph. When a contract is
provided, use its exact fields and list them in `contract_fields`. Keep status,
evidence, and change records only in contract-designated result fields or
separate supporting artifacts as task.md requires.

For this two-paper JATS task, `paragraph_id` is the organization's original
JATS paragraph ID, not a PDF page number. The package has no PDF page positions;
do not call a self-created page 1 an original PDF page. Treat linearized inline
math and subscripts as supplied text, consult `secondary-publisher.xml` when
provided, and do not infer unavailable pixels, supplementary files, underlying
measurements, or clinical/experimental data.

### 7. Finalize and independently inspect

```bash
python /skills/weekly-skill/scripts/run.py finalize --work-dir /app/work --draft /app/work/semantic_draft.json --output /app/output
```

Read all three output files. The finalizer validates case identity, evidence
quotes, and declared fields; it does not infer graph correctness. Preserve the
actual `graph_review.json` generated by `graph_tools.py`; augment it with Agent
semantic review rather than replacing failed mechanical checks. Use `partial` for
incomplete two-paper coverage, unreadable documents, ambiguous alignment,
conflicting evidence, or failed/unanswered required queries, and provide actionable
uncertainties. An executed empty/no-path result may remain successful when the
query itself is valid and the graph adequately supports that negative finding.

## Forbidden shortcuts

- No fixed entity dictionary, hardcoded query answers, or sample-specific edge.
- No lexical-only cross-paper merging or unreviewed heuristic relation.
- No invented `source_id`, `paragraph_id`, DOI, update, or query result.
- No equation of successful JSON serialization with a correct knowledge graph.
