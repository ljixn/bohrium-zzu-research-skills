#!/usr/bin/env python3
"""Conservative reference/citation audit; semantic authority stays with the Agent."""
from __future__ import annotations

import re
from html import unescape
from xml.etree import ElementTree as ET

NUMERIC = re.compile(r"[\[［【](\d+(?:\s*[-–—,，]\s*\d+)*)[\]］】]")
AUTHOR_YEAR = re.compile(r"\b([A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’-]+)(?:\s+et\s+al\.?|(?:\s+(?:and|&)\s+[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’-]*))?\s*,?\s*\(?((?:19|20)\d{2}[a-z]?)\)?")
PAREN_AUTHOR_YEAR = re.compile(r"[（(]([^()（）]{1,200}?(?:19|20)\d{2}[a-z]?[^()（）]{0,60})[）)]")


def parse_bibtex(text):
    """Parse ordinary .bib entries without arbitrary code evaluation.

    It preserves original fields for Agent review, rather than claiming a
    complete style conversion. Nested braces and quoted scalar fields work.
    """
    entries = []
    pattern = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", re.MULTILINE)
    for match in pattern.finditer(text):
        start = match.end()
        depth, quote, escaped = 1, False, False
        index = start
        while index < len(text):
            char = text[index]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quote = not quote
            elif not quote and char == "{":
                depth += 1
            elif not quote and char == "}":
                depth -= 1
                if depth == 0:
                    break
            index += 1
        if depth != 0:
            continue
        body = text[start:index]
        fields = {}
        for field in re.finditer(r"(?m)([A-Za-z][\w-]*)\s*=\s*", body):
            value_start = field.end()
            while value_start < len(body) and body[value_start].isspace():
                value_start += 1
            if value_start >= len(body):
                continue
            opener = body[value_start]
            if opener in "{ \"".replace(" ", ""):
                closer = "}" if opener == "{" else '"'
                cursor = value_start + 1
                level = 1 if opener == "{" else 0
                while cursor < len(body):
                    if opener == "{" and body[cursor] == "{" and body[cursor - 1] != "\\":
                        level += 1
                    elif body[cursor] == closer and body[cursor - 1] != "\\":
                        if opener == '"' or level == 1:
                            break
                        level -= 1
                    cursor += 1
                fields[field.group(1).lower()] = body[value_start + 1:cursor].strip()
            else:
                fields[field.group(1).lower()] = body[value_start:].split(",", 1)[0].strip()
        entries.append({"type": match.group(1).lower(), "key": match.group(2),
                        "fields": fields})
    return entries


def jats_references(xml_text):
    root = ET.fromstring(xml_text)
    references = []
    for item in root.iter():
        if item.tag.rsplit("}", 1)[-1] != "ref":
            continue
        entry = {"source_id": item.get("id"), "text": " ".join("".join(item.itertext()).split()),
                 "doi": None, "authors": [], "year": None, "title": None}
        for child in item.iter():
            name = child.tag.rsplit("}", 1)[-1]
            text = "".join(child.itertext()).strip()
            if name == "pub-id" and child.get("pub-id-type") == "doi":
                entry["doi"] = text
            elif name in {"year", "article-title", "source"} and text:
                if name == "year":
                    entry["year"] = text
                elif name == "article-title":
                    entry["title"] = text
            elif name == "name":
                surname = next(("".join(node.itertext()).strip() for node in child if node.tag.rsplit("}", 1)[-1] == "surname"), "")
                given = next(("".join(node.itertext()).strip() for node in child if node.tag.rsplit("}", 1)[-1] == "given-names"), "")
                if surname or given:
                    entry["authors"].append({"surname": surname, "given_names": given})
        references.append(entry)
    return references


def find_citations(text):
    """Find candidate numeric and author-year markers with exact offsets.

    Office superscript/footnote formatting cannot be recovered from plain text;
    use Word rendering/OOXML inspection when the task requires those forms.
    """
    candidates = []
    for match in NUMERIC.finditer(text):
        candidates.append({"kind": "numeric", "text": match.group(0),
                           "numbers": [int(item) for item in re.findall(r"\d+", match.group(1))],
                           "start": match.start(), "end": match.end()})
    for match in PAREN_AUTHOR_YEAR.finditer(text):
        candidates.append({"kind": "parenthetical_author_year", "text": match.group(0),
                           "start": match.start(), "end": match.end()})
    for match in AUTHOR_YEAR.finditer(text):
        if any(item["start"] <= match.start() < item["end"] for item in candidates):
            continue
        before = text[max(0, match.start() - 2):match.start()]
        if "(" in before or "（" in before:
            continue
        candidates.append({"kind": "narrative_or_unparenthesized_author_year",
                           "text": match.group(0), "start": match.start(), "end": match.end()})
    return sorted(candidates, key=lambda item: item["start"])


def identity(reference):
    """Conservative DOI/title/year key for candidate matching, not auto-merge."""
    if not isinstance(reference, dict):
        return None
    doi = str(reference.get("doi") or "").lower().removeprefix("https://doi.org/").strip()
    if doi:
        return "doi:" + doi
    title = re.sub(r"\W+", "", str(reference.get("title") or "").lower())
    year = str(reference.get("year") or "")
    return f"title:{title}:year:{year}" if title else None


def main():
    print("Import parse_bibtex(), jats_references() or find_citations() from this module; all results are candidates requiring Agent verification.")


if __name__ == "__main__":
    main()
