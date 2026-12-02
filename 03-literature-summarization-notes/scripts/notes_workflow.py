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


def prepare_outline(manifest, work_dir: Path):
    """Create conservative chapter candidates; the Agent must review them."""
    mapping = source_map(manifest)
    groups = {}
    consumed_titles = set()
    chapter_pattern = re.compile(r"^(.*\.(?:chapters|sections)\.\d+)(?:\.|$)")
    for block in block_sequence(manifest):
        block_id = block.get("block_id", "")
        match = chapter_pattern.match(block_id)
        if not match:
            continue
        prefix = match.group(1)
        group = groups.setdefault(prefix, {"chapter_id": prefix, "chapter_title": None,
                                           "source_block_ids": [], "status": "candidate"})
        if block.get("kind") == "metadata" and block_id == prefix + ".title":
            group["chapter_title"] = block.get("text")
            consumed_titles.add(block_id)
        elif block.get("kind") != "metadata":
            group["source_block_ids"].append(block_id)
    for block in block_sequence(manifest):
        section = block.get("chapter", block.get("section"))
        if section is None or not str(section).strip():
            continue
        block_id = block.get("block_id")
        prefix = str(block.get("source_file") or "source") + "::" + str(section).strip()
        if any(block_id in group["source_block_ids"] for group in groups.values()):
            continue
        group = groups.setdefault(prefix, {"chapter_id": prefix, "chapter_title": str(section).strip(),
                                           "source_block_ids": [], "status": "candidate"})
        if block.get("kind") != "metadata":
            group["source_block_ids"].append(block_id)
    assigned = {block_id for group in groups.values() for block_id in group["source_block_ids"]}
    unassigned = [block_id for block_id in mapping
                  if block_id not in assigned and block_id not in consumed_titles]
    outline = {
        "schema_version": "notes-outline/v1",
        "case_id": manifest.get("case_id"),
        "source_blocks_sha256": sources_sha256(manifest),
        "status": "candidate_requires_agent_review",
        "chapters": list(groups.values()),
        "unassigned_block_ids": unassigned,
        "instructions": [
            "Read the actual sources and correct chapter titles, order and source_block_ids.",
            "Set status to reviewed only after checking the mapping against the document.",
            "Do not assign unsupported text or discard conflicting evidence merely to complete the outline.",
        ],
    }
    dump_json(work_dir / "notes_outline.json", outline)
    return outline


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
        _anchors(point.get("source_blocks"), label, mapping, fatal, incomplete)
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


def validate_outline(outline, manifest, content, require_chapters=True):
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
    chapter_sources = {}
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
        chapter_sources[chapter_id] = set(source_ids)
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


def anchor_record(block_id, mapping):
    block = mapping[block_id]
    return {key: block.get(key) for key in
            ("block_id", "source_file", "source_id", "paragraph_id", "page", "bbox", "document_id", "paper_id")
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


def render_markdown(content, uncertainties, mapping, source_hash):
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
        if point.get("aliases"):
            lines.append("- Aliases reported by the paper: " + display(point["aliases"]))
        for block_id in point.get("source_blocks", []):
            if block_id in mapping:
                lines.append("- Source: `" + block_id + "` — " + json.dumps(anchor_record(block_id, mapping), ensure_ascii=False))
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
    content, uncertainties, present, case_id = extract_content(value)
    content_hash = stable_hash({"content": content, "uncertainties": uncertainties})
    draft_value = value if draft_value is None else draft_value
    draft_result = draft_value.get("result") if isinstance(draft_value, dict) else None
    draft_result_hash = stable_hash(draft_result)
    outline_hash = stable_hash(outline) if isinstance(outline, dict) else None
    scope, scope_errors = notes_scope(value, manifest)
    fatal, incomplete = validate_content(content, uncertainties, present, mapping, scope)
    fatal.extend(scope_errors)
    outline_fatal, outline_incomplete, chapter_sources = validate_outline(
        outline, manifest, content, "chapter_summaries" in scope)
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
    evidence_hash = stable_hash(evidence)
    review = blank_review(manifest.get("case_id"), source_hash, content_hash)
    review["notes_scope"] = scope
    review["outline_sha256"] = outline_hash
    review["draft_result_sha256"] = draft_result_hash
    review["evidence_sha256"] = evidence_hash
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
    }
    atomic_write(output / "notes.md", render_markdown(content, uncertainties, mapping, source_hash))
    dump_json(output / "notes_index.json", index)
    review["notes_md_sha256"] = file_hash(output / "notes.md")
    review["notes_index_sha256"] = file_hash(output / "notes_index.json")
    review["cross_chapter_anchor_count"] = len(cross_chapter)
    if not cross_chapter:
        review["anchor_review"]["cross_chapter_anchors_reviewed"] = True
    dump_json(output / "notes_review.json", review)
    return {"status": "rendered", "errors": [], "limitations": incomplete,
            "notes_md": str(output / "notes.md"), "notes_index": str(output / "notes_index.json")}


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
        content, uncertainties, present, case_id = extract_content(value)
        content_hash = stable_hash({"content": content, "uncertainties": uncertainties})
        scope, scope_errors = notes_scope(value, manifest)
        draft_result = draft.get("result")
        draft_result_hash = stable_hash(draft_result)
        evidence_hash = stable_hash(draft.get("evidence", []))
        report.update({"content_sha256": content_hash, "draft_result_sha256": draft_result_hash,
                       "evidence_sha256": evidence_hash, "notes_scope": scope})
        mapping = source_map(manifest)
        fatal, incomplete = validate_content(content, uncertainties, present, mapping, scope)
        fatal.extend(scope_errors)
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
            outline, manifest, content, "chapter_summaries" in scope)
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
            if index.get("cross_chapter_anchors", []) != current_cross:
                fatal.append("notes_index.json cross-chapter anchors do not match the current outline and content.")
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
    render = sub.add_parser("render")
    render.add_argument("--manifest", default="/app/work/material_manifest.json")
    render.add_argument("--draft", default="/app/work/semantic_draft.json")
    render.add_argument("--notes", help="Optional canonical notes JSON when the official result contract has another shape.")
    render.add_argument("--outline", default="/app/work/notes_outline.json")
    render.add_argument("--output", default="/app/output")
    args = parser.parse_args(argv)
    manifest = None
    output = Path(args.output) if args.command == "render" else None
    try:
        if output is not None:
            invalidate_final_outputs(output)
        manifest = load_json(Path(args.manifest))
        if args.command == "prepare-outline":
            result = prepare_outline(manifest, Path(args.work_dir))
            print(json.dumps({"status": result["status"], "chapters": len(result["chapters"])}, ensure_ascii=False))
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
