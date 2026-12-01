#!/usr/bin/env python3
"""Task-local finalization gate for complete, freshly reviewed polish artifacts."""
import hashlib
import json
from pathlib import Path


REVIEW_CHECKS = {"complete_text_reread", "terminology_glossary", "qualifiers_negation_causality",
                 "numbers_formulas_units", "citations_cross_references", "abbreviations_symbols",
                 "requested_style", "bilingual_quality"}


def load_object(path, label, errors):
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            errors.append(label + " must contain one JSON object")
            return {}
        return value
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        errors.append(label + " is missing or unreadable: " + type(exc).__name__)
        return {}


def enforce_review(work_dir, draft_path, output):
    """Return (effective_draft_path, report); never delete or replace manuscripts.

    A success draft with missing/stale/failed reviews is routed through a new
    partial draft. The original draft and all partial artifacts remain intact.
    """
    work_dir, output = Path(work_dir), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    errors = []
    coverage = load_object(output / "coverage_review.json", "coverage_review.json", errors)
    mechanical = load_object(output / "mechanical_review.json", "mechanical_review.json", errors)
    semantic = load_object(output / "polishing_review.json", "polishing_review.json", errors)
    ledger_path = work_dir / "coverage_ledger.json"
    ledger_bytes = b""
    try:
        ledger_bytes = ledger_path.read_bytes()
        ledger = json.loads(ledger_bytes.decode("utf-8-sig"))
        rows = ledger.get("coverage", []) if isinstance(ledger, dict) else []
        if any(isinstance(row, dict) and row.get("disposition") == "unresolved" for row in rows):
            errors.append("unresolved coverage rows must remain partial")
        semantic_ledger_review = ledger.get("semantic_review", {}) if isinstance(ledger, dict) else {}
        if any(isinstance(item, dict) and item.get("status") == "issues_found"
               for item in semantic_ledger_review.values()):
            errors.append("coverage ledger semantic_review issues must remain partial")
    except OSError:
        errors.append("coverage_ledger.json is required before success")
    except (UnicodeError, json.JSONDecodeError):
        errors.append("coverage_ledger.json is not valid UTF-8 JSON")
    if coverage.get("status") != "coverage_checks_complete":
        errors.append("coverage_review.json does not report coverage_checks_complete")
    if mechanical.get("status") != "mechanical_checks_complete":
        errors.append("mechanical_review.json does not report mechanical_checks_complete")
    raw_polished_path = coverage.get("polished_path")
    polished_path = Path(raw_polished_path) if isinstance(raw_polished_path, str) else Path("")
    polished_bytes = None
    if not polished_path.name.startswith("polished_manuscript.") or not polished_path.is_file():
        errors.append("coverage review must identify an existing polished_manuscript.<ext> artifact")
    elif polished_path.resolve().parent != output.resolve():
        errors.append("reviewed polished manuscript must be saved directly under the output directory")
    else:
        polished_bytes = polished_path.read_bytes()
    if polished_bytes is not None:
        # Review scripts hash decoded UTF-8 text; reproduce that exact measure.
        try:
            polished_hash = hashlib.sha256(polished_bytes.decode("utf-8-sig").encode("utf-8")).hexdigest()
        except UnicodeDecodeError:
            polished_hash = ""
            errors.append("polished manuscript is not readable UTF-8 text")
        for label, review in (("coverage", coverage), ("mechanical", mechanical), ("semantic", semantic)):
            if review.get("polished_sha256", review.get("saved_manuscript_sha256")) != polished_hash:
                errors.append(label + " review is stale or belongs to another polished manuscript")
    if ledger_bytes and coverage.get("ledger_sha256") != hashlib.sha256(ledger_bytes).hexdigest():
        errors.append("coverage review is stale or belongs to another coverage ledger")
    if coverage.get("original_sha256") != mechanical.get("original_sha256"):
        errors.append("coverage and mechanical reviews do not use the same original manuscript")
    if semantic.get("status") != "review_complete":
        errors.append("polishing_review.json must have status review_complete before success")
    if semantic.get("reread_saved_manuscript") is not True:
        errors.append("polishing_review.json must record an actual saved-manuscript re-read")
    checks = semantic.get("checks")
    names = {item.get("name") for item in checks if isinstance(item, dict)} if isinstance(checks, list) else set()
    if not REVIEW_CHECKS <= names:
        errors.append("polishing_review.json checks must cover: " + ", ".join(sorted(REVIEW_CHECKS)))
    if isinstance(checks, list):
        for name in sorted(REVIEW_CHECKS):
            matching = [item for item in checks if isinstance(item, dict) and item.get("name") == name]
            if len(matching) != 1:
                if matching:
                    errors.append("polishing_review.json has duplicate check: " + name)
                continue
            if (matching[0].get("status") not in {"reviewed", "not_applicable"}
                    or not str(matching[0].get("notes", "")).strip()):
                errors.append("polishing_review.json check needs reviewed/not_applicable plus notes: " + name)
    if semantic.get("issues") != []:
        errors.append("semantic review issues must be resolved or the draft must remain partial")
    report = {"status": "issues_found" if errors else "review_gate_complete", "errors": errors,
              "note": "The gate preserves manuscripts and never converts missing review work into success."}
    (output / "review_gate.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                             encoding="utf-8")
    effective = Path(draft_path) if draft_path else None
    if errors and effective is not None:
        try:
            draft = json.loads(effective.read_text(encoding="utf-8-sig"))
            if isinstance(draft, dict) and draft.get("status") == "success":
                gated = dict(draft)
                gated["status"] = "partial"
                result = gated.get("result")
                if isinstance(result, dict) and "status" in result:
                    result = dict(result)
                    result["status"] = "partial"
                    gated["result"] = result
                uncertainties = list(gated.get("uncertainties", []))
                uncertainties.append({"field": "review_artifacts",
                                      "reason": "; ".join(errors),
                                      "action": "Complete fresh coverage, mechanical and saved-manuscript semantic reviews."})
                gated["uncertainties"] = uncertainties
                effective = work_dir / "gated_semantic_draft.json"
                effective.write_text(json.dumps(gated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError):
            # The common finalizer remains responsible for malformed/missing drafts.
            effective = Path(draft_path)
    return effective, report
