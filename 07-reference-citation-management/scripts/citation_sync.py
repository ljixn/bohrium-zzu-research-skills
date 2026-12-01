#!/usr/bin/env python3
"""Conservative numeric-citation candidates, atomic renumbering and audits."""
import argparse
from collections import Counter
import hashlib
import json
import re
import sys
from pathlib import Path


TOKEN = re.compile(r"\[(\d+(?:\s*[-–]\s*\d+)?(?:\s*[,;；]\s*\d+(?:\s*[-–]\s*\d+)?)*)\]")


def numbers(token):
    result = []
    for part in re.split(r"[,;；]", token):
        bounds = re.split(r"\s*[-–]\s*", part.strip())
        if len(bounds) == 2:
            start, end = map(int, bounds)
            if end < start or end - start > 1000:
                raise ValueError(f"Unsafe citation range: {part}")
            result.extend(range(start, end + 1))
        else:
            result.append(int(bounds[0]))
    return result


def renumber(text, mapping):
    """Rewrite only markers whose complete range/multi-citation can be mapped."""
    replacements = []

    def replace(match):
        old = numbers(match.group(1))
        if any(number not in mapping for number in old):
            return match.group(0)
        new = [mapping[number] for number in dict.fromkeys(old)]
        replacements.append({"original": match.group(0), "old": old, "new": new})
        return "[" + ",".join(str(number) for number in new) + "]"

    return TOKEN.sub(replace, text), replacements


def candidates_in(text):
    return [{"marker": match.group(0), "numbers": numbers(match.group(1)),
             "start": match.start(), "end": match.end()} for match in TOKEN.finditer(text)]


def bracket_numbers(text):
    return [number for match in TOKEN.finditer(text) for number in numbers(match.group(1))]


def labeled_references(text):
    """Return an Agent-verified ``[n] ...`` plain-text bibliography ledger."""
    matches = list(re.finditer(r"(?m)^[ \t]*\[(\d+)\](?=[ \t]|$)", text))
    references = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        references.append({"number": int(match.group(1)), "label": match.group(0),
                           "start": match.start(), "end": match.end(), "block_end": end,
                           "entry": text[match.end():end].strip()})
    return references


def candidate_key(item):
    return (item.get("start"), item.get("end"), item.get("marker"))


def validate_exclusions(excluded, candidates, label, errors):
    if not isinstance(excluded, list):
        errors.append(label + " must be an array")
        return set()
    candidate_keys = {candidate_key(item) for item in candidates}
    keys = set()
    for item in excluded:
        if (not isinstance(item, dict)
                or not isinstance(item.get("start"), int) or isinstance(item.get("start"), bool)
                or not isinstance(item.get("end"), int) or isinstance(item.get("end"), bool)
                or not isinstance(item.get("marker"), str)
                or candidate_key(item) not in candidate_keys):
            errors.append(label + " entries must match an exact candidate start/end/marker")
            continue
        if not item.get("reason"):
            errors.append(label + " entries require a non-citation reason")
            continue
        keys.add(candidate_key(item))
    return keys


