#!/usr/bin/env python3
"""Conservative numeric-citation candidates, atomic renumbering and audits."""
import argparse
import json
import re
import sys
from pathlib import Path


TOKEN = re.compile(r"\[(\d+(?:\s*[-–]\s*\d+)?(?:\s*,\s*\d+(?:\s*[-–]\s*\d+)?)*)\]")


def numbers(token):
    result = []
    for part in token.split(","):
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
    replacements = []

    def replace(match):
        old = numbers(match.group(1))
        if any(number not in mapping for number in old):
            return match.group(0)
        new = [mapping[number] for number in dict.fromkeys(old)]
        replacements.append({"original": match.group(0), "old": old, "new": new})
        return "[" + ",".join(str(number) for number in new) + "]"

    return TOKEN.sub(replace, text), replacements


def bracket_numbers(text):
    return [number for match in TOKEN.finditer(text) for number in numbers(match.group(1))]


def labeled_references(text):
    """Return an Agent-verified ``[n] ...`` plain-text bibliography ledger."""
    matches = list(re.finditer(r"(?m)^[ \t]*\[(\d+)\](?=[ \t]|$)", text))
    references = []
    for index, match in enumerate(matches):
        label = [int(match.group(1))]
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        references.append({"number": label[0], "label": match.group(0),
                           "start": match.start(), "end": match.end(),
                           "entry": text[match.end():end].strip()})
    return references


def consistency(original, revised, reference_text, candidates, excluded):
    errors = []
    excluded_keys = {(item.get("start"), item.get("end"), item.get("marker")) for item in excluded}
    candidate_keys = {(item.get("start"), item.get("end"), item.get("marker")) for item in candidates}
    included = [item for item in candidates if (item["start"], item["end"], item["marker"]) not in excluded_keys]
    original_numbers = [number for item in included for number in item["numbers"]]
    revised_candidates = [{"marker": match.group(0), "numbers": numbers(match.group(1)),
                           "start": match.start(), "end": match.end()} for match in TOKEN.finditer(revised)]
    excluded_indices = [index for index, item in enumerate(candidates)
                        if (item["start"], item["end"], item["marker"]) in excluded_keys]
    if len(revised_candidates) != len(candidates):
        errors.append("Revised bracket candidates differ from the original; classify the revised manuscript before auditing")
        revised_included = revised_candidates
    else:
        revised_included = [item for index, item in enumerate(revised_candidates) if index not in excluded_indices]
    revised_numbers = [number for item in revised_included for number in item["numbers"]]
    reference_numbers = [item["number"] for item in labeled_references(reference_text)]
    if not original.strip() or not revised.strip() or not reference_text.strip():
        errors.append("Original manuscript, revised manuscript and revised references must all be non-empty saved artifacts")
    if not excluded_keys <= candidate_keys:
        errors.append("Excluded candidate offsets do not match original bracket candidates")
    for marker in excluded:
        if not marker.get("reason"):
            errors.append("Excluded bracket candidates require a reason")
    if len(set(reference_numbers)) != len(reference_numbers):
        errors.append("Revised bibliography contains duplicate numeric labels")
    if reference_numbers != sorted(reference_numbers):
        errors.append("Bibliography labels are not in ascending order; reorder and review the entries")
    missing = sorted(set(revised_numbers) - set(reference_numbers))
    orphans = sorted(set(reference_numbers) - set(revised_numbers))
    if missing:
        errors.append("Cited numbers have no bibliography entry: " + str(missing))
    if orphans:
        errors.append("Bibliography entries are not cited in the manuscript: " + str(orphans))
    return {"status": "issues_found" if errors else "mechanical_checks_complete",
            "original_classified_citations": len(included),
            "original_citation_numbers": original_numbers,
            "revised_citation_numbers": revised_numbers,
            "reference_numbers": reference_numbers,
            "missing_references": missing, "orphan_references": orphans,
            "errors": errors,
            "limits": ["Only classified ASCII numeric brackets are checked.",
                       "Author-year, Word fields, footnotes and claim-source support require separate Agent review.",
                       "A complete numeric mapping does not prove bibliography ordering or citation correctness."]}


