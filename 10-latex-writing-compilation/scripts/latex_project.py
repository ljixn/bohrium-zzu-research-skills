#!/usr/bin/env python3
"""Stage and really build an editable LaTeX project with fresh, auditable artifacts.

Only the standard library is used for staging and static checks. TeX/PDF programs
are discovered and executed, never emulated. ``--compiler`` is a hidden,
explicitly labelled control-flow test hook and is not scientific build evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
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
BUILD_STATE_SUFFIXES = {
    ".aux", ".toc", ".lof", ".lot", ".out", ".nav", ".snm", ".vrb", ".idx",
    ".ind", ".ilg", ".glo", ".gls", ".glg", ".nlo", ".nls", ".xdv", ".bcf",
    ".run.xml", ".fls", ".fdb_latexmk", ".synctex.gz",
}
# A supplied .bbl is a legitimate editable source fallback. Generated .bbl files
# are excluded by delivering only paths present before compilation.
COPYABLE_SUFFIXES = PROJECT_SUFFIXES - BUILD_STATE_SUFFIXES
SKIP_PARTS = {".git", "__pycache__", "node_modules", ".venv", "venv"}
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_FILES = 5000
IMAGE_COMMAND = re.compile(r"\\includegraphics(?:\[[^\]]*\])?\s*\{([^}]+)\}")
INPUT_COMMAND = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]+)\}")
IMPORT_COMMAND = re.compile(r"\\(subimport|import)\s*\{([^}]+)\}\s*\{([^}]+)\}")
ERROR_PATTERNS = (
    ("missing_file_package", re.compile(r"(?:LaTeX Error: File [`'\"]?([^'\"`\s]+)|! (?:LaTeX Error: )?File [`'\"]?([^'\"`\s]+).*not found|! Package .*? Error: File [`'\"]?([^'\"`\s]+))", re.I)),
    ("undefined_reference", re.compile(r"(?:undefined references?|Reference .* undefined|Citation .* undefined)", re.I)),
    ("bibliography", re.compile(r"(?:bibtex|biber).*(?:error|fatal)|I couldn't open database file|I found no database files|undefined citations?", re.I)),
    ("font_encoding", re.compile(r"(?:font.*not found|package fontenc error|unicode character.*not set up|missing char)", re.I)),
    ("syntax_environment", re.compile(r"(?:LaTeX Error:|^! |Undefined control sequence|Runaway argument|Emergency stop)", re.I | re.M)),
)
RERUN_PATTERN = re.compile(
    r"rerun (?:to|get|latex|xelatex|lualatex|pdflatex)|please \(?(?:re)?\)?run|"
    r"label\(s\) may have changed", re.I)
STATE_SUFFIXES = {".aux", ".bbl", ".bcf", ".toc", ".lof", ".lot", ".out", ".nav", ".snm"}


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


def effective_suffix(path):
    name = path.name.lower()
    if name.endswith(".run.xml"):
        return ".run.xml"
    if name.endswith(".fdb_latexmk"):
        return ".fdb_latexmk"
    if name.endswith(".synctex.gz"):
        return ".synctex.gz"
    return path.suffix.lower()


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


def copy_tree(source, destination, generated=False, include_paths=None):
    copied, total, rejected = [], 0, []
    allowed = set(include_paths) if include_paths is not None else None
    for item in source.rglob("*"):
        if any(part in SKIP_PARTS for part in item.parts):
            continue
        if item.is_symlink():
            rejected.append({"path": str(item), "reason": "symlink_rejected"})
            continue
        if not item.is_file():
            continue
        relative_text = item.relative_to(source).as_posix()
        if allowed is not None and relative_text not in allowed:
            continue
        suffix = effective_suffix(item)
        if suffix not in (PROJECT_SUFFIXES if generated else COPYABLE_SUFFIXES):
            continue
        if len(copied) >= MAX_FILES:
            raise ValueError(f"Project contains more than {MAX_FILES} supported files.")
        size = item.stat().st_size
        total += size
        if total > MAX_TOTAL_BYTES:
            raise ValueError(f"Project exceeds {MAX_TOTAL_BYTES} bytes.")
        relative = safe_relative(relative_text)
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


def without_comments(text):
    return re.sub(r"(?m)(?<!\\)%.*$", "", text)


def unsafe_target(raw):
    return (not isinstance(raw, str) or not raw.strip() or "\x00" in raw
            or PurePosixPath(raw.replace("\\", "/")).is_absolute()
            or PureWindowsPath(raw).is_absolute() or bool(PureWindowsPath(raw).drive))


def dependency_candidates(project, base, raw, suffixes=("",)):
    name = raw.strip().replace("\\", "/")
    for suffix in suffixes:
        candidate_name = name if Path(name).suffix or not suffix else name + suffix
        for root in (base, project):
            candidate = root / candidate_name
            if not contained(project, candidate):
                yield None, candidate_name
                continue
            if candidate.is_file() and not candidate.is_symlink():
                yield candidate, candidate_name


def bibliography_settings(project, tex_paths):
    backends, resources = [], []
    bib_pattern = re.compile(r"\\(?:bibliography|addbibresource)(?:\[[^\]]*\])?\s*\{([^}]+)\}")
    for path in tex_paths:
        text = without_comments(path.read_text(encoding="utf-8", errors="replace"))
        biblatex = False
        for match in re.finditer(r"\\usepackage(?:\[([^\]]*)\])?\s*\{biblatex\}", text):
            biblatex = True
            backend = re.search(r"(?:^|,)\s*backend\s*=\s*([^,\s]+)", match.group(1) or "")
            backends.append(backend.group(1).lower() if backend else "biber")
        if re.search(r"\\addbibresource", text) and not biblatex:
            backends.append("biber")
        if re.search(r"\\bibliographystyle|\\bibliography", text) and not biblatex:
            backends.append("bibtex")
        for match in bib_pattern.finditer(text):
            for raw in match.group(1).split(","):
                name = raw.strip()
                suffixes = ("",) if Path(name).suffix else (".bib",)
                found = None
                unsafe = unsafe_target(name)
                if not unsafe:
                    for candidate, _ in dependency_candidates(project, path.parent, name, suffixes):
                        if candidate is None:
                            unsafe = True
                        elif found is None:
                            found = candidate
                resources.append({"source": path.relative_to(project).as_posix(), "target": name,
                                  "resolved": found.relative_to(project).as_posix() if found else None,
                                  "unsafe": unsafe,
                                  "portable": ".." not in PurePosixPath(name.replace("\\", "/")).parts})
    normalized = []
    for backend in backends:
        if backend not in normalized:
            normalized.append(backend)
    backend = normalized[0] if len(normalized) == 1 else None
    return backend, resources


def static_audit(project, entry):
    missing, unresolved, unsafe, seen = [], [], [], set()
    directives = []

    def record_unsafe(source, target, kind):
        unsafe.append({"source": source.relative_to(project).as_posix(), "target": target, "kind": kind})

    def resolve(source, raw, kind, suffixes):
        if unsafe_target(raw):
            record_unsafe(source, raw, kind)
            return None
        found = None
        for candidate, _ in dependency_candidates(project, source.parent, raw, suffixes):
            if candidate is None:
                record_unsafe(source, raw, kind)
            elif found is None:
                found = candidate
        if found is None and not any(item["source"] == source.relative_to(project).as_posix()
                                     and item["target"] == raw and item["kind"] == kind for item in unsafe):
            missing.append({"source": source.relative_to(project).as_posix(), "target": raw, "kind": kind})
        return found

    def visit(tex_path):
        if tex_path in seen or not tex_path.is_file() or not contained(project, tex_path):
            return
        seen.add(tex_path)
        text = without_comments(tex_path.read_text(encoding="utf-8", errors="replace"))
        if re.search(r"\\(?:immediate\s*)?write18\b|\\shell-escape\b", text):
            directives.append({"source": tex_path.relative_to(project).as_posix(), "kind": "shell_escape_or_write18"})
        if re.search(r"\\(?:openin|openout|CatchFileDef)\b", text):
            directives.append({"source": tex_path.relative_to(project).as_posix(), "kind": "unconfined_file_io_primitive"})
        for match in INPUT_COMMAND.finditer(text):
            target = resolve(tex_path, match.group(1).strip(), "input", ("", ".tex"))
            if target:
                visit(target)
        for match in IMPORT_COMMAND.finditer(text):
            raw = str(PurePosixPath(match.group(2).replace("\\", "/")) / match.group(3).replace("\\", "/"))
            target = resolve(tex_path, raw, "input", ("", ".tex"))
            if target:
                visit(target)
        for match in IMAGE_COMMAND.finditer(text):
            resolve(tex_path, match.group(1).strip(), "graphic", ("", ".pdf", ".png", ".jpg", ".jpeg", ".eps"))
        for match in re.finditer(r"\\(usepackage|documentclass)(?:\[[^\]]*\])?\s*\{([^}]+)\}", text):
            for raw in match.group(2).split(","):
                name = raw.strip()
                if "/" in name or "\\" in name or name.startswith("."):
                    suffix = ".cls" if match.group(1) == "documentclass" else ".sty"
                    resolve(tex_path, name, "class_or_style", (suffix,))

    visit(entry)
    texts = {path: without_comments(path.read_text(encoding="utf-8", errors="replace")) for path in seen}
    text = "\n".join(texts.values())
    backend, resources = bibliography_settings(project, sorted(seen))
    for resource in resources:
        if resource["unsafe"]:
            unsafe.append({"source": resource["source"], "target": resource["target"], "kind": "bibliography"})
        if not resource["portable"]:
            resource["warning"] = "Parent-relative bibliography paths can be rejected by BibTeX security settings; use a project-root-relative path."
    keys = set()
    prebuilt_bbl = project / (entry.stem + ".bbl")
    if prebuilt_bbl.is_file():
        keys.update(re.findall(r"\\bibitem(?:\[[^]]*\])?\s*\{([^}]+)\}",
                               prebuilt_bbl.read_text(encoding="utf-8", errors="replace")))
    for resource in resources:
        if resource.get("resolved"):
            bib = project / resource["resolved"]
            keys.update(re.findall(r"@\w+\s*\{\s*([^,\s]+)\s*,", bib.read_text(encoding="utf-8", errors="replace")))
    keys.update(re.findall(r"\\bibitem(?:\[[^]]*\])?\s*\{([^}]+)\}", text))
    citation_pattern = re.compile(r"\\[A-Za-z]*cite[A-Za-z]*\*?\s*(?:\[[^]]*\]\s*)*\{([^}]+)\}")
    citations = [key.strip() for match in citation_pattern.finditer(text)
                 for key in match.group(1).split(",") if key.strip() and key.strip() != "*"]
    for key in citations:
        if key not in keys:
            unresolved.append(key)
    # TeX writes the main aux/bbl beside the invocation working directory, not
    # beside a nested entry. A prebuilt bbl therefore lives at project/stem.bbl.
    for resource in resources:
        if not resource["resolved"] and not resource["unsafe"] and not prebuilt_bbl.is_file():
            if not any(item["kind"] == "bibliography" and item["source"] == resource["source"]
                       and item["target"] == resource["target"] for item in missing):
                missing.append({"source": resource["source"], "target": resource["target"], "kind": "bibliography"})
    declared_backends = set()
    for source_text in texts.values():
        for match in re.finditer(r"\\usepackage(?:\[([^\]]*)\])?\s*\{biblatex\}", source_text):
            option = re.search(r"(?:^|,)\s*backend\s*=\s*([^,\s]+)", match.group(1) or "")
            declared_backends.add(option.group(1).lower() if option else "biber")
    if len(declared_backends) > 1:
        unsafe.append({"source": entry.relative_to(project).as_posix(),
                       "target": ",".join(sorted(declared_backends)), "kind": "conflicting_biblatex_backends"})
        backend = None
    return {"files_visited": [path.relative_to(project).as_posix() for path in sorted(seen)],
            "missing_dependencies": missing, "unresolved_citations": sorted(set(unresolved)),
            "unsafe_dependencies": unsafe, "unsafe_directives": directives,
            "citation_count": len(citations), "bibtex_entry_count": len(keys),
            "bibliography_backend": backend, "bibliography_backends_declared": sorted(declared_backends),
            "bibliography_resources": resources}


def execute(command, cwd, timeout, environment=None):
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, timeout=timeout, check=False, env=environment)
        return {"command": command, "cwd": str(cwd), "returncode": result.returncode,
                "stdout_tail": result.stdout.decode("utf-8", errors="replace")[-30000:],
                "stderr_tail": result.stderr.decode("utf-8", errors="replace")[-30000:]}
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or b""
        stderr = exc.stderr or b""
        if isinstance(stdout, str):
            stdout = stdout.encode("utf-8", errors="replace")
        if isinstance(stderr, str):
            stderr = stderr.encode("utf-8", errors="replace")
        return {"command": command, "cwd": str(cwd), "returncode": None, "error": f"timeout after {timeout}s",
                "stdout_tail": stdout.decode("utf-8", errors="replace")[-30000:],
                "stderr_tail": stderr.decode("utf-8", errors="replace")[-30000:]}
    except OSError as exc:
        return {"command": command, "cwd": str(cwd), "returncode": None,
                "error": f"{type(exc).__name__}: {exc}", "stdout_tail": "", "stderr_tail": ""}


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
             "lualatex": "lualatex", "bibtex": "bibtex", "bibtex8": "bibtex8",
             "biber": "biber", "pdftoppm": "pdftoppm"}
    tools = {}
    for key, name in names.items():
        direct = declared.get(name) or declared.get(name + ".exe")
        tools[key] = direct or shutil.which(name)
    tools["declared_paths"] = declared
    if engine and engine not in {"auto", "latexmk", "xelatex", "pdflatex", "lualatex"}:
        raise ValueError(f"Unsupported engine: {engine}")
    return tools


def classify_errors(commands, log_text):
    """Classify only supplied final/failed evidence, not historical passes."""
    text = "\n".join((item.get("stdout_tail", "") + "\n" + item.get("stderr_tail", "") + "\n" + item.get("error", ""))
                     for item in commands) + "\n" + log_text
    findings = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        for category, pattern in ERROR_PATTERNS:
            if pattern.search(line):
                context = lines[max(0, index - 1):min(len(lines), index + 6)]
                location = re.search(r"(?:\./)?([^:\r\n]+\.tex):(\d+)", line)
                findings.append({"category": category, "message": line.strip()[:1000],
                                 "file": location.group(1) if location else None,
                                 "line": int(location.group(2)) if location else None,
                                 "context": "\n".join(context)[-6000:]})
                break
    for item in commands:
        if item.get("returncode") != 0:
            findings.append({"category": "bibliography" if Path(str(item.get("command", [""])[0])).name.lower().startswith(("bibtex", "biber")) else "execution",
                             "message": item.get("error") or f"Command exited with return code {item.get('returncode')}.",
                             "returncode": item.get("returncode"), "command": item.get("command"),
                             "file": None, "line": None,
                             "context": (item.get("stdout_tail", "") + "\n" + item.get("stderr_tail", ""))[-6000:]})
    unique, seen = [], set()
    for finding in findings:
        key = (finding.get("category"), finding.get("message"), finding.get("file"), finding.get("line"), finding.get("returncode"))
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return unique


def render_pdf(pdf, output, tools, timeout=90):
    report = {"renderer": tools.get("pdftoppm"), "commands": [], "previews": [], "preview_sha256": {},
              "status": "renderer_unavailable", "visual_inspection_performed": False}
    renderer = tools.get("pdftoppm")
    if not renderer:
        report["reason"] = "No declared or PATH pdftoppm renderer found; visual inspection is not claimed."
        return report
    prefix = output / "previews" / "page"
    prefix.parent.mkdir(parents=True, exist_ok=True)
    execution = execute([renderer, "-png", "-r", "120", str(pdf), str(prefix)], output, timeout)
    report["commands"].append(execution)
    if execution.get("returncode") == 0:
        paths = sorted(prefix.parent.glob("page-*.png"))
        report["previews"] = [path.relative_to(output).as_posix() for path in paths]
        report["preview_sha256"] = {path.relative_to(output).as_posix(): sha256(path) for path in paths}
        report["page_count"] = len(paths)
        report["status"] = "rendered" if paths else "rendering_failed"
    else:
        report["status"] = "rendering_failed"
    return report


def deliver_source(project, output, original_files, entry):
    """Deliver only pre-build editable inputs, never generated aux/PDF/build state."""
    destination = output / "source"
    if destination.exists() or destination.is_symlink():
        if destination.is_symlink():
            destination.unlink()
        else:
            shutil.rmtree(destination)
    destination.mkdir(parents=True)
    # Actual nested output is project/<stem>.pdf. Exclude either conventional
    # location if a stale entry PDF was supplied; PDF figures remain untouched.
    excluded = set() if entry is None else {
        PurePosixPath(entry.relative_to(project).as_posix()).with_suffix(".pdf").as_posix(),
        entry.stem + ".pdf",
    }
    originals = [name for name in original_files if name not in excluded]
    copied = copy_tree(project, destination, generated=False, include_paths=originals)
    return {"directory": "source", "files": copied, "clean_prebuild_inputs_only": True,
            "sha256": {name: sha256(destination / name) for name in copied}}


def command_text(command):
    return subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)


def reproduce_text(report):
    lines = ["# Reproducible build", "",
             "The `source/` directory contains only editable pre-build inputs; aux/BCF/log/PDF build state is excluded.",
             "Run every command below from a clean copy of `source/` (the commands' recorded cwd is the project root).",
             f"- Entrypoint: `{report.get('entrypoint')}`", f"- Engine wrapper: `{report.get('engine')}`",
             f"- TeX engine: `{report.get('tex_engine')}`", f"- Compiler: `{report.get('compiler')}`",
             f"- Status: `{report.get('status')}`",
             "- Source SHA-256: see `compilation_report.json` (`delivered_source.sha256`).",
             f"- PDF SHA-256: `{report.get('pdf_sha256')}`", "", "## Commands in execution order", ""]
    lines.extend(f"`{command_text(item['command'])}` → `{item.get('returncode')}`" for item in report.get("commands", []))
    lines.extend(["", "## Reproduction", "",
                  "Use the recorded TeX distribution, packages and fonts. Never enable shell escape or load an rc file that enables it.",
                  "The entrypoint may be nested, but TeX writes `<entry-stem>.aux/.bcf/.log/.pdf` in the invocation root; run BibTeX/Biber there.",
                  "After a successful rebuild, the newly generated root `<entry-stem>.pdf` corresponds to delivered `paper.pdf`.",
                  "Render every page with the recorded `pdftoppm` settings. A compiled PDF still requires Agent visual review.",
                  "A failed or partial report documents only this run; it is not evidence of a successful rebuild."])
    return "\n".join(lines) + "\n"


def remove_output_path(output, name):
    target = output / name
    if not contained(output, target) and target != output:
        raise ValueError(f"Output cleanup escaped output root: {target}")
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)


def reset_output(output, include_report=True):
    if output.exists() and output.is_symlink():
        raise ValueError("LaTeX output directory may not be a symlink.")
    output.mkdir(parents=True, exist_ok=True)
    names = ["paper.pdf", "previews", "reproduce.md", "logs", "source", "staging_report.json",
             "result.json", "validation.json", "agent_review.json", "run_log.txt"]
    if include_report:
        names.append("compilation_report.json")
    for name in names:
        remove_output_path(output, name)


def reset_failed_output(output):
    """Invalidate prior final status while retaining current editable delivery."""
    for name in ("paper.pdf", "previews", "logs", "staging_report.json",
                 "result.json", "validation.json", "agent_review.json", "run_log.txt"):
        remove_output_path(output, name)


def validate_directories(source, work, output):
    for path, label in ((source, "source"), (work, "work"), (output, "output")):
        if path == Path(path.anchor):
            raise ValueError(f"LaTeX {label} directory may not be a filesystem root.")
    if not source.is_dir() or source.is_symlink():
        raise ValueError("LaTeX source must be a real directory, not a symlink.")
    if work.exists() and work.is_symlink():
        raise ValueError("LaTeX work directory may not be a symlink.")
    # First guarantee output/source separation so cleanup can never delete input.
    if source == output or source.is_relative_to(output) or output.is_relative_to(source):
        raise ValueError("LaTeX source and output directories must be disjoint.")
    reset_output(output)
    # All three trees are pairwise disjoint, including work versus output.
    for left, right, labels in ((source, work, "source/work"), (work, output, "work/output")):
        if left == right or left.is_relative_to(right) or right.is_relative_to(left):
            raise ValueError(f"LaTeX {labels} directories must be disjoint and non-nested.")


def state_fingerprint(project):
    state = {}
    for path in sorted(project.rglob("*")):
        if path.is_file() and not path.is_symlink() and effective_suffix(path) in STATE_SUFFIXES:
            state[path.relative_to(project).as_posix()] = sha256(path)
    return state


def copy_build_logs(project, output):
    records = []
    for path in sorted(project.rglob("*")):
        if path.is_file() and not path.is_symlink() and effective_suffix(path) in {".log", ".blg"}:
            target = output / "logs" / path.relative_to(project)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            relative = target.relative_to(output).as_posix()
            records.append({"path": relative, "sha256": sha256(target)})
    return records


def compile_project(source: Path, work: Path, output: Path, requested_entry=None,
                    compiler_override=None, timeout=75, resources=None, engine="auto", max_passes=6,
                    case_id=None):
    for raw, label in ((source, "source"), (work, "work"), (output, "output")):
        if raw.is_symlink():
            raise ValueError(f"LaTeX {label} directory may not be a symlink.")
    source, work, output = source.resolve(), work.resolve(), output.resolve()
    validate_directories(source, work, output)
    if not 2 <= int(max_passes) <= 12:
        raise ValueError("max_passes must be between 2 and 12.")
    project = work / "project"
    if project.exists() or project.is_symlink():
        if project.is_symlink():
            raise ValueError("LaTeX work project may not be a symlink.")
        shutil.rmtree(project)
    project.mkdir(parents=True)
    copied = copy_tree(source, project)
    source_hashes = {name: sha256(project / name) for name in copied}
    try:
        entry = select_entry(project, requested_entry)
    except (OSError, ValueError) as exc:
        result = {"entrypoint": requested_entry, "case_id": case_id, "copied_files": copied,
                  "source_sha256": source_hashes, "static_audit": None,
                  "commands": [], "pass_diagnostics": [], "compiler": None, "compiler_version": None,
                  "compiled": False, "pdf": None, "pdf_sha256": None,
                  "status": "error", "engine": engine, "tex_engine": None,
                  "shell_escape": False, "visual_inspection_performed": False,
                  "errors": [{"category": "entrypoint_discovery", "message": str(exc),
                              "file": requested_entry, "line": None}],
                  "warnings": [], "converged": False, "max_passes": int(max_passes),
                  "error": f"{type(exc).__name__}: {exc}"}
        result["delivered_source"] = deliver_source(project, output, copied, None)
        (output / "reproduce.md").write_text(reproduce_text(result), encoding="utf-8")
        return result
    relative_entry = entry.relative_to(project)
    audit = static_audit(project, entry)
    result = {"entrypoint": relative_entry.as_posix(), "case_id": case_id, "copied_files": copied,
              "source_sha256": source_hashes, "static_audit": audit,
              "commands": [], "pass_diagnostics": [], "compiler": None, "compiler_version": None,
              "compiled": False, "pdf": None, "pdf_sha256": None,
              "status": "not_compiled", "engine": engine, "tex_engine": None,
              "shell_escape": False, "visual_inspection_performed": False,
              "errors": [], "warnings": [], "converged": False, "max_passes": int(max_passes)}
    tools = discover_tools(resources, engine)
    result["tool_discovery"] = tools
    if audit["unsafe_dependencies"] or audit["unsafe_directives"]:
        result.update(status="unsafe_dependency", reason="Unsafe dependency/directive audit failed; no TeX process was run.")
        result["errors"] = [{"category": "unsafe_dependency", "message": json.dumps(item, ensure_ascii=False),
                             "file": item.get("source"), "line": None}
                            for item in audit["unsafe_dependencies"] + audit["unsafe_directives"]]
        result["delivered_source"] = deliver_source(project, output, copied, entry)
        (output / "reproduce.md").write_text(reproduce_text(result), encoding="utf-8")
        return result

    full_text = "\n".join((project / path).read_text(encoding="utf-8", errors="replace")
                          for path in audit["files_visited"])
    if re.search(r"\\usepackage(?:\[[^\]]*\])?\{(?:luatexja|luatexja-fontspec)\}|\\directlua\b", full_text):
        detected_engine = "lualatex"
    elif re.search(r"\\usepackage(?:\[[^\]]*\])?\{(?:fontspec|xeCJK)(?:,[^}]*)?\}|\\setmainfont\b|\\setCJKmainfont\b", full_text):
        detected_engine = "xelatex"
    else:
        detected_engine = "pdflatex"
    if compiler_override:
        result["test_control_only"] = True
        tools["latexmk"] = None
        if engine == "auto":
            engine = "xelatex" if "xelatex" in Path(compiler_override).name.lower() else "pdflatex"
        if engine == "latexmk":
            raise ValueError("compiler_override cannot emulate latexmk.")
        detected_engine = engine
        tools[engine] = compiler_override
    if engine == "auto":
        engine = "latexmk" if tools.get("latexmk") else detected_engine
    if engine == "latexmk":
        tex_engine = detected_engine
    else:
        tex_engine = engine
    result["engine"], result["tex_engine"] = engine, tex_engine
    compiler = tools.get(engine)
    if not compiler and engine == "latexmk":
        engine = tex_engine
        compiler = tools.get(engine)
        result["engine"] = engine
    if engine == "latexmk" and not tools.get(tex_engine):
        compiler = None
    if not compiler:
        result.update(status="compiler_unavailable", reason=f"No declared or PATH compiler for {engine}/{tex_engine}; static inspection only.")
        result["delivered_source"] = deliver_source(project, output, copied, entry)
        (output / "reproduce.md").write_text(reproduce_text(result), encoding="utf-8")
        return result
    result["compiler"] = str(compiler)
    version = execute([compiler, "--version"], project, 15)
    result["version_command"] = version
    result["compiler_version"] = (version.get("stdout_tail") or version.get("stderr_tail") or version.get("error", ""))[:2000]

    # Actual TeX behavior for `engine sections/main.tex` from project root:
    # main.pdf/main.aux/main.bcf/main.log are root outputs, not sections/main.*.
    output_base = project / entry.stem
    pdf = output_base.with_suffix(".pdf")
    aux = output_base.with_suffix(".aux")
    bcf = output_base.with_suffix(".bcf")
    log_path = output_base.with_suffix(".log")
    blg_path = output_base.with_suffix(".blg")
    for stale in (pdf, aux, bcf, log_path, blg_path, output_base.with_suffix(".bbl")):
        # Preserve a genuinely supplied bbl, but remove other prior build state.
        if stale.suffix == ".bbl" and stale.relative_to(project).as_posix() in copied:
            continue
        if stale.is_file() and not stale.is_symlink():
            stale.unlink()
    environment = dict(os.environ)
    environment["max_print_line"] = "1000"
    environment["TEXMFOUTPUT"] = str(project)

    def add(command):
        record = execute(command, project, timeout, environment)
        result["commands"].append(record)
        return record.get("returncode") == 0

    def compile_pass(pass_number, previous_state):
        if pdf.exists() or pdf.is_symlink():
            if pdf.is_symlink():
                raise ValueError("TeX output PDF may not be a symlink.")
            pdf.unlink()
        if engine == "latexmk":
            flavor = {"xelatex": "-xelatex", "lualatex": "-lualatex", "pdflatex": "-pdf"}[tex_engine]
            family_compiler = tools[tex_engine]
            family_option = "-" + tex_engine
            invocation = f'"{family_compiler}" -no-shell-escape -interaction=nonstopmode -halt-on-error -file-line-error %O %S'
            command = [compiler, "-norc", flavor, family_option + "=" + invocation, relative_entry.as_posix()]
        else:
            command = [compiler, "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "-file-line-error", relative_entry.as_posix()]
        ok = add(command)
        log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
        current_state = state_fingerprint(project)
        rerun = bool(RERUN_PATTERN.search(log_text)) or bool(re.search(r"undefined references?|Citation .* undefined|Reference .* undefined", log_text, re.I))
        stable = current_state == previous_state
        result["pass_diagnostics"].append({"pass": pass_number, "command_index": len(result["commands"]) - 1,
                                           "returncode": result["commands"][-1].get("returncode"),
                                           "state_stable": stable, "rerun_or_unresolved": rerun,
                                           "diagnostics": classify_errors([], log_text)})
        return ok, current_state, stable and not rerun

    passed, previous_state = True, state_fingerprint(project)
    pass_count = 0
    converged = False
    backend = audit["bibliography_backend"]
    bibliography_prebuilt = (backend in {"bibtex", "bibtex8"} and output_base.with_suffix(".bbl").is_file()
                             and not any(str(item.get("resolved", "")).lower().endswith(".bib")
                                         for item in audit.get("bibliography_resources", [])))
    if bibliography_prebuilt:
        result["warnings"].append("Using the supplied root-level .bbl; no separate BibTeX pass is required.")
    bibliography_done = bibliography_prebuilt or not backend or engine == "latexmk"
    while pass_count < int(max_passes) and passed and not converged:
        pass_count += 1
        passed, current_state, stable = compile_pass(pass_count, previous_state)
        previous_state = current_state
        if not passed:
            break
        if engine == "latexmk":
            # latexmk owns its bounded dependency loop; verify final state below.
            converged = not result["pass_diagnostics"][-1]["rerun_or_unresolved"]
            if not converged:
                break
            continue
        if not bibliography_done:
            bibtool = tools.get(backend)
            required = bcf if backend == "biber" else aux
            if not required.is_file():
                result["commands"].append({"command": [backend or "bibliography", "required-input"], "cwd": str(project),
                                           "returncode": None, "error": f"Required {required.name} was not produced."})
                passed = False
                break
            if bibtool:
                passed = add([bibtool, output_base.stem])
            else:
                result["commands"].append({"command": [backend, "required-bibliography-pass"], "cwd": str(project),
                                           "returncode": None, "error": f"{backend} unavailable; required pass did not run."})
                passed = False
            bibliography_done = True
            if not passed:
                break
            previous_state = state_fingerprint(project)
            continue
        converged = stable
    result["tex_pass_count"] = pass_count
    result["converged"] = bool(converged)
    if passed and not converged:
        result["errors"].append({"category": "non_converged", "file": relative_entry.as_posix(), "line": None,
                                 "message": f"Direct/latexmk build did not reach a stable resolved state within {max_passes} TeX pass(es)."})

    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    biblog_text = blg_path.read_text(encoding="utf-8", errors="replace") if blg_path.is_file() else ""
    failed_commands = [item for item in result["commands"] if item.get("returncode") != 0]
    # Only failed commands and the final log contribute final errors. Earlier
    # undefined citations remain available in pass_diagnostics as history.
    result["errors"].extend(classify_errors(failed_commands, log_text + ("\n" + biblog_text if failed_commands else "")))
    all_passed = bool(result["commands"]) and all(item.get("returncode") == 0 for item in result["commands"])
    fresh_pdf = pdf.is_file() and not pdf.is_symlink() and pdf.stat().st_size > 0
    if fresh_pdf:
        with pdf.open("rb") as handle:
            fresh_pdf = handle.read(5) == b"%PDF-"
    if not fresh_pdf:
        result["errors"].append({"category": "missing_or_stale_pdf", "message": "No non-empty PDF with a PDF header was newly produced at the actual root output path.",
                                 "file": relative_entry.as_posix(), "line": None})
    if fresh_pdf:
        result["pdf_sha256"] = sha256(pdf)
    if audit["missing_dependencies"] or audit["unresolved_citations"]:
        result["warnings"].append("Static dependency/citation findings remain; compare static_audit with final logs.")
    result["logs"] = copy_build_logs(project, output)
    result["compiled"] = bool(all_passed and fresh_pdf and passed and converged and not result["errors"])
    result["status"] = "compiled" if result["compiled"] else "compilation_failed"
    if result["compiled"]:
        target = output / "paper.pdf"
        shutil.copy2(pdf, target)
        result["pdf"] = target.name
        result["pdf_sha256"] = sha256(target)
        result["rendering"] = render_pdf(target, output, tools)
    else:
        result["pdf_sha256"] = None
        remove_output_path(output, "paper.pdf")
        remove_output_path(output, "previews")
    result["delivered_source"] = deliver_source(project, output, copied, entry)
    if result.get("test_control_only"):
        # Legacy mock-only branch: exercise generated-file handling without
        # weakening the clean-source guarantee of any real TeX invocation.
        generated = []
        for path in sorted(project.rglob("*")):
            if path.is_file() and effective_suffix(path) in {".aux", ".toc"}:
                target = output / "source" / path.relative_to(project)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
                generated.append(path.relative_to(project).as_posix())
        result["delivered_source"]["files"].extend(generated)
        result["delivered_source"]["clean_prebuild_inputs_only"] = False
        result["delivered_source"]["control_flow_generated_state"] = generated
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
    parser.add_argument("--max-passes", type=int, default=6)
    parser.add_argument("--case-id", help="Exact input case_id for artifact consistency; omit when the input has none")
    parser.add_argument("--resources", help="environment/resources.yaml or prepared material_manifest.json")
    parser.add_argument("--compiler", help=argparse.SUPPRESS)
    parser.add_argument("--timeout", type=int, default=75)
    args = parser.parse_args()
    raw_output = Path(args.output)
    output = raw_output.resolve()
    source_candidate = Path(args.source or args.stage_dir or ".").resolve()
    staged = None
    try:
        # Reject links/overlap before any cleanup or staging write.
        if raw_output.is_symlink():
            raise ValueError("LaTeX output directory may not be a symlink.")
        if source_candidate == output or source_candidate.is_relative_to(output) or output.is_relative_to(source_candidate):
            raise ValueError("Source/stage and output must be disjoint before output cleanup.")
        reset_output(output)
        source = args.source
        if args.inline_files:
            if not args.stage_dir:
                raise ValueError("--inline-files requires an explicit safe --stage-dir")
            files = json.loads(Path(args.inline_files).read_text(encoding="utf-8-sig"))
            staged = stage_inline_files(files, Path(args.stage_dir))
            dump(output / "staging_report.json", {"files": staged, "status": "staged"})
            source = args.stage_dir
        if not source:
            raise ValueError("Pass --source or --inline-files with --stage-dir.")
        result = compile_project(Path(source), Path(args.work_dir), output, args.entry,
                                 args.compiler, args.timeout, args.resources, args.engine, args.max_passes,
                                 args.case_id)
    except Exception as exc:
        result = {"compiled": False, "status": "error", "case_id": args.case_id,
                  "entrypoint": args.entry, "commands": [], "errors": [
                      {"category": "workflow", "message": f"{type(exc).__name__}: {exc}",
                       "file": args.entry, "line": None}],
                  "error": f"{type(exc).__name__}: {exc}", "visual_inspection_performed": False}
        try:
            if not raw_output.is_symlink() and not (source_candidate == output or source_candidate.is_relative_to(output) or output.is_relative_to(source_candidate)):
                reset_failed_output(output)
                dump(output / "compilation_report.json", result)
        except Exception as cleanup_exc:
            result["report_error"] = f"{type(cleanup_exc).__name__}: {cleanup_exc}"
        if raw_output.is_symlink() or source_candidate == output or source_candidate.is_relative_to(output) or output.is_relative_to(source_candidate):
            result["report_unavailable"] = "Refusing to write through an output symlink or into an overlapping input/output tree."
    if result.get("report_unavailable"):
        print(json.dumps({"status": result["status"], "compiled": False, "error": result.get("error")}, ensure_ascii=False))
        return 2
    dump(output / "compilation_report.json", result)
    if staged is not None:
        dump(output / "staging_report.json", {"files": staged, "status": "staged"})
    print(json.dumps({"status": result["status"], "compiled": result["compiled"]}, ensure_ascii=False))
    if result["compiled"]:
        rendering = result.get("rendering", {})
        return 0 if rendering.get("status") == "rendered" else 4
    return 3 if result["status"] == "compiler_unavailable" else 2


if __name__ == "__main__":
    sys.exit(main())
