#!/usr/bin/env python3
"""Check saved prose, source-bound claims, gaps, contributions and comparison rows."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / "common"
if not COMMON.is_dir():
    COMMON = ROOT.parent / "common"
sys.path.insert(0, str(COMMON))
from citations import find_citations
from materials import quote_in_sources

DIMENSIONS = {"problem", "method", "data", "assumptions", "evaluation", "limitations"}
CLAIM_TYPES = {"external_work", "comparison", "gap", "contribution", "synthesis", "limitation"}


def source_map(path):
    if not path:
        return None
    value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    mapping = {block.get("block_id"): block for block in value.get("inline_blocks", [])}
    for material in value.get("materials", []):
        for block in material.get("blocks", []):
            enriched = dict(block)
            enriched.setdefault("source_file", material.get("path"))
            if material.get("document_id") is not None:
                enriched.setdefault("document_id", material.get("document_id"))
            mapping[enriched.get("block_id")] = enriched
    return mapping


def check_evidence(items, blocks, label, errors):
    if not isinstance(items, list) or not items:
        errors.append(label + " lacks verbatim source evidence")
        return
    for item in items:
        if not isinstance(item, dict) or not item.get("block_id") or not item.get("quote"):
            errors.append(label + " evidence lacks block_id/quote")
        elif blocks is not None:
            block = blocks.get(item["block_id"])
            if block is None:
                errors.append(label + " has an unknown evidence block_id")
            elif not quote_in_sources(item["quote"], {item["block_id"]: block}):
                errors.append(label + " evidence quote is not in its actual source block")


def valid_index(value, claims):
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(claims)


def check_citation(claim, excerpt, resolved, label, errors):
    citation = claim.get("citation")
    if not isinstance(citation, str) or not citation:
        errors.append(label + " requires an actual supplied string citation")
        return
    if not isinstance(excerpt, str) or citation not in excerpt:
        errors.append(label + " citation does not occur in its manuscript excerpt")
    elif citation not in resolved:
        errors.append(label + " citation is not resolved by the supplied reference ledger")
    elif not any(item["text"] == citation for item in find_citations(excerpt)):
        errors.append(label + " citation is not a recognized numeric or author-year marker")


def current_manuscript_blocks(ledger, blocks, claims, errors):
    """Resolve the Agent's declared current-manuscript set to prepared blocks."""
    if not any(isinstance(claim, dict) and claim.get("claim_type") == "contribution"
               for claim in claims):
        return set()
    declaration = ledger.get("current_manuscript")
    if not isinstance(declaration, dict) or not isinstance(declaration.get("block_ids"), list) \
            or not declaration.get("block_ids"):
        errors.append("contribution review requires current_manuscript.block_ids from prepared source_blocks")
        return set()
    identifiers = declaration["block_ids"]
    if (any(not isinstance(item, str) or not item for item in identifiers)
            or len(set(identifiers)) != len(identifiers)):
        errors.append("current_manuscript.block_ids must be unique non-empty strings")
        return set()
    if blocks is None:
        errors.append("current-manuscript contribution binding requires --source-blocks")
        return set()
    selectors = {}
    for key in ("source_files", "document_ids"):
        raw = declaration.get(key, [])
        if not isinstance(raw, list) or any(not isinstance(item, str) or not item for item in raw):
            errors.append("current_manuscript." + key + " must be an array of non-empty strings")
            raw = []
        selectors[key] = set(raw)
    source_files = selectors["source_files"]
    document_ids = selectors["document_ids"]
    for identifier in identifiers:
        block = blocks.get(identifier)
        if block is None:
            errors.append("current_manuscript contains an unknown block_id: " + identifier)
            continue
        if source_files and block.get("source_file") not in source_files:
            errors.append("current_manuscript block belongs to another source_file: " + identifier)
        if document_ids and block.get("document_id") not in document_ids:
            errors.append("current_manuscript block belongs to another document/paper: " + identifier)
    return set(identifiers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manuscript", required=True)
    parser.add_argument("--ledger", required=True, help="Agent-authored claims and source evidence")
    parser.add_argument("--source-blocks", help="prepare-generated source_blocks.json for verbatim evidence checks")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    manuscript = Path(args.manuscript).read_text(encoding="utf-8-sig")
    ledger = json.loads(Path(args.ledger).read_text(encoding="utf-8-sig"))
    blocks = source_map(args.source_blocks)
    source_case_id = None
    if args.source_blocks:
        source_payload = json.loads(Path(args.source_blocks).read_text(encoding="utf-8-sig"))
        source_case_id = source_payload.get("case_id") if isinstance(source_payload, dict) else None
    errors = []
    if not isinstance(ledger, dict):
        errors.append("ledger must be one JSON object")
        ledger = {}
    references = ledger.get("references")
    if not isinstance(references, list):
        errors.append("references must be an array; an empty supplied bibliography must remain explicit")
        references = []
    resolved = set()
    for index, reference in enumerate(references):
        if not isinstance(reference, dict) or not isinstance(reference.get("citation"), str) \
                or not reference.get("citation"):
            errors.append(f"references[{index}] lacks its actual supplied string citation key")
            continue
        if reference["citation"] in resolved:
            errors.append(f"references[{index}] repeats an already resolved citation key")
        resolved.add(reference["citation"])
        check_evidence(reference.get("metadata_evidence"), blocks, f"references[{index}]", errors)
        missing = [key for key in ("title", "authors", "year") if not reference.get(key)]
        if missing and not reference.get("missing_metadata_reason"):
            errors.append(f"references[{index}] does not explain missing metadata: {missing}")
    claims = ledger.get("claims")
    if not isinstance(claims, list) or not claims:
        errors.append("claims must be a non-empty Agent-authored array")
        claims = []
    current_blocks = current_manuscript_blocks(ledger, blocks, claims, errors)
    for index, claim in enumerate(claims):
        if not isinstance(claim, dict):
            errors.append(f"claims[{index}] is not an object")
            continue
        claim_type = claim.get("claim_type")
        if claim_type not in CLAIM_TYPES:
            errors.append(f"claims[{index}] lacks a declared claim_type")
        excerpt = claim.get("manuscript_excerpt")
        if not isinstance(excerpt, str) or not excerpt.strip() or excerpt.strip() not in manuscript:
            errors.append(f"claims[{index}] excerpt is absent from the saved manuscript")
        if claim_type in {"external_work", "comparison"}:
            check_citation(claim, excerpt, resolved, f"claims[{index}]", errors)
            check_evidence(claim.get("evidence"), blocks, f"claims[{index}]", errors)
        else:
            # Optional citations/evidence on synthesis and limitations are still
            # checked; labels do not launder invented sources into valid evidence.
            if claim.get("citation"):
                check_citation(claim, excerpt, resolved, f"claims[{index}]", errors)
            if claim.get("evidence"):
                check_evidence(claim.get("evidence"), blocks, f"claims[{index}]", errors)
        if claim_type == "contribution":
            source_locator = claim.get("source_locator")
            if not isinstance(source_locator, str) or not source_locator:
                errors.append(f"claims[{index}] contribution requires a current-manuscript string source locator")
            evidence = claim.get("evidence", [])
            current_evidence = [item for item in evidence if isinstance(item, dict)
                                and item.get("source_role") == "current_manuscript"]
            if not current_evidence:
                errors.append(f"claims[{index}] contribution evidence must identify the current manuscript, not only prior work")
            if not any(item.get("block_id") in current_blocks for item in current_evidence):
                errors.append(f"claims[{index}] contribution evidence is outside declared current_manuscript.block_ids")
            if any(blocks is not None and blocks.get(item.get("block_id"), {}).get("kind") == "metadata"
                   for item in current_evidence):
                errors.append(f"claims[{index}] contribution cannot be supported only by bibliographic metadata")
            if not isinstance(source_locator, str) or source_locator not in {item.get("block_id") for item in current_evidence}:
                errors.append(f"claims[{index}] source_locator must equal a current-manuscript evidence block_id")
            if isinstance(source_locator, str) and source_locator not in current_blocks:
                errors.append(f"claims[{index}] source_locator is not an actual declared current-manuscript block")
            gap_indices = claim.get("gap_claim_indices")
            if not isinstance(gap_indices, list) or not gap_indices:
                errors.append(f"claims[{index}] contribution must link to the research-gap claims it addresses")
            else:
                for gap_index in gap_indices:
                    if (not valid_index(gap_index, claims) or gap_index == index
                            or not isinstance(claims[gap_index], dict)
                            or claims[gap_index].get("claim_type") != "gap"):
                        errors.append(f"claims[{index}] has an invalid research-gap link: {gap_index}")
        if claim_type == "gap":
            basis_indices = claim.get("basis_claim_indices", [])
            if not isinstance(basis_indices, list):
                errors.append(f"claims[{index}] basis_claim_indices must be an array")
                basis_indices = []
            if not basis_indices and not claim.get("limitation_label"):
                errors.append(f"claims[{index}] gap requires prior-work basis or explicit limitation label")
            basis_types = set()
            for basis in basis_indices:
                if (not valid_index(basis, claims) or not isinstance(claims[basis], dict)
                        or claims[basis].get("claim_type") not in {"external_work", "comparison", "synthesis", "limitation"}):
                    errors.append(f"claims[{index}] has an invalid prior-work basis index: {basis}")
                else:
                    basis_types.add(claims[basis]["claim_type"])
            if basis_indices and not claim.get("inference"):
                errors.append(f"claims[{index}] gap must explain its bounded inference rather than claim literature-wide novelty")
            # A chain with any synthesis/limitation and no direct external-work/
            # comparison basis is not externally proven. It must say so and state
            # exactly what evidence is missing or bounded.
            direct_basis = bool(basis_types & {"external_work", "comparison"})
            if not direct_basis:
                limitations = claim.get("evidence_limitations")
                if not claim.get("limitation_label"):
                    errors.append(f"claims[{index}] synthesis-only gap requires an explicit limitation_label")
                if not ((isinstance(limitations, str) and limitations.strip())
                        or (isinstance(limitations, list) and limitations
                            and all(isinstance(item, str) and item.strip() for item in limitations))):
                    errors.append(f"claims[{index}] synthesis-only gap requires explicit evidence_limitations")
                if claim.get("evidence_status") != "bounded_author_synthesis":
                    errors.append(f"claims[{index}] synthesis-only gap must use evidence_status bounded_author_synthesis")
            if claim.get("externally_proven") is True or claim.get("evidence_status") in {"externally_proven", "literature_wide_proven"}:
                errors.append(f"claims[{index}] cannot present a bounded source set as an externally proven literature-wide gap")
        if claim_type in {"synthesis", "limitation"} and not claim.get("reason"):
            errors.append(f"claims[{index}] synthesis/limitation requires a reason")
    matrix = ledger.get("comparison_matrix", [])
    if not isinstance(matrix, list) or not matrix:
        errors.append("comparison_matrix must compare supplied works on actual dimensions")
        matrix = []
    for index, row in enumerate(matrix):
        if (not isinstance(row, dict) or not isinstance(row.get("citation"), str)
                or row.get("citation") not in resolved):
            errors.append(f"comparison_matrix[{index}] lacks a resolved supplied-work citation")
            continue
        excerpt = row.get("manuscript_excerpt")
        if not isinstance(excerpt, str) or not excerpt.strip() or excerpt.strip() not in manuscript:
            errors.append(f"comparison_matrix[{index}] lacks an exact manuscript_excerpt in the saved manuscript")
        elif row["citation"] not in excerpt or not any(item["text"] == row["citation"]
                                                       for item in find_citations(excerpt)):
            errors.append(f"comparison_matrix[{index}] citation is not attached to its saved comparison prose")
        dimensions = row.get("dimensions")
        if not isinstance(dimensions, dict) or set(dimensions) != DIMENSIONS:
            errors.append(f"comparison_matrix[{index}] must contain exactly {sorted(DIMENSIONS)}")
            continue
        for dimension, cell in dimensions.items():
            if not isinstance(cell, dict) or not str(cell.get("value", "")).strip():
                errors.append(f"comparison_matrix[{index}].{dimension} lacks a value or not_reported")
            elif cell["value"] == "not_reported":
                if not cell.get("scope"):
                    errors.append(f"comparison_matrix[{index}].{dimension} not_reported requires the inspected source scope")
            else:
                check_evidence(cell.get("evidence"), blocks, f"comparison_matrix[{index}].{dimension}", errors)
    manuscript_citations = sorted({item["text"] for item in find_citations(manuscript)})
    for citation in manuscript_citations:
        if citation not in resolved:
            errors.append(f"Manuscript citation is not resolved by the supplied reference ledger: {citation}")
    report = {"status": "issues_found" if errors else "structural_review_complete",
              "case_id": ledger.get("case_id", source_case_id),
              "claims_checked": len(claims), "errors": errors,
              "references_checked": len(references),
              "manuscript_citations": manuscript_citations,
              "current_manuscript_blocks_checked": len(current_blocks),
              "source_quote_validation": "performed" if blocks is not None else "not_performed_supply_source_blocks",
              "semantic_review": "Structural/source matching does not establish actual support, thematic quality or completeness."}
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "errors": len(errors)}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
