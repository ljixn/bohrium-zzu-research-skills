#!/usr/bin/env python3
"""CLI for conservative citation and structured bibliography inspection."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMON = ROOT / "common"
if not COMMON.is_dir():
    COMMON = ROOT.parent / "common"
sys.path.insert(0, str(COMMON))
from citations import find_citations, jats_references, parse_bibtex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["audit", "bib", "jats"])
    parser.add_argument("--text")
    parser.add_argument("--input")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.command == "audit":
        if not args.text or not Path(args.text).is_file():
            parser.error("audit requires an existing --text file")
        value = {"status": "candidates_require_agent_review", "citations": find_citations(Path(args.text).read_text(encoding="utf-8-sig"))}
    elif not args.input or not Path(args.input).is_file():
        parser.error(f"{args.command} requires an existing --input file")
    elif args.command == "bib":
        value = {"status": "parsed_fields_require_agent_review", "entries": parse_bibtex(Path(args.input).read_text(encoding="utf-8-sig"))}
    else:
        value = {"status": "parsed_fields_require_agent_review", "entries": jats_references(Path(args.input).read_text(encoding="utf-8-sig"))}
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": value["status"], "count": len(value.get("citations", value.get("entries", [])))}, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
