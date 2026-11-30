from dataclasses import dataclass
import math
import os
from pathlib import Path
import tempfile

import pymupdf as pdf
from PIL import Image, ImageChops


HIGHLIGHTS = {
    "黄": ("#facc15", (1.0, 0.82, 0.09)),
    "緑": ("#4ade80", (0.27, 0.90, 0.42)),
    "青": ("#60a5fa", (0.25, 0.65, 1.0)),
    "赤": ("#fb7185", (1.0, 0.34, 0.40)),
}
HIGHLIGHT_OPACITY = 0.35


@dataclass(frozen=True)
class Mark:
    page: int
    tool: str
    boxes: tuple[tuple[float, float, float, float], ...]


@dataclass(frozen=True)
class TextEdit:
    page: int
    erase: tuple[float, float, float, float]
    origin: tuple[float, float]
    fontsize: float
    color: tuple[float, float, float]
    font: str
    text: str
    tool = "編集"


@dataclass(frozen=True)
class TextEditBatch:
    page: int
    edits: tuple[TextEdit, ...]
    tool = "編集"


def open_document(data, password=None):
    document = pdf.open(stream=data, filetype="pdf")
    if document.is_encrypted and not document.authenticate(password or ""):
        document.close()
        raise PermissionError("PDF を開くには正しいパスワードが必要です。")
    if not document.page_count:
        document.close()
        raise ValueError("ページがありません。")
    return document


def highlight_boxes(page, selection):
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    transform = page.rotation_matrix
    boxes = []
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", ()):
            line_box = pdf.Rect()
            for span in line["spans"]:
                for char in span["chars"]:
                    if char["c"].isspace():
                        continue
                    bounds = pdf.Rect(char["bbox"]) * transform
                    center = (bounds.tl + bounds.br) / 2
                    if center in selection:
                        line_box |= bounds
            if not line_box.is_empty:
                boxes.append(tuple(line_box & page.rect))
    return tuple(boxes) or (tuple(selection),)


def add_highlight(page, mark, transform):
    rectangles = [pdf.Rect(box) * transform for box in mark.boxes]
    annot = page.add_highlight_annot(rectangles)
    annot.set_colors(stroke=HIGHLIGHTS[mark.tool][1])
    annot.update(opacity=HIGHLIGHT_OPACITY, blend_mode="Multiply")


def preview_highlights(base, marks, scale):
    if not marks:
        return base
    image = base.copy()
    for mark in marks:
        tint = tuple(round(255 * (1 - HIGHLIGHT_OPACITY * (1 - c))) for c in HIGHLIGHTS[mark.tool][1])
        for x0, y0, x1, y1 in mark.boxes:
            box = (
                max(0, math.floor(x0 * scale)), max(0, math.floor(y0 * scale)),
                min(image.width, math.ceil(x1 * scale)), min(image.height, math.ceil(y1 * scale)),
            )
            if box[0] < box[2] and box[1] < box[3]:
                region = image.crop(box)
                image.paste(ImageChops.multiply(region, Image.new("RGB", region.size, tint)), box)
    return image


def search_document(document, phrase, marks=()):
    redactions = {}
    for mark in marks:
        if mark.tool == "墨消し":
            redactions.setdefault(mark.page, []).extend(pdf.Rect(box) for box in mark.boxes)
    for page in document:
        transform = page.rotation_matrix
        unrotated = page.rect * page.derotation_matrix
        masks = redactions.get(page.number, ())
        for match in page.search_for(phrase):
            bounds = match * transform
            if not any(bounds.intersects(box) for box in masks):
                line = pdf.Rect(unrotated.x0, match.y0 - 1, unrotated.x1, match.y1 + 1)
                context = " ".join(extract_text(page, masks, clip=line).split())
                position = context.casefold().find(phrase.casefold())
                start = max(0, position - 17)
                snippet = ("…" if start else "") + context[start:start + 45]
                if len(context) > start + 45:
                    snippet += "…"
                yield page.number, bounds, snippet or phrase


def page_text_for_chat(page, marks):
    masks = [pdf.Rect(box) for mark in marks if mark.page == page.number and mark.tool == "墨消し"
             for box in mark.boxes]
    return extract_text(page, masks)


def extract_text(page, masks, *, clip=None):
    if not masks:
        return page.get_text() if clip is None else page.get_textbox(clip)
    transform = page.rotation_matrix
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    lines = []
    for block in page.get_text("rawdict", flags=flags, clip=clip)["blocks"]:
        for line in block.get("lines", ()):
            chars = []
            for span in line["spans"]:
                for char in span["chars"]:
                    bounds = pdf.Rect(char["bbox"]) * transform
                    chars.append(" " if any(bounds.intersects(mask) for mask in masks) else char["c"])
            lines.append("".join(chars))
    return "\n".join(lines)


