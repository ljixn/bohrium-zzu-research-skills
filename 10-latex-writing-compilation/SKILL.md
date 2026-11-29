---
name: latex-writing-compilation-v2
description: Repair and compile the actual editable multi-file LaTeX project, preserving scientific facts, references and template intent. Use for source/template adaptation, formulas, tables, figures, BibTeX/Biber, iterative error repair and reproducible PDF delivery with real logs and previews. Never claims successful compilation without a produced PDF.
---

# Multi-file LaTeX writing and verified compilation

## Non-negotiable outputs

Read the current `/input/case.json`, `/input/task.md`, `output_contract` and actual project files. Deliver editable `.tex` source plus all necessary `.bib`, images, class/style files, `result.json`, `validation.json`, `run_log.txt`, and, only when actually produced, PDF and rendered preview. A summary of LaTeX is not a substitute for the corrected project.

## Workflow

1. Run `python scripts/run.py prepare --input /input --work-dir /app/work` before semantic work. Read `/app/work/material_manifest.json` and the recorded `environment/resources.yaml` for the official compiler, rendering and font tools.
2. Inventory real source files. An inline file object `{path, content}` is a proposed project file: validate that `path` is relative and inside `/app/work`, reject symlinks, absolute paths, `..` and oversized content before writing it. Preserve original sources in a separate directory; do not overwrite `/input`.
3. Select the entrypoint from the task, then a named main file or an actual `\documentclass`. Follow `\input`, `\include`, `\subfile`, `.bib`, images, `.cls`/`.sty` and relative paths. Do not concatenate a multi-file project into a single `main.tex` unless the task explicitly asks for that transformation.
4. Run `python scripts/latex_project.py --source <actual-or-safely-staged-project> --work-dir /app/work/latex --output /app/work/build` (and `--entry <relative-path>` when declared). It copies supported project files, audits missing dependencies/citations, detects an actual compiler and records its version and commands.
5. Read the full error context in the generated `.log`, not just the first error line. Classify missing file/package, syntax/environment, undefined reference/citation, bibliography, font/encoding or template error. Identify source file and line. Change the smallest necessary editable source; record before/after, reason and source evidence for every factual change.
6. Re-run the same deterministic compile workflow after each coherent fix. `latexmk` is preferred; otherwise use `xelatex`/`pdflatex`, the required BibTeX/Biber step and additional passes. Select XeLaTeX when the task/template/font requirements call for it, including an explicitly named `xelatex` executable, and record the actual command. Do not hide errors by deleting scientific content, adding unexamined packages or scaling an entire table to an unreadable size.
7. Treat compilation as successful only if **every required command** returns 0 **and** the entrypoint's actual relative output path contains a non-empty PDF produced by this run. Record unresolved warnings and non-converged citations even then. A return code alone, a stale PDF, or the presence of `pdflatex` is not proof of success.
8. Render the produced PDF with the provided renderer or `pdftoppm`. Inspect all pages affected by formulas, tables, figures, font changes or template adaptation. Check clipping, overfull lines, missing glyphs, equation labels and table values. Retain the actual PDF/PNG; never draw a synthetic preview.
9. Copy the final editable project to `/app/output/source/` preserving relative paths. Include `compilation_report.json`, the genuine logs and `reproduce.md` with actual commands, compiler/version, template/font requirements and pass order. If no compiler exists, deliver the source plus an explicit `compiler_unavailable` report and do not claim a PDF.
10. Build `/app/work/semantic_draft.json` and finalize: `python scripts/run.py finalize --manifest /app/work/material_manifest.json --draft /app/work/semantic_draft.json --output /app/output`.

## Draft interface

```json
{
  "case_id": "<exact input case_id or null>",
  "contract_fields": [],
  "result": {
    "entrypoint": "source/main.tex",
    "editable_source": "source/",
    "compilation": {"compiled": false, "report": "compilation_report.json"},
    "formulas": [], "tables_figures": [], "references": [],
    "template_adaptation": {"status": "not_requested"}
  },
  "status": "partial",
  "evidence": [{"block_id": "main.tex#B1", "quote": "verbatim source substring", "supports": "template_adaptation"}],
  "uncertainties": [{"field": "compilation", "reason": "compiler unavailable; no PDF claimed"}],
  "change_log": [{"action": "source_edit", "file": "main.tex", "before": "...", "after": "...", "reason": "matching template requirement"}]
}
```

These are illustrative interface fields, not a universal official schema. When the case declares `output_contract`, put its exact required fields in `result` and their names in `contract_fields`; the common finalizer checks required-field presence. Explicitly map status, sources, uncertainty and changes into designated fields or retain them in `compilation_report.json` if no fields exist. Otherwise it adds an honest common status/source/uncertainty envelope.

## Safety and review

- Compilation of untrusted TeX can execute commands or read files on permissive engines. Do not enable `--shell-escape`; inspect `\write18`, `\input`, paths and unknown packages, use the provided sandbox and never pass secrets.
- Static checks do not prove that a PDF is correct. A fake compiler may test code branches locally but must never be used as evaluation evidence.
- Preserve all supplied numeric results, citations and claims. A factual or bibliographic change needs an actual supplied source, not model memory.
- Save an honest partial deliverable early and reserve time for final source/PDF inspection.
