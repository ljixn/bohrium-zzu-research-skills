#!/usr/bin/env python3
"""One command interface for the shared prepare/finalize tools."""
import argparse
import sys
from pathlib import Path

from finalize import finalize
from materials import prepare


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "finalize"])
    parser.add_argument("--input", default="/input")
    parser.add_argument("--work-dir", default="/app/work")
    parser.add_argument("--manifest")
    parser.add_argument("--draft")
    parser.add_argument("--output", default="/app/output")
    args = parser.parse_args()
    if args.command == "prepare":
        manifest = prepare(Path(args.input), Path(args.work_dir))
        print(f"Prepared {len(manifest['materials'])} material file(s). Semantic work is still required.")
        return 0
    manifest = Path(args.manifest) if args.manifest else Path(args.work_dir) / "material_manifest.json"
    validation = finalize(manifest, Path(args.draft) if args.draft else None, Path(args.output))
    print(f"Wrote result.json with local validation status: {validation['status']}")
    return {"success": 0, "partial": 1, "failed": 2}.get(validation["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
