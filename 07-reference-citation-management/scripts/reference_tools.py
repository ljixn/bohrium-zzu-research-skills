#!/usr/bin/env python3
"""CLI for conservative citation and structured bibliography inspection."""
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
from citations import find_citations, jats_references, parse_bibtex


def normalized_text(value):
    return re.sub(r"[^\w]+", "", str(value or ""), flags=re.UNICODE).casefold()


def normalized_doi(value):
    value = str(value or "").strip().casefold()
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value).rstrip(" .")


def duplicate_candidates(entries):
    """Group only explicit identifier/title evidence; never perform a merge."""
    groups = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        doi = normalized_doi(entry.get("doi") or entry.get("DOI") or field_value(entry, "doi", "DO"))
        title = normalized_text(entry.get("title") or entry.get("TI") or entry.get("T1") or field_value(entry, "title", "TI", "T1"))
        year = str(entry.get("year") or entry.get("PY") or entry.get("Y1") or field_value(entry, "year", "PY", "Y1") or "")[:4]
        for kind, key in (("doi", doi), ("title_year", title + ":" + year if title else "")):
            if key:
                groups.setdefault((kind, key), []).append(index)
    candidates = []
    for (kind, key), indices in groups.items():
        if len(indices) < 2:
            continue
        candidates.append({"match_evidence": kind, "normalized_value": key,
                           "entry_indices": indices, "status": "candidate_only_requires_agent_review",
                           "required_checks": ["authors", "year", "title translation or version relation",
                                               "preprint/journal or edition conflicts", "all differing fields"]})
    return candidates


def parse_ris(text):
    entries = []
    current = None
    last_tag = None
    for line in text.replace("\r\n", "\n").split("\n"):
        match = re.match(r"^([A-Z][A-Z0-9]) {2}- ?(.*)$", line.rstrip("\r"))
        if not match:
            if current is not None and last_tag and line.startswith((" ", "\t")):
                current["fields"][last_tag][-1] += "\n" + line.strip()
            continue
        tag, value = match.group(1), match.group(2).strip()
        if tag == "TY":
            if current is not None:
                current["warnings"].append("Missing RIS ER terminator before the next TY record")
                entries.append(current)
            current = {"type": value, "fields": {}, "warnings": []}
        elif tag == "ER":
            if current is not None:
                entries.append(current)
                current = None
        elif current is not None:
            current["fields"].setdefault(tag, []).append(value)
            last_tag = tag
    if current is not None:
        current["warnings"].append("Missing RIS ER terminator")
        entries.append(current)
    for entry in entries:
        if not entry["fields"].get("TI"):
            entry["warnings"].append("Title not reported in RIS TI field")
        entry["warnings"].extend(f"Metadata not reported in RIS {tag} field" for tag in ("AU", "PY") if not entry["fields"].get(tag))
    return entries


def field_value(entry, *names):
    fields = entry.get("fields", {})
    for name in names:
        value = fields.get(name)
        if isinstance(value, list):
            return value[0] if value else None
        if value:
            return value
    return None


def authors(entry):
    fields = entry.get("fields", {})
    value = fields.get("AU", fields.get("A1"))
    if isinstance(value, list):
        return [part.strip() for part in value if part.strip()]
    value = fields.get("author")
    if isinstance(value, list):
        return [part.strip() for part in value if part.strip()]
    return [part.strip() for part in re.split(r"\s+and\s+", str(value or "")) if part.strip()]


