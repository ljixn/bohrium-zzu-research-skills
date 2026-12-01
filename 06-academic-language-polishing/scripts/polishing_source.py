#!/usr/bin/env python3
"""Materialize an exact inline source block as a manuscript, without JSON syntax."""
import argparse
import hashlib
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-blocks", required=True,
                        help="prepare-generated source_blocks.json or material_manifest.json")
    parser.add_argument("--block-id", action="append", required=True,
                        help="actual manuscript block to include; repeat in source order")
    parser.add_argument("--output", required=True,
                        help="task-local editable original, normally /app/work/original_manuscript.md")
    parser.add_argument("--provenance",
                        help="default: <output>.sources.json")
    args = parser.parse_args()
    source_path = Path(args.source_blocks)
    supplied = json.loads(source_path.read_text(encoding="utf-8-sig"))
    blocks = list(supplied.get("inline_blocks", []))
    for material in supplied.get("materials", []):
        for block in material.get("blocks", []):
            enriched = dict(block)
            enriched.setdefault("source_file", material.get("path"))
            if material.get("document_id") is not None:
                enriched.setdefault("document_id", material.get("document_id"))
            blocks.append(enriched)
    by_id = {}
    for block in blocks:
        identifier = block.get("block_id")
        if identifier in by_id:
            parser.error("Duplicate prepared block_id requires corrected preparation: " + str(identifier))
        by_id[identifier] = block
    if len(set(args.block_id)) != len(args.block_id):
        parser.error("Each --block-id may be selected only once")
    missing = [identifier for identifier in args.block_id if identifier not in by_id]
    if missing:
        parser.error("Unknown manuscript block_id values: " + ", ".join(missing))
    selected = [by_id[identifier] for identifier in args.block_id]
    if any(not isinstance(block.get("text"), str) or not block["text"].strip() for block in selected):
        parser.error("Every selected manuscript block must contain non-empty text")
    # Deliberately serialize only source text, never the case/manifest object.
    manuscript = "\n\n".join(block["text"] for block in selected)
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(manuscript, encoding="utf-8")
    provenance = Path(args.provenance) if args.provenance else Path(str(target) + ".sources.json")
    provenance.parent.mkdir(parents=True, exist_ok=True)
    provenance.write_text(json.dumps({
        "source_blocks": str(source_path.resolve()),
        "source_blocks_sha256": hashlib.sha256(source_path.read_bytes()).hexdigest(),
        "manuscript_sha256": hashlib.sha256(manuscript.encode("utf-8")).hexdigest(),
        "selected_blocks": [{key: block.get(key) for key in
                             ("block_id", "source_id", "paragraph_id", "source_file", "document_id")
                             if block.get(key) is not None} for block in selected],
        "note": "The manuscript contains only exact prepared source text joined by blank lines; no JSON fields are manuscript content."
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "source_manuscript_materialized",
                      "blocks": len(selected), "output": str(target),
                      "provenance": str(provenance)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
