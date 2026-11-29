#!/usr/bin/env python3
"""Inspect PDF text regions and write translated text into the original pages."""

import argparse
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import file_digest
from html import escape
import json
from math import isfinite
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unicodedata

import pymupdf as pdf


SELECTOR = re.compile(r"(b\d+(?:\.l\d+(?:\.s\d+)?)?)(?:\[(\d+):(\d+)\])?")
ROTATIONS = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}
FONT_FAMILIES = {"serif", "sans-serif", "monospace"}
TYPOGRAPHY_NUMBERS = ("font_size", "line_height", "min_scale")
PROSE_ROLES = {"body", "caption"}
INLINE_MARKER = re.compile(r"\{\{([a-zA-Z][a-zA-Z0-9_-]*)\}\}")
COPY_IGNORABLE = re.compile(r"[\s\u00ad\u200b\ufeff]+")
COPY_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"})


def checksum(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def page_spans(page):
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line_number, line in enumerate(block["lines"]):
            for span_number, span in enumerate(line["spans"]):
                name = f"b{block['number']}.l{line_number}.s{span_number}"
                yield name, dict(span, direction=line["dir"])


def page_numbers(document, pages):
    numbers = pages or list(range(1, len(document) + 1))
    for number in numbers:
        if not 1 <= number <= len(document):
            raise ValueError(f"No page {number}")
    if len(set(numbers)) != len(numbers):
        raise ValueError("Each page number can be selected once")
    return numbers


def inspect(document, digest, pages):
    result = []
    for number in page_numbers(document, pages):
        page = document[number - 1]
        spans = []
        for name, span in page_spans(page):
            spans.append({
                "id": name,
                "text": "".join(char["c"] for char in span["chars"]),
                "box": span["bbox"],
                "direction": span["direction"],
                "font": span["font"],
                "size": round(span["size"], 2),
            })
        result.append({
            "page": number, "size": [page.cropbox.width, page.cropbox.height],
            "rotation": page.rotation, "spans": spans,
        })
    print(json.dumps({"source_sha256": digest, "pages": result}, ensure_ascii=False, indent=2))


def selection(selectors, spans):
    if not isinstance(selectors, list) or not selectors:
        raise ValueError("Each entry needs a nonempty select list")
    for selector in selectors:
        match = SELECTOR.fullmatch(selector)
        if not match:
            raise ValueError(f"Invalid selector {selector!r}")
        name, start, stop = match.groups()
        if start is not None:
            if name not in spans or not 0 <= int(start) < int(stop) <= len(spans[name]["chars"]):
                raise ValueError(f"Invalid span interval {selector!r}")
            yield name, int(start), int(stop)
            continue
        matches = [key for key in spans if key == name or key.startswith(name + ".")]
        if not matches:
            raise ValueError(f"No PDF text matches {selector!r}")
        for key in matches:
            yield key, 0, len(spans[key]["chars"])


def glyph_key(char):
    return char["c"], tuple(round(value, 2) for value in char["origin"])


def visible_chars(spans):
    return {
        (name, index): char
        for name, span in spans.items()
        for index, char in enumerate(span["chars"])
        if not char["c"].isspace()
    }


def inline_parts(edit, spans, selected):
    """Return source-derived inline literals and translated text in reading order."""
    translated = edit["zh"].strip()
    if "inline" not in edit:
        return [(translated, False)]
    tokens = edit["inline"]
    if not isinstance(tokens, dict) or not tokens:
        raise ValueError("inline must map placeholder names to source selectors")
    matches = list(INLINE_MARKER.finditer(translated))
    if Counter(match[1] for match in matches) != Counter(dict.fromkeys(tokens, 1)):
        raise ValueError("Use every declared inline placeholder exactly once")

    owned = {(name, i) for name, start, stop in selected for i in range(start, stop)}
    used = set()
    parts = []
    start = 0
    for match in matches:
        parts.append((translated[start:match.start()], False))
        ranges = list(selection(tokens[match[1]], spans))
        items = [(name, i) for name, lo, hi in ranges for i in range(lo, hi)]
        keys = set(items)
        if not keys or not keys <= owned or len(keys) != len(items) or used.intersection(keys):
            raise ValueError(f"Inline placeholder {match[1]!r} must select distinct characters within its edit")
        used.update(keys)
        lines = {name.rsplit(".s", 1)[0] for name, _ in items}
        text = "".join(spans[name]["chars"][i]["c"] for name, i in items)
        # Baseline shifts encode TeX scripts that a plain text placeholder would lose.
        cross_axis = 1 if abs(spans[items[0][0]]["direction"][0]) > .99 else 0
        baselines = [
            spans[name]["chars"][i]["origin"][cross_axis]
            for name, i in items if not spans[name]["chars"][i]["c"].isspace()
        ]
        if len(lines) != 1 or not baselines or max(baselines) - min(baselines) > .25:
            raise ValueError(f"Inline placeholder {match[1]!r} needs one baseline. Use source layout for complex math.")
        parts.append((text.strip(), True))
        start = match.end()
    parts.append((translated[start:], False))
    return parts


def edit_box(edit, bounds, original, other_chars):
    box = pdf.Rect(edit["box"]) if "box" in edit else original
    if box.is_empty or box.is_infinite or box not in bounds:
        raise ValueError(f"Invalid or out-of-page text box for {edit['select']!r}")
    for char in other_chars:
        center = (pdf.Rect(char["bbox"]).tl + pdf.Rect(char["bbox"]).br) / 2
        if box.x0 < center.x < box.x1 and box.y0 < center.y < box.y1:
            raise ValueError(f"Text box for {edit['select']!r} covers other text near {center}")
    return box


def edit_layout(edit, spans, selected, chars, bounds):
    original = pdf.Rect()
    redactions = []
    rotations = set()
    for name, start, stop in selected:
        rect = pdf.Rect()
        for char in spans[name]["chars"][start:stop]:
            if not char["c"].isspace():
                rect |= pdf.Rect(char["bbox"])
        if rect.is_empty:
            continue
        direction = tuple(round(value, 3) for value in spans[name]["direction"])
        if direction not in ROTATIONS:
            raise ValueError(f"Unsupported text direction in {name}: {direction}")
        rotation = ROTATIONS[direction]
        rotations.add(rotation)
        original |= rect
        # Follow the middle of the original text run so adjoining rows survive.
        if rotation % 180:
            middle = (rect.x0 + rect.x1) / 2
            inset = min(0.15, rect.height / 4)
            redactions.append(pdf.Rect(middle - 0.15, rect.y0 + inset, middle + 0.15, rect.y1 - inset))
        else:
            middle = (rect.y0 + rect.y1) / 2
            inset = min(0.15, rect.width / 4)
            redactions.append(pdf.Rect(rect.x0 + inset, middle - 0.15, rect.x1 - inset, middle + 0.15))
    if len(rotations) != 1:
        raise ValueError(f"Select text in a single direction for {edit['select']!r}")
    own_chars = {(name, index) for name, start, stop in selected for index in range(start, stop)}
    box = edit_box(edit, bounds, original, (char for key, char in chars.items() if key not in own_chars))
    largest_span = max(selected, key=lambda item: item[2] - item[1])[0]
    return redactions, box, rotations.pop(), spans[largest_span]


def apply_redactions(document, page, redactions):
    # MuPDF removes links that intersect a redaction. Restore the original
    # annotations array so the exact same link objects and destinations survive.
    annotation_xrefs = page.annot_xrefs()
    if any(kind == pdf.PDF_ANNOT_REDACT for _, kind, _ in annotation_xrefs):
        raise ValueError("The source page already contains redaction annotations")
    kind, reference = document.xref_get_key(page.xref, "Annots")
    if kind == "xref":
        array_xref = int(reference.split()[0])
        array_object = document.xref_object(array_xref)
    for rect in redactions:
        page.add_redact_annot(rect, fill=False, cross_out=False)
    page.apply_redactions(images=0, graphics=0)
    if kind == "xref":
        document.update_object(array_xref, array_object)
    document.xref_set_key(page.xref, "Annots", reference)
    page = document.reload_page(page)
    if page.annot_xrefs() != annotation_xrefs:
        raise ValueError("Could not preserve the original annotations or links")
    return page


def parse_typography(options, directory):
    if not isinstance(options, dict):
        raise ValueError("typography must be an object")
    unknown = options.keys() - {*TYPOGRAPHY_NUMBERS, "font_family", "font_file"}
    if unknown:
        raise ValueError(f"Unknown typography options: {', '.join(sorted(unknown))}")
    for key in TYPOGRAPHY_NUMBERS:
        if key not in options:
            continue
        value = options[key]
        if type(value) not in (int, float) or not isfinite(value) or value <= 0:
            raise ValueError(f"typography.{key} must be a positive finite number")
    if options.get("min_scale", 1) > 1:
        raise ValueError("typography.min_scale must be at most 1")
    if "font_family" in options:
        family = options["font_family"]
        if not isinstance(family, str) or family not in FONT_FAMILIES:
            raise ValueError("typography.font_family must be serif, sans-serif, or monospace")
    font_file = options.get("font_file")
    if font_file is None:
        return options
    if not isinstance(font_file, str) or not font_file.strip():
        raise ValueError("typography.font_file must be a file path or null")
    path = (directory / font_file).resolve()
    if path.suffix.lower() not in {".otf", ".ttf"} or not path.is_file():
        raise ValueError(f"typography.font_file must point to a local OTF or TTF file: {path}")
    return dict(options, font_file=path)


@lru_cache(maxsize=8)
def font_archive(path):
    resource = "translation-font" + path.suffix.lower()
    data = path.read_bytes()
    try:
        pdf.Font(fontbuffer=data)
    except RuntimeError as error:
        raise ValueError(f"Could not load typography.font_file: {path}") from error
    return resource, pdf.Archive((data, resource))


def place_text(page, edit, box, rotation, span):
    prose = edit.get("role") in PROSE_ROLES
    align = edit.get("align", "justify" if prose else "left")
    if align not in {"left", "center", "right", "justify"}:
        raise ValueError(f"Unsupported text alignment {align!r}")
    flags = span["flags"]
    family = "sans-serif"
    if flags & pdf.TEXT_FONT_MONOSPACED:
        family = "monospace"
    elif flags & pdf.TEXT_FONT_SERIFED:
        family = "serif"
    weight = "bold" if flags & pdf.TEXT_FONT_BOLD else "normal"
    style = "italic" if flags & pdf.TEXT_FONT_ITALIC else "normal"
    options = edit["typography"]
    family = options.get("font_family", family)
    font_size = options.get("font_size", span["size"])
    line_height = options.get("line_height", 1.3 if prose else 1)
    archive = None
    css = ""
    if options.get("font_file"):
        resource, archive = font_archive(options["font_file"])
        css = (
            f"@font-face {{ font-family: TranslationFont; src: url({resource}); "
            f"font-weight:{weight}; font-style:{style}; }}"
        )
        family = f"TranslationFont, {family}"
    css += (
        f"body {{ margin:0; color:#{span['color']:06x}; font-family:{family}; "
        f"font-size:{font_size}pt; font-weight:{weight}; font-style:{style}; "
        f"text-align:{align}; line-height:{line_height}; }}"
    )
    content = "".join(
        escape(text).replace(" ", "&nbsp;") if literal else escape(text).replace("\n", "<br>")
        for text, literal in edit["parts"]
    ).strip()
    spare, scale = page.insert_htmlbox(
        box, content, css=css, archive=archive,
        scale_low=options.get("min_scale", .95 if prose else .8), rotate=rotation,
    )
    if spare < 0:
        raise ValueError(f"Translation does not fit {edit['select']!r}")
    if scale < 0.99:
        print(f"Page {page.number + 1}: {', '.join(edit['select'])} fitted at {font_size * scale:.2f} pt ({scale:.0%})")


def render_page(document, page, entries):
    spans = dict(page_spans(page))
    chars = visible_chars(spans)
    covered = set()
    removed = set()
    layouts = []
    bounds = pdf.Rect(0, 0, page.cropbox.width, page.cropbox.height)
    for entry in entries:
        selected = list(selection(entry["select"], spans))
        for name, start, stop in selected:
            for index in range(start, stop):
                key = (name, index)
                if key not in chars:
                    continue
                if key in covered:
                    raise ValueError(f"Overlapping selections at {name}[{index}]")
                covered.add(key)
                if "zh" in entry:
                    removed.add(key)
        if "zh" in entry:
            entry = dict(entry, parts=inline_parts(entry, spans, selected))
            layouts.append((entry, *edit_layout(entry, spans, selected, chars, bounds)))
    missing = {key for key in chars if key not in covered}
    if missing:
        names = sorted({name for name, _ in missing})
        raise ValueError(f"Unreviewed source characters in {', '.join(names[:12])} ({len(names)} spans)")
    if layouts:
        redactions = [rect for _, rects, _, _, _ in layouts for rect in rects]
        page = apply_redactions(document, page, redactions)
        expected = Counter(glyph_key(char) for key, char in chars.items() if key not in removed)
        actual = Counter(map(glyph_key, visible_chars(dict(page_spans(page))).values()))
        if expected != actual:
            raise ValueError("Text removal did not exactly preserve all unselected glyphs. Inspect and split the selected regions.")
        # The placement matrix uses crop-relative coordinates on unrotated pages.
        page_rotation = page.rotation
        if page_rotation:
            page.set_rotation(0)
        for edit, _, box, rotation, span in layouts:
            place_text(page, edit, box, rotation, span)
        if page_rotation:
            page.set_rotation(page_rotation)
        # The HTML box fitter can accept text that the inserted form clips.
        issues = audit_copy_phrases(copy_text(page.get_text("text")), entries, spans)
        if issues:
            raise ValueError("; ".join(issues))


def copy_text(text):
    # Readers can expand Latin ligatures. Keep math symbols such as ² distinct from 2.
    return COPY_IGNORABLE.sub("", unicodedata.normalize("NFC", text.translate(COPY_LIGATURES)))


def text_list(value, minimum):
    return isinstance(value, list) and len(value) >= minimum and all(
        isinstance(text, str) and copy_text(text) for text in value
    )


def load_mapping(document, digest, translation):
    payload = json.loads(translation.read_text(encoding="utf-8"))
    if payload["source_sha256"] != digest:
        raise ValueError("Mismatch between the original PDF and the translation mapping")
    typography = parse_typography(payload.get("typography", {}), translation.parent)
    entries_by_page = defaultdict(list)
    for entry_type, field in (("edits", "zh"), ("keep", "reason")):
        for entry in payload.get(entry_type, []):
            number = entry["page"]
            if type(number) is not int or not 1 <= number <= len(document):
                raise ValueError(f"Invalid page number {number!r}")
            if not isinstance(entry.get(field), str) or not entry[field].strip():
                raise ValueError(f"Page {number}: each {entry_type} entry needs nonempty {field}")
            if entry_type == "keep" and "zh" in entry:
                raise ValueError(f"Page {number}: move entries with translated text to edits")
            if entry_type == "edits":
                overrides = parse_typography(entry.get("typography", {}), translation.parent)
                entry = dict(entry, typography=typography | overrides)
            entries_by_page[number].append(entry)
    if not payload.get("edits"):
        raise ValueError("The mapping contains no translated text")
    reading_order = {}
    for item in payload.get("reading_order", []):
        number = item["page"]
        anchors = item["anchors"]
        absent = item.get("absent", [])
        if type(number) is not int or not 1 <= number <= len(document) or number in reading_order:
            raise ValueError(f"Invalid or duplicate reading_order page {number!r}")
        if not text_list(anchors, 2):
            raise ValueError(f"Page {number}: reading_order requires two or more nonempty anchors")
        if not text_list(absent, 0):
            raise ValueError(f"Page {number}: reading_order.absent must list nonempty text")
        reading_order[number] = anchors, absent
    return entries_by_page, reading_order


def render(document, digest, translation, output, pages=None):
    if output.exists():
        raise FileExistsError(output)
    entries_by_page, _ = load_mapping(document, digest, translation)
    numbers = page_numbers(document, pages)
    if not any("zh" in entry for number in numbers for entry in entries_by_page[number]):
        raise ValueError("The selected pages contain no translated text")
    for number in numbers:
        try:
            render_page(document, document[number - 1], entries_by_page[number])
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(f"Page {number}: {error}") from error
    if pages:
        document.select([number - 1 for number in numbers])
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / "translated.pdf"
        document.save(staged, garbage=4, deflate=True)
        os.link(staged, output)
    print(output)


def copied_pages(candidate, reader):
    if reader == "mupdf":
        for page in candidate:
            yield page.get_text("text")
        return
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as error:
        raise ValueError("Install pypdf to use --reader pypdf") from error
    try:
        pages = PdfReader(candidate.name).pages
        if len(pages) != len(candidate):
            raise ValueError("PDF readers disagree on the candidate page count")
        for page in pages:
            yield page.extract_text()
    except PdfReadError as error:
        raise ValueError(f"pypdf could not extract the candidate text: {error}") from error


def audit_copy_phrases(copied, entries, spans):
    translations = Counter()
    retained = Counter()
    for entry in entries:
        selected = list(selection(entry["select"], spans))
        if "zh" in entry:
            phrase = copy_text("".join(text for text, _ in inline_parts(entry, spans, selected)))
            if phrase:
                translations[phrase] += 1
        else:
            phrase = copy_text("".join(
                char["c"] for name, start, stop in selected
                for char in spans[name]["chars"][start:stop]
            ))
            if phrase:
                retained[phrase] += 1

    issues = []
    remaining = copied
    # Consume longer passages first so a word inside a paragraph cannot also satisfy a separate edit.
    phrases = sorted(translations.keys() | retained.keys(), key=lambda phrase: (-len(phrase), phrase))
    for phrase in phrases:
        if remaining.count(phrase) < translations[phrase]:
            issues.append(f"missing or interrupted translation {phrase[:50]!r}")
        remaining = remaining.replace(phrase, "\0", translations[phrase] + retained[phrase])
    for phrase in translations:
        if phrase in remaining:
            issues.append(f"repeated translation {phrase[:50]!r}")
    return issues


def audit(source, digest, translation, candidate, preview_pages, print_text, reader="mupdf"):
    entries_by_page, reading_order = load_mapping(source, digest, translation)
    numbers = page_numbers(source, preview_pages)
    if not candidate.is_pdf or candidate.needs_pass or len(candidate) != len(numbers):
        raise ValueError("Candidate PDF has a different page count or cannot be read")

    issues = []
    for number, output_page, extracted in zip(numbers, candidate, copied_pages(candidate, reader)):
        original = source[number - 1]
        if original.rect != output_page.rect or original.rotation != output_page.rotation:
            issues.append(f"Page {number}: page dimensions or rotation differ")
        if print_text:
            print(f"--- Source page {number} ---\n{extracted}")
        copied = copy_text(extracted)
        spans = dict(page_spans(original))
        issues.extend(f"Page {number}: {issue}" for issue in audit_copy_phrases(copied, entries_by_page[number], spans))
        anchors, absent = reading_order.get(number, ([], []))
        offset = 0
        for anchor in anchors:
            phrase = copy_text(anchor)
            start = copied.find(phrase, offset)
            if start == -1:
                issues.append(f"Page {number}: missing or out-of-order copy anchor {anchor!r}")
                break
            offset = start + len(phrase)
        for phrase in absent:
            if copy_text(phrase) in copied:
                issues.append(f"Page {number}: unexpected copied source text {phrase!r}")
    if issues:
        raise ValueError("\n".join(issues))
    sequence_count = sum(number in reading_order for number in numbers)
    print(f"Audited {len(numbers)} pages and {sequence_count} explicit reading sequences.", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    inspect_parser = commands.add_parser("inspect", help="extract text and coordinates as JSON")
    inspect_parser.add_argument("source", type=Path)
    inspect_parser.add_argument("--pages", nargs="+", type=int)
    render_parser = commands.add_parser("render", help="replace mapped text and save a new PDF")
    render_parser.add_argument("source", type=Path)
    render_parser.add_argument("translation", type=Path)
    render_parser.add_argument("output", type=Path)
    preview_parser = commands.add_parser("preview", help="render only selected original pages")
    preview_parser.add_argument("source", type=Path)
    preview_parser.add_argument("translation", type=Path)
    preview_parser.add_argument("output", type=Path)
    preview_parser.add_argument("--pages", nargs="+", type=int, required=True)
    audit_parser = commands.add_parser("audit", help="check missing or repeated translations and declared reading order")
    audit_parser.add_argument("source", type=Path)
    audit_parser.add_argument("translation", type=Path)
    audit_parser.add_argument("candidate", type=Path)
    audit_parser.add_argument("--preview-pages", nargs="+", type=int)
    audit_parser.add_argument("--reader", choices=("mupdf", "pypdf"), default="mupdf")
    audit_parser.add_argument("--text", action="store_true", help="print copy-order text for review")
    args = parser.parse_args()
    pdf.TOOLS.set_small_glyph_heights(True)
    try:
        digest = checksum(args.source)
        with pdf.open(args.source) as document:
            if not document.is_pdf or document.needs_pass:
                raise ValueError("Expected a readable PDF")
            if args.command == "inspect":
                inspect(document, digest, args.pages)
            elif args.command == "audit":
                with pdf.open(args.candidate) as candidate:
                    audit(document, digest, args.translation, candidate, args.preview_pages, args.text, args.reader)
            else:
                render(document, digest, args.translation, args.output, getattr(args, "pages", None))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
