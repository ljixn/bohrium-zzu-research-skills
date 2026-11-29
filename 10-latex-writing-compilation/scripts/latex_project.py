#!/usr/bin/env python3
"""Stage and build an editable LaTeX project with auditable, fresh artifacts.

The standard library is sufficient for staging and static checks. Real TeX and
PDF tools are discovered, never emulated. --compiler is reserved for explicitly
labelled control-flow tests and must not be used as scientific build evidence.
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
from pathlib import Path, PurePosixPath, PureWindowsPath

PROJECT_SUFFIXES = {
    ".tex", ".ltx", ".bib", ".cls", ".sty", ".bst", ".bbx", ".cbx", ".def",
    ".clo", ".cfg", ".fd", ".lua", ".png", ".jpg", ".jpeg", ".pdf", ".eps",
    ".svg", ".tif", ".tiff", ".txt", ".csv", ".tsv", ".dat", ".ist", ".mst",
    ".bbl", ".aux", ".toc", ".lof", ".lot", ".out", ".nav", ".snm", ".vrb",
    ".idx", ".ind", ".ilg", ".glo", ".gls", ".glg", ".nlo", ".nls", ".xdv",
    ".bcf", ".run.xml", ".fls", ".fdb_latexmk", ".synctex.gz",
}
COPYABLE_SUFFIXES = PROJECT_SUFFIXES - {".aux", ".out", ".fls", ".fdb_latexmk", ".synctex.gz", ".xdv"}
SKIP_PARTS = {".git", "__pycache__", "node_modules", ".venv", "venv"}
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_FILES = 5000
IMAGE_COMMAND = re.compile(r"\\includegraphics(?:\[[^\]]*\])?\s*\{([^}]+)\}")
INPUT_COMMAND = re.compile(r"\\(?:input|include|subfile|import|subimport)\s*(?:\{[^}]*\})?\s*\{([^}]+)\}")
ERROR_PATTERNS = (
    ("missing_file_package", re.compile(r"(?:LaTeX Error: File [`'\"]?([^'\"`\s]+)|! (?:LaTeX Error: )?File [`'\"]?([^'\"`\s]+).*not found|! Package .*? Error: File [`'\"]?([^'\"`\s]+))", re.I)),
    ("undefined_reference", re.compile(r"(?:undefined references?|Reference .* undefined|Citation .* undefined)", re.I)),
    ("bibliography", re.compile(r"(?:bibtex|biber).*(?:error|warning)|undefined citations?", re.I)),
    ("font_encoding", re.compile(r"(?:font.*not found|package fontenc error|unicode character.*not set up|missing char)", re.I)),
    ("syntax_environment", re.compile(r"(?:LaTeX Error:|^! |Runaway argument|Emergency stop)", re.I | re.M)),
)


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_relative(value):
    text = str(value)
    if "\x00" in text or PureWindowsPath(text).is_absolute() or PureWindowsPath(text).drive:
        raise ValueError(f"Unsafe project path: {value!r}")
    path = PurePosixPath(text.replace("\\", "/"))
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError(f"Unsafe project path: {value!r}")
    return Path(*path.parts)


def contained(root, path):
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def safe_copy(source, target, source_root, destination_root):
    if source.is_symlink() or not source.is_file() or not contained(source_root, source):
        raise ValueError(f"Unsafe source file: {source}")
    if target.exists() and target.is_symlink():
        raise ValueError(f"Refusing symlink destination: {target}")
    if not contained(destination_root, target):
        raise ValueError(f"Unsafe destination: {target}")
    if source.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"Project file exceeds {MAX_FILE_BYTES} bytes: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def copy_tree(source, destination, generated=False):
    copied, total, rejected = [], 0, []
    for item in source.rglob("*"):
        if any(part in SKIP_PARTS for part in item.parts):
            continue
        if item.is_symlink():
            rejected.append({"path": str(item), "reason": "symlink_rejected"})
            continue
        if not item.is_file():
            continue
        suffix = item.suffix.lower()
        if item.name.lower().endswith(".run.xml"):
            suffix = ".run.xml"
        if suffix not in (PROJECT_SUFFIXES if generated else COPYABLE_SUFFIXES):
            continue
        if len(copied) >= MAX_FILES:
            raise ValueError(f"Project contains more than {MAX_FILES} supported files.")
        size = item.stat().st_size
        total += size
        if total > MAX_TOTAL_BYTES:
            raise ValueError(f"Project exceeds {MAX_TOTAL_BYTES} bytes.")
        relative = safe_relative(item.relative_to(source).as_posix())
        target = destination / relative
        safe_copy(item, target, source, destination)
        copied.append(relative.as_posix())
    if rejected:
        raise ValueError("Project contains symlinks: " + json.dumps(rejected, ensure_ascii=False))
    return copied


def stage_inline_files(files, destination):
    """Stage only actual {path, content} objects beneath destination."""
    if isinstance(files, dict):
        files = files.get("files", files.get("project_files", []))
    if not isinstance(files, list):
        raise ValueError("Inline project files must be a list of {path, content} objects.")
    if destination.exists() and destination.is_symlink():
        raise ValueError("Staging destination may not be a symlink.")
    destination.mkdir(parents=True, exist_ok=True)
    destination = destination.resolve()
    staged, total = [], 0
    for index, item in enumerate(files):
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not isinstance(item.get("content"), str):
            raise ValueError(f"Inline file {index} must contain string path and content.")
        relative = safe_relative(item["path"])
        encoded = item["content"].encode("utf-8")
        total += len(encoded)
        if len(encoded) > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
            raise ValueError("Inline project size limit exceeded.")
        target = destination / relative
        if not contained(destination, target):
            raise ValueError(f"Inline destination escapes staging root: {relative}")
        ancestor = target.parent
        while ancestor != destination:
            if ancestor.is_symlink():
                raise ValueError(f"Inline destination parent is a symlink: {ancestor}")
            if not contained(destination, ancestor):
                raise ValueError(f"Unsafe inline destination parent: {ancestor}")
            ancestor = ancestor.parent
        if target.exists() and target.is_symlink():
            raise ValueError(f"Inline destination is a symlink: {relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(encoded)
        staged.append({"path": relative.as_posix(), "bytes": len(encoded), "sha256": hashlib.sha256(encoded).hexdigest()})
    if len(staged) > MAX_FILES:
        raise ValueError("Too many inline project files.")
    return staged


def select_entry(project, requested=None):
    if requested:
        entry = project / safe_relative(requested)
        if not entry.is_file() or entry.is_symlink() or not contained(project, entry):
            raise FileNotFoundError(f"Requested entrypoint does not safely exist: {requested}")
        return entry
    candidates = sorted(path for path in project.rglob("*.tex")
                        if "\\documentclass" in path.read_text(encoding="utf-8", errors="replace"))
    if not candidates:
        raise ValueError("No .tex file with \\documentclass was found; do not invent an entrypoint.")
    for name in ("main.tex", "paper.tex", "manuscript.tex"):
        for candidate in candidates:
            if candidate.name == name:
                return candidate
    if len(candidates) > 1:
        raise ValueError("Multiple documentclass entry candidates; pass --entry explicitly: " + ", ".join(path.relative_to(project).as_posix() for path in candidates))
    return candidates[0]


def bibliography_settings(project, tex_paths):
    backend, resources = None, []
    bib_pattern = re.compile(r"\\(?:bibliography|addbibresource)(?:\[[^\]]*\])?\s*\{([^}]+)\}")
    for path in tex_paths:
        text = path.read_text(encoding="utf-8", errors="replace")
        if re.search(r"\\(?:usepackage(?:\[[^\]]*backend\s*=\s*biber[^\]]*\])?\{biblatex\}|addbibresource)", text):
            backend = "biber"
        if re.search(r"\\bibliographystyle|\\bibliography", text) and backend is None:
            backend = "bibtex"
        for match in bib_pattern.finditer(text):
            for raw in match.group(1).split(","):
                name = raw.strip()
                candidates = [path.parent / name, project / name]
                if not Path(name).suffix:
                    candidates = [candidate.with_suffix(".bib") for candidate in candidates]
                resource = next((candidate for candidate in candidates if candidate.is_file()), None)
                resources.append({"source": path.relative_to(project).as_posix(), "target": name,
                                  "resolved": resource.relative_to(project).as_posix() if resource and contained(project, resource) else None})
    return backend, resources


def static_audit(project, entry):
    missing, unresolved, seen = [], [], set()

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
                missing.append({"source": tex_path.relative_to(project).as_posix(), "target": match.group(1), "kind": "input"})
            else:
                visit(target)
        for match in IMAGE_COMMAND.finditer(text):
            name = match.group(1)
            if not any((tex_path.parent / (name + suffix)).is_file() or (project / (name + suffix)).is_file()
                       for suffix in ("", ".pdf", ".png", ".jpg", ".jpeg", ".eps")):
                missing.append({"source": tex_path.relative_to(project).as_posix(), "target": name, "kind": "graphic"})
        for match in re.finditer(r"\\(?:usepackage|documentclass)(?:\[[^\]]*\])?\s*\{([^}]+)\}", text):
            for raw in match.group(1).split(","):
                suffix = ".cls" if "documentclass" in match.group(0) else ".sty"
                if "/" in raw or "\\" in raw:
                    candidate = tex_path.parent / (raw + suffix)
                    if not candidate.is_file() and not (project / (raw + suffix)).is_file():
                        missing.append({"source": tex_path.relative_to(project).as_posix(), "target": raw, "kind": "class_or_style"})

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
    backend, resources = bibliography_settings(project, seen)
    for resource in resources:
        if not resource["resolved"] and not entry.with_suffix(".bbl").is_file():
            missing.append({"source": resource["source"], "target": resource["target"], "kind": "bibliography"})
    return {"files_visited": [path.relative_to(project).as_posix() for path in seen],
            "missing_dependencies": missing, "unresolved_citations": sorted(set(unresolved)),
            "citation_count": len(citations), "bibtex_entry_count": len(keys),
            "bibliography_backend": backend, "bibliography_resources": resources}


def execute(command, cwd, timeout, environment=None):
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, timeout=timeout, check=False, env=environment)
        return {"command": command, "returncode": result.returncode,
                "stdout_tail": result.stdout.decode("utf-8", errors="replace")[-30000:],
                "stderr_tail": result.stderr.decode("utf-8", errors="replace")[-30000:]}
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or b""
        if isinstance(stdout, str):
            stdout = stdout.encode("utf-8", errors="replace")
        return {"command": command, "returncode": None, "error": f"timeout after {timeout}s",
                "stdout_tail": stdout.decode("utf-8", errors="replace")[-30000:]}
    except OSError as exc:
        return {"command": command, "returncode": None, "error": f"{type(exc).__name__}: {exc}"}


def declared_tool_paths(resources):
    """Collect concrete paths from simple YAML or prepared JSON resource manifests."""
    if not resources:
        return {}
    candidates = []
    if isinstance(resources, (str, Path)):
        path = Path(resources)
        if path.is_file():
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            if path.suffix.lower() == ".json":
                resources = json.loads(text)
            else:
                for match in re.finditer(r"(?m)^\s*(?:path|executable|command)\s*:\s*['\"]?([^'\"\r\n#]+)", text):
                    candidates.append(match.group(1).strip())
    if isinstance(resources, dict):
        def walk(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in {"path", "executable", "command"} and isinstance(item, str):
                        candidates.append(item)
                    else:
                        walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)
        walk(resources)
    found = {}
    for raw in candidates:
        value = os.path.expandvars(raw.strip())
        path = Path(value)
        if path.is_file() and os.access(path, os.X_OK):
            found[path.name.lower()] = str(path)
        elif os.sep not in value and "/" not in value:
            located = shutil.which(value)
            if located:
                found[Path(value).name.lower()] = located
    return found


def discover_tools(resources=None, engine=None):
    declared = declared_tool_paths(resources)
    names = {"latexmk": "latexmk", "xelatex": "xelatex", "pdflatex": "pdflatex",
             "lualatex": "lualatex", "bibtex": "bibtex", "biber": "biber", "pdftoppm": "pdftoppm"}
    tools = {}
    for key, name in names.items():
        direct = declared.get(name) or declared.get(name + ".exe")
        tools[key] = direct or shutil.which(name)
    tools["declared_paths"] = declared
    if engine and engine not in {"auto", "latexmk", "xelatex", "pdflatex", "lualatex"}:
        raise ValueError(f"Unsupported engine: {engine}")
    return tools


def classify_errors(commands, log_text):
    text = "\n".join((item.get("stdout_tail", "") + "\n" + item.get("stderr_tail", "") + "\n" + item.get("error", "")) for item in commands) + "\n" + log_text
    findings = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        for category, pattern in ERROR_PATTERNS:
            if pattern.search(line):
                context = lines[max(0, index - 1):min(len(lines), index + 6)]
                location = re.search(r"(?:\./)?([^:\r\n]+\.tex):(\d+)", "\n".join(context))
                findings.append({"category": category, "message": line.strip()[:1000],
                                 "file": location.group(1) if location else None,
                                 "line": int(location.group(2)) if location else None,
                                 "context": "\n".join(context)[-6000:]})
                break
    for item in commands:
        if item.get("error"):
            findings.append({"category": "execution", "message": item["error"], "file": None, "line": None, "context": ""})
    return findings


def render_pdf(pdf, output, tools, timeout=90):
    report = {"renderer": tools.get("pdftoppm"), "commands": [], "previews": [], "status": "renderer_unavailable"}
    renderer = tools.get("pdftoppm")
    if not renderer:
        report["reason"] = "No declared or PATH pdftoppm renderer found; visual inspection is not claimed."
        return report
    prefix = output / "previews" / "page"
    prefix.parent.mkdir(parents=True, exist_ok=True)
    for old in prefix.parent.glob("page-*.png"):
        old.unlink()
    execution = execute([renderer, "-png", "-r", "120", str(pdf), str(prefix)], output, timeout)
    report["commands"].append(execution)
    if execution.get("returncode") == 0:
        report["previews"] = sorted(path.relative_to(output).as_posix() for path in prefix.parent.glob("page-*.png"))
        report["page_count"] = len(report["previews"])
        report["status"] = "rendered" if report["previews"] else "rendering_failed"
    else:
        report["status"] = "rendering_failed"
    return report


def deliver_source(project, output):
    destination = output / "source"
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    copied = copy_tree(project, destination, generated=True)
    return {"directory": "source", "files": copied, "sha256": {name: sha256(destination / name) for name in copied}}


def reproduce_text(report):
    lines = ["# Reproducible build", "", "This report records an actual tool invocation, not a claimed TeX result.",
             f"- Entrypoint: `{report.get('entrypoint')}`", f"- Engine: `{report.get('engine')}`",
             f"- Compiler: `{report.get('compiler')}`", f"- Status: `{report.get('status')}`",
             "- Source SHA-256: see `compilation_report.json` (`source_sha256`).",
             f"- PDF SHA-256: `{report.get('pdf_sha256')}`", "", "## Commands in execution order", ""]
    lines.extend(f"`{subprocess.list2cmdline(item['command'])}` → `{item.get('returncode')}`" for item in report.get("commands", []))
    lines.extend(["", "## Reproduction", "", "From `source/`, run the recorded commands in order with the same entrypoint and bibliography tool. Never add `--shell-escape`.",
                  "Install the exact TeX distribution, packages and fonts declared by the case; their availability is not inferred from this local script.",
                  "A compiled PDF must be newly generated by this run. Unresolved warnings and preview failures remain limitations, even with exit code zero."])
    return "\n".join(lines) + "\n"


def compile_project(source: Path, work: Path, output: Path, requested_entry=None,
                    compiler_override=None, timeout=75, resources=None, engine="auto"):
    source = source.resolve()
    work = work.resolve()
    output = output.resolve()
    for path, label in ((work, "work"), (output, "output")):
        if path == source or path.is_relative_to(source):
            raise ValueError(f"LaTeX {label} directory must be outside the source tree to prevent recursive staging.")
        if source == path or source.is_relative_to(path):
            raise ValueError(f"LaTeX source directory must not be inside the {label} directory.")
    project = work / "project"
    if project.exists():
        shutil.rmtree(project)
    project.mkdir(parents=True)
    output.mkdir(parents=True, exist_ok=True)
    for name in ("paper.pdf", "compilation_report.json"):
        target = output / name
        if target.is_file() and not target.is_symlink():
            target.unlink()
    preview_dir = output / "previews"
    if preview_dir.is_dir() and not preview_dir.is_symlink():
        for preview in preview_dir.glob("page-*.png"):
            preview.unlink()
    copied = copy_tree(source, project)
    entry = select_entry(project, requested_entry)
    relative_entry = entry.relative_to(project)
    audit = static_audit(project, entry)
    source_hashes = {name: sha256(project / name) for name in copied}
    result = {"entrypoint": relative_entry.as_posix(), "copied_files": copied,
              "source_sha256": source_hashes, "static_audit": audit,
              "commands": [], "compiler": None, "compiler_version": None,
              "compiled": False, "pdf": None, "pdf_sha256": None,
              "status": "not_compiled", "engine": engine,
              "visual_inspection_performed": False, "errors": [], "warnings": []}
    tools = discover_tools(resources, engine)
    result["tool_discovery"] = tools
    if compiler_override:
        result["test_control_only"] = True
        tools["latexmk"] = None
        tools[engine if engine in {"xelatex", "pdflatex", "lualatex"} else "pdflatex"] = compiler_override
        if engine == "auto":
            engine = "xelatex" if "xelatex" in Path(compiler_override).name.lower() else "pdflatex"
    if engine == "auto":
        text = "\n".join((project / path).read_text(encoding="utf-8", errors="replace") for path in audit["files_visited"])
        engine = "xelatex" if re.search(r"\\usepackage(?:\[[^\]]*\])?\{(?:fontspec|xeCJK)\}|\\setmainfont|xelatex", text) else "pdflatex"
        if tools.get("latexmk"):
            engine = "latexmk"
    compiler = tools.get(engine)
    if not compiler and engine == "latexmk":
        engine = "xelatex" if tools.get("xelatex") else "pdflatex"
        compiler = tools.get(engine)
    result["engine"] = engine
    if not compiler:
        result.update(status="compiler_unavailable", reason=f"No declared or PATH compiler for {engine}; static inspection only.")
        result["delivered_source"] = deliver_source(project, output)
        (output / "reproduce.md").write_text(reproduce_text(result), encoding="utf-8")
        return result
    result["compiler"] = str(compiler)
    version = execute([compiler, "--version"], project, 15)
    result["compiler_version"] = (version.get("stdout_tail") or version.get("stderr_tail") or "")[:2000]
    pdf = entry.with_suffix(".pdf")
    if pdf.exists():
        pdf.unlink()
    environment = dict(os.environ)
    environment["max_print_line"] = "1000"

    def add(command, cwd=project):
        record = execute(command, cwd, timeout, environment)
        result["commands"].append(record)
        return record.get("returncode") == 0

    def compile_pass():
        if pdf.exists():
            pdf.unlink()
        if engine == "latexmk":
            flavor = "-xelatex" if tools.get("xelatex") and re.search(r"fontspec|xeCJK|setmainfont", entry.read_text(encoding="utf-8", errors="replace")) else "-pdf"
            return add([compiler, flavor, "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", relative_entry.as_posix()])
        return add([compiler, "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", relative_entry.as_posix()])

    passed = compile_pass()
    backend = audit["bibliography_backend"]
    bibliography_prebuilt = (backend == "bibtex" and entry.with_suffix(".bbl").is_file()
                             and not any(str(item.get("resolved", "")).lower().endswith(".bib")
                                         for item in audit.get("bibliography_resources", [])))
    if bibliography_prebuilt:
        result["warnings"].append("Using the supplied .bbl; no separate BibTeX pass is required.")
    if passed and backend and engine != "latexmk" and not bibliography_prebuilt:
        bibtool = tools.get(backend)
        if bibtool:
            aux = entry.with_suffix(".bcf" if backend == "biber" else ".aux")
            argument = str(aux.relative_to(entry.parent)) if aux.is_file() else entry.stem
            passed = add([bibtool, argument], entry.parent)
        else:
            result["commands"].append({"command": [backend, "required-bibliography-pass"], "returncode": None, "error": f"{backend} unavailable; required pass did not run."})
            passed = False
    if engine != "latexmk":
        for _ in range(2):
            if passed:
                passed = compile_pass()
    log_path = entry.with_suffix(".log")
    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    result["errors"] = classify_errors(result["commands"], log_text)
    all_passed = bool(result["commands"]) and all(item.get("returncode") == 0 for item in result["commands"])
    fresh_pdf = pdf.is_file() and pdf.stat().st_size > 0
    result["compiled"] = bool(all_passed and fresh_pdf and passed)
    result["status"] = "compiled" if result["compiled"] else "compilation_failed"
    if not fresh_pdf:
        result["errors"].append({"category": "missing_or_stale_pdf", "message": "No non-empty PDF was newly produced for the selected entrypoint.", "file": relative_entry.as_posix(), "line": None})
    if fresh_pdf:
        result["pdf_sha256"] = sha256(pdf)
    if audit["missing_dependencies"] or audit["unresolved_citations"]:
        result["warnings"].append("Static dependency/citation findings remain; inspect static_audit and actual logs.")
    if result["compiled"]:
        if result["errors"]:
            result["warnings"].append("Compilation commands returned zero, but log findings remain; resolve them before treating the project as clean.")
        target = output / "paper.pdf"
        if target.exists():
            target.unlink()
        shutil.copy2(pdf, target)
        result["pdf"] = target.name
        result["pdf_sha256"] = sha256(target)
        result["rendering"] = render_pdf(target, output, tools)
    else:
        target = output / "paper.pdf"
        if target.is_file() and not target.is_symlink():
            target.unlink()
            result["warnings"].append("A produced PDF was discarded because the complete required command sequence did not succeed.")
    for log in project.rglob("*.log"):
        target = output / "logs" / log.relative_to(project)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(log, target)
    result["delivered_source"] = deliver_source(project, output)
    (output / "reproduce.md").write_text(reproduce_text(result), encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", help="Actual project directory")
    parser.add_argument("--inline-files", help="JSON list of actual {path, content} project files")
    parser.add_argument("--stage-dir", help="Safe destination for --inline-files")
    parser.add_argument("--work-dir", default="/app/work/latex")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--entry")
    parser.add_argument("--engine", choices=["auto", "latexmk", "xelatex", "pdflatex", "lualatex"], default="auto")
    parser.add_argument("--resources", help="environment/resources.yaml or prepared material_manifest.json")
    parser.add_argument("--compiler", help=argparse.SUPPRESS)
    parser.add_argument("--timeout", type=int, default=75)
    args = parser.parse_args()
    try:
        source = args.source
        if args.inline_files:
            if not args.stage_dir:
                raise ValueError("--inline-files requires an explicit safe --stage-dir")
            files = json.loads(Path(args.inline_files).read_text(encoding="utf-8-sig"))
            staged = stage_inline_files(files, Path(args.stage_dir))
            dump(Path(args.output) / "staging_report.json", {"files": staged, "status": "staged"})
            source = args.stage_dir
        if not source:
            raise ValueError("Pass --source or --inline-files with --stage-dir.")
        result = compile_project(Path(source), Path(args.work_dir), Path(args.output), args.entry,
                                 args.compiler, args.timeout, args.resources, args.engine)
    except Exception as exc:
        result = {"compiled": False, "status": "error", "error": f"{type(exc).__name__}: {exc}"}
    dump(Path(args.output) / "compilation_report.json", result)
    print(json.dumps({"status": result["status"], "compiled": result["compiled"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
