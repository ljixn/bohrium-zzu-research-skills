#!/usr/bin/env python3
"""Source-bound chapter outlines and deterministic rendering of Agent notes.

The Agent supplies all semantic content and performs the recorded review. This
module only groups explicit source candidates, validates pointers, renders the
supplied content, and binds the delivered files to the current case and sources.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR.parent / "common"))
from materials import atomic_write, dump_json, load_json, quote_in_sources, source_map
from finalize import contract_fields

CONTENT_FIELDS = ("chapter_summaries", "paper_card", "knowledge_points", "review_and_reuse")
CARD_FIELDS = ("research_question", "data", "methods", "findings", "limitations")
CLAIM_EVIDENCE_V1 = "claim-evidence/v1"
STATEMENT_TYPES = {"reported", "agent_synthesis", "conflict", "unresolved"}
REVIEW_FLAGS = (
    "chapter_coverage.performed",
    "chapter_coverage.source_order_checked",
    "paper_card_fields.performed",
    "anchor_review.performed",
    "numeric_qualifier_review.performed",
    "conflict_review.performed",
    "reuse_review.performed",
    "reuse_review.notes_md_reread",
    "reuse_review.index_checked",
)


def stable_hash(value) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sources_sha256(manifest) -> str:
    return stable_hash(source_map(manifest))


def block_sequence(manifest):
    """Retain manifest order for candidate chapter construction."""
    blocks = list(manifest.get("inline_blocks", []))
    for material in manifest.get("materials", []):
        for block in material.get("blocks", []):
            blocks.append({**block, "source_file": material.get("path")})
    return blocks


NAMED_HEADINGS = {
    "abstract", "introduction", "methods", "method", "materials and methods",
    "results", "results and discussion", "discussion", "conclusion", "conclusions",
    "limitations", "limitation",
}
UNASSIGNED_STATUSES = {"frontmatter", "references", "excluded", "unresolved", "requires_review"}


def heading_candidate(block):
    """Return a conservative heading candidate, never a reading-order assertion."""
    if block.get("kind") != "text_block":
        return None
    text = str(block.get("text", "")).strip()
    if not text or len(text) > 1000:
        return None
    first_line = text.splitlines()[0].strip()
    markdown = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", first_line)
    if markdown:
        return {"title": markdown.group(2).strip(), "level": len(markdown.group(1)),
                "candidate_kind": "markdown"}
    tex = re.match(r"^\\(part|chapter|section|subsection|subsubsection|paragraph)\*?\{([^{}]+)\}\s*$",
                   first_line)
    if tex:
        levels = {"part": 0, "chapter": 0, "section": 1, "subsection": 2,
                  "subsubsection": 3, "paragraph": 4}
        return {"title": tex.group(2).strip(), "level": levels[tex.group(1)],
                "candidate_kind": "tex"}
    if len(first_line) > 200 or first_line.endswith((".", ";", "?", "!")):
        # A numbered heading may end in a period only when the period belongs to
        # the number, so handle numbered forms before this prose guard.
        numbered_allowed = re.match(r"^\d+(?:\.\d+)+\.?\s+\S", first_line)
        if not numbered_allowed:
            return None
    numbered = re.match(r"^(\d+(?:\.\d+){0,5})([).:\-]?)\s+(\S.*)$", first_line)
    if numbered:
        number, punctuation, title = numbered.groups()
        if (punctuation or "." in number or title[:1].isupper()) and title.strip():
            return {"title": title.strip(), "level": number.count(".") + 1,
                    "candidate_kind": "numbered"}
    roman = re.match(r"^([IVXLC]+)[).:\-]\s+(\S.*)$", first_line, re.IGNORECASE)
    if roman:
        return {"title": roman.group(2).strip(), "level": 1, "candidate_kind": "numbered"}
    normalized_title = re.sub(r"\s+", " ", first_line).strip(" ::-").casefold()
    if normalized_title in NAMED_HEADINGS:
        return {"title": first_line.strip(" ::-"), "level": None,
                "candidate_kind": "named"}
    return None


def _unassigned_disposition(block):
    kind = block.get("kind")
    if kind == "ref":
        return "references", "Reference-list entry; retain for lookup rather than chapter summarization."
    if kind in {"metadata", "article-title", "abstract"}:
        return "frontmatter", "Document frontmatter/metadata; not assigned to a body chapter candidate."
    return "requires_review", "No conservative chapter assignment was determined; Agent review is required."


def prepare_outline(manifest, work_dir: Path):
    """Create source-ordered chapter candidates; the Agent must review them."""
    mapping = source_map(manifest)
    blocks = block_sequence(manifest)
    groups = {}
    assigned = set()
    consumed_titles = set()
    chapter_pattern = re.compile(r"^(.*\.(?:chapters|sections)\.\d+)(?:\.|$)")

    def get_group(key, title, index, **extra):
        if key not in groups:
            groups[key] = {"chapter_id": key, "chapter_title": title,
                           "source_block_ids": [], "status": "candidate",
                           "_first_source_index": index, **extra}
        return groups[key]

    for index, block in enumerate(blocks):
        block_id = block.get("block_id", "")
        match = chapter_pattern.match(block_id)
        if match:
            prefix = match.group(1)
            group = get_group(prefix, None, index)
            if block.get("kind") == "metadata" and block_id == prefix + ".title":
                group["chapter_title"] = block.get("text")
                consumed_titles.add(block_id)
            elif block.get("kind") != "metadata":
                group["source_block_ids"].append(block_id)
                assigned.add(block_id)
            continue
        section = block.get("chapter", block.get("section"))
        if section is None or not str(section).strip():
            continue
        source = str(block.get("source_file") or "source")
        section_key = block.get("section_key")
        if section_key:
            prefix = source + "::" + str(section_key)
        elif block.get("section_id"):
            prefix = source + "::section-id:" + str(block["section_id"])
        else:
            prefix = source + "::" + str(section).strip()
        extra = {key: block.get(key) for key in
                 ("section_id", "section_key", "section_level", "section_path")
                 if block.get(key) is not None}
        group = get_group(prefix, str(section).strip(), index, **extra)
        if block.get("kind") == "metadata":
            consumed_titles.add(block_id)
        else:
            group["source_block_ids"].append(block_id)
            assigned.add(block_id)

    # Only unsectioned text blocks participate in heading heuristics.  Each
    # candidate owns following unassigned blocks up to the next candidate or an
    # explicitly assigned source region.
    index = 0
    while index < len(blocks):
        block = blocks[index]
        block_id = block.get("block_id", "")
        if block_id in assigned or block_id in consumed_titles:
            index += 1
            continue
        candidate = heading_candidate(block)
        if candidate is None:
            index += 1
            continue
        source = str(block.get("source_file") or "source")
        prefix = source + "::heading-candidate::" + block_id
        group = get_group(prefix, candidate["title"], index,
                          heading_candidate=True, candidate_kind=candidate["candidate_kind"],
                          section_level=candidate["level"])
        group["source_block_ids"].append(block_id)
        assigned.add(block_id)
        following = index + 1
        while following < len(blocks):
            next_block = blocks[following]
            next_id = next_block.get("block_id", "")
            if next_id in assigned or next_id in consumed_titles or heading_candidate(next_block):
                break
            if next_block.get("kind") not in {"metadata", "article-title", "ref"}:
                group["source_block_ids"].append(next_id)
                assigned.add(next_id)
            following += 1
        index = following

    ordered_groups = sorted(groups.values(), key=lambda group: group["_first_source_index"])
    for group in ordered_groups:
        group.pop("_first_source_index", None)
    unassigned_blocks = []
    for block in blocks:
        block_id = block.get("block_id")
        if block_id in assigned or block_id in consumed_titles:
            continue
        status, reason = _unassigned_disposition(block)
        unassigned_blocks.append({"block_id": block_id, "status": status, "reason": reason})
    outline = {
        "schema_version": "notes-outline/v1",
        "case_id": manifest.get("case_id"),
        "source_blocks_sha256": sources_sha256(manifest),
        "status": "candidate_requires_agent_review",
        "chapters": ordered_groups,
        "unassigned_blocks": unassigned_blocks,
        "unassigned_block_ids": [item["block_id"] for item in unassigned_blocks],
        "source_order_status": "candidate_in_extraction_order_requires_agent_review",
        "column_order_status": "not_automatically_recovered_or_verified",
        "instructions": [
            "Read the actual sources and correct chapter titles, order and source_block_ids.",
            "Heading candidates do not establish semantic headings or recover multi-column reading order.",
            "Set status to reviewed only after checking the mapping against the document.",
            "Give every unassigned block a reason and a non-requires_review disposition before v1 full success.",
            "Do not assign unsupported text or discard conflicting evidence merely to complete the outline.",
        ],
    }
    dump_json(work_dir / "notes_outline.json", outline)
    return outline


def claim_evidence_version(value):
    if not isinstance(value, dict):
        return None
    if value.get("claim_evidence_version") is not None:
        return value.get("claim_evidence_version")
    result = value.get("result")
    if isinstance(result, dict):
        return result.get("claim_evidence_version")
    return None


def extract_content(value):
    if not isinstance(value, dict):
        raise ValueError("Notes input must be one JSON object.")
    result = value.get("result")
    candidate = result if isinstance(result, dict) and any(key in result for key in CONTENT_FIELDS) else value
    present = {key for key in CONTENT_FIELDS if key in candidate}
    content = {
        "chapter_summaries": candidate.get("chapter_summaries", []),
        "paper_card": candidate.get("paper_card", {}),
        "knowledge_points": candidate.get("knowledge_points", []),
        "review_and_reuse": candidate.get("review_and_reuse", {}),
    }
    if "claims" in candidate or claim_evidence_version(value) is not None:
        content["claims"] = candidate.get("claims", [])
    uncertainties = value.get("uncertainties", candidate.get("uncertainties", []))
    case_id = value.get("case_id", candidate.get("case_id"))
    return content, uncertainties, present, case_id


def notes_scope(value, manifest):
    """Honor a narrow focus without ever shrinking the actual output contract."""
    official = set(contract_fields(manifest.get("output_contract")))
    contract_scoped = {field for field in CONTENT_FIELDS if field in official}
    explicit = value.get("notes_scope") if isinstance(value, dict) else None
    if explicit is None and isinstance(value, dict) and isinstance(value.get("result"), dict):
        explicit = value["result"].get("notes_scope")
    if explicit is not None:
        if (not isinstance(explicit, list) or not explicit
                or any(not isinstance(item, str) or item not in CONTENT_FIELDS for item in explicit)
                or len(set(explicit)) != len(explicit)):
            return list(CONTENT_FIELDS), ["notes_scope must be a non-empty unique subset of canonical note fields."]
        selected = {field for field in CONTENT_FIELDS if field in explicit}
        omitted = sorted(contract_scoped - selected)
        effective = [field for field in CONTENT_FIELDS if field in selected or field in contract_scoped]
        if omitted:
            return effective, ["notes_scope omits contract-required canonical fields: " + ", ".join(omitted)]
        return effective, []
    scoped = [field for field in CONTENT_FIELDS if field in contract_scoped]
    return (scoped or list(CONTENT_FIELDS)), []


def _anchors(value, label, mapping, fatal, incomplete):
    if value is None:
        incomplete.append(label + " has no source_blocks.")
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        fatal.append(label + " source_blocks must be an array of non-empty block IDs.")
        return []
    if not value:
        incomplete.append(label + " has an empty source_blocks array.")
    for block_id in value:
        if block_id not in mapping:
            fatal.append(label + " cites unknown source block: " + block_id)
    return value


def validate_content(content, uncertainties, present, mapping, scope=CONTENT_FIELDS):
    fatal, incomplete = [], []
    scope = set(scope)
    if not isinstance(uncertainties, list):
        fatal.append("Notes uncertainties must be an array.")
    for field in scope:
        if field not in present:
            incomplete.append("Semantic notes are missing contracted field: " + field)
    chapters = content.get("chapter_summaries")
    if not isinstance(chapters, list):
        fatal.append("chapter_summaries must be an array.")
        chapters = []
    if not chapters and "chapter_summaries" in scope:
        incomplete.append("No chapter summaries were supplied for the contracted chapter scope.")
    chapter_ids = set()
    for index, chapter in enumerate(chapters, 1):
        label = f"chapter_summaries[{index}]"
        if not isinstance(chapter, dict):
            fatal.append(label + " must be an object.")
            continue
        chapter_id = chapter.get("chapter_id")
        if not isinstance(chapter_id, str) or not chapter_id.strip():
            incomplete.append(label + " lacks a stable chapter_id.")
        elif chapter_id in chapter_ids:
            fatal.append("Duplicate chapter_id: " + chapter_id)
        else:
            chapter_ids.add(chapter_id)
        for field in ("chapter_title", "summary"):
            if not isinstance(chapter.get(field), str) or not chapter.get(field).strip():
                incomplete.append(label + " lacks non-empty " + field + ".")
        anchors = _anchors(chapter.get("source_blocks"), label, mapping, fatal, incomplete)
        known_anchors = [mapping[block_id] for block_id in anchors if block_id in mapping]
        if anchors and len(known_anchors) == len(anchors) and all(
                block.get("kind") == "metadata" for block in known_anchors):
            incomplete.append(label + " cites only metadata, not substantive chapter text.")
        if "key_points" in chapter and not isinstance(chapter["key_points"], list):
            fatal.append(label + " key_points must be an array when present.")
    points = content.get("knowledge_points")
    if not isinstance(points, list):
        fatal.append("knowledge_points must be an array.")
        points = []
    if not points and "knowledge_points" in scope:
        incomplete.append("No searchable knowledge points were supplied for the contracted knowledge-point scope.")
    point_ids = set()
    for index, point in enumerate(points, 1):
        label = f"knowledge_points[{index}]"
        if not isinstance(point, dict):
            fatal.append(label + " must be an object.")
            continue
        point_id = point.get("id")
        if not isinstance(point_id, str) or not point_id.strip():
            incomplete.append(label + " lacks a stable id.")
        elif point_id in point_ids:
            fatal.append("Duplicate knowledge-point id: " + point_id)
        else:
            point_ids.add(point_id)
        for field in ("content", "category"):
            if not isinstance(point.get(field), str) or not point.get(field).strip():
                incomplete.append(label + " lacks non-empty " + field + ".")
        if "canonical_term" in point and (
                not isinstance(point["canonical_term"], str) or not point["canonical_term"].strip()):
            fatal.append(label + " canonical_term must be a non-empty string when present.")
        for field in ("aliases", "abbreviations", "conflicts_with"):
            if field not in point:
                continue
            value = point[field]
            if (not isinstance(value, list)
                    or any(not isinstance(item, str) or not item.strip() for item in value)):
                fatal.append(label + " " + field + " must be an array of non-empty strings when present.")
        if "conditions" in point and point["conditions"] is not None and not isinstance(point["conditions"], str):
            fatal.append(label + " conditions must be a string or null when present.")
        _anchors(point.get("source_blocks"), label, mapping, fatal, incomplete)
    for index, point in enumerate(points, 1):
        if not isinstance(point, dict) or not isinstance(point.get("conflicts_with"), list):
            continue
        for target_id in point["conflicts_with"]:
            if isinstance(target_id, str) and target_id not in point_ids:
                fatal.append(f"knowledge_points[{index}] conflicts_with references an unknown KP id: {target_id}")
    card = content.get("paper_card")
    if not isinstance(card, dict):
        fatal.append("paper_card must be an object.")
        card = {}
    if "paper_card" in scope:
        for field in CARD_FIELDS:
            if field not in card:
                incomplete.append("paper_card is missing required field: " + field)
    reuse = content.get("review_and_reuse")
    if not isinstance(reuse, dict):
        fatal.append("review_and_reuse must be an object.")
        reuse = {}
    if "review_and_reuse" in scope:
        for field in ("coverage", "unresolved_fields", "reuse"):
            if field not in reuse:
                incomplete.append("review_and_reuse is missing field: " + field)
        for field in ("coverage", "reuse"):
            if field in reuse and (reuse[field] is None or reuse[field] == "" or reuse[field] == [] or reuse[field] == {}):
                incomplete.append("review_and_reuse." + field + " must be non-empty for full success.")
    if "unresolved_fields" in reuse and not isinstance(reuse["unresolved_fields"], list):
        fatal.append("review_and_reuse.unresolved_fields must be an array.")
    explained = set()
    if isinstance(uncertainties, list):
        for item in uncertainties:
            if isinstance(item, dict) and isinstance(item.get("field"), str):
                explained.add(item["field"])
                explained.add(item["field"].removeprefix("paper_card."))
    unresolved = reuse.get("unresolved_fields", [])
    if isinstance(unresolved, list):
        for item in unresolved:
            if isinstance(item, str):
                explained.add(item.removeprefix("paper_card."))
            elif isinstance(item, dict) and isinstance(item.get("field"), str):
                explained.add(item["field"].removeprefix("paper_card."))
    if "paper_card" in scope:
        for field in CARD_FIELDS:
            empty = field in card and (card[field] is None or card[field] == "" or card[field] == [] or card[field] == {})
            if empty and field not in explained:
                incomplete.append(f"paper_card.{field} is empty but is not listed as unresolved or uncertain.")
    return fatal, incomplete


def normalized_term(value):
    """Case/whitespace-normalized lookup key; never a semantic equivalence proof."""
    return re.sub(r"\s+", " ", value).strip().casefold() if isinstance(value, str) else ""


def knowledge_point_terms(point):
    """Yield canonical terms, aliases and abbreviations with their original spelling."""
    if not isinstance(point, dict):
        return
    if isinstance(point.get("canonical_term"), str) and point["canonical_term"].strip():
        yield "canonical_term", point["canonical_term"]
    for field in ("aliases", "abbreviations"):
        values = point.get(field, [])
        if isinstance(values, list):
            for value in values:
                if isinstance(value, str) and value.strip():
                    yield field, value


def build_term_index(points):
    """Build a deterministic term-to-ID lookup without merging any knowledge points."""
    grouped = {}
    for point in points if isinstance(points, list) else []:
        if not isinstance(point, dict) or not isinstance(point.get("id"), str):
            continue
        point_id = point["id"]
        for field, term in knowledge_point_terms(point):
            key = normalized_term(term)
            if not key:
                continue
            entry = grouped.setdefault(key, {"normalized_term": key, "term": term,
                                             "knowledge_point_ids": [], "occurrences": []})
            if point_id not in entry["knowledge_point_ids"]:
                entry["knowledge_point_ids"].append(point_id)
            occurrence = {"knowledge_point_id": point_id, "field": field, "term": term}
            if occurrence not in entry["occurrences"]:
                entry["occurrences"].append(occurrence)
    return {
        "schema_version": "knowledge-point-term-index/v1",
        "normalization": "unicode_casefold_and_whitespace_collapse",
        "terms": [grouped[key] for key in sorted(grouped)],
        "note": "Lookup entries only; a shared term does not establish semantic equivalence or justify merging.",
    }


def build_knowledge_point_audit(points):
    """List duplicate/conflict review candidates; never merge or adjudicate points."""
    values = [point for point in (points if isinstance(points, list) else [])
              if isinstance(point, dict) and isinstance(point.get("id"), str)]
    by_id = {point["id"]: point for point in values}
    duplicates = []
    for left_index, left in enumerate(values):
        for right in values[left_index + 1:]:
            reasons = []
            left_content = normalized_term(left.get("content"))
            right_content = normalized_term(right.get("content"))
            if left_content and left_content == right_content:
                reasons.append({"type": "same_normalized_content", "normalized_content": left_content})
            left_terms = {normalized_term(term) for _, term in knowledge_point_terms(left)}
            right_terms = {normalized_term(term) for _, term in knowledge_point_terms(right)}
            shared = sorted(term for term in left_terms & right_terms if term)
            if shared:
                reasons.append({"type": "shared_canonical_term_alias_or_abbreviation",
                                "normalized_terms": shared})
            if reasons:
                duplicates.append({"knowledge_point_ids": [left["id"], right["id"]],
                                   "reasons": reasons, "status": "requires_agent_review"})
    directed = {}
    for point in values:
        links = point.get("conflicts_with", [])
        if not isinstance(links, list):
            continue
        for target_id in links:
            if not isinstance(target_id, str) or target_id not in by_id:
                continue
            pair = tuple(sorted((point["id"], target_id)))
            directed.setdefault(pair, []).append({"from": point["id"], "to": target_id})
    conflicts = [{"knowledge_point_ids": list(pair), "declared_by": directed[pair],
                  "source": "explicit_conflicts_with", "status": "requires_agent_review"}
                 for pair in sorted(directed)]
    return {
        "schema_version": "knowledge-point-audit/v1",
        "duplicate_candidates": duplicates,
        "conflict_candidates": conflicts,
        "automatic_merge": False,
        "automatic_conflict_verdict": False,
        "note": ("Candidates only. Normalized content or shared terms may be legitimate repetition, and "
                 "explicit conflicts_with links require source-based Agent review; no points are merged or rejected."),
    }


def resolve_target(content, target):
    """Resolve canonical one-based targets such as chapter_summaries[1]."""
    if not isinstance(target, str) or not target.strip() or target != target.strip():
        return False, None
    current = content
    position = 0
    expect_key = True
    while position < len(target):
        if expect_key:
            match = re.match(r"[A-Za-z_][A-Za-z0-9_-]*", target[position:])
            if not match:
                return False, None
            key = match.group(0)
            if not isinstance(current, dict) or key not in current:
                return False, None
            current = current[key]
            position += len(key)
            expect_key = False
        elif target[position] == ".":
            position += 1
            expect_key = True
        elif target[position] == "[":
            match = re.match(r"\[(\d+)\]", target[position:])
            if not match:
                return False, None
            index = int(match.group(1))
            if index < 1 or not isinstance(current, list) or index > len(current):
                return False, None
            current = current[index - 1]
            position += len(match.group(0))
        else:
            return False, None
    return not expect_key, current


def non_empty(value):
    return value is not None and value != "" and value != [] and value != {}


def validate_claim_evidence(content, evidence, scope):
    """Validate v1 structure, reciprocal links and full-success coverage."""
    fatal, incomplete = [], []
    claims = content.get("claims", [])
    if not isinstance(claims, list):
        return ["Canonical content claims must be an array in claim-evidence/v1."], incomplete
    claim_by_id = {}
    claim_links = {}
    claims_by_target = {}
    for index, claim in enumerate(claims, 1):
        label = f"claims[{index}]"
        if not isinstance(claim, dict):
            fatal.append(label + " must be an object.")
            continue
        claim_id = claim.get("claim_id")
        if not isinstance(claim_id, str) or not claim_id.strip():
            fatal.append(label + " requires a non-empty claim_id.")
            continue
        if claim_id in claim_by_id:
            fatal.append("Duplicate claim_id: " + claim_id)
            continue
        claim_by_id[claim_id] = claim
        target = claim.get("target")
        exists, _ = resolve_target(content, target)
        if not exists:
            fatal.append(label + " has an unknown or invalid target: " + str(target))
        else:
            claims_by_target.setdefault(target, []).append(claim_id)
        if not isinstance(claim.get("text"), str) or not claim.get("text", "").strip():
            fatal.append(label + " requires non-empty text.")
        if claim.get("statement_type") not in STATEMENT_TYPES:
            fatal.append(label + " statement_type must be reported, agent_synthesis, conflict or unresolved.")
        if "conditions" not in claim:
            fatal.append(label + " requires conditions (use null when no conditions are supplied).")
        links = claim.get("evidence_ids")
        if not isinstance(links, list) or any(not isinstance(item, str) or not item.strip() for item in links):
            fatal.append(label + " evidence_ids must be an array of evidence IDs.")
            links = []
        if len(set(links)) != len(links):
            fatal.append(label + " evidence_ids contains duplicates.")
        claim_links[claim_id] = links
        if not links:
            incomplete.append("Claim has no evidence: " + claim_id)

    evidence_by_id = {}
    evidence_supports = {}
    for index, item in enumerate(evidence, 1):
        label = f"evidence[{index}]"
        if not isinstance(item, dict):
            continue  # The common evidence validator reports the object shape.
        evidence_id = item.get("evidence_id")
        if not isinstance(evidence_id, str) or not evidence_id.strip():
            fatal.append(label + " requires a non-empty evidence_id in claim-evidence/v1.")
            continue
        if evidence_id in evidence_by_id:
            fatal.append("Duplicate evidence_id: " + evidence_id)
            continue
        evidence_by_id[evidence_id] = item
        supports = item.get("supports")
        if isinstance(supports, str):
            supports = [supports]
        if (not isinstance(supports, list) or not supports
                or any(not isinstance(value, str) or not value.strip() for value in supports)):
            fatal.append(label + " supports must be a non-empty target string or string array.")
            supports = []
        if len(set(supports)) != len(supports):
            fatal.append(label + " supports contains duplicates.")
        evidence_supports[evidence_id] = supports
        for support in supports:
            if support.startswith("claim:"):
                linked_id = support.removeprefix("claim:")
                if linked_id not in claim_by_id:
                    fatal.append(label + " supports an unknown claim: " + linked_id)
            else:
                exists, _ = resolve_target(content, support)
                if not exists:
                    fatal.append(label + " supports an unknown target path: " + support)
                elif support not in claims_by_target:
                    fatal.append(label + " supports a target with no corresponding claim: " + support)

    for claim_id, links in claim_links.items():
        claim = claim_by_id[claim_id]
        for evidence_id in links:
            if evidence_id not in evidence_by_id:
                fatal.append(f"Claim {claim_id} cites unknown evidence_id: {evidence_id}")
                continue
            supports = evidence_supports.get(evidence_id, [])
            if "claim:" + claim_id not in supports and claim.get("target") not in supports:
                fatal.append(f"Claim/evidence reverse link is missing: {claim_id} <- {evidence_id}")
    for evidence_id, supports in evidence_supports.items():
        for support in supports:
            linked_claims = []
            if support.startswith("claim:"):
                claim_id = support.removeprefix("claim:")
                linked_claims = [claim_id] if claim_id in claim_by_id else []
            else:
                linked_claims = claims_by_target.get(support, [])
            for claim_id in linked_claims:
                if evidence_id not in claim_links.get(claim_id, []):
                    fatal.append(f"Evidence/claim reverse link is missing: {evidence_id} -> {claim_id}")

    scope = set(scope)
    for field in ("chapter_summaries", "knowledge_points"):
        if field not in scope:
            continue
        values = content.get(field, [])
        if isinstance(values, list):
            for index, _ in enumerate(values, 1):
                target = f"{field}[{index}]"
                if target not in claims_by_target:
                    incomplete.append("No corresponding claim for " + target)
    if "paper_card" in scope:
        card = content.get("paper_card", {})
        if isinstance(card, dict):
            for field in (*CARD_FIELDS, "unresolved_questions"):
                if non_empty(card.get(field)) and "paper_card." + field not in claims_by_target:
                    incomplete.append("No corresponding claim for non-empty paper_card." + field)
    return fatal, incomplete


def validate_outline(outline, manifest, content, require_chapters=True, claim_version=None):
    if outline is None:
        return ([], ["Reviewed notes_outline.json is missing."], {}) if require_chapters else ([], [], {})
    if not isinstance(outline, dict):
        return ["notes_outline.json must contain one object."], [], {}
    fatal, incomplete = [], []
    if outline.get("case_id") != manifest.get("case_id"):
        fatal.append("notes_outline.json belongs to another case or lacks the current case_id.")
    if outline.get("source_blocks_sha256") != sources_sha256(manifest):
        fatal.append("notes_outline.json source hash does not match the current material manifest.")
    if require_chapters and outline.get("status") != "reviewed":
        incomplete.append("The chapter outline has not been marked reviewed by the Agent.")
    chapters = outline.get("chapters")
    if not isinstance(chapters, list):
        return fatal + ["notes_outline.chapters must be an array."], incomplete, {}
    mapping = source_map(manifest)
    source_order = {block.get("block_id"): index for index, block in enumerate(block_sequence(manifest))}
    chapter_sources = {}
    source_owners = {}
    for index, chapter in enumerate(chapters, 1):
        if not isinstance(chapter, dict):
            fatal.append(f"outline.chapters[{index}] must be an object.")
            continue
        chapter_id = chapter.get("chapter_id")
        if not isinstance(chapter_id, str) or not chapter_id.strip():
            fatal.append(f"outline.chapters[{index}] lacks chapter_id.")
            continue
        if chapter_id in chapter_sources:
            fatal.append("Duplicate outline chapter_id: " + chapter_id)
            continue
        source_ids = chapter.get("source_block_ids", [])
        if not isinstance(source_ids, list) or any(not isinstance(item, str) for item in source_ids):
            fatal.append("Outline source_block_ids must be an array of block IDs for " + chapter_id)
            continue
        unknown = [item for item in source_ids if item not in mapping]
        if unknown:
            fatal.append("Outline chapter " + chapter_id + " cites unknown blocks: " + ", ".join(unknown))
        for block_id in dict.fromkeys(source_ids):
            source_owners.setdefault(block_id, []).append(chapter_id)
        duplicates = sorted({block_id for block_id in source_ids if source_ids.count(block_id) > 1})
        if duplicates:
            fatal.append("Outline chapter " + chapter_id + " assigns a block more than once: " + ", ".join(duplicates))
        known_order = [source_order[block_id] for block_id in source_ids if block_id in source_order]
        if known_order != sorted(known_order):
            fatal.append("Outline chapter has source blocks in reverse/inverted source order: " + chapter_id)
        chapter_sources[chapter_id] = set(source_ids)
    for block_id, owners in source_owners.items():
        if len(owners) > 1:
            fatal.append("Source block is assigned to multiple chapters: " + block_id +
                         " (" + ", ".join(owners) + ")")
    if claim_version == CLAIM_EVIDENCE_V1:
        unassigned_objects = outline.get("unassigned_blocks")
        if not isinstance(unassigned_objects, list):
            fatal.append("claim-evidence/v1 requires unassigned_blocks to be an array of dispositions.")
            unassigned_objects = []
        object_ids = []
        for index, item in enumerate(unassigned_objects, 1):
            label = f"outline.unassigned_blocks[{index}]"
            if not isinstance(item, dict):
                fatal.append(label + " must be an object.")
                continue
            block_id = item.get("block_id")
            if isinstance(block_id, str):
                object_ids.append(block_id)
            if not isinstance(block_id, str) or block_id not in mapping:
                fatal.append(label + " cites an unknown block_id: " + str(block_id))
            status = item.get("status")
            if status not in UNASSIGNED_STATUSES:
                fatal.append(label + " has an invalid disposition status: " + str(status))
            elif status == "requires_review":
                incomplete.append(label + " remains requires_review and prevents v1 full success.")
            if not isinstance(item.get("reason"), str) or not item.get("reason", "").strip():
                fatal.append(label + " requires a non-empty disposition reason.")
        if len(set(object_ids)) != len(object_ids):
            fatal.append("outline.unassigned_blocks contains duplicate block IDs.")
        for block_id in sorted(set(object_ids) & set(source_owners)):
            fatal.append("Source block is both chapter-assigned and marked unassigned: " + block_id)
        for block_id, block in mapping.items():
            if (block.get("kind") != "metadata" and block_id not in source_owners
                    and block_id not in object_ids):
                incomplete.append("Source block lacks both chapter assignment and an unassigned disposition: " + block_id)
        legacy_ids = outline.get("unassigned_block_ids", [])
        if not isinstance(legacy_ids, list):
            fatal.append("outline.unassigned_block_ids must remain an array for backward compatibility.")
        else:
            if any(not isinstance(block_id, str) for block_id in legacy_ids):
                fatal.append("outline.unassigned_block_ids must contain only block ID strings.")
            valid_legacy_ids = [block_id for block_id in legacy_ids if isinstance(block_id, str)]
            for block_id in valid_legacy_ids:
                if block_id not in object_ids:
                    fatal.append("Unassigned block lacks a v1 disposition object and reason: " + str(block_id))
            if set(valid_legacy_ids) != set(object_ids) or len(valid_legacy_ids) != len(legacy_ids):
                fatal.append("unassigned_blocks and legacy unassigned_block_ids do not describe the same blocks.")
    if require_chapters:
        summary_ids = [chapter.get("chapter_id") for chapter in content.get("chapter_summaries", [])
                       if isinstance(chapter, dict)]
        for chapter_id in summary_ids:
            if chapter_id not in chapter_sources:
                incomplete.append("Chapter is absent from the reviewed outline: " + str(chapter_id))
        substantive = [chapter_id for chapter_id, sources in chapter_sources.items() if sources]
        missing = [chapter_id for chapter_id in substantive if chapter_id not in summary_ids]
        for chapter_id in missing:
            incomplete.append("Reviewed substantive chapter has no summary: " + chapter_id)
        expected_order = [chapter_id for chapter_id in chapter_sources if chapter_id in summary_ids]
        if summary_ids != expected_order:
            incomplete.append("Chapter summaries do not follow the reviewed outline order.")
        all_owned = set().union(*chapter_sources.values()) if chapter_sources else set()
        for chapter in content.get("chapter_summaries", []):
            if not isinstance(chapter, dict):
                continue
            chapter_id = chapter.get("chapter_id")
            own = chapter_sources.get(chapter_id, set())
            for block_id in chapter.get("source_blocks", []):
                if block_id in mapping and block_id not in own and block_id not in all_owned:
                    incomplete.append(f"Chapter {chapter_id} cites a block outside every reviewed chapter assignment: {block_id}")
    return fatal, incomplete, chapter_sources


def cross_chapter_records(content, chapter_sources):
    records = []
    for chapter in content.get("chapter_summaries", []):
        if not isinstance(chapter, dict):
            continue
        chapter_id = chapter.get("chapter_id")
        own = chapter_sources.get(chapter_id, set())
        for block_id in chapter.get("source_blocks", []):
            owners = sorted(owner for owner, members in chapter_sources.items()
                            if block_id in members and owner != chapter_id)
            if owners and block_id not in own:
                records.append({"chapter_id": chapter_id, "block_id": block_id,
                                "owner_chapter_ids": owners, "status": "requires_semantic_review"})
    return records


# ---------------------------------------------------------------------------
# M2: deterministic review candidates.  These helpers never judge scientific
# correctness; they only list tokens and coverage pointers for the Agent.

NUMBER_TOKEN = re.compile(
    # ASCII lookbehind (not \w) so numbers adjacent to CJK qualifiers such as
    # "约24个" are still found, while identifiers like "sample24" are skipped.
    r"(?<![A-Za-z0-9_.])[-+−–]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?\s*%?")
LATIN_UNIT_TERMS = (
    "wt%", "vol%", "mol%", "°C", "°F", "MPa", "GPa", "kPa", "Pa", "mmol", "mol",
    "mM", "µM", "μM", "uM", "nM", "pM", "mL", "µL", "μL", "uL", "nm", "µm",
    "μm", "um", "mm", "cm", "km", "mg", "µg", "μg", "ug", "kg", "ng", "kHz",
    "MHz", "GHz", "Hz", "ms", "min", "rpm", "kJ", "kW", "mV", "mA", "h", "s",
    "m", "g", "L", "M", "K", "N", "J", "W", "V", "A", "K",
)
CHINESE_UNIT_TERMS = (
    "摄氏度", "兆帕", "千帕", "纳米", "微米", "毫米", "厘米", "小时", "分钟",
    "样本", "倍", "个", "例", "组",
)
EN_NEGATION_TERMS = (
    "cannot", "can't", "couldn't", "didn't", "doesn't", "don't", "isn't",
    "wasn't", "weren't", "won't", "wouldn't", "shouldn't", "mustn't", "not",
    "no", "never", "neither", "nor", "none", "nothing", "without", "hardly",
    "scarcely", "barely", "unable", "fail", "fails", "failed", "lack", "lacks",
    "lacking", "absent", "absence", "exclude", "excludes", "excluded",
)
EN_MODALITY_TERMS = (
    "may", "might", "could", "should", "would", "must", "shall", "will", "can",
    "likely", "unlikely", "possibly", "probably", "perhaps", "potentially",
    "suggests", "suggest", "suggested", "indicates", "indicate", "indicated",
    "implies", "imply", "implied", "appears", "appear", "appeared", "seems",
    "seem", "seemed", "tends", "tend", "tended", "assumes", "assume", "assumed",
    "presumably", "arguably", "reportedly", "hypothesized", "hypothesize",
)
EN_QUALIFIER_TERMS = (
    "approximately", "about", "around", "roughly", "nearly", "almost", "circa",
    "only", "just", "merely", "solely", "at least", "at most", "up to",
    "more than", "less than", "greater than", "fewer than", "no more than",
    "no less than", "over", "under", "above", "below", "some", "several",
    "few", "many", "most", "all", "each", "every", "always", "sometimes",
    "often", "usually", "generally", "typically", "mainly", "primarily",
    "partially", "partly", "slightly", "significantly", "substantially",
    "markedly", "respectively", "in part", "in some cases", "on average",
)
ZH_NEGATION_TERMS = (
    "未报道", "未报告", "并不是", "尚未", "从未", "毫不", "并不", "并非",
    "没有", "不能", "无法", "不可", "缺乏", "缺少", "排除", "不", "没", "未", "无",
)
ZH_MODALITY_TERMS = (
    "可能", "或许", "也许", "大概", "推测", "预计", "倾向于", "潜在", "表明",
    "提示", "显示", "说明", "有望", "假定", "假设",
)
ZH_QUALIFIER_TERMS = (
    "大约", "接近", "至少", "至多", "最多", "最少", "不超过", "不低于", "只有",
    "部分", "一些", "某些", "大多数", "多数", "少数", "所有", "全部", "通常",
    "一般", "经常", "很少", "显著", "明显", "略微", "主要", "基本", "几乎",
    "约", "近", "仅",
)


def _english_pattern(terms, ignore_case=True):
    body = "|".join(re.escape(term) for term in sorted(terms, key=len, reverse=True))
    flags = re.IGNORECASE if ignore_case else 0
    return re.compile(r"(?<![A-Za-z])(" + body + r")(?![A-Za-z])", flags)


def _chinese_pattern(terms):
    return re.compile("|".join(re.escape(term) for term in sorted(terms, key=len, reverse=True)))


UNIT_PATTERN = _english_pattern(LATIN_UNIT_TERMS, ignore_case=False)
ZH_UNIT_PATTERN = _chinese_pattern(CHINESE_UNIT_TERMS)
TOKEN_PATTERNS = (
    ("number", NUMBER_TOKEN, "number"),
    ("unit", UNIT_PATTERN, "unit"),
    ("unit", ZH_UNIT_PATTERN, "unit"),
    ("negation", _english_pattern(EN_NEGATION_TERMS), "word"),
    ("negation", _chinese_pattern(ZH_NEGATION_TERMS), "word"),
    ("modality", _english_pattern(EN_MODALITY_TERMS), "word"),
    ("modality", _chinese_pattern(ZH_MODALITY_TERMS), "word"),
    ("qualifier", _english_pattern(EN_QUALIFIER_TERMS), "word"),
    ("qualifier", _chinese_pattern(ZH_QUALIFIER_TERMS), "word"),
)


def _audit_text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def extract_audit_tokens(text):
    """Extract numeric/unit/negation/modality/qualifier candidates, not facts."""
    tokens = []
    seen = set()
    for category, pattern, mode in TOKEN_PATTERNS:
        for match in pattern.finditer(text or ""):
            raw = match.group(0).strip()
            if not raw:
                continue
            if mode == "number":
                normalized = re.sub(r"[\s,]", "", raw).replace("−", "-").replace("–", "-").casefold()
            elif mode == "unit":
                normalized = raw
            else:
                normalized = re.sub(r"\s+", " ", raw).casefold()
            key = (category, normalized)
            if key in seen:
                continue
            seen.add(key)
            tokens.append({"token": raw, "category": category, "normalized": normalized})
    return tokens


def semantic_audit_candidates(content, evidence):
    """Per-claim token hints; every entry explicitly requires Agent review."""
    claims = content.get("claims", [])
    if not isinstance(claims, list):
        claims = []
    evidence_by_id = {item.get("evidence_id"): item for item in (evidence or [])
                      if isinstance(item, dict)}
    candidates = []
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        claim_text = _audit_text(claim.get("text"))
        conditions = claim.get("conditions")
        conditions_text = _audit_text(conditions)
        claim_tokens = extract_audit_tokens(claim_text + "\n" + conditions_text)
        claim_keys = {(item["category"], item["normalized"]) for item in claim_tokens}
        linked = []
        union_tokens = []
        union_keys = set()
        links = claim.get("evidence_ids", [])
        if not isinstance(links, list):
            links = []
        for evidence_id in links:
            item = evidence_by_id.get(evidence_id)
            if item is None:
                continue
            quote = _audit_text(item.get("quote"))
            tokens = extract_audit_tokens(quote)
            for token in tokens:
                key = (token["category"], token["normalized"])
                if key not in union_keys:
                    union_keys.add(key)
                    union_tokens.append(token)
            linked.append({"evidence_id": item.get("evidence_id"), "block_id": item.get("block_id"),
                           "quote": quote, "tokens": tokens})
        candidates.append({
            "claim_id": claim.get("claim_id"),
            "target": claim.get("target"),
            "statement_type": claim.get("statement_type"),
            "claim_text": claim_text,
            "conditions": conditions,
            "claim_tokens": claim_tokens,
            "evidence": linked,
            "claim_tokens_not_found_in_evidence": [
                token for token in claim_tokens
                if (token["category"], token["normalized"]) not in union_keys],
            "evidence_tokens_not_found_in_claim": [
                token for token in union_tokens
                if (token["category"], token["normalized"]) not in claim_keys],
            "requires_agent_review": True,
            "automatic_verdict": "none_candidate_hints_only",
            "note": ("Token differences are heuristic review hints, never automatic errors. "
                     "Paraphrase, spelled-out numbers, synonyms and valid conditions may explain them; "
                     "the Agent must compare claim, conditions and quoted source text."),
        })
    return candidates


def coverage_matrix(content, outline, scope):
    """Map every claim-required target to its claims and coverage status."""
    scope = set(scope)
    claims = content.get("claims", [])
    if not isinstance(claims, list):
        claims = []
    claims_by_target = {}
    for claim in claims:
        if isinstance(claim, dict) and isinstance(claim.get("target"), str):
            claims_by_target.setdefault(claim["target"], []).append(claim)

    def target_entry(target, **extra):
        linked = claims_by_target.get(target, [])
        claim_ids = [claim.get("claim_id") for claim in linked]
        without_evidence = [claim.get("claim_id") for claim in linked if not claim.get("evidence_ids")]
        return {**extra, "target": target, "claim_ids": claim_ids,
                "coverage": "covered" if claim_ids else "missing_claim",
                "claims_without_evidence": without_evidence}

    chapters = []
    chapter_values = content.get("chapter_summaries", [])
    if not isinstance(chapter_values, list):
        chapter_values = []
    outline_chapters = {}
    if isinstance(outline, dict) and isinstance(outline.get("chapters"), list):
        outline_chapters = {chapter.get("chapter_id"): chapter
                            for chapter in outline["chapters"] if isinstance(chapter, dict)}
    if "chapter_summaries" in scope:
        for index, chapter in enumerate(chapter_values, 1):
            chapter = chapter if isinstance(chapter, dict) else {}
            outline_chapter = outline_chapters.get(chapter.get("chapter_id"), {})
            chapters.append(target_entry(
                f"chapter_summaries[{index}]", chapter_id=chapter.get("chapter_id"),
                chapter_title=chapter.get("chapter_title"),
                outline_status=outline_chapter.get("status"),
                source_block_ids=chapter.get("source_blocks", [])))
    card_fields = []
    if "paper_card" in scope:
        card = content.get("paper_card", {})
        card = card if isinstance(card, dict) else {}
        for field in (*CARD_FIELDS, "unresolved_questions"):
            entry = target_entry("paper_card." + field, field=field,
                                 value_present=non_empty(card.get(field)))
            if not entry["value_present"] and not entry["claim_ids"]:
                entry["coverage"] = "empty_field_no_claim_required"
            card_fields.append(entry)
    points = []
    if "knowledge_points" in scope:
        values = content.get("knowledge_points", [])
        values = values if isinstance(values, list) else []
        for index, point in enumerate(values, 1):
            point = point if isinstance(point, dict) else {}
            points.append(target_entry(f"knowledge_points[{index}]", knowledge_point_id=point.get("id"),
                                       category=point.get("category")))
    unassigned = outline.get("unassigned_blocks", []) if isinstance(outline, dict) else []
    unassigned = unassigned if isinstance(unassigned, list) else []
    by_status = {}
    for item in unassigned:
        if isinstance(item, dict):
            status = str(item.get("status"))
            by_status[status] = by_status.get(status, 0) + 1
    entries = chapters + card_fields + points
    return {
        "schema_version": "notes-coverage-matrix/v1",
        "chapters": chapters,
        "paper_card_fields": card_fields,
        "knowledge_points": points,
        "unassigned_disposition": {
            "status": "recorded" if isinstance(outline, dict) else "outline_unavailable",
            "total": len(unassigned),
            "by_status": by_status,
            "block_ids": [item.get("block_id") for item in unassigned if isinstance(item, dict)],
            "requires_review_block_ids": [item.get("block_id") for item in unassigned
                                          if isinstance(item, dict) and item.get("status") == "requires_review"],
        },
        "summary": {
            "targets": len(entries),
            "covered": sum(1 for entry in entries if entry["coverage"] == "covered"),
            "missing_claim": sum(1 for entry in entries if entry["coverage"] == "missing_claim"),
            "claims_without_evidence": sum(len(entry["claims_without_evidence"]) for entry in entries),
        },
        "note": "Mechanical target/claim mapping only; it does not prove semantic support.",
    }


def validate_claim_reviews(claims, value):
    """Gate v1 success on exactly one explicit, supported review per claim."""
    fatal, incomplete = [], []
    if value is None:
        return fatal, ["claim-evidence/v1 success requires one notes_review.claim_reviews entry "
                       "per claim; the review array is absent."]
    if not isinstance(value, list):
        return ["claim-evidence/v1 notes_review.claim_reviews must be an array."], incomplete
    expected = [claim.get("claim_id") for claim in claims
                if isinstance(claim, dict) and isinstance(claim.get("claim_id"), str)]
    seen = {}
    for index, item in enumerate(value, 1):
        label = f"claim_reviews[{index}]"
        if not isinstance(item, dict):
            fatal.append(label + " must be an object.")
            continue
        claim_id = item.get("claim_id")
        if not isinstance(claim_id, str) or not claim_id.strip():
            fatal.append(label + " requires a non-empty claim_id.")
            continue
        seen.setdefault(claim_id, []).append(item)
        if not isinstance(item.get("issues", []), list):
            fatal.append(label + " issues must be an array.")
    for claim_id in expected:
        entries = seen.get(claim_id, [])
        if not entries:
            incomplete.append("Missing claim review: " + claim_id)
            continue
        if len(entries) > 1:
            incomplete.append("Duplicate claim review: " + claim_id)
            continue
        item = entries[0]
        if item.get("status") != "reviewed":
            incomplete.append(f"Claim review {claim_id} status is {item.get('status')!r}, not reviewed.")
        if item.get("status") == "issue_retained":
            incomplete.append(f"Claim review {claim_id} retains issues: "
                              + json.dumps(item.get("issues", []), ensure_ascii=False))
        if item.get("evidence_fit") != "supported":
            incomplete.append(f"Claim review {claim_id} evidence_fit is {item.get('evidence_fit')!r}, not supported.")
        if item.get("numeric_qualifier_checked") is not True:
            incomplete.append(f"Claim review {claim_id} numeric_qualifier_checked is not true.")
        if item.get("conditions_checked") is not True:
            incomplete.append(f"Claim review {claim_id} conditions_checked is not true.")
    for claim_id in seen:
        if claim_id not in expected:
            incomplete.append("Claim review references an unknown claim_id: " + claim_id)
    return fatal, incomplete


def prepare_batches(manifest, outline, work_dir: Path, max_blocks=12):
    """Split a reviewed outline into deterministic source-only reading batches."""
    if not isinstance(max_blocks, int) or isinstance(max_blocks, bool) or max_blocks < 1:
        raise ValueError("--max-blocks must be a positive integer.")
    if not isinstance(outline, dict):
        raise ValueError("Batching requires one reviewed notes_outline.json object.")
    if outline.get("status") != "reviewed":
        raise ValueError("Batching requires outline status=reviewed; current status: "
                         + str(outline.get("status")))
    if outline.get("case_id") != manifest.get("case_id"):
        raise ValueError("notes_outline.json belongs to another case or lacks the current case_id.")
    source_hash = sources_sha256(manifest)
    if outline.get("source_blocks_sha256") != source_hash:
        raise ValueError("notes_outline.json source hash does not match the current material manifest.")
    chapters = outline.get("chapters")
    if not isinstance(chapters, list):
        raise ValueError("notes_outline.chapters must be an array.")
    mapping = source_map(manifest)
    source_order = {block.get("block_id"): index for index, block in enumerate(block_sequence(manifest))}
    outline_hash = stable_hash(outline)
    owners = {}
    chapter_ids = set()
    batches = []
    skipped_empty = []
    for chapter_index, chapter in enumerate(chapters, 1):
        if not isinstance(chapter, dict):
            raise ValueError(f"outline.chapters[{chapter_index}] must be an object.")
        chapter_id = chapter.get("chapter_id")
        if not isinstance(chapter_id, str) or not chapter_id.strip():
            raise ValueError(f"outline.chapters[{chapter_index}] lacks a stable chapter_id.")
        if chapter_id in chapter_ids:
            raise ValueError("Duplicate outline chapter_id: " + chapter_id)
        chapter_ids.add(chapter_id)
        source_ids = chapter.get("source_block_ids", [])
        if not isinstance(source_ids, list) or any(not isinstance(item, str) for item in source_ids):
            raise ValueError("Outline source_block_ids must be an array of block IDs for " + chapter_id)
        unknown = [item for item in source_ids if item not in mapping]
        if unknown:
            raise ValueError("Outline chapter " + chapter_id + " cites unknown blocks: " + ", ".join(unknown))
        for block_id in source_ids:
            if block_id in owners:
                raise ValueError("Source block is assigned to multiple chapters or repeated: " + block_id)
            owners[block_id] = chapter_id
        known_order = [source_order[block_id] for block_id in source_ids]
        if known_order != sorted(known_order):
            raise ValueError("Outline chapter has source blocks in reverse/inverted source order: " + chapter_id)
        if not source_ids:
            skipped_empty.append(chapter_id)
            continue
        parts = [source_ids[start:start + max_blocks] for start in range(0, len(source_ids), max_blocks)]
        for part_index, part in enumerate(parts, 1):
            batch_id = f"batch_{len(batches) + 1:03d}"
            chapter_meta = {key: chapter.get(key) for key in
                            ("chapter_id", "chapter_title", "section_id", "section_key",
                             "section_level", "section_path", "status")
                            if chapter.get(key) is not None}
            chapter_meta.update({"chapter_index": chapter_index, "chapter_part": part_index,
                                 "chapter_parts": len(parts)})
            batch = {
                "schema_version": "notes-batch/v1",
                "case_id": manifest.get("case_id"),
                "source_blocks_sha256": source_hash,
                "outline_sha256": outline_hash,
                "batch_id": batch_id,
                "chapter": chapter_meta,
                "source_block_ids": list(part),
                "source_blocks": [copy.deepcopy(mapping[block_id]) for block_id in part],
                "instructions": [
                    "Read these complete source blocks and write the shard named in batch_plan.json.",
                    "The shard carries result.chapter_summaries/result.claims, optional "
                    "result.knowledge_points, and top-level evidence/uncertainties/change_log.",
                    "This batch contains source material only; no scientific summary has been generated.",
                ],
            }
            batches.append((batch, chapter_meta, part))
    directory = work_dir / "notes_batches"
    directory.mkdir(parents=True, exist_ok=True)
    plan_batches = []
    for batch, chapter_meta, part in batches:
        batch_file = batch["batch_id"] + ".json"
        dump_json(directory / batch_file, batch)
        plan_batches.append({
            "batch_id": batch["batch_id"],
            "batch_file": batch_file,
            "shard_file": batch["batch_id"] + ".shard.json",
            "chapter_id": chapter_meta.get("chapter_id"),
            "chapter_title": chapter_meta.get("chapter_title"),
            "chapter_part": chapter_meta["chapter_part"],
            "chapter_parts": chapter_meta["chapter_parts"],
            "source_block_ids": list(part),
            "block_count": len(part),
            "batch_sha256": file_hash(directory / batch_file),
        })
    plan = {
        "schema_version": "notes-batch-plan/v1",
        "case_id": manifest.get("case_id"),
        "source_blocks_sha256": source_hash,
        "outline_sha256": outline_hash,
        "max_blocks": max_blocks,
        "status": "awaiting_agent_shards",
        "batch_count": len(plan_batches),
        "batches": plan_batches,
        "skipped_empty_chapter_ids": skipped_empty,
        "unassigned_block_ids": outline.get("unassigned_block_ids", []),
        "unassigned_blocks": outline.get("unassigned_blocks", []),
        "instructions": [
            "Batches follow reviewed outline order and source order; a chapter may span several batches.",
            "Write each shard next to this plan using the shard_file name; keep case/hash/batch_id unchanged.",
            "Merge with merge-shards into a full semantic skeleton, then render, perform the actual Agent "
            "review and finalize; merging never marks success or replaces semantic review.",
        ],
    }
    dump_json(directory / "batch_plan.json", plan)
    return plan


def _merge_ids(target, seen, values, key, label, errors):
    for item in values:
        item_id = item.get(key) if isinstance(item, dict) else None
        if isinstance(item_id, str) and item_id.strip():
            if item_id in seen:
                errors.append(f"Duplicate {label}: {item_id}")
                continue
            seen.add(item_id)
        target.append(item)


def merge_shards(skeleton, plan, plan_dir: Path):
    """Deterministically concatenate Agent shards into a deep-copied skeleton."""
    errors = []
    if not isinstance(skeleton, dict):
        raise ValueError("The semantic skeleton must be one JSON object.")
    if not isinstance(plan, dict) or not isinstance(plan.get("batches"), list):
        raise ValueError("batch_plan.json must contain one object with a batches array.")
    if skeleton.get("case_id") != plan.get("case_id"):
        raise ValueError("Skeleton case_id does not match the batch plan case_id.")
    if not isinstance(skeleton.get("result"), dict):
        raise ValueError("The semantic skeleton must contain a result object; merge only concatenates "
                         "Agent content and never creates paper_card/review fields.")
    merged = copy.deepcopy(skeleton)
    result = merged["result"]
    for field in ("chapter_summaries", "claims", "knowledge_points"):
        if field in result and not isinstance(result[field], list):
            raise ValueError("Skeleton result." + field + " must be an array when present.")
        result.setdefault(field, [])
    for field in ("evidence", "uncertainties", "change_log"):
        if field in merged and not isinstance(merged[field], list):
            raise ValueError("Skeleton " + field + " must be an array when present.")
        merged.setdefault(field, [])
    # Rebuild base lists through the same duplicate check used for shards.
    base = {field: list(result[field]) for field in ("chapter_summaries", "claims", "knowledge_points")}
    base["evidence"] = list(merged["evidence"])
    for field in base:
        (result if field != "evidence" else merged)[field] = []
    seen = {"chapter_id": set(), "claim_id": set(), "id": set(), "evidence_id": set()}
    _merge_ids(result["chapter_summaries"], seen["chapter_id"], base["chapter_summaries"],
               "chapter_id", "chapter_id", errors)
    _merge_ids(result["claims"], seen["claim_id"], base["claims"], "claim_id", "claim_id", errors)
    _merge_ids(result["knowledge_points"], seen["id"], base["knowledge_points"], "id",
               "knowledge-point id", errors)
    _merge_ids(merged["evidence"], seen["evidence_id"], base["evidence"], "evidence_id", "evidence_id", errors)
    merged_ids, missing = [], []
    for entry in plan["batches"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("batch_id"), str):
            errors.append("Each batch plan entry requires a batch_id.")
            continue
        batch_id = entry["batch_id"]
        shard_name = entry.get("shard_file", batch_id + ".shard.json")
        shard_path = plan_dir / shard_name
        if not shard_path.is_file():
            missing.append(batch_id)
            continue
        try:
            shard = load_json(shard_path)
        except Exception as exc:
            errors.append(f"Cannot read shard {batch_id}: {type(exc).__name__}: {exc}")
            continue
        if not isinstance(shard, dict):
            errors.append("Shard must be one object: " + batch_id)
            continue
        for field, expected, message in (
                ("case_id", plan.get("case_id"), "case_id"),
                ("source_blocks_sha256", plan.get("source_blocks_sha256"), "source hash"),
                ("outline_sha256", plan.get("outline_sha256"), "outline hash"),
                ("batch_id", batch_id, "batch_id")):
            if shard.get(field) != expected:
                errors.append(f"Shard {batch_id} has mismatched {message}: {shard.get(field)!r}")
        shard_result = shard.get("result")
        if not isinstance(shard_result, dict):
            errors.append("Shard result must be an object: " + batch_id)
            continue
        shard_lists = {}
        for field in ("chapter_summaries", "claims", "knowledge_points"):
            value = shard_result.get(field, [])
            if not isinstance(value, list):
                errors.append(f"Shard {batch_id} result.{field} must be an array.")
                value = []
            shard_lists[field] = value
        for field in ("evidence", "uncertainties", "change_log"):
            value = shard.get(field, [])
            if not isinstance(value, list):
                errors.append(f"Shard {batch_id} {field} must be an array.")
                value = []
            shard_lists[field] = value
        _merge_ids(result["chapter_summaries"], seen["chapter_id"], shard_lists["chapter_summaries"],
                   "chapter_id", "chapter_id", errors)
        _merge_ids(result["claims"], seen["claim_id"], shard_lists["claims"], "claim_id", "claim_id", errors)
        _merge_ids(result["knowledge_points"], seen["id"], shard_lists["knowledge_points"], "id",
                   "knowledge-point id", errors)
        _merge_ids(merged["evidence"], seen["evidence_id"], shard_lists["evidence"], "evidence_id",
                   "evidence_id", errors)
        merged["uncertainties"].extend(copy.deepcopy(shard_lists["uncertainties"]))
        merged["change_log"].extend(copy.deepcopy(shard_lists["change_log"]))
        merged_ids.append(batch_id)
    if errors:
        raise ValueError("Merge-shards validation failed:\n" + "\n".join(errors))
    if missing:
        merged["status"] = "partial"
        if "status" in result:
            result["status"] = "partial"
        merged["uncertainties"].append({
            "field": "notes_batches",
            "reason": "Batch shards are missing; only the real merged content is retained.",
            "missing_batch_ids": missing,
            "action": "Write the missing shards, rerun merge-shards, then render, review and finalize.",
        })
    merged["change_log"].append({"action": "merge_batch_shards", "merged_batch_ids": merged_ids,
                                 "missing_batch_ids": missing,
                                 "note": "Concatenation only; render, Agent claim review and finalize remain required."})
    summary = {"merged_batch_ids": merged_ids, "missing_batch_ids": missing,
               "status": merged.get("status"),
               "chapter_summaries": len(result["chapter_summaries"]),
               "claims": len(result["claims"]), "evidence": len(merged["evidence"])}
    return merged, summary


def anchor_record(block_id, mapping):
    block = mapping[block_id]
    return {key: block.get(key) for key in
            ("block_id", "source_file", "source_id", "paragraph_id", "page", "bbox",
             "line_start", "line_end", "kind", "extraction", "document_id", "paper_id",
             "section_id", "section_key", "section_level")
            if block.get(key) is not None}


def display(value):
    if value is None or value == "" or value == [] or value == {}:
        return "Not reported in the supplied material."
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "; ".join(display(item) for item in value)
    if isinstance(value, (dict, int, float)) and not isinstance(value, bool):
        return json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else str(value)
    return str(value)


def render_markdown(content, uncertainties, mapping, source_hash, evidence=None, claim_version=None):
    card = content["paper_card"]
    title = card.get("title") if isinstance(card, dict) else None
    lines = ["# Literature notes" + (": " + str(title) if isinstance(title, str) and title.strip() else ""),
             "", f"- Source blocks SHA-256: `{source_hash}`", "", "## Paper card", ""]
    preferred = ["title", "authors", "year", *CARD_FIELDS, "unresolved_questions"]
    keys = list(dict.fromkeys(preferred + list(card)))
    for key in keys:
        lines.append(f"- **{key}**: {display(card.get(key))}")
    lines.extend(["", "## Chapter summaries", ""])
    for chapter in content["chapter_summaries"]:
        if not isinstance(chapter, dict):
            continue
        lines.extend([f"### {display(chapter.get('chapter_id'))} — {display(chapter.get('chapter_title'))}", "",
                      display(chapter.get("summary")), ""])
        if chapter.get("key_points"):
            lines.append("Key points:")
            for point in chapter["key_points"]:
                lines.append("- " + display(point))
            lines.append("")
        for block_id in chapter.get("source_blocks", []):
            if block_id in mapping:
                lines.append("- Source: `" + block_id + "` — " + json.dumps(anchor_record(block_id, mapping), ensure_ascii=False))
        lines.append("")
    lines.extend(["## Knowledge points", ""])
    for point in content["knowledge_points"]:
        if not isinstance(point, dict):
            continue
        lines.extend([f"### {display(point.get('id'))} — {display(point.get('category'))}", "",
                      display(point.get("content")), ""])
        for field, label in (("canonical_term", "Canonical term"), ("aliases", "Aliases"),
                             ("abbreviations", "Abbreviations"), ("conditions", "Conditions"),
                             ("conflicts_with", "Explicit conflict candidates")):
            if field in point and point[field] not in (None, "", []):
                lines.append(f"- {label}: " + display(point[field]))
        for block_id in point.get("source_blocks", []):
            if block_id in mapping:
                lines.append("- Source: `" + block_id + "` — " + json.dumps(anchor_record(block_id, mapping), ensure_ascii=False))
        lines.append("")
    if claim_version == CLAIM_EVIDENCE_V1:
        lines.extend(["## Claims and evidence", ""])
        evidence_by_id = {item.get("evidence_id"): item for item in (evidence or [])
                          if isinstance(item, dict)}
        for claim in content.get("claims", []):
            if not isinstance(claim, dict):
                continue
            lines.extend([f"### {display(claim.get('claim_id'))} — {display(claim.get('target'))}", "",
                          "- **Target**: " + display(claim.get("target")),
                          "- **Text**: " + display(claim.get("text")),
                          "- **Conditions**: " + display(claim.get("conditions")),
                          "- **Type**: " + display(claim.get("statement_type")), ""])
            for evidence_id in claim.get("evidence_ids", []):
                item = evidence_by_id.get(evidence_id)
                if not item:
                    continue
                lines.append(f"- **Evidence `{evidence_id}`** (`{item.get('block_id')}`): {display(item.get('quote'))}")
                if item.get("block_id") in mapping:
                    lines.append("  - Location: " + json.dumps(anchor_record(item["block_id"], mapping), ensure_ascii=False))
            lines.append("")
    lines.extend(["## Review and reuse", ""])
    for key, value in content["review_and_reuse"].items():
        lines.append(f"- **{key}**: {display(value)}")
    lines.extend(["", "## Uncertainties", ""])
    if uncertainties:
        for item in uncertainties:
            lines.append("- " + display(item))
    else:
        lines.append("- None declared by the Agent; this is not a proof that no uncertainty exists.")
    return "\n".join(lines).rstrip() + "\n"


def blank_review(case_id, source_hash, content_hash):
    return {
        "schema_version": "notes-review/v1",
        "case_id": case_id,
        "source_blocks_sha256": source_hash,
        "content_sha256": content_hash,
        "status": "incomplete",
        "chapter_coverage": {"performed": False, "source_order_checked": False, "issues": []},
        "paper_card_fields": {"performed": False, "issues": []},
        "anchor_review": {"performed": False, "cross_chapter_anchors_reviewed": False, "issues": []},
        "numeric_qualifier_review": {"performed": False, "issues": []},
        "conflict_review": {"performed": False, "issues": []},
        "reuse_review": {"performed": False, "notes_md_reread": False, "index_checked": False, "issues": []},
        "unperformed_checks": ["all semantic reviews require the current Agent"],
    }


def invalidate_final_outputs(output: Path):
    """A new render invalidates every prior final-status artifact immediately."""
    output.mkdir(parents=True, exist_ok=True)
    for name in ("result.json", "validation.json", "agent_review.json", "notes_gate.json", "run_log.txt"):
        target = output / name
        if target.is_symlink() or target.is_file():
            target.unlink()


def record_render_failure(output: Path, case_id, source_hash, content_hash, errors, review=None):
    review = review if isinstance(review, dict) else blank_review(case_id, source_hash, content_hash)
    review["status"] = "failed"
    review["errors"] = list(errors)
    review["unperformed_checks"] = ["render failed; semantic review must be repeated after correction"]
    dump_json(output / "notes_review.json", review)
    dump_json(output / "result.json", {
        "case_id": case_id, "status": "failed", "result": None, "sources": [],
        "uncertainties": [{"field": "render", "reason": str(error),
                           "action": "Correct the notes inputs, rerender and repeat the affected review."}
                          for error in errors],
        "change_log": [{"action": "invalidate_stale_success_after_render_failure"}],
    })
    dump_json(output / "validation.json", {
        "schema_version": "notes-render-validation/v1", "case_id": case_id,
        "status": "failed", "errors": list(errors), "warnings": [],
        "checks": [{"name": "current_render_completed", "passed": False}],
    })
    dump_json(output / "notes_gate.json", {"case_id": case_id, "status": "failed",
                                            "errors": list(errors), "limitations": []})
    atomic_write(output / "run_log.txt", "Notes render failed; prior final status was invalidated.\n" +
                 "\n".join("ERROR: " + str(error) for error in errors) + "\n")


def render_notes(manifest, value, outline, output: Path, draft_value=None):
    output.mkdir(parents=True, exist_ok=True)
    mapping = source_map(manifest)
    source_hash = sources_sha256(manifest)
    draft_value = value if draft_value is None else draft_value
    claim_version = claim_evidence_version(value) or claim_evidence_version(draft_value)
    content, uncertainties, present, case_id = extract_content(value)
    if claim_version == CLAIM_EVIDENCE_V1:
        content.setdefault("claims", [])
    content_hash = stable_hash({"content": content, "uncertainties": uncertainties})
    draft_result = draft_value.get("result") if isinstance(draft_value, dict) else None
    draft_result_hash = stable_hash(draft_result)
    outline_hash = stable_hash(outline) if isinstance(outline, dict) else None
    scope, scope_errors = notes_scope(value, manifest)
    fatal, incomplete = validate_content(content, uncertainties, present, mapping, scope)
    fatal.extend(scope_errors)
    value_claim_version = claim_evidence_version(value)
    draft_claim_version = claim_evidence_version(draft_value)
    if value_claim_version and draft_claim_version and value_claim_version != draft_claim_version:
        fatal.append("Canonical notes and semantic draft declare different claim_evidence_version values.")
    if claim_version is not None and claim_version != CLAIM_EVIDENCE_V1:
        fatal.append("Unsupported claim_evidence_version: " + str(claim_version))
    outline_fatal, outline_incomplete, chapter_sources = validate_outline(
        outline, manifest, content, "chapter_summaries" in scope, claim_version)
    fatal.extend(outline_fatal)
    incomplete.extend(outline_incomplete)
    if case_id != manifest.get("case_id"):
        fatal.append("Notes content case_id does not equal the input case_id.")
    if draft_value is not value and isinstance(draft_value, dict):
        draft_content, draft_uncertainties, draft_present, _ = extract_content(draft_value)
        if draft_present and (draft_content != content or draft_uncertainties != uncertainties):
            fatal.append("Canonical draft result and separate notes_content.json diverge.")
        draft_scope, draft_scope_errors = notes_scope(draft_value, manifest)
        fatal.extend(draft_scope_errors)
        if draft_scope != scope:
            fatal.append("The semantic draft and separate notes_content.json declare different note scopes.")
        if value.get("uncertainties", []) != draft_value.get("uncertainties", []):
            fatal.append("notes_content.json uncertainties differ from the semantic draft.")
    if isinstance(draft_result, dict):
        if "uncertainties" in draft_result and draft_result["uncertainties"] != uncertainties:
            fatal.append("Contracted result uncertainties differ from the canonical notes uncertainties.")
        if "change_log" in draft_result and draft_result["change_log"] != draft_value.get("change_log", []):
            fatal.append("Contracted result change_log differs from the semantic draft change_log.")
    evidence = draft_value.get("evidence", []) if isinstance(draft_value, dict) else []
    if not isinstance(evidence, list):
        fatal.append("Draft evidence must be an array.")
        evidence = []
    for index, item in enumerate(evidence, 1):
        if not isinstance(item, dict):
            fatal.append(f"evidence[{index}] must be an object.")
            continue
        block_id = item.get("block_id")
        if block_id not in mapping:
            fatal.append(f"evidence[{index}] cites unknown source block: {block_id}")
        elif not quote_in_sources(item.get("quote"), {block_id: mapping[block_id]}):
            fatal.append(f"evidence[{index}] quote is not present in its cited source block.")
    if claim_version == CLAIM_EVIDENCE_V1:
        claim_fatal, claim_incomplete = validate_claim_evidence(content, evidence, scope)
        fatal.extend(claim_fatal)
        incomplete.extend(claim_incomplete)
    evidence_hash = stable_hash(evidence)
    review = blank_review(manifest.get("case_id"), source_hash, content_hash)
    review["notes_scope"] = scope
    review["outline_sha256"] = outline_hash
    review["draft_result_sha256"] = draft_result_hash
    review["evidence_sha256"] = evidence_hash
    coverage = audit = None
    if claim_version == CLAIM_EVIDENCE_V1:
        coverage = coverage_matrix(content, outline, scope)
        audit = semantic_audit_candidates(content, evidence)
        review["claim_evidence_version"] = claim_version
        review["coverage_matrix"] = coverage
        review["coverage_matrix_sha256"] = stable_hash(coverage)
        review["semantic_audit_candidates"] = audit
        review["semantic_audit_sha256"] = stable_hash(audit)
        review["claim_reviews"] = []
        review["claim_review_instructions"] = (
            "For every claim_id listed here, the Agent must add exactly one claim_reviews entry with "
            "claim_id, status (reviewed|issue_retained), evidence_fit (supported|partial|unsupported), "
            "numeric_qualifier_checked (bool), conditions_checked (bool) and an issues array. "
            "Semantic audit candidates are hints only; they never auto-flag errors.")
        review["claim_ids"] = [claim.get("claim_id") for claim in content.get("claims", [])
                               if isinstance(claim, dict) and isinstance(claim.get("claim_id"), str)]
    review["errors"] = fatal
    review["mechanical_completeness_issues"] = incomplete
    if fatal:
        for name in ("notes.md", "notes_index.json"):
            target = output / name
            if target.is_symlink() or target.is_file():
                target.unlink()
        record_render_failure(output, manifest.get("case_id"), source_hash, content_hash, fatal, review)
        return {"status": "failed", "errors": fatal, "limitations": incomplete}
    cross_chapter = cross_chapter_records(content, chapter_sources)
    anchor_ids = []
    for chapter in content["chapter_summaries"]:
        anchor_ids.extend(chapter.get("source_blocks", []))
    for point in content["knowledge_points"]:
        anchor_ids.extend(point.get("source_blocks", []))
    for item in evidence:
        anchor_ids.append(item["block_id"])
    index = {
        "schema_version": "notes-index/v1",
        "case_id": manifest.get("case_id"),
        "source_blocks_sha256": source_hash,
        "content_sha256": content_hash,
        "outline_sha256": outline_hash,
        "draft_result_sha256": draft_result_hash,
        "evidence_sha256": evidence_hash,
        "notes_scope": scope,
        "render_status": "rendered_from_agent_content",
        **content,
        "uncertainties": uncertainties,
        "anchors": [anchor_record(block_id, mapping) for block_id in dict.fromkeys(anchor_ids)],
        "cross_chapter_anchors": cross_chapter,
        "knowledge_point_audit": build_knowledge_point_audit(content.get("knowledge_points", [])),
        "term_index": build_term_index(content.get("knowledge_points", [])),
    }
    if claim_version == CLAIM_EVIDENCE_V1:
        index["claim_evidence_version"] = claim_version
        index["evidence"] = evidence
    atomic_write(output / "notes.md", render_markdown(
        content, uncertainties, mapping, source_hash, evidence=evidence, claim_version=claim_version))
    dump_json(output / "notes_index.json", index)
    review["notes_md_sha256"] = file_hash(output / "notes.md")
    review["notes_index_sha256"] = file_hash(output / "notes_index.json")
    review["cross_chapter_anchor_count"] = len(cross_chapter)
    if not cross_chapter:
        review["anchor_review"]["cross_chapter_anchors_reviewed"] = True
    dump_json(output / "notes_review.json", review)
    return {"status": "rendered", "errors": [], "limitations": incomplete,
            "notes_md": str(output / "notes.md"), "notes_index": str(output / "notes_index.json")}


def search_notes(index, query=None, category=None, claim_id=None, chapter_id=None,
                 source_file=None, limit=50):
    """Search existing notes records only; all matching is case-folded substring/exact filtering."""
    if not isinstance(index, dict):
        raise ValueError("Search index must be one notes_index.json object.")
    collections = {}
    for field in ("knowledge_points", "claims", "chapter_summaries", "anchors", "evidence"):
        value = index.get(field, [])
        if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
            raise ValueError("Search index field " + field + " must be an array of objects when present.")
        collections[field] = value
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("--limit must be a positive integer.")
    filters = {"query": query, "category": category, "claim_id": claim_id,
               "chapter_id": chapter_id, "source_file": source_file}
    for name, value in filters.items():
        if value is not None and not isinstance(value, str):
            raise ValueError("--" + name.replace("_", "-") + " must be a string.")
    if not any(isinstance(value, str) and value.strip() for value in filters.values()):
        raise ValueError("Search requires --query or at least one of --category, --claim-id, "
                         "--chapter-id and --source-file.")
    needle = normalized_term(query)
    category_key = normalized_term(category)
    claim_key = normalized_term(claim_id)
    chapter_key = normalized_term(chapter_id)
    source_key = normalized_term(source_file)
    anchors = {item.get("block_id"): item for item in collections["anchors"]
               if isinstance(item.get("block_id"), str)}
    evidence = {item.get("evidence_id"): item for item in collections["evidence"]
                if isinstance(item.get("evidence_id"), str)}
    claims = collections["claims"]

    def linked_evidence_ids(target):
        links = []
        for claim in claims:
            if claim.get("target") != target:
                continue
            values = claim.get("evidence_ids", [])
            if isinstance(values, list):
                for value in values:
                    if isinstance(value, str) and value not in links:
                        links.append(value)
        return links

    def locations(block_ids):
        return [copy.deepcopy(anchors[block_id]) for block_id in dict.fromkeys(block_ids)
                if block_id in anchors]

    def source_matches(block_ids):
        if not source_key:
            return True
        return any(normalized_term(anchors[block_id].get("source_file")) == source_key
                   for block_id in block_ids if block_id in anchors)

    def query_matches(values):
        return not needle or any(needle in normalized_term(value) for value in values)

    results = []
    if not claim_key and not chapter_key:
        for position, point in enumerate(collections["knowledge_points"], 1):
            point_id = point.get("id")
            if category_key and normalized_term(point.get("category")) != category_key:
                continue
            block_ids = [value for value in point.get("source_blocks", []) if isinstance(value, str)] \
                if isinstance(point.get("source_blocks", []), list) else []
            if not source_matches(block_ids):
                continue
            searchable = [point.get("content"), point.get("canonical_term")]
            for field in ("aliases", "abbreviations"):
                values = point.get(field, [])
                if isinstance(values, list):
                    searchable.extend(values)
            if not query_matches(searchable):
                continue
            target = f"knowledge_points[{position}]"
            results.append({"type": "knowledge_point", "id": point_id,
                            "text": point.get("content"), "category": point.get("category"),
                            "target": target, "evidence_ids": linked_evidence_ids(target),
                            "source_block_ids": block_ids, "locations": locations(block_ids)})
    if not category_key and not chapter_key:
        for claim in claims:
            current_id = claim.get("claim_id")
            if claim_key and normalized_term(current_id) != claim_key:
                continue
            evidence_ids = [value for value in claim.get("evidence_ids", []) if isinstance(value, str)] \
                if isinstance(claim.get("evidence_ids", []), list) else []
            block_ids = [evidence[value]["block_id"] for value in evidence_ids
                         if value in evidence and isinstance(evidence[value].get("block_id"), str)]
            if not source_matches(block_ids) or not query_matches([claim.get("text")]):
                continue
            results.append({"type": "claim", "id": current_id, "text": claim.get("text"),
                            "target": claim.get("target"), "evidence_ids": evidence_ids,
                            "source_block_ids": list(dict.fromkeys(block_ids)),
                            "locations": locations(block_ids)})
    if not category_key and not claim_key:
        for position, chapter in enumerate(collections["chapter_summaries"], 1):
            current_id = chapter.get("chapter_id")
            if chapter_key and normalized_term(current_id) != chapter_key:
                continue
            block_ids = [value for value in chapter.get("source_blocks", []) if isinstance(value, str)] \
                if isinstance(chapter.get("source_blocks", []), list) else []
            if not source_matches(block_ids):
                continue
            searchable = [chapter.get("chapter_title"), chapter.get("summary")]
            key_points = chapter.get("key_points", [])
            if isinstance(key_points, list):
                searchable.extend(key_points)
            if not query_matches(searchable):
                continue
            target = f"chapter_summaries[{position}]"
            results.append({"type": "chapter_summary", "id": current_id,
                            "text": chapter.get("summary"), "target": target,
                            "evidence_ids": linked_evidence_ids(target),
                            "source_block_ids": block_ids, "locations": locations(block_ids)})
    return results[:limit]


def nested(value, path):
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def enforce_finalization(work_dir: Path, draft_path, output: Path, manifest_path=None):
    """Bind every reviewed artifact to the same draft, outline and sources."""
    output.mkdir(parents=True, exist_ok=True)
    report = {"case_id": None, "original_status": None, "effective_status": None,
              "status": "failed", "errors": [], "limitations": []}
    selected_manifest = Path(manifest_path) if manifest_path else work_dir / "material_manifest.json"
    try:
        manifest = load_json(selected_manifest)
        report["case_id"] = manifest.get("case_id")
        report["source_blocks_sha256"] = sources_sha256(manifest)
        report["manifest_path"] = str(selected_manifest)
    except Exception as exc:
        report["errors"].append(f"Cannot inspect notes manifest: {type(exc).__name__}: {exc}")
        dump_json(output / "notes_gate.json", report)
        return None, report
    if draft_path is None:
        report["errors"].append("Semantic draft is missing.")
        dump_json(output / "notes_gate.json", report)
        return None, report
    draft = None
    try:
        draft = load_json(Path(draft_path))
        if not isinstance(draft, dict):
            raise ValueError("Semantic draft must be one object.")
        report["original_status"] = draft.get("status")
        notes_path = work_dir / "notes_content.json"
        separate_notes = notes_path.is_file()
        value = load_json(notes_path) if separate_notes else draft
        claim_version = claim_evidence_version(value) or claim_evidence_version(draft)
        content, uncertainties, present, case_id = extract_content(value)
        if claim_version == CLAIM_EVIDENCE_V1:
            content.setdefault("claims", [])
        content_hash = stable_hash({"content": content, "uncertainties": uncertainties})
        scope, scope_errors = notes_scope(value, manifest)
        draft_result = draft.get("result")
        draft_result_hash = stable_hash(draft_result)
        evidence = draft.get("evidence", [])
        evidence_hash = stable_hash(evidence)
        report.update({"content_sha256": content_hash, "draft_result_sha256": draft_result_hash,
                       "evidence_sha256": evidence_hash, "notes_scope": scope})
        if claim_version == CLAIM_EVIDENCE_V1:
            report["claim_evidence_version"] = claim_version
        mapping = source_map(manifest)
        fatal, incomplete = validate_content(content, uncertainties, present, mapping, scope)
        fatal.extend(scope_errors)
        value_claim_version = claim_evidence_version(value)
        draft_claim_version = claim_evidence_version(draft)
        if value_claim_version and draft_claim_version and value_claim_version != draft_claim_version:
            fatal.append("Canonical notes and semantic draft declare different claim_evidence_version values.")
        if claim_version is not None and claim_version != CLAIM_EVIDENCE_V1:
            fatal.append("Unsupported claim_evidence_version: " + str(claim_version))
        if claim_version == CLAIM_EVIDENCE_V1:
            claim_fatal, claim_incomplete = validate_claim_evidence(content, evidence, scope)
            fatal.extend(claim_fatal)
            incomplete.extend(claim_incomplete)
        if separate_notes:
            if value.get("uncertainties", []) != draft.get("uncertainties", []):
                fatal.append("notes_content.json uncertainties differ from the semantic draft.")
            draft_content, draft_uncertainties, draft_present, _ = extract_content(draft)
            if draft_present and (draft_content != content or draft_uncertainties != uncertainties):
                fatal.append("Canonical draft result and separate notes_content.json diverge.")
            draft_scope, draft_scope_errors = notes_scope(draft, manifest)
            fatal.extend(draft_scope_errors)
            if draft_scope != scope:
                fatal.append("The semantic draft and separate notes_content.json declare different note scopes.")
        if isinstance(draft_result, dict):
            if "uncertainties" in draft_result and draft_result["uncertainties"] != uncertainties:
                fatal.append("Contracted result uncertainties differ from the canonical notes uncertainties.")
            if "change_log" in draft_result and draft_result["change_log"] != draft.get("change_log", []):
                fatal.append("Contracted result change_log differs from the semantic draft change_log.")
        outline_path = work_dir / "notes_outline.json"
        outline = load_json(outline_path) if outline_path.is_file() else None
        outline_hash = stable_hash(outline) if isinstance(outline, dict) else None
        report["outline_sha256"] = outline_hash
        outline_fatal, outline_incomplete, chapter_sources = validate_outline(
            outline, manifest, content, "chapter_summaries" in scope, claim_version)
        fatal.extend(outline_fatal)
        incomplete.extend(outline_incomplete)
        current_cross = cross_chapter_records(content, chapter_sources)
        if case_id != manifest.get("case_id"):
            fatal.append("Notes content case_id does not equal the input case_id.")
        index_path = output / "notes_index.json"
        index = None
        if index_path.is_symlink():
            fatal.append("notes_index.json must not be a symlink.")
        elif index_path.is_file():
            index = load_json(index_path)
            if not isinstance(index, dict):
                fatal.append("notes_index.json must contain one object.")
                index = None
        if index is None:
            incomplete.append("notes_index.json is missing or unreadable.")
        if index is not None:
            if index.get("case_id") != manifest.get("case_id"):
                fatal.append("notes_index.json belongs to another case.")
            for field, expected, message in (
                    ("source_blocks_sha256", report["source_blocks_sha256"], "stale source hash"),
                    ("content_sha256", content_hash, "divergent semantic content"),
                    ("outline_sha256", outline_hash, "stale reviewed outline"),
                    ("draft_result_sha256", draft_result_hash, "divergent official draft result"),
                    ("evidence_sha256", evidence_hash, "divergent reviewed evidence"),
                    ("notes_scope", scope, "different note scope")):
                if index.get(field) != expected:
                    fatal.append("notes_index.json has " + message + ".")
            for field in (*CONTENT_FIELDS, "uncertainties"):
                expected = content.get(field) if field in CONTENT_FIELDS else uncertainties
                if index.get(field) != expected:
                    fatal.append("notes_index.json has stale or divergent field: " + field)
            if claim_version == CLAIM_EVIDENCE_V1:
                if index.get("claim_evidence_version") != CLAIM_EVIDENCE_V1:
                    fatal.append("notes_index.json lacks the current claim_evidence_version.")
                if index.get("claims") != content.get("claims"):
                    fatal.append("notes_index.json has stale or divergent claims.")
                if index.get("evidence") != evidence:
                    fatal.append("notes_index.json does not contain the complete current evidence records.")
            if index.get("cross_chapter_anchors", []) != current_cross:
                fatal.append("notes_index.json cross-chapter anchors do not match the current outline and content.")
            expected_term_index = build_term_index(content.get("knowledge_points", []))
            if index.get("term_index") != expected_term_index:
                fatal.append("notes_index.json has stale or divergent term_index for the current knowledge points.")
            expected_kp_audit = build_knowledge_point_audit(content.get("knowledge_points", []))
            if index.get("knowledge_point_audit") != expected_kp_audit:
                fatal.append("notes_index.json has stale or divergent knowledge_point_audit for the current knowledge points.")
        review_path = output / "notes_review.json"
        review = None
        if review_path.is_symlink():
            fatal.append("notes_review.json must not be a symlink.")
        elif review_path.is_file():
            review = load_json(review_path)
            if not isinstance(review, dict):
                fatal.append("notes_review.json must contain one object.")
                review = None
        if review is None:
            incomplete.append("notes_review.json is missing or unreadable.")
        if review is not None:
            if review.get("case_id") != manifest.get("case_id"):
                fatal.append("notes_review.json belongs to another case.")
            for field, expected, message in (
                    ("source_blocks_sha256", report["source_blocks_sha256"], "stale source hash"),
                    ("content_sha256", content_hash, "divergent semantic content"),
                    ("outline_sha256", outline_hash, "stale reviewed outline"),
                    ("draft_result_sha256", draft_result_hash, "divergent official draft result"),
                    ("evidence_sha256", evidence_hash, "divergent reviewed evidence"),
                    ("notes_scope", scope, "different note scope")):
                if review.get(field) != expected:
                    fatal.append("notes_review.json has " + message + ".")
            if claim_version == CLAIM_EVIDENCE_V1 and review.get("claim_evidence_version") != CLAIM_EVIDENCE_V1:
                fatal.append("notes_review.json lacks the current claim_evidence_version binding.")
            if claim_version == CLAIM_EVIDENCE_V1:
                for field, digest_field in (("coverage_matrix", "coverage_matrix_sha256"),
                                            ("semantic_audit_candidates", "semantic_audit_sha256")):
                    digest = review.get(digest_field)
                    if digest != stable_hash(review.get(field)):
                        fatal.append("notes_review.json render-time " + field
                                     + " is missing or was modified after rendering.")
                if draft.get("status") == "success":
                    review_fatal, review_incomplete = validate_claim_reviews(
                        content.get("claims", []), review.get("claim_reviews"))
                    fatal.extend(review_fatal)
                    incomplete.extend(review_incomplete)
            for field, name in (("notes_md_sha256", "notes.md"), ("notes_index_sha256", "notes_index.json")):
                target = output / name
                if not target.is_file() or target.is_symlink() or review.get(field) != file_hash(target):
                    fatal.append("notes_review.json has missing/stale hash binding for " + name)
            if draft.get("status") == "success":
                if review.get("status") != "review_complete":
                    incomplete.append("Agent semantic review is not marked review_complete.")
                for path in REVIEW_FLAGS:
                    if nested(review, path) is not True:
                        incomplete.append("Agent review check was not performed or not confirmed: " + path)
                if review.get("mechanical_completeness_issues"):
                    incomplete.append("The render-time completeness limitations remain unresolved.")
                if current_cross and nested(review, "anchor_review.cross_chapter_anchors_reviewed") is not True:
                    incomplete.append("Cross-chapter anchors require explicit semantic review.")
        report["errors"] = list(dict.fromkeys(fatal))
        report["limitations"] = list(dict.fromkeys(incomplete))
    except Exception as exc:
        report["errors"].append(f"Cannot inspect notes artifacts: {type(exc).__name__}: {exc}")
    effective = Path(draft_path)
    original = report.get("original_status")
    if report["errors"]:
        report["status"] = "failed"
        report["effective_status"] = "failed"
    elif report["limitations"]:
        report["status"] = "partial"
        report["effective_status"] = "partial" if original == "success" else original
    else:
        report["status"] = "passed"
        report["effective_status"] = original
    should_record_gate = isinstance(draft, dict) and (
        report["effective_status"] != original
        or (original in {"partial", "failed"} and bool(report["errors"] or report["limitations"])))
    if should_record_gate:
        effective_draft = copy.deepcopy(draft)
        effective_draft["status"] = report["effective_status"]
        issues = report["errors"] + report["limitations"]
        gate_uncertainties = [
            {"field": "notes_gate", "reason": issue,
             "action": "Correct the cited notes artifact or retain the honest non-success status."}
            for issue in issues]
        existing = effective_draft.get("uncertainties", [])
        existing = existing if isinstance(existing, list) else []
        effective_draft["uncertainties"] = existing + gate_uncertainties
        gate_change = {"action": ("notes_gate_adjusted_status" if report["effective_status"] != original
                                   else "notes_gate_recorded_limitations"),
                       "from": original, "to": report["effective_status"]}
        changes = effective_draft.get("change_log", [])
        changes = changes if isinstance(changes, list) else []
        effective_draft["change_log"] = changes + [gate_change]
        contracted = effective_draft.get("result")
        if isinstance(contracted, dict):
            if "status" in contracted:
                contracted["status"] = report["effective_status"]
            if "uncertainties" in contracted:
                current = contracted.get("uncertainties") if isinstance(contracted.get("uncertainties"), list) else []
                contracted["uncertainties"] = current + gate_uncertainties
            if "change_log" in contracted:
                current = contracted.get("change_log") if isinstance(contracted.get("change_log"), list) else []
                contracted["change_log"] = current + [gate_change]
        effective = work_dir / "semantic_draft.notes-gated.json"
        dump_json(effective, effective_draft)
    dump_json(output / "notes_gate.json", report)
    return effective, report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    outline_cmd = sub.add_parser("prepare-outline")
    outline_cmd.add_argument("--manifest", default="/app/work/material_manifest.json")
    outline_cmd.add_argument("--work-dir", default="/app/work")
    batches_cmd = sub.add_parser("batches", help="Split a reviewed outline into source-only reading batches.")
    batches_cmd.add_argument("--manifest", default="/app/work/material_manifest.json")
    batches_cmd.add_argument("--outline", default="/app/work/notes_outline.json")
    batches_cmd.add_argument("--work-dir", default="/app/work")
    batches_cmd.add_argument("--max-blocks", type=int, default=12)
    merge_cmd = sub.add_parser("merge-shards", help="Deterministically merge Agent batch shards into a skeleton.")
    merge_cmd.add_argument("--skeleton", required=True, help="Complete semantic draft skeleton JSON path.")
    merge_cmd.add_argument("--batch-plan", required=True, help="notes_batches/batch_plan.json path.")
    merge_cmd.add_argument("--output", required=True, help="Merged semantic draft output path.")
    render = sub.add_parser("render")
    render.add_argument("--manifest", default="/app/work/material_manifest.json")
    render.add_argument("--draft", default="/app/work/semantic_draft.json")
    render.add_argument("--notes", help="Optional canonical notes JSON when the official result contract has another shape.")
    render.add_argument("--outline", default="/app/work/notes_outline.json")
    render.add_argument("--output", default="/app/output")
    search = sub.add_parser("search", help="Search existing knowledge points, claims and chapter summaries.")
    search.add_argument("--index", required=True, help="Rendered notes_index.json path.")
    search.add_argument("--query")
    search.add_argument("--category")
    search.add_argument("--claim-id")
    search.add_argument("--chapter-id")
    search.add_argument("--source-file")
    search.add_argument("--limit", type=int, default=50)
    args = parser.parse_args(argv)
    manifest = None
    output = Path(args.output) if args.command == "render" else None
    try:
        if args.command == "search":
            results = search_notes(load_json(Path(args.index)), query=args.query,
                                   category=args.category, claim_id=args.claim_id,
                                   chapter_id=args.chapter_id, source_file=args.source_file,
                                   limit=args.limit)
            print(json.dumps(results, ensure_ascii=False))
            return 0
        if args.command == "merge-shards":
            merge_output = Path(args.output)
            protected_inputs = {Path(args.skeleton).resolve(), Path(args.batch_plan).resolve()}
            if merge_output.resolve() in protected_inputs:
                raise ValueError("merge-shards --output must not overwrite the skeleton or batch plan.")
            if merge_output.is_symlink() or merge_output.is_file():
                merge_output.unlink()  # Invalidate a stale merge before validating the new one.
            skeleton = load_json(Path(args.skeleton))
            plan_path = Path(args.batch_plan)
            plan = load_json(plan_path)
            merged, summary = merge_shards(skeleton, plan, plan_path.resolve().parent)
            dump_json(merge_output, merged)
            print(json.dumps(summary, ensure_ascii=False))
            return 0
        if output is not None:
            invalidate_final_outputs(output)
        manifest = load_json(Path(args.manifest))
        if args.command == "prepare-outline":
            result = prepare_outline(manifest, Path(args.work_dir))
            print(json.dumps({"status": result["status"], "chapters": len(result["chapters"])}, ensure_ascii=False))
            return 0
        if args.command == "batches":
            outline = load_json(Path(args.outline))
            plan = prepare_batches(manifest, outline, Path(args.work_dir), args.max_blocks)
            print(json.dumps({"status": plan["status"], "batches": plan["batch_count"],
                              "batch_plan": str(Path(args.work_dir) / "notes_batches" / "batch_plan.json")},
                             ensure_ascii=False))
            return 0
        draft_value = load_json(Path(args.draft))
        value = load_json(Path(args.notes)) if args.notes else draft_value
        outline_path = Path(args.outline)
        outline = load_json(outline_path) if outline_path.is_file() else None
        result = render_notes(manifest, value, outline, output, draft_value=draft_value)
        print(json.dumps(result, ensure_ascii=False))
        return 2 if result["status"] == "failed" else 0
    except Exception as exc:
        if output is not None:
            case_id = manifest.get("case_id") if isinstance(manifest, dict) else None
            try:
                source_hash = sources_sha256(manifest) if isinstance(manifest, dict) else None
            except Exception:
                source_hash = None
            record_render_failure(output, case_id, source_hash, None,
                                  [f"Notes workflow failed: {type(exc).__name__}: {exc}"])
        print(f"Notes workflow failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
