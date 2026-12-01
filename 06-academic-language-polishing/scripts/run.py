#!/usr/bin/env python3
"""Prepare inputs and finalize only after task-specific polishing review gates."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "common"))
from cli import main as common_main
from polishing_gate import enforce_review


def main():
    if sys.argv[1:2] == ["finalize"]:
        parser = argparse.ArgumentParser(add_help=False)
        parser.add_argument("--work-dir", default="/app/work")
        parser.add_argument("--draft")
        parser.add_argument("--output", default="/app/output")
        args, _ = parser.parse_known_args()
        effective, report = enforce_review(args.work_dir, args.draft, args.output)
        if effective is not None and (args.draft is None or str(effective) != args.draft):
            if args.draft:
                index = sys.argv.index(args.draft)
                if index > 0 and sys.argv[index - 1] == "--draft":
                    sys.argv[index] = str(effective)
                else:
                    sys.argv.extend(["--draft", str(effective)])
            else:
                sys.argv.extend(["--draft", str(effective)])
        if report["errors"]:
            print("Polishing review gate kept the run partial: " + str(len(report["errors"])) + " issue(s)")
    return common_main()


if __name__ == "__main__":
    sys.exit(main())