def consistency(original, revised, reference_text, candidates, excluded, revised_excluded=None):
    """Audit revised citations against the bibliography, allowing cited-work edits."""
    errors = []
    excluded_keys = validate_exclusions(excluded, candidates, "Original excluded brackets", errors)
    revised_candidates = candidates_in(revised)
    revised_excluded = revised_excluded if revised_excluded is not None else []
    revised_excluded_keys = validate_exclusions(revised_excluded, revised_candidates,
                                                "Revised excluded brackets", errors)
    included = [item for item in candidates if candidate_key(item) not in excluded_keys]
    revised_included = [item for item in revised_candidates
                        if candidate_key(item) not in revised_excluded_keys]
    original_numbers = [number for item in included for number in item["numbers"]]
    revised_numbers = [number for item in revised_included for number in item["numbers"]]
    reference_numbers = [item["number"] for item in labeled_references(reference_text)]
    if not original.strip() or not revised.strip() or not reference_text.strip():
        errors.append("Original manuscript, revised manuscript and revised references must all be non-empty saved artifacts")
    if len(set(reference_numbers)) != len(reference_numbers):
        errors.append("Revised bibliography contains duplicate numeric labels")
    if reference_numbers != sorted(reference_numbers):
        errors.append("Bibliography labels are not in ascending order; reorder and review the entries")
    elif reference_numbers and reference_numbers != list(range(1, max(reference_numbers) + 1)):
        errors.append("Bibliography labels are not contiguous from 1")
    missing = sorted(set(revised_numbers) - set(reference_numbers))
    orphans = sorted(set(reference_numbers) - set(revised_numbers))
    if missing:
        errors.append("Cited numbers have no bibliography entry: " + str(missing))
    if orphans:
        errors.append("Bibliography entries are not cited in the manuscript: " + str(orphans))
    before = Counter(item["marker"] for item in included)
    after = Counter(item["marker"] for item in revised_included)
    added = list((after - before).elements())
    deleted = list((before - after).elements())
    return {"status": "issues_found" if errors else "mechanical_checks_complete",
            "original_classified_citations": len(included),
            "revised_classified_citations": len(revised_included),
            "original_citation_numbers": original_numbers,
            "revised_citation_numbers": revised_numbers,
            "citation_marker_additions": added, "citation_marker_deletions": deleted,
            "reference_numbers": reference_numbers,
            "missing_references": missing, "orphan_references": orphans,
            "errors": errors,
            "limits": ["Only classified ASCII numeric brackets are checked.",
                       "Author-year, Word fields, footnotes and claim-source support require separate Agent review.",
                       "Citation additions/deletions are audited against the bibliography; their semantic support still requires Agent evidence.",
                       "A complete numeric mapping does not prove bibliography ordering or citation correctness."]}


def apply_orphan_policy(report, args, review=None):
    if review is None:
        try:
            review = json.loads(Path(args.orphan_review).read_text(encoding="utf-8-sig")) if args.orphan_review else []
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            review = []
            report["errors"].append("Cannot read orphan review: " + type(exc).__name__)
    report["orphan_review"] = review
    report["bibliography_policy"] = args.bibliography_policy
    report["errors"] = [error for error in report["errors"] if not error.startswith("Bibliography entries are not cited")]
    if not isinstance(review, list):
        report["errors"].append("Orphan review must be an array")
        review = []
        report["orphan_review"] = review
    if not report["orphan_references"]:
        if review:
            report["errors"].append("Orphan review was supplied but no orphan bibliography entries were found")
    elif args.bibliography_policy == "strict-cited-only":
        report["errors"].append("Uncited entries violate strict-cited-only policy: " + str(report["orphan_references"]))
    else:
        reviewed = {item.get("number") for item in review if isinstance(item, dict)
                    and isinstance(item.get("number"), int) and not isinstance(item.get("number"), bool)
                    and item.get("disposition") in {"retained_uncited", "unresolved"} and item.get("reason")}
        if reviewed != set(report["orphan_references"]):
            report["errors"].append("Every preserved uncited entry needs a number, disposition retained_uncited/unresolved and reason")
        if any(isinstance(item, dict) and item.get("disposition") == "unresolved" for item in review):
            report["errors"].append("Unresolved orphan-reference decisions keep this audit partial")
    report["status"] = "issues_found" if report["errors"] else "mechanical_checks_complete"


def load_array(path, label, errors):
    if not path:
        return []
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(value, list):
            errors.append(label + " must be an array")
            return []
        return value
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        errors.append(label + " cannot be read: " + type(exc).__name__)
        return []


