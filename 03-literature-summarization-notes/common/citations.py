#!/usr/bin/env python3
"""Conservative reference/citation audit; semantic authority stays with the Agent."""
from __future__ import annotations

import re
from html import unescape
from xml.etree import ElementTree as ET

NUMERIC = re.compile(r"[\[［【](\d+(?:\s*[-–—,，;；]\s*\d+)*)[\]］】]")
AUTHOR_YEAR = re.compile(r"\b([A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’-]+)(?:\s+et\s+al\.?|(?:\s+(?:and|&)\s+[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’-]*))?\s*,?\s*\(?((?:19|20)\d{2}[a-z]?)\)?")
PAREN_AUTHOR_YEAR = re.compile(r"[（(]([^()（）]{1,200}?(?:19|20)\d{2}[a-z]?[^()（）]{0,60})[）)]")
AUTHOR_STOPWORDS = {
    "A", "An", "The", "This", "That", "These", "Those", "In", "On", "At",
    "For", "From", "With", "Without", "Using", "Use", "Figure", "Table",
    "Section", "Equation", "Model", "Method", "Result", "Results",
}


def _bibtex_matching(text, start, opener):
    """Return the matching entry delimiter without evaluating BibTeX code."""
    closer = "}" if opener == "{" else ")"
    depth = 1
    brace_depth = 0
    quote = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == '"' and ((opener == "{" and depth == 1)
                            or (opener == "(" and brace_depth == 0)):
            quote = not quote
            continue
        if quote:
            continue
        if opener == "(":
            if char == "{":
                brace_depth += 1
            elif char == "}" and brace_depth:
                brace_depth -= 1
            elif not brace_depth and char == "(":
                depth += 1
            elif not brace_depth and char == ")":
                depth -= 1
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        if depth == 0:
            return index
    return None


def _bibtex_split_top_level(text, delimiter=","):
    parts, start = [], 0
    braces = parentheses = 0
    quote = escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
        elif char == '"' and braces == 0:
            quote = not quote
        elif not quote:
            if char == "{":
                braces += 1
            elif char == "}" and braces:
                braces -= 1
            elif char == "(" and not braces:
                parentheses += 1
            elif char == ")" and not braces and parentheses:
                parentheses -= 1
            elif char == delimiter and not braces and not parentheses:
                parts.append(text[start:index])
                start = index + 1
    parts.append(text[start:])
    return parts


def _bibtex_value(value):
    value = value.strip()
    if len(value) < 2:
        return value
    if value[0] == "{":
        depth = 1
        escaped = False
        for index in range(1, len(value)):
            char = value[index]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return value[1:index].strip() if index == len(value) - 1 else value
        return value
    if value[0] == '"':
        escaped = False
        for index in range(1, len(value)):
            char = value[index]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                return value[1:index].strip() if index == len(value) - 1 else value
        return value
    return value


def parse_bibtex(text):
    """Parse top-level BibTeX entries and fields conservatively.

    Nested field text cannot overwrite real fields, and comment/string/preamble
    blocks do not become references. Unknown macros remain raw for Agent review.
    """
    entries = []
    cursor = 0
    while cursor < len(text):
        at = text.find("@", cursor)
        if at < 0:
            break
        match = re.match(r"@([A-Za-z]+)\s*([{(])", text[at:])
        if not match:
            cursor = at + 1
            continue
        entry_type = match.group(1).lower()
        opener = match.group(2)
        body_start = at + match.end()
        end = _bibtex_matching(text, body_start, opener)
        if end is None:
            break
        body = text[body_start:end]
        cursor = end + 1
        if entry_type in {"comment", "string", "preamble"}:
            continue
        segments = _bibtex_split_top_level(body)
        if not segments or not segments[0].strip():
            continue
        key = segments[0].strip()
        fields = {}
        for segment in segments[1:]:
            field = re.match(r"\s*([A-Za-z][\w-]*)\s*=\s*(.*)\s*$", segment, re.DOTALL)
            if field:
                fields[field.group(1).lower()] = _bibtex_value(field.group(2))
        entries.append({"type": entry_type, "key": key, "fields": fields})
    return entries


def jats_references(xml_text):
    root = ET.fromstring(xml_text)
    references = []
    for item in root.iter():
        if item.tag.rsplit("}", 1)[-1] != "ref":
            continue
        entry = {"source_id": item.get("id"), "text": " ".join("".join(item.itertext()).split()),
                 "doi": None, "authors": [], "year": None, "title": None,
                 "source": None, "volume": None, "issue": None,
                 "fpage": None, "lpage": None}
        for child in item.iter():
            name = child.tag.rsplit("}", 1)[-1]
            text = "".join(child.itertext()).strip()
            if name == "pub-id" and child.get("pub-id-type", "").lower() == "doi":
                entry["doi"] = text
            elif name in {"year", "article-title", "source", "volume", "issue", "fpage", "lpage"} and text:
                destination = "title" if name == "article-title" else name
                if entry.get(destination) is None:
                    entry[destination] = text
            elif name == "name":
                surname = next(("".join(node.itertext()).strip() for node in child if node.tag.rsplit("}", 1)[-1] == "surname"), "")
                given = next(("".join(node.itertext()).strip() for node in child if node.tag.rsplit("}", 1)[-1] == "given-names"), "")
                if surname or given:
                    entry["authors"].append({"surname": surname, "given_names": given})
        entry["fields"] = {key: entry[key] for key in
                           ("title", "year", "source", "volume", "issue", "fpage", "lpage", "doi")
                           if entry.get(key) is not None}
        references.append(entry)
    return references


def find_citations(text):
    """Find candidate numeric and author-year markers with exact offsets.

    Office superscript/footnote formatting cannot be recovered from plain text;
    use Word rendering/OOXML inspection when the task requires those forms.
    """
    candidates = []
    for match in NUMERIC.finditer(text):
        numbers = []
        for component in re.split(r"[,，;；]", match.group(1)):
            bounds = [int(item) for item in re.findall(r"\d+", component)]
            if len(bounds) == 2 and re.search(r"[-–—]", component):
                step = 1 if bounds[1] >= bounds[0] else -1
                numbers.extend(range(bounds[0], bounds[1] + step, step))
            else:
                numbers.extend(bounds)
        candidates.append({"kind": "numeric", "text": match.group(0),
                           "numbers": list(dict.fromkeys(numbers)),
                           "start": match.start(), "end": match.end()})
    for match in PAREN_AUTHOR_YEAR.finditer(text):
        if not re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", match.group(1)):
            continue
        candidates.append({"kind": "parenthetical_author_year", "text": match.group(0),
                           "start": match.start(), "end": match.end()})
    for match in AUTHOR_YEAR.finditer(text):
        if match.group(1) in AUTHOR_STOPWORDS:
            continue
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