def select_page_text(page, start, end, marks):
    masks = [pdf.Rect(box) for mark in marks if mark.page == page.number and mark.tool == "墨消し"
             for box in mark.boxes]
    transform = page.rotation_matrix
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    lines = []
    for block in page.get_text("rawdict", flags=flags, sort=True)["blocks"]:
        for line in block.get("lines", ()):
            chars = [(char["c"], pdf.Rect(char["bbox"]) * transform)
                     for span in line["spans"] for char in span["chars"]]
            if chars:
                lines.append((pdf.Rect(line["bbox"]) * transform, chars))
    if not lines:
        return "", ()

    def distance(value, low, high):
        return max(low - value, value - high, 0)

    def nearest(point):
        axis = 0 if page.rotation in (90, 270) else 1
        line_index = min(range(len(lines)), key=lambda i: (
            distance(point[axis], lines[i][0][axis], lines[i][0][axis + 2]),
            distance(point[1 - axis], lines[i][0][1 - axis], lines[i][0][3 - axis]),
        ))
        chars = lines[line_index][1]
        char_index = min(range(len(chars)), key=lambda i: sum(
            (point[axis] - (chars[i][1][axis] + chars[i][1][axis + 2]) / 2) ** 2
            for axis in (0, 1)
        ))
        return line_index, char_index

    (first, start_char), (last, end_char) = sorted((nearest(start), nearest(end)))
    result = []
    boxes = []
    for index in range(first, last + 1):
        chars = lines[index][1]
        begin = start_char if index == first else 0
        limit = end_char + 1 if index == last else len(chars)
        selected = []
        run = pdf.Rect()
        for letter, box in chars[begin:limit]:
            if any(box.intersects(mask) for mask in masks):
                if not run.is_empty:
                    boxes.append(tuple(run))
                    run = pdf.Rect()
                selected.append(" ")
            else:
                selected.append(letter)
                run |= box
        if not run.is_empty:
            boxes.append(tuple(run))
        result.append("".join(selected).rstrip())
    return "\n".join(result).strip(), tuple(boxes)


def group_marks(marks):
    pages = {}
    for mark in marks:
        pages.setdefault(mark.page, []).append(mark)
    return pages


def page_lines(page):
    flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    return [line for block in page.get_text("dict", flags=flags, sort=True)["blocks"]
            for line in block.get("lines", ())]


def text_line_at(page, display_point, marks):
    point = pdf.Point(*display_point) * page.derotation_matrix
    lines = page_lines(page)
    hits = [line for line in lines if point in pdf.Rect(line["bbox"])]
    if not hits:
        return None
    line = min(hits, key=lambda item: abs(point.y - (item["bbox"][1] + item["bbox"][3]) / 2))
    return editable_line(page, line, lines, marks)


def editable_lines(page, marks):
    lines = page_lines(page)
    result = []
    for line in lines:
        try:
            editable = editable_line(page, line, lines, marks)
        except ValueError:
            continue
        if editable:
            result.append(editable)
    return result


def editable_line(page, line, lines, marks):
    bounds = pdf.Rect(line["bbox"])
    if line["dir"] != (1.0, 0.0):
        raise ValueError("この向きの文字は編集できません。")
    display_bounds = bounds * page.rotation_matrix
    if any(display_bounds.intersects(pdf.Rect(box)) for mark in marks
           if mark.page == page.number and mark.tool == "墨消し" for box in mark.boxes):
        raise ValueError("墨消しを指定した範囲と重なる行は編集できません。")
    spans = line["spans"]
    original = "".join(span["text"] for span in spans)
    if not original.strip():
        return None
    origin = spans[0]["origin"]
    size = spans[0]["size"]
    # A thin strip inside the line removes the glyphs without crossing the
    # ascender/descender bounds of the preceding and following lines.
    erase = pdf.Rect(bounds.x0, origin[1] - size * 0.32, bounds.x1, origin[1] - size * 0.12)
    if any(other is not line and erase.intersects(pdf.Rect(other["bbox"])) for other in lines):
        raise ValueError("隣の文字と重なっている行は編集できません。")
    color = pdf.sRGB_to_pdf(spans[0]["color"])
    return original, tuple(erase), tuple(origin), size, color, bounds.width