def apply_orphan_policy(report, args):
    review = json.loads(Path(args.orphan_review).read_text(encoding="utf-8-sig")) if args.orphan_review else []
    report["orphan_review"] = review
    report["bibliography_policy"] = args.bibliography_policy
    report["errors"] = [error for error in report["errors"] if not error.startswith("Bibliography entries are not cited")]
    if not report["orphan_references"]:
        if review:
            report["errors"].append("Orphan review was supplied but no orphan bibliography entries were found")
    elif args.bibliography_policy == "strict-cited-only":
        report["errors"].append("Uncited entries violate strict-cited-only policy: " + str(report["orphan_references"]))
    else:
        reviewed = {item.get("number") for item in review if isinstance(item, dict)
                    and item.get("disposition") in {"retained_uncited", "unresolved"} and item.get("reason")}
        if reviewed != set(report["orphan_references"]):
            report["errors"].append("Every preserved uncited entry needs a number, disposition retained_uncited/unresolved and reason")
        if any(isinstance(item, dict) and item.get("disposition") == "unresolved" for item in review):
            report["errors"].append("Unresolved orphan-reference decisions keep this audit partial")
    report["status"] = "issues_found" if report["errors"] else "mechanical_checks_complete"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("audit", "renumber", "audit-sync"):
        sub = subparsers.add_parser(name)
        sub.add_argument("--manuscript", required=True)
        sub.add_argument("--output", required=True)
        sub.add_argument("--excluded", help="Agent-classified non-citation bracket candidates")
        sub.add_argument("--bibliography-policy", choices=["strict-cited-only", "preserve-reviewed-orphans"], default="strict-cited-only")
        sub.add_argument("--orphan-review", help="Agent-reviewed dispositions for every orphan bibliography number")
        if name == "renumber":
            sub.add_argument("--mapping", required=True, help="JSON object of old integer to new integer")
            sub.add_argument("--references")
            sub.add_argument("--revised-manuscript", required=True)
            sub.add_argument("--revised-references")
        if name == "audit-sync":
            sub.add_argument("--revised-manuscript", required=True)
            sub.add_argument("--revised-references", required=True)
    args = parser.parse_args()
    text = Path(args.manuscript).read_text(encoding="utf-8-sig")
    candidates = [{"marker": match.group(0), "numbers": numbers(match.group(1)),
                   "start": match.start(), "end": match.end()} for match in TOKEN.finditer(text)]
    report = {"status": "candidates_require_agent_review", "citation_candidates": candidates,
              "note": "Bracketed numbers in math, years or data require Agent classification before editing."}
    if args.command == "audit-sync":
        excluded = json.loads(Path(args.excluded).read_text(encoding="utf-8-sig")) if args.excluded else []
        report = consistency(text, Path(args.revised_manuscript).read_text(encoding="utf-8-sig"),
                             Path(args.revised_references).read_text(encoding="utf-8-sig"), candidates, excluded)
        apply_orphan_policy(report, args)
    elif args.command == "renumber":
        raw_mapping = json.loads(Path(args.mapping).read_text(encoding="utf-8-sig"))
        mapping = {int(key): int(value) for key, value in raw_mapping.items()}
        if (len(set(mapping.values())) != len(mapping) or any(value < 1 for value in mapping.values())
                or any(key < 1 for key in mapping)):
            parser.error("Mapping must be a one-to-one map of positive integers")
        excluded = json.loads(Path(args.excluded).read_text(encoding="utf-8-sig")) if args.excluded else []
        excluded_keys = {(item.get("start"), item.get("end")) for item in excluded if item.get("reason")}
        candidate_keys = {(item["start"], item["end"]) for item in candidates}
        if not excluded_keys <= candidate_keys:
            parser.error("Excluded brackets must match actual candidate offsets")
        if len(excluded_keys) != len(excluded):
            parser.error("Every excluded non-citation bracket needs an exact candidate and a reason")
        rewritten = list(text)
        replacements = []
        for item in reversed(candidates):
            key = (item["start"], item["end"])
            if key in excluded_keys or any(number not in mapping for number in item["numbers"]):
                continue
            new = [mapping[number] for number in dict.fromkeys(item["numbers"])]
            marker = "[" + ",".join(str(number) for number in new) + "]"
            rewritten[item["start"]:item["end"]] = marker
            replacements.append({"original": item["marker"], "old": item["numbers"], "new": new,
                                 "start": item["start"], "end": item["end"]})
        revised = "".join(rewritten)
        target = Path(args.revised_manuscript)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(revised, encoding="utf-8")
        report["replacements"] = replacements
        report["excluded_non_citations"] = excluded
        report["unresolved_markers"] = [item["marker"] for item in candidates
                                        if (item["start"], item["end"]) not in excluded_keys
                                        and any(number not in mapping for number in item["numbers"])]
        report["status"] = ("partial_unresolved_markers_require_agent_review" if report["unresolved_markers"]
                            else "renumbered_manual_bidirectional_review_required")
        if args.references:
            reference_text = Path(args.references).read_text(encoding="utf-8-sig")
            references = labeled_references(reference_text)
            if len({item["number"] for item in references}) != len(references):
                parser.error("Original bibliography has duplicate numeric labels; resolve them before renumbering")
            if any(item["number"] not in mapping for item in references):
                parser.error("Every original bibliography label needs an explicit mapping before automatic renumbering")
            pieces, cursor = [], 0
            for item in references:
                pieces.append(reference_text[cursor:item["start"]])
                pieces.append("[" + str(mapping[item["number"]]) + "]")
                cursor = item["end"]
            pieces.append(reference_text[cursor:])
            revised_references = "".join(pieces)
            if not args.revised_references:
                parser.error("--revised-references is required when --references is supplied")
            Path(args.revised_references).write_text(revised_references, encoding="utf-8")
        report["status"] = "manual_bidirectional_review_required"
        report["bidirectional_review"] = consistency(text, revised, revised_references if args.references else "",
                                                    candidates, excluded) if args.references else "not_checked_no_references_supplied"
        if isinstance(report["bidirectional_review"], dict):
            apply_orphan_policy(report["bidirectional_review"], args)
        if isinstance(report["bidirectional_review"], dict) and report["bidirectional_review"]["errors"]:
            report["status"] = "partial_bidirectional_issues_require_agent_review"
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "candidates": len(candidates)}, ensure_ascii=False))
    return 1 if (args.command == "audit-sync" and report["errors"]) or report["status"] == "partial_bidirectional_issues_require_agent_review" else 0


if __name__ == "__main__":
    sys.exit(main())