def write_text(path, text):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("audit", "renumber", "audit-sync"):
        sub = subparsers.add_parser(name)
        sub.add_argument("--manuscript", required=True)
        sub.add_argument("--output", required=True)
        sub.add_argument("--excluded", help="Agent-classified non-citation bracket candidates in the original")
        sub.add_argument("--bibliography-policy", choices=["strict-cited-only", "preserve-reviewed-orphans"], default="strict-cited-only")
        sub.add_argument("--orphan-review", help="Agent-reviewed dispositions for every orphan bibliography number")
        if name == "renumber":
            sub.add_argument("--mapping", required=True, help="JSON object of old integer to new integer")
            sub.add_argument("--references")
            sub.add_argument("--reorder-references", action="store_true",
                             help="Reorder complete blocks only after every label is mapped; use for a standalone bibliography reviewed by the Agent")
            sub.add_argument("--revised-manuscript", required=True)
            sub.add_argument("--revised-references")
        if name == "audit-sync":
            sub.add_argument("--revised-manuscript", required=True)
            sub.add_argument("--revised-references", required=True)
            sub.add_argument("--revised-excluded",
                             help="Agent-classified non-citation brackets at exact revised offsets")
            sub.add_argument("--renumber-review",
                             help="Required after renumber: its sync_review.json, hash-bound to the revised artifacts")
    args = parser.parse_args()
    text = Path(args.manuscript).read_text(encoding="utf-8-sig")
    candidates = candidates_in(text)
    report = {"status": "candidates_require_agent_review", "citation_candidates": candidates,
              "note": "Bracketed numbers in math, years or data require Agent classification before editing."}
    exit_code = 0
    if args.command == "audit-sync":
        errors = []
        excluded = load_array(args.excluded, "Original exclusions", errors)
        revised_excluded = load_array(args.revised_excluded, "Revised exclusions", errors)
        try:
            revised = Path(args.revised_manuscript).read_text(encoding="utf-8-sig")
            references = Path(args.revised_references).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            errors.append("Cannot read synchronized artifacts: " + type(exc).__name__ + ": " + str(exc))
            report = {"status": "issues_found", "errors": errors,
                      "missing_references": [], "orphan_references": []}
        else:
            report = consistency(text, revised, references, candidates, excluded, revised_excluded)
            report["errors"] = errors + report["errors"]
            apply_orphan_policy(report, args)
        if args.renumber_review:
            try:
                prior = json.loads(Path(args.renumber_review).read_text(encoding="utf-8-sig"))
                if not isinstance(prior, dict):
                    raise ValueError("renumber review must be one JSON object")
                report["renumber_review"] = {"path": str(args.renumber_review),
                                             "status": prior.get("status")}
                if prior.get("status") != "manual_bidirectional_review_required":
                    report["errors"].append("Prior renumbering did not reach the clean manual-review gate: " + str(prior.get("status")))
                if prior.get("unresolved_markers") or prior.get("unresolved_reference_labels"):
                    report["errors"].append("Prior renumbering contains unresolved markers or bibliography labels")
                expected = {
                    "revised_manuscript_sha256": file_sha256(args.revised_manuscript),
                    "revised_references_sha256": file_sha256(args.revised_references),
                }
                for field, digest in expected.items():
                    if prior.get(field) != digest:
                        report["errors"].append("Prior renumber review is stale or belongs to other artifacts: " + field)
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
                report["errors"].append("Cannot validate prior renumber review: " + type(exc).__name__ + ": " + str(exc))
        report["status"] = "issues_found" if report["errors"] else "mechanical_checks_complete"
        exit_code = 1 if report["errors"] else 0
    elif args.command == "renumber":
        errors = []
        excluded = load_array(args.excluded, "Original exclusions", errors)
        orphan_review = load_array(args.orphan_review, "Orphan review", errors) if args.orphan_review else []
        mapping = {}
        try:
            raw_mapping = json.loads(Path(args.mapping).read_text(encoding="utf-8-sig"))
            if not isinstance(raw_mapping, dict):
                raise ValueError("mapping must be one JSON object")
            if any(isinstance(value, bool) for value in raw_mapping.values()):
                raise ValueError("mapping values must be integers, not booleans")
            mapping = {int(key): int(value) for key, value in raw_mapping.items()}
            if (len(set(mapping.values())) != len(mapping)
                    or any(value < 1 for value in mapping.values())
                    or any(key < 1 for key in mapping)):
                raise ValueError("mapping must be a one-to-one map of positive integers")
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError) as exc:
            errors.append("Cannot apply numbering map: " + str(exc))
        excluded_keys = validate_exclusions(excluded, candidates, "Original excluded brackets", errors)
        can_rewrite = not errors
        revised = text
        replacements = []
        unresolved_markers = []
        revised_excluded = []
        if can_rewrite:
            pieces, cursor = [], 0
            output_length = 0
            for item in candidates:
                prefix = text[cursor:item["start"]]
                pieces.append(prefix)
                output_length += len(prefix)
                marker = item["marker"]
                key = candidate_key(item)
                if key not in excluded_keys and any(number not in mapping for number in item["numbers"]):
                    unresolved_markers.append({**item, "reason": "one or more numbers lack an explicit mapping; whole marker retained"})
                if key not in excluded_keys and not any(number not in mapping for number in item["numbers"]):
                    new = [mapping[number] for number in dict.fromkeys(item["numbers"])]
                    marker = "[" + ",".join(str(number) for number in new) + "]"
                    replacements.append({"original": item["marker"], "old": item["numbers"], "new": new,
                                         "start": item["start"], "end": item["end"]})
                new_start = output_length
                pieces.append(marker)
                new_end = new_start + len(marker)
                output_length = new_end
                if key in excluded_keys:
                    original_decision = next(decision for decision in excluded if candidate_key(decision) == key)
                    revised_excluded.append({"start": new_start, "end": new_end, "marker": marker,
                                             "reason": original_decision["reason"]})
                cursor = item["end"]
            pieces.append(text[cursor:])
            revised = "".join(pieces)
        else:
            errors.append("Manuscript was preserved unmodified because mapping/exclusion validation failed")
        revised_target = Path(args.revised_manuscript)
        write_text(revised_target, revised)
        report.update({"replacements": replacements, "excluded_non_citations": excluded,
                       "revised_excluded_non_citations": revised_excluded,
                       "unresolved_markers": unresolved_markers, "errors": errors,
                       "revised_manuscript": str(revised_target),
                       "revised_manuscript_sha256": file_sha256(revised_target)})
        reference_text = None
        unresolved_reference_labels = []
        revised_reference_target = None
        if args.references:
            revised_reference_target = (Path(args.revised_references) if args.revised_references else
                                        revised_target.with_name("revised_references" + (revised_target.suffix or ".md")))
            try:
                reference_text = Path(args.references).read_text(encoding="utf-8-sig")
                references = labeled_references(reference_text)
                if len({item["number"] for item in references}) != len(references):
                    raise ValueError("Original bibliography has duplicate numeric labels; reference list preserved unmodified")
                if can_rewrite:
                    prefix = reference_text[:references[0]["start"]] if references else reference_text
                    blocks = []
                    for item in references:
                        if item["number"] in mapping:
                            new_number = mapping[item["number"]]
                            label = re.sub(r"\[\d+\]", "[" + str(new_number) + "]", item["label"], count=1)
                        else:
                            new_number = item["number"]
                            label = item["label"]
                            unresolved_reference_labels.append(item["number"])
                        blocks.append({"number": new_number,
                                       "text": label + reference_text[item["end"]:item["block_end"]]})
                    if args.reorder_references and blocks:
                        if unresolved_reference_labels:
                            errors.append("Cannot reorder bibliography blocks while labels remain unmapped")
                        else:
                            blocks.sort(key=lambda item: item["number"])
                    revised_references = prefix + "".join(item["text"] for item in blocks)
                else:
                    revised_references = reference_text
            except (OSError, UnicodeError, ValueError) as exc:
                errors.append("Reference synchronization is partial: " + str(exc))
                revised_references = reference_text if reference_text is not None else ""
            if reference_text is not None:
                # Preserve even an explicitly empty readable bibliography as a
                # partial artifact; its audit will correctly report missing targets.
                write_text(revised_reference_target, revised_references)
                report["revised_references"] = str(revised_reference_target)
                report["revised_references_sha256"] = file_sha256(revised_reference_target)
            else:
                errors.append("No readable synchronized reference list could be saved")
        else:
            errors.append("No original reference list supplied; synchronized references remain unresolved")
        report["unresolved_reference_labels"] = unresolved_reference_labels
        if reference_text is not None and revised_reference_target and revised_reference_target.is_file():
            saved_references = revised_reference_target.read_text(encoding="utf-8-sig")
            review = consistency(text, revised, saved_references, candidates, excluded, revised_excluded)
            apply_orphan_policy(review, args, orphan_review)
            report["bidirectional_review"] = review
        else:
            report["bidirectional_review"] = "not_checked_no_synchronized_references_saved"
        review_errors = (report["bidirectional_review"].get("errors", [])
                         if isinstance(report["bidirectional_review"], dict) else [])
        if unresolved_markers or unresolved_reference_labels:
            report["status"] = "partial_unresolved_renumbering"
        elif reference_text is None or not revised_reference_target or not revised_reference_target.is_file():
            report["status"] = "partial_missing_synchronized_references"
        elif errors or review_errors:
            report["status"] = "partial_bidirectional_issues_require_agent_review"
        else:
            report["status"] = "manual_bidirectional_review_required"
        # A clean mechanical rewrite still requires the separately saved audit;
        # every renumber outcome is intentionally nonzero until that review passes.
        exit_code = 1
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "candidates": len(candidates)}, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
