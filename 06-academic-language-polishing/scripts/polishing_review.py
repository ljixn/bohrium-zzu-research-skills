#!/usr/bin/env python3
"""Check saved polishing artifacts; semantic correctness remains Agent-reviewed."""
import argparse
from collections import Counter
import hashlib
import json
import re
import sys
from pathlib import Path

SURNAME = r"[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’-]+"
AUTHOR = SURNAME + r"(?:\s+et\s+al\.?|(?:\s+(?:and|&)\s+" + SURNAME + r"))?"
YEAR = r"(?:19|20)\d{2}[a-z]?"
NUMERIC_CITATION = re.compile(r"[\[［【]\d+(?:\s*[-–—,，]\s*\d+)*[\]］】]")
NARRATIVE_AUTHOR_YEAR = re.compile(r"\b" + AUTHOR + r"\s*\(" + YEAR + r"\)")
PARENTHETICAL = re.compile(r"[（(]([^()（）]{1,240})[）)]")
PAREN_AUTHOR_YEAR = re.compile(r"\b" + AUTHOR + r"\s*,\s*" + YEAR)


def citation_tokens(text):
    """Extract explicit citation forms, not capitalized words near any year.

    In particular, ``The 2024 dataset`` is not a narrative citation. Ambiguous
    unparenthesized/no-comma forms remain for Agent review instead of becoming
    protected-token false positives.
    """
    found = []
    occupied = []
    for match in NUMERIC_CITATION.finditer(text):
        found.append(match.group(0))
        occupied.append((match.start(), match.end()))
    for match in PARENTHETICAL.finditer(text):
        if PAREN_AUTHOR_YEAR.search(match.group(1)):
            found.append(match.group(0))
            occupied.append((match.start(), match.end()))
    for match in NARRATIVE_AUTHOR_YEAR.finditer(text):
        if not any(match.start() < end and match.end() > start for start, end in occupied):
            found.append(match.group(0))
    return found


def paragraphs(text):
    return [part.strip() for part in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if part.strip()]


def protected(text):
    return {
        "numbers": re.findall(r"(?<![\w.])[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?%?(?![\w.])", text),
        "numeric_units": re.findall(r"(?<![\w.])[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?\s*(?:%|‰|°[CF]?|[A-Za-zµμΩ°][A-Za-z0-9µμΩ°/^·*−-]*)?", text),
        "citations": citation_tokens(text),
        "math": re.findall(r"\$\$.*?\$\$|\$[^$\n]+\$|\\\(.*?\\\)|\\\[.*?\\\]|\\begin\{[^}]+\}.*?\\end\{[^}]+\}", text, re.DOTALL),
        "cross_references": re.findall(r"\b(?:Fig(?:ure)?s?|Tables?|Equations?|Sections?)\s*\.?\s*[A-Za-z]?\d+[A-Za-z]?\b", text, re.I),
        "latex_references": re.findall(r"\\(?:cite\w*|ref|eqref|autoref|cref|Cref|label)\s*(?:\[[^]]*\])?\s*\{[^}]*\}", text),
        "identifiers": re.findall(r"\b(?:10\.\d{4,9}/[-._;()/:A-Z0-9]+|(?:NCBI:)?(?:GSE|GSM|SRR|SRP|PRJNA|ENSG|ENST)\d+)\b", text, re.I),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", required=True)
    parser.add_argument("--polished", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    original = Path(args.original).read_text(encoding="utf-8-sig")
    polished = Path(args.polished).read_text(encoding="utf-8-sig")
    before, after = paragraphs(original), paragraphs(polished)
    checks = [{"name": "complete_editable_text_saved", "passed": bool(polished.strip())},
              {"name": "paragraph_count_diagnostic", "passed": True,
               "requires_coverage_ledger": len(before) != len(after),
               "original": len(before), "polished": len(after)}]
    for kind, values in protected(original).items():
        target_values = protected(polished)[kind]
        checks.append({"name": "protected_tokens_preserved", "kind": kind,
                       "passed": Counter(values) == Counter(target_values),
                       "original_occurrences": len(values), "polished_occurrences": len(target_values),
                       "original": values if Counter(values) != Counter(target_values) else [],
                       "polished": target_values if Counter(values) != Counter(target_values) else []})
    value = {"status": "issues_found" if any(not item["passed"] for item in checks) else "mechanical_checks_complete",
             "checks": checks, "original_path": str(Path(args.original)),
             "polished_path": str(Path(args.polished)),
             "semantic_review": "not performed by this script; record actual Agent review separately",
             "original_sha256": hashlib.sha256(original.encode("utf-8")).hexdigest(),
             "polished_sha256": hashlib.sha256(polished.encode("utf-8")).hexdigest(),
             "note": "Matching tokens do not prove meaning, grammar or terminology is correct. Sentence/paragraph restructuring requires a complete coverage ledger."}
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": value["status"], "output": str(target)}, ensure_ascii=False))
    return 1 if value["status"] == "issues_found" else 0


if __name__ == "__main__":
    sys.exit(main())
