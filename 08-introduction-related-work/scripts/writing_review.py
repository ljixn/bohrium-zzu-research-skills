#!/usr/bin/env python3
"""Check a saved manuscript, real source quotes and claim-to-citation links."""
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
        mapping.update({block.get("block_id"): block for block in material.get("blocks", [])})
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
    errors = []
    if not isinstance(ledger, dict):
        errors.append("ledger must be one JSON object")
        ledger = {}
    references = ledger.get("references") if isinstance(ledger, dict) else None
    if not isinstance(references, list):
        errors.append("references must be an array; an empty supplied bibliography must remain explicit")
        references = []
    resolved = set()
    for index, reference in enumerate(references):
        if not isinstance(reference, dict) or not reference.get("citation"):
            errors.append(f"references[{index}] lacks its actual supplied citation key")
            continue
        if reference["citation"] in resolved:
            errors.append(f"references[{index}] repeats an already resolved citation key")
        resolved.add(reference["citation"])
        check_evidence(reference.get("metadata_evidence"), blocks, f"references[{index}]", errors)
        missing = [key for key in ("title", "authors", "year") if not reference.get(key)]
        if missing and not reference.get("missing_metadata_reason"):
            errors.append(f"references[{index}] does not explain missing metadata: {missing}")
    claims = ledger.get("claims") if isinstance(ledger, dict) else None
    if not isinstance(claims, list) or not claims:
        errors.append("claims must be a non-empty Agent-authored array")
        claims = []
    for index, claim in enumerate(claims):
        if not isinstance(claim, dict):
            errors.append(f"claims[{index}] is not an object")
            continue
        if claim.get("claim_type") not in CLAIM_TYPES:
            errors.append(f"claims[{index}] lacks a declared claim_type")
        excerpt = claim.get("manuscript_excerpt")
        if not isinstance(excerpt, str) or excerpt.strip() not in manuscript:
            errors.append(f"claims[{index}] excerpt is absent from the saved manuscript")
        if claim.get("claim_type") in {"external_work", "comparison"}:
            if not claim.get("citation"):
                errors.append(f"claims[{index}] requires an actual supplied citation")
            elif not isinstance(excerpt, str) or claim["citation"] not in excerpt:
                errors.append(f"claims[{index}] citation does not occur in its manuscript excerpt")
            elif claim["citation"] not in resolved:
                errors.append(f"claims[{index}] citation is not resolved by the supplied reference ledger")
            elif not any(item["text"] == claim["citation"] for item in find_citations(excerpt)):
                errors.append(f"claims[{index}] citation is not a recognized numeric or author-year marker")
            check_evidence(claim.get("evidence"), blocks, f"claims[{index}]", errors)
        if claim.get("claim_type") == "contribution":
            if not claim.get("source_locator"):
                errors.append(f"claims[{index}] contribution requires a current-manuscript source locator")
            check_evidence(claim.get("evidence"), blocks, f"claims[{index}]", errors)
            evidence = claim.get("evidence", [])
            if not any(isinstance(item, dict) and item.get("source_role") == "current_manuscript" for item in evidence):
                errors.append(f"claims[{index}] contribution evidence must identify the current manuscript, not only prior work")
            gap_indices = claim.get("gap_claim_indices")
            if not isinstance(gap_indices, list) or not gap_indices:
                errors.append(f"claims[{index}] contribution must link to the research-gap claims it addresses")
            else:
                for gap_index in gap_indices:
                    if (not isinstance(gap_index, int) or isinstance(gap_index, bool)
                            or gap_index not in range(len(claims)) or gap_index == index
                            or claims[gap_index].get("claim_type") != "gap"):
                        errors.append(f"claims[{index}] has an invalid research-gap link: {gap_index}")
        if claim.get("claim_type") == "gap":
            if not claim.get("basis_claim_indices") and not claim.get("limitation_label"):
                errors.append(f"claims[{index}] gap requires prior-work basis or explicit limitation label")
            for basis in claim.get("basis_claim_indices", []):
                if (basis not in range(len(claims)) or not isinstance(claims[basis], dict)
                        or claims[basis].get("claim_type") not in {"external_work", "comparison", "synthesis", "limitation"}):
                    errors.append(f"claims[{index}] has an invalid prior-work basis index: {basis}")
            if claim.get("basis_claim_indices") and not claim.get("inference"):
                errors.append(f"claims[{index}] gap must explain its bounded inference rather than claim literature-wide novelty")
        if claim.get("claim_type") in {"synthesis", "limitation"} and not claim.get("reason"):
            errors.append(f"claims[{index}] synthesis/limitation requires a reason")
    matrix = ledger.get("comparison_matrix", [])
    if not isinstance(matrix, list) or not matrix:
        errors.append("comparison_matrix must compare supplied works on actual dimensions")
        matrix = []
    for index, row in enumerate(matrix):
        if not isinstance(row, dict) or row.get("citation") not in resolved:
            errors.append(f"comparison_matrix[{index}] lacks a resolved supplied-work citation")
            continue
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
              "claims_checked": len(claims), "errors": errors,
              "references_checked": len(references),
              "manuscript_citations": manuscript_citations,
              "source_quote_validation": "performed" if blocks is not None else "not_performed_supply_source_blocks",
              "semantic_review": "Structural/source matching does not establish actual support, thematic quality or completeness."}
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "errors": len(errors)}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