def make_text_edit(page_number, line, replacement):
    _original, erase, origin, size, color, width = line
    latin = pdf.Font("helv")
    font = "helv" if all(latin.has_glyph(ord(char)) for char in replacement) else "japan"
    replacement_font = latin if font == "helv" else pdf.Font("cjk")
    if any(not replacement_font.has_glyph(ord(char)) for char in replacement):
        raise ValueError("置換テキストに表示できない文字があります。")
    length = replacement_font.text_length(replacement, fontsize=size)
    if length > width:
        size *= width / length
    if size < 3:
        raise ValueError("元の行の幅に収まりません。置換する文字数を減らしてください。")
    return TextEdit(page_number, erase, origin, size, color, font, replacement)


def apply_text_edits(document, marks):
    edits = (edit for mark in marks for edit in (
        mark.edits if isinstance(mark, TextEditBatch) else (mark,) if isinstance(mark, TextEdit) else ()
    ))
    for edit in edits:
        page = document[edit.page]
        if list(page.annots(types=(pdf.PDF_ANNOT_REDACT,))):
            raise ValueError("既存の墨消し注釈が付いたページでは本文を編集できません。")
        page.add_redact_annot(pdf.Rect(edit.erase), fill=False, cross_out=False)
        if not page.apply_redactions(images=0, graphics=0, text=0):
            raise ValueError("元の文字を置換できませんでした。")
        if edit.text:
            page.insert_text(edit.origin, edit.text, fontsize=edit.fontsize, fontname=edit.font,
                             color=edit.color, overlay=True)


def apply_highlights(source, page_marks):
    for number, entries in page_marks.items():
        page = source[number]
        for mark in entries:
            if mark.tool in HIGHLIGHTS:
                add_highlight(page, mark, page.derotation_matrix)


def rasterize(source, output, page_marks, page_numbers=None):
    if page_numbers is None:
        page_numbers = range(source.page_count)
    for source_number in page_numbers:
        source_page = source[source_number]
        page = output.new_page(width=source_page.rect.width, height=source_page.rect.height)
        marks = page_marks.get(source_page.number, ())
        # Bound peak memory for unusually large pages. A4 exports at 240 dpi.
        width, height = source_page.rect.width, source_page.rect.height
        scale = min(240 / 72, 7500 / max(width, height), math.sqrt(18_000_000 / (width * height)))
        pix = source_page.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csRGB)
        redactions = []
        for mark in marks:
            if mark.tool != "墨消し":
                continue
            for x0, y0, x1, y1 in mark.boxes:
                # Round outwards and include an extra pixel for antialiasing.
                bounds = pdf.IRect(
                    math.floor(x0 * scale) - pix.x - 1,
                    math.floor(y0 * scale) - pix.y - 1,
                    math.ceil(x1 * scale) - pix.x + 1,
                    math.ceil(y1 * scale) - pix.y + 1,
                )
                bounds &= pdf.IRect(0, 0, pix.width, pix.height)
                if not bounds.is_empty:
                    pix.set_rect(bounds, (0, 0, 0))
                    redactions.append(pdf.Rect(
                        bounds.x0 * width / pix.width, bounds.y0 * height / pix.height,
                        bounds.x1 * width / pix.width, bounds.y1 * height / pix.height,
                    ))
        page.insert_image(page.rect, pixmap=pix, keep_proportion=False)
        for mark in marks:
            if mark.tool not in HIGHLIGHTS:
                continue
            # An annotation over a black box can paint its own appearance.
            # Keep only highlight boxes that do not overlap a redaction.
            boxes = tuple(box for box in mark.boxes if not any(
                pdf.Rect(box).intersects(area) for area in redactions
            ))
            if boxes:
                add_highlight(page, Mark(mark.page, mark.tool, boxes), pdf.Identity)


def file_signature(stats):
    return stats.st_dev, stats.st_ino, stats.st_size, stats.st_mtime_ns


def export_pdf(data, password, marks, destination, expected=None):
    page_marks = group_marks(marks)
    redact = any(mark.tool == "墨消し" for mark in marks)
    destination = Path(destination)
    descriptor, filename = tempfile.mkstemp(
        prefix=".pdf-editor-", suffix=".pdf", dir=destination.parent,
    )
    os.close(descriptor)
    temporary = Path(filename)
    try:
        if not marks:
            temporary.write_bytes(data)
        else:
            with open_document(data, password) as source:
                apply_text_edits(source, marks)
                if redact:
                    with pdf.open() as output:
                        rasterize(source, output, page_marks)
                        output.save(str(temporary), garbage=4, deflate=True)
                else:
                    apply_highlights(source, page_marks)
                    source.save(
                        str(temporary), garbage=4, deflate=True, encryption=pdf.PDF_ENCRYPT_KEEP,
                    )
        if expected is not None and (
            not destination.exists() or file_signature(destination.stat()) != expected
        ):
            raise OSError("ファイルが別のアプリで変更されました。「別名で保存」を使ってください。")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