def format_entry(entry, style):
    """Conservative field mapper; the Agent supplies the requested style details."""
    fields = entry.get("fields", {})
    if style == "ris":
        tag_map = {"TY": "type", "AU": "author", "TI": "title", "PY": "year", "JO": "journal",
                   "VL": "volume", "IS": "number", "SP": "pages", "DO": "doi", "UR": "url"}
        lines = []
        for tag, name in tag_map.items():
            value = fields.get(name, fields.get(tag))
            if tag == "TY":
                value = {"article": "JOUR", "book": "BOOK", "inproceedings": "CPAPER", "conference": "CPAPER",
                         "phdthesis": "THES", "mastersthesis": "THES", "techreport": "RPRT"}.get(str(value or entry.get("type") or "").lower(), value or entry.get("type"))
                if not value:
                    raise ValueError("Missing RIS TY; do not guess the publication type")
            if isinstance(value, str) and tag == "SP" and "-" in value:
                start, end = value.split("-", 1)
                lines.extend([f"SP  - {start.strip()}", f"EP  - {end.strip()}"])
                continue
            values = value if isinstance(value, list) else ([value] if value else [])
            lines.extend(f"{tag}  - {item}" for item in values)
        lines.append("ER  -")
        return "\n".join(lines)
    names = authors(entry)
    year = field_value(entry, "year", "PY", "Y1")
    title = field_value(entry, "title", "TI", "T1")
    venue = field_value(entry, "journal", "booktitle", "JO", "JF", "T2")
    volume, issue = field_value(entry, "volume", "VL"), field_value(entry, "number", "issue", "IS")
    pages, doi = field_value(entry, "pages", "SP"), field_value(entry, "doi", "DO")
    missing = [name for name, value in (("authors", names), ("year", year), ("title", title)) if not value]
    if missing:
        raise ValueError("Missing required conversion metadata: " + ", ".join(missing))
    if style == "apa7":
        if len(names) > 20:
            raise ValueError("APA 7 references with more than 20 authors require verified first-19/ellipsis/final-author formatting")
        rendered_names = []
        for name in names:
            if "," not in name:
                raise ValueError("APA author initials require verified structured names, not guessed inversion")
            surname, given = (part.strip() for part in name.split(",", 1))
            initials = " ".join(part[0].upper() + "." for part in re.findall(r"[\wÀ-ÖØ-öø-ÿ]+", given) if part)
            if not initials:
                raise ValueError("Author has no usable given-name initials")
            rendered_names.append(f"{surname}, {initials}")
        author_text = ", ".join(rendered_names[:-1]) + (", & " + rendered_names[-1] if len(rendered_names) > 1 else rendered_names[0])
        result = f"{author_text} ({year}). {title}."
        if venue:
            result += f" {venue}"
            if volume:
                result += f", {volume}" + (f"({issue})" if issue else "")
            if pages:
                result += f", {pages}"
            result += "."
        if doi:
            result += f" https://doi.org/{normalized_doi(doi)}"
        return result
    if style == "gbt7714-2015":
        if len(names) > 3:
            raise ValueError("GB/T author truncation language requires Agent verification for more than three authors")
        entry_type = str(entry.get("type") or "article").lower()
        type_code = {"article": "J", "book": "M", "inproceedings": "C", "conference": "C",
                     "phdthesis": "D", "mastersthesis": "D", "techreport": "R", "misc": "EB/OL"}.get(entry_type)
        if not type_code:
            raise ValueError("Unsupported GB/T entry type requires Agent review: " + entry_type)
        result = ", ".join(names) + f". {title}[{type_code}]."
        if venue:
            result += f" {venue}, {year}"
            if volume:
                result += f", {volume}" + (f"({issue})" if issue else "")
            if pages:
                result += f": {pages}"
            result += "."
        else:
            result += f" {year}."
        if doi:
            result += f" DOI: {normalized_doi(doi)}."
        return result
    raise ValueError("Unsupported style; use ris, apa7 or gbt7714-2015")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["audit", "bib", "jats", "ris", "duplicates", "convert"])
    parser.add_argument("--text")
    parser.add_argument("--input")
    parser.add_argument("--output", required=True)
    parser.add_argument("--format", choices=["ris", "apa7", "gbt7714-2015"])
    args = parser.parse_args()
    if args.command == "audit":
        if not args.text or not Path(args.text).is_file():
            parser.error("audit requires an existing --text file")
        value = {"status": "candidates_require_agent_review", "citations": find_citations(Path(args.text).read_text(encoding="utf-8-sig"))}
    elif not args.input or not Path(args.input).is_file():
        parser.error(f"{args.command} requires an existing --input file")
    elif args.command == "duplicates":
        raw = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
        entries = raw.get("entries", raw.get("references")) if isinstance(raw, dict) else raw
        if not isinstance(entries, list):
            parser.error("duplicates requires a JSON reference array or an object with entries/references")
        value = {"status": "candidate_only_no_merge_performed", "duplicate_candidates": duplicate_candidates(entries)}
    elif args.command == "bib":
        value = {"status": "parsed_fields_require_agent_review", "entries": parse_bibtex(Path(args.input).read_text(encoding="utf-8-sig"))}
    elif args.command == "ris":
        value = {"status": "parsed_fields_require_agent_review", "entries": parse_ris(Path(args.input).read_text(encoding="utf-8-sig")),
                 "note": "Fields remain RIS-tagged and unconverted; Agent applies the requested style and reports unknown metadata."}
    elif args.command == "convert":
        if not args.format:
            parser.error("convert requires --format")
        raw = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
        entries = raw.get("entries", raw.get("references")) if isinstance(raw, dict) else raw
        if not isinstance(entries, list) or not entries:
            parser.error("convert requires a non-empty JSON entry array")
        converted, unresolved = [], []
        for index, entry in enumerate(entries):
            try:
                converted.append({"entry_index": index, "formatted": format_entry(entry, args.format),
                                  "status": "field_mapped_requires_agent_review"})
            except (TypeError, ValueError, AttributeError) as exc:
                unresolved.append({"entry_index": index, "reason": str(exc), "status": "unresolved_no_fields_invented"})
        value = {"status": "partial" if unresolved else "field_mapped_requires_agent_review",
                 "requested_style": args.format, "conversions": converted, "unresolved": unresolved,
                 "note": "Field mapping is not external metadata verification; verify casing, authors and style requirements."}
    else:
        value = {"status": "parsed_fields_require_agent_review", "entries": jats_references(Path(args.input).read_text(encoding="utf-8-sig"))}
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": value["status"], "count": len(value.get("citations", value.get("entries", [])))}, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
