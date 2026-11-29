#!/usr/bin/env python3
"""Stage, inspect and compile a real multi-file LaTeX project.

Python standard library; an actual TeX distribution is required for a real PDF.
The optional --compiler PATH is useful for controlled CI tests and must not be
represented as a particular TeX engine in production reports.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_SUFFIXES = {".tex", ".bib", ".cls", ".sty", ".bst", ".png", ".jpg", ".jpeg", ".pdf", ".eps"}
SKIP_PARTS = {".git", "__pycache__", "node_modules", ".venv", "venv"}
IMAGE_COMMAND = re.compile(r"\\includegraphics(?:\[[^\]]*\])?\s*\{([^}]+)\}")
INPUT_COMMAND = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]+)\}")


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def safe_relative(value):
    path = Path(str(value).replace("\\", "/"))
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError(f"Unsafe project path: {value!r}")
    return path


def copy_tree(source: Path, destination: Path):
    copied = []
    for item in source.rglob("*"):
        if not item.is_file() or item.is_symlink() or any(part in SKIP_PARTS for part in item.parts):
            continue
        relative = item.relative_to(source)
        if item.suffix.lower() not in PROJECT_SUFFIXES:
            continue
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
        copied.append(relative.as_posix())
    return copied


def select_entry(project: Path, requested=None):
    if requested:
        entry = project / safe_relative(requested)
        if not entry.is_file():
            raise FileNotFoundError(f"Requested entrypoint does not exist: {requested}")
        return entry
    candidates = sorted(path for path in project.rglob("*.tex")
                        if "\\documentclass" in path.read_text(encoding="utf-8", errors="replace"))
    if not candidates:
        raise ValueError("No .tex file with \\documentclass was found; do not invent an entrypoint.")
    for name in ("main.tex", "paper.tex", "manuscript.tex"):
        for candidate in candidates:
            if candidate.name == name:
                return candidate
    return candidates[0]


def static_audit(project: Path, entry: Path):
    missing, unresolved = [], []
    seen = set()

    def visit(tex_path):
        if tex_path in seen or not tex_path.is_file():
            return
        seen.add(tex_path)
        text = tex_path.read_text(encoding="utf-8", errors="replace")
        for match in INPUT_COMMAND.finditer(text):
            target = tex_path.parent / match.group(1)
            if not target.suffix:
                target = target.with_suffix(".tex")
            if not target.is_file():
                missing.append({"source": tex_path.relative_to(project).as_posix(),
                                "target": match.group(1), "kind": "input"})
            else:
                visit(target)
        for match in IMAGE_COMMAND.finditer(text):
            name = match.group(1)
            if not any((tex_path.parent / (name + suffix)).is_file() for suffix in ("", ".pdf", ".png", ".jpg", ".jpeg", ".eps")):
                missing.append({"source": tex_path.relative_to(project).as_posix(),
                                "target": name, "kind": "graphic"})
    visit(entry)
    text = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in seen)
    keys = set()
    for bib in project.rglob("*.bib"):
        keys.update(re.findall(r"@\w+\s*\{\s*([^,\s]+)\s*,", bib.read_text(encoding="utf-8", errors="replace")))
    keys.update(re.findall(r"\\bibitem(?:\[[^]]*\])?\s*\{([^}]+)\}", text))
    citations = [key.strip() for match in re.finditer(r"\\cite\w*\s*(?:\[[^]]*\]\s*)*\{([^}]+)\}", text) for key in match.group(1).split(",")]
    for key in citations:
        if key not in keys:
            unresolved.append(key)
    return {"files_visited": [path.relative_to(project).as_posix() for path in seen],
            "missing_dependencies": missing, "unresolved_citations": sorted(set(unresolved)),
            "citation_count": len(citations), "bibtex_entry_count": len(keys)}


def execute(command, cwd, timeout):
    started = subprocess.list2cmdline(command)
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, timeout=timeout, check=False)
        stdout = result.stdout.decode("utf-8", errors="replace")
        stderr = result.stderr.decode("utf-8", errors="replace")
        return {"command": command, "returncode": result.returncode,
                "stdout_tail": stdout[-20000:], "stderr_tail": stderr[-20000:]}
    except subprocess.TimeoutExpired as exc:
        return {"command": command, "returncode": None, "error": f"timeout after {timeout}s",
                "stdout_tail": (exc.stdout or b"").decode("utf-8", errors="replace")[-20000:]}


def compile_project(source: Path, work: Path, output: Path, requested_entry=None,
                    compiler_override=None, timeout=75):
    project = work / "project"
    project.mkdir(parents=True, exist_ok=True)
    copied = copy_tree(source, project)
    entry = select_entry(project, requested_entry)
    relative_entry = entry.relative_to(project)
    audit = static_audit(project, entry)
    sha256 = {name: hashlib.sha256((project / name).read_bytes()).hexdigest() for name in copied}
    result = {"entrypoint": relative_entry.as_posix(), "copied_files": copied,
              "source_sha256": sha256, "static_audit": audit,
              "commands": [], "compiler": None, "compiler_version": None,
              "compiled": False, "pdf": None, "status": "not_compiled"}
    compiler = compiler_override or shutil.which("latexmk") or shutil.which("xelatex") or shutil.which("pdflatex")
    if not compiler:
        result.update(status="compiler_unavailable", reason="No latexmk/xelatex/pdflatex found; static inspection only.")
        return result
    result["compiler"] = str(compiler)
    version = execute([compiler, "--version"], project, 15)
    result["compiler_version"] = (version.get("stdout_tail") or version.get("stderr_tail") or "")[:1000]
    executable_name = Path(compiler).name.lower()
    use_xelatex = "xelatex" in executable_name
    if "latexmk" in executable_name:
        command = [compiler, "-xelatex" if use_xelatex else "-pdf", "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", relative_entry.as_posix()]
        result["commands"].append(execute(command, project, timeout))
    else:
        command = [compiler, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", relative_entry.as_posix()]
        result["commands"].append(execute(command, project, timeout))
        has_bibliography = bool(list(project.rglob("*.bib"))) or "\\bibitem" in entry.read_text(encoding="utf-8", errors="replace")
        if has_bibliography and result["commands"][-1]["returncode"] == 0:
            bibtex = shutil.which("biber" if entry.with_suffix(".bcf").is_file() else "bibtex")
            if bibtex:
                result["commands"].append(execute([bibtex, entry.stem], entry.parent, timeout))
            else:
                result.setdefault("warnings", []).append("Bibliography tool unavailable; citation convergence is not claimed.")
                result["commands"].append({"command": ["bibliography-tool"], "returncode": None,
                                           "error": "Required bibliography pass was not run."})
        for _ in range(2):
            if result["commands"][-1]["returncode"] == 0:
                result["commands"].append(execute(command, project, timeout))
    pdf = entry.with_suffix(".pdf")
    all_passed = bool(result["commands"]) and all(item.get("returncode") == 0 for item in result["commands"])
    result["compiled"] = bool(all_passed and pdf.is_file() and pdf.stat().st_size > 0)
    result["status"] = "compiled" if result["compiled"] else "compilation_failed"
    output.mkdir(parents=True, exist_ok=True)
    if result["compiled"]:
        target = output / "paper.pdf"
        shutil.copy2(pdf, target)
        result["pdf"] = target.name
        renderer = shutil.which("pdftoppm")
        if renderer:
            preview = subprocess.run([renderer, "-png", "-r", "120", str(target), str(output / "preview")], capture_output=True, timeout=60, check=False)
            previews = sorted(path.name for path in output.glob("preview-*.png")) if preview.returncode == 0 else []
            result["previews"] = previews
            result["preview"] = previews[0] if previews else None
            if not previews:
                result.setdefault("warnings", []).append("PDF preview rendering failed or produced no pages; no visual inspection is claimed.")
    for log in project.rglob("*.log"):
        target = output / "logs" / log.relative_to(project)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(log, target)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="Actual project directory")
    parser.add_argument("--work-dir", default="/app/work/latex")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--entry")
    parser.add_argument("--compiler", help=argparse.SUPPRESS)
    parser.add_argument("--timeout", type=int, default=75)
    args = parser.parse_args()
    try:
        result = compile_project(Path(args.source), Path(args.work_dir), Path(args.output), args.entry, args.compiler, args.timeout)
    except Exception as exc:
        result = {"compiled": False, "status": "error", "error": f"{type(exc).__name__}: {exc}"}
    dump(Path(args.output) / "compilation_report.json", result)
    print(json.dumps({"status": result["status"], "compiled": result["compiled"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
