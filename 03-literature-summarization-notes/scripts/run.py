#!/usr/bin/env python3
"""Prepare note sources and enforce task-specific artifact/review gates."""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "common"))
sys.path.insert(0, str(ROOT / "scripts"))
from cli import main as common_main
from materials import load_json
from notes_workflow import enforce_finalization, prepare_outline


def _replace_draft_argument(effective):
    if effective is None:
        return
    arguments = sys.argv
    if "--draft" in arguments:
        index = arguments.index("--draft")
        if index + 1 < len(arguments):
            arguments[index + 1] = str(effective)
    else:
        arguments.extend(["--draft", str(effective)])


def main():
    command = sys.argv[1:2]
    if command == ["finalize"]:
        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument("--work-dir", default="/app/work")
        parser.add_argument("--manifest")
        parser.add_argument("--draft")
        parser.add_argument("--output", default="/app/output")
        args, _ = parser.parse_known_args()
        effective, report = enforce_finalization(Path(args.work_dir), args.draft, Path(args.output), args.manifest)
        if effective is not None:
            _replace_draft_argument(effective)
        if report["errors"] or report["limitations"]:
            print("Notes gate status: {status}; errors={errors}; limitations={limitations}".format(
                status=report["status"], errors=len(report["errors"]), limitations=len(report["limitations"])))
        return common_main()
    if command == ["prepare"]:
        code = common_main()
        if code != 0:
            return code
        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument("--work-dir", default="/app/work")
        args, _ = parser.parse_known_args()
        work_dir = Path(args.work_dir)
        manifest = load_json(work_dir / "material_manifest.json")
        outline = prepare_outline(manifest, work_dir)
        print("Prepared source-bound chapter outline candidates: " + str(len(outline["chapters"])))
        return 0
    return common_main()


if __name__ == "__main__":
    sys.exit(main())
