#!/usr/bin/env python3
"""Inspect PDF text regions and write translated text into the original pages."""

import argparse
from collections import Counter, defaultdict
from hashlib import file_digest
from html import escape
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import pymupdf as pdf


SELECTOR = re.compile(r"(b\d+(?:\.l\d+(?:\.s\d+)?)?)(?:\[(\d+):(\d+)\])?")
ROTATIONS = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}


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


def inspect(document, digest, pages):
    result = []
    for number in pages or range(1, len(document) + 1):
        if not 1 <= number <= len(document):
            raise ValueError(f"No page {number}")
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


def place_text(page, edit, box, rotation, span):
    align = edit.get("align", "left")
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
    css = (
        f"body {{ margin:0; color:#{span['color']:06x}; font-family:{family}; "
        f"font-size:{span['size']}pt; font-weight:{weight}; font-style:{style}; "
        f"text-align:{align}; line-height:1; }}"
    )
    content = escape(edit["zh"].strip()).replace("\n", "<br>")
    spare, scale = page.insert_htmlbox(box, content, css=css, scale_low=0.8, rotate=rotation)
    if spare < 0:
        raise ValueError(f"Translation does not fit {edit['select']!r}")
    if scale < 0.99:
        print(f"Page {page.number + 1}: {', '.join(edit['select'])} fitted at {scale:.0%} font size")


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


def render(document, digest, translation, output):
    if output.exists():
        raise FileExistsError(output)
    payload = json.loads(translation.read_text(encoding="utf-8"))
    if payload["source_sha256"] != digest:
        raise ValueError("Mismatch between the original PDF and the translation mapping")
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
            entries_by_page[number].append(entry)
    if not payload.get("edits"):
        raise ValueError("The mapping contains no translated text")
    for page in document:
        number = page.number + 1
        try:
            render_page(document, page, entries_by_page[number])
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(f"Page {number}: {error}") from error
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / "translated.pdf"
        document.save(staged, garbage=4, deflate=True)
        os.link(staged, output)
    print(output)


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
    args = parser.parse_args()
    pdf.TOOLS.set_small_glyph_heights(True)
    try:
        digest = checksum(args.source)
        with pdf.open(args.source) as document:
            if not document.is_pdf or document.needs_pass:
                raise ValueError("Expected a readable PDF")
            if args.command == "inspect":
                inspect(document, digest, args.pages)
            else:
                render(document, digest, args.translation, args.output)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
