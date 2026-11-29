#!/usr/bin/env python3
"""Check saved polishing artifacts; semantic correctness remains Agent-reviewed."""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / "common"
if not COMMON.is_dir():
    COMMON = ROOT.parent / "common"
sys.path.insert(0, str(COMMON))
from citations import find_citations


def paragraphs(text):
    return [part.strip() for part in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if part.strip()]


def protected(text):
    return {
        "numbers": re.findall(r"(?<!\w)[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?%?(?!\w)", text),
        "citations": [item["text"] for item in find_citations(text)],
        "math": re.findall(r"\$[^$\n]+\$|\\(?:begin|end)\{[^}]+\}", text),
        "cross_references": re.findall(r"\b(?:Fig(?:ure)?s?|Tables?|Equations?|Sections?)\s*\.?\s*[A-Za-z]?\d+[A-Za-z]?\b", text, re.I),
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
              {"name": "paragraph_count_preserved", "passed": len(before) == len(after),
               "original": len(before), "polished": len(after)}]
    if len(before) == len(after):
        for index, (source, target) in enumerate(zip(before, after), 1):
            for kind, values in protected(source).items():
                if values != protected(target)[kind]:
                    checks.append({"name": "protected_tokens_preserved", "paragraph": index,
                                   "kind": kind, "passed": False, "original": values,
                                   "polished": protected(target)[kind]})
    value = {"status": "issues_found" if any(not item["passed"] for item in checks) else "mechanical_checks_complete",
             "checks": checks, "original_path": str(Path(args.original)),
             "polished_path": str(Path(args.polished)),
             "semantic_review": "not performed by this script; record actual Agent review separately",
             "note": "Matching tokens do not prove meaning, grammar or terminology is correct."}
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": value["status"], "output": str(target)}, ensure_ascii=False))
    return 1 if value["status"] == "issues_found" else 0


if __name__ == "__main__":
    sys.exit(main())
