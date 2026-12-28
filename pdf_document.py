from dataclasses import dataclass, replace
from itertools import chain, islice
import math
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

import pymupdf as pdf
from PIL import Image, ImageChops


HIGHLIGHTS = {
    "黄": ("#facc15", (1.0, 0.82, 0.09)),
    "緑": ("#4ade80", (0.27, 0.90, 0.42)),
    "青": ("#60a5fa", (0.25, 0.65, 1.0)),
    "赤": ("#fb7185", (1.0, 0.34, 0.40)),
}
HIGHLIGHT_OPACITY = 0.35
HIRAGANA = "\u3041-\u309f"
KATAKANA = "\u30a1-\u30fa\u30fc-\u30ff\uff66-\uff9f"
IDEOGRAPHS = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af"
ALPHANUMERIC = rf"(?:(?![{HIRAGANA}{KATAKANA}{IDEOGRAPHS}])[^\W_]|[\u0300-\u036f])+"
WORD_PATTERN = re.compile(
    rf"[{HIRAGANA}]+|[{KATAKANA}]+|[{IDEOGRAPHS}]+|{ALPHANUMERIC}(?:['’_\-‐‑]{ALPHANUMERIC})*"
)


@dataclass(frozen=True)
class Mark:
    page: int
    tool: str
    boxes: tuple[tuple[float, float, float, float], ...]
    comment: str = ""


@dataclass(frozen=True)
class HighlightComment:
    page: int
    text: str
    xref: int | None = None
    mark_index: int | None = None
    tool = "highlight_comment"


@dataclass(frozen=True)
class HighlightDeletion:
    page: int
    xref: int | None = None
    mark_index: int | None = None
    tool = "highlight_deletion"


@dataclass(frozen=True)
class HighlightColor:
    page: int
    color: str
    xref: int | None = None
    mark_index: int | None = None
    tool = "highlight_color"


@dataclass(frozen=True)
class HighlightNote:
    page: int
    boxes: tuple[tuple[float, float, float, float], ...]
    text: str
    xref: int | None = None
    mark_index: int | None = None
    color: str | None = None

    @property
    def key(self):
        return self.page, self.xref, self.mark_index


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
class LinkEdit:
    page: int
    boxes: tuple[tuple[float, float, float, float], ...]
    url: str


@dataclass(frozen=True)
class TextEditBatch:
    page: int
    edits: tuple[TextEdit | LinkEdit, ...]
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


def add_highlight(page, mark, transform):
    rectangles = [pdf.Rect(box) * transform for box in mark.boxes]
    annot = page.add_highlight_annot(rectangles)
    if mark.comment:
        annot.set_info(content=mark.comment)
    annot.set_colors(stroke=HIGHLIGHTS[mark.tool][1])
    annot.update(opacity=HIGHLIGHT_OPACITY, blend_mode="Multiply")


def highlight_notes(document, marks, page_number=None):
    deleted = deleted_highlights(marks)
    updates = {(mark.page, mark.xref, mark.mark_index): mark.text
               for mark in marks if isinstance(mark, HighlightComment)}
    pending_colors = {mark.mark_index: mark.color for mark in marks
                      if isinstance(mark, HighlightColor) and mark.mark_index is not None}
    pages = document if page_number is None else (document[page_number],)
    for page in pages:
        for annot in page.annots(types=(pdf.PDF_ANNOT_HIGHLIGHT,)):
            if (page.number, annot.xref, None) in deleted:
                continue
            vertices = annot.vertices or ()
            rects = [pdf.Quad(vertices[i:i + 4]).rect for i in range(0, len(vertices) - 3, 4)]
            boxes = tuple(tuple(rect * page.rotation_matrix) for rect in (rects or [annot.rect]))
            text = updates.get((page.number, annot.xref, None), annot.info.get("content") or "")
            stroke = annot.colors["stroke"] or ()
            color = next((name for name, (_, rgb) in HIGHLIGHTS.items()
                          if len(stroke) == len(rgb) and all(abs(a - b) < 1e-5 for a, b in zip(stroke, rgb))), None)
            yield HighlightNote(page.number, boxes, text, xref=annot.xref, color=color)
    for index, mark in enumerate(marks):
        if (mark.tool in HIGHLIGHTS and (page_number is None or mark.page == page_number)
                and (mark.page, None, index) not in deleted):
            text = updates.get((mark.page, None, index), mark.comment)
            yield HighlightNote(mark.page, mark.boxes, text, mark_index=index,
                                color=pending_colors.get(index, mark.tool))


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


def group_comment_notes(document, marks):
    """Group duplicate comments for the same target without modifying annotations."""
    notes = sorted((note for note in highlight_notes(document, marks) if note.text.strip()),
                   key=lambda note: (note.page, note.boxes[0][1], note.boxes[0][0]))
    counts = {}
    for note in notes:
        text = " ".join(note.text.split())
        counts[text] = counts.get(text, 0) + 1
    groups = {}
    for note in notes:
        text = " ".join(note.text.split())
        key = note.key
        if counts[text] > 1:
            # Dictionary comments already identify their target, even when the
            # highlighting spans several glyphs or the PDF text is malformed.
            if re.match(r'^"[^"]+" is not in the English dictionary\.', text):
                key = ("dictionary", text)
            else:
                target = text_in_highlight(document[note.page], note.boxes, marks)
                if target:
                    key = ("comment", text, target)
        groups.setdefault(key, []).append(note)
    return tuple(tuple(group) for group in groups.values())


def search_page(page, phrase, marks=()):
    if not phrase:
        return
    transform = page.rotation_matrix
    unrotated = page.rect * page.derotation_matrix
    masks = highlight_redaction_masks(page, marks)
    matches = page.search_for(phrase)
    if not matches:
        return
    # Reuse the page's text representation for all snippets rather than
    # interpreting the entire PDF page once for every match.
    textpage = page.get_textpage() if not masks else None
    contexts = {}
    folded = phrase.casefold()
    for match in matches:
        bounds = match * transform
        if any(bounds.intersects(box) for box in masks):
            continue
        line = pdf.Rect(unrotated.x0, match.y0 - 1, unrotated.x1, match.y1 + 1)
        key = tuple(line)
        if key not in contexts:
            text = (page.get_textbox(line, textpage=textpage) if textpage is not None
                    else extract_text(page, masks, clip=line))
            contexts[key] = " ".join(text.split())
        context = contexts[key]
        position = context.casefold().find(folded)
        start = max(0, position - 17)
        snippet = ("…" if start else "") + context[start:start + 45]
        if len(context) > start + 45:
            snippet += "…"
        yield page.number, bounds, snippet or phrase


def search_document(document, phrase, marks=()):
    for page in document:
        yield from search_page(page, phrase, marks)


def search_page_order(page_count, current_page):
    """Visit the current page, then subsequent pages, wrapping once."""
    return chain(range(current_page, page_count), range(current_page))


# ProcessPoolExecutor initializer and task. MuPDF documents must never be
# shared with a thread or another process; each worker opens its own snapshot.
_search_document = None
_search_marks = ()


def initialize_search_worker(data, password, marks):
    global _search_document, _search_marks
    _search_document = open_document(data, password)
    _search_marks = marks
    apply_document_edits(_search_document, marks)


def search_worker_pages(numbers, phrase):
    return [hit for number in numbers
            for hit in search_page(_search_document[number], phrase, _search_marks)]


def page_text_for_chat(page, marks):
    return extract_text(page, highlight_redaction_masks(page, marks))


def document_info_for_chat(document, filename, current_page, marks, *, max_chars=48_000, max_pages=120):
    page_count = document.page_count
    order = chain((current_page,), range(current_page), range(current_page + 1, page_count))
    pages = []
    remaining = max_chars
    truncated = page_count > max_pages
    for index in islice(order, max_pages):
        text = page_text_for_chat(document[index], marks).strip()
        if not text:
            continue
        if remaining == 0:
            truncated = True
            break
        truncated |= len(text) > remaining
        pages.append({"page": index + 1, "text": text[:remaining]})
        remaining -= min(remaining, len(text))
    pages.sort(key=lambda entry: entry["page"])
    return {"filename": filename, "page_count": page_count, "current_page": current_page + 1,
            "pages": pages, "truncated": truncated}


def text_in_highlight(page, boxes, marks):
    regions = [pdf.Rect(box) for box in boxes]
    transform = page.rotation_matrix
    masks = highlight_redaction_masks(page, marks)
    lines = []
    for line in page_lines(page, raw=True):
        if not any(region.intersects(pdf.Rect(line["bbox"]) * transform) for region in regions):
            continue
        characters = []
        for span in line["spans"]:
            for glyph in span["chars"]:
                bounds = pdf.Rect(glyph["bbox"]) * transform
                center = (bounds.tl + bounds.br) / 2
                covered = any(center in region for region in regions)
                masked = any(bounds.intersects(mask) for mask in masks)
                characters.append(glyph["c"] if covered and not masked else " ")
        text = " ".join("".join(characters).split())
        if text:
            lines.append(text)
    return " ".join(lines)


def highlight_redaction_masks(page, marks):
    masks = [pdf.Rect(box) for mark in marks if mark.page == page.number and mark.tool == "墨消し"
             for box in mark.boxes]
    masks.extend(annot.rect * page.rotation_matrix for annot in page.annots(types=(pdf.PDF_ANNOT_REDACT,)))
    return masks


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


def selection_lines(page):
    transform = page.rotation_matrix
    lines = []
    for line in page_lines(page, raw=True):
        chars = [(char["c"], pdf.Rect(char["bbox"]) * transform)
                 for span in line["spans"] for char in span["chars"]]
        if chars:
            lines.append((pdf.Rect(line["bbox"]) * transform, chars, line))
    return lines


def drag_text_range(page, start, end, *, lines=None):
    if lines is None:
        lines = selection_lines(page)
    if not lines:
        return None

    def distance(value, low, high):
        return max(low - value, value - high, 0)

    def nearest(point):
        axis = 0 if page.rotation in (90, 270) else 1
        line_index = min(range(len(lines)), key=lambda i: (
            distance(point[axis], lines[i][0][axis], lines[i][0][axis + 2]),
            distance(point[1 - axis], lines[i][0][1 - axis], lines[i][0][3 - axis]),
        ))
        chars = lines[line_index][1]
        char_index = min(range(len(chars)), key=lambda i: (
            sum(distance(point[axis], chars[i][1][axis], chars[i][1][axis + 2]) ** 2 for axis in (0, 1)),
            sum((point[axis] - (chars[i][1][axis] + chars[i][1][axis + 2]) / 2) ** 2 for axis in (0, 1)),
        ))
        return line_index, char_index

    first, last = sorted((nearest(start), nearest(end)))
    return lines, first, last


def text_near_point(page, point, marks, tolerance):
    x, y = point
    area = pdf.Rect(x - tolerance, y - tolerance, x + tolerance, y + tolerance)
    masks = highlight_redaction_masks(page, marks)
    return any(
        not letter.isspace() and box.intersects(area) and not any(box.intersects(mask) for mask in masks)
        for bounds, glyphs, _ in selection_lines(page) if bounds.intersects(area)
        for letter, box in glyphs
    )


def word_highlight_at(page, point, marks):
    dragged = drag_text_range(page, point, point)
    if dragged is None:
        return ()
    lines, (line_index, index), _ = dragged
    glyphs = lines[line_index][1]
    if pdf.Point(point) not in glyphs[index][1]:
        return ()
    text = "".join(letter for letter, _ in glyphs)
    offset = sum(len(letter) for letter, _ in glyphs[:index])
    word = next((match for match in WORD_PATTERN.finditer(text) if match.start() <= offset < match.end()), None)
    if word is None:
        return ()
    masks = highlight_redaction_masks(page, marks)
    bounds = pdf.Rect()
    offset = 0
    for letter, glyph_bounds in glyphs:
        end = offset + len(letter)
        if end > word.start() and offset < word.end():
            if any(glyph_bounds.intersects(mask) for mask in masks):
                return ()
            bounds |= glyph_bounds
        offset = end
    return (tuple(bounds),) if not bounds.is_empty else ()


def select_page_text(page, start, end, marks, *, text_start_only=False, lines=None):
    dragged = drag_text_range(page, start, end, lines=lines)
    if dragged is None:
        return "", ()
    lines, (first, start_char), (last, end_char) = dragged
    if text_start_only:
        point = pdf.Point(start)
        if not any(point in box for bounds, glyphs, _ in lines if point in bounds for _, box in glyphs):
            return "", ()
    masks = [pdf.Rect(box) for mark in marks if mark.page == page.number and mark.tool == "墨消し"
             for box in mark.boxes]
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
    deleted = deleted_highlights(marks)
    pending_comments = {mark.mark_index: mark.text for mark in marks
                        if isinstance(mark, HighlightComment) and mark.mark_index is not None}
    pending_colors = {mark.mark_index: mark.color for mark in marks
                      if isinstance(mark, HighlightColor) and mark.mark_index is not None}
    pages = {}
    for index, mark in enumerate(marks):
        if isinstance(mark, (HighlightColor, HighlightDeletion)) or (mark.page, None, index) in deleted:
            continue
        if isinstance(mark, HighlightComment):
            if mark.mark_index is not None or (mark.page, mark.xref, None) in deleted:
                continue
        if index in pending_comments:
            mark = replace(mark, comment=pending_comments[index])
        if index in pending_colors:
            mark = replace(mark, tool=pending_colors[index])
        pages.setdefault(mark.page, []).append(mark)
    return pages


def deleted_highlights(marks):
    return {(mark.page, mark.xref, mark.mark_index) for mark in marks if isinstance(mark, HighlightDeletion)}


def page_lines(page, *, raw=False):
    flags = pdf.TEXTFLAGS_RAWDICT if raw else pdf.TEXTFLAGS_DICT
    kind = "rawdict" if raw else "dict"
    return [line for block in page.get_text(kind, flags=flags & ~pdf.TEXT_PRESERVE_IMAGES, sort=True)["blocks"]
            for line in block.get("lines", ())]


def selected_text_line(page, start, end, marks):
    dragged = drag_text_range(page, start, end)
    if dragged is None:
        raise ValueError("選択範囲に変更できる文字がありません。")
    lines, (first, left), (last, right) = dragged
    if first != last:
        raise ValueError("同じ行の中で変更したい文字を選択してください。")
    line = editable_line(page, lines[first][2], [item[2] for item in lines], marks)
    if line is None:
        raise ValueError("選択範囲に変更できる文字がありません。")
    text = line[0]
    right += 1
    selected = text[left:right]
    if not selected.strip():
        raise ValueError("選択範囲に変更できる文字がありません。")
    left += len(selected) - len(selected.lstrip())
    right -= len(selected) - len(selected.rstrip())
    return line, left, right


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
    original = "".join(span["text"] if "text" in span else "".join(char["c"] for char in span["chars"])
                       for span in spans)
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


def is_web_url(url):
    if not isinstance(url, str) or not 1 <= len(url) <= 2048:
        return False
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 or char == "\\" for char in url):
        return False
    try:
        parsed = urlsplit(url)
        return (parsed.scheme in ("https", "http") and bool(parsed.hostname)
                and parsed.username is None and parsed.password is None
                and (parsed.port is None or parsed.port > 0))
    except ValueError:
        return False


def make_link_edit(page, label, url, marks):
    if not is_web_url(url):
        raise ValueError("リンク先には有効な HTTP または HTTPS の URL を指定してください。")
    text = " ".join(label.split())
    characters = []
    rectangles = []
    for index, line in enumerate(page_lines(page, raw=True)):
        glyphs = [glyph for span in line["spans"] for glyph in span["chars"]]
        raw = "".join(glyph["c"] for glyph in glyphs)
        for word in re.finditer(r"\S+", raw):
            if characters:
                characters.append(" ")
                rectangles.append(None)
            for offset in range(word.start(), word.end()):
                characters.append(raw[offset])
                rectangles.append((index, glyphs[offset]["bbox"]))
    page_text = "".join(characters)
    start = page_text.find(text)
    if not text or start < 0:
        raise ValueError("リンクを付ける文字列がこのページに見つかりません。")
    if page_text.find(text, start + 1) >= 0:
        raise ValueError("リンクを付ける文字列が複数あります。対象を一つに絞ってください。")
    rows = {}
    for location in rectangles[start:start + len(text)]:
        if location is not None:
            index, bounds = location
            rows.setdefault(index, pdf.Rect())
            rows[index] |= pdf.Rect(bounds)
    masks = [pdf.Rect(box) for mark in marks if mark.page == page.number and mark.tool == "墨消し"
             for box in mark.boxes]
    for bounds in rows.values():
        if any((bounds * page.rotation_matrix).intersects(mask) for mask in masks):
            raise ValueError("墨消しを指定した範囲にリンクを追加できません。")
    existing = [bounds for bounds, _url in page_links(page, marks)]
    if any((bounds * page.rotation_matrix).intersects(link) for bounds in rows.values() for link in existing):
        raise ValueError("指定範囲にはすでにリンクがあります。")
    return LinkEdit(page.number, tuple(tuple(bounds) for bounds in rows.values()), url)


def page_links(page, marks):
    for link in page.get_links():
        yield link["from"], link.get("uri") if link["kind"] == pdf.LINK_URI else None
    for mark in marks:
        if isinstance(mark, TextEditBatch) and mark.page == page.number:
            for edit in mark.edits:
                if isinstance(edit, LinkEdit):
                    for bounds in edit.boxes:
                        yield pdf.Rect(bounds) * page.rotation_matrix, edit.url


def web_link_at(page, point, marks=()):
    position = pdf.Point(point)
    for bounds, url in page_links(page, marks):
        if position in bounds and is_web_url(url):
            masks = highlight_redaction_masks(page, marks)
            if not any(bounds.intersects(mask) for mask in masks):
                return url
    return None


def apply_text_edits(document, marks):
    edits = (edit for mark in marks for edit in (
        mark.edits if isinstance(mark, TextEditBatch) else (mark,) if isinstance(mark, TextEdit) else ()
    ))
    for edit in edits:
        page = document[edit.page]
        if isinstance(edit, LinkEdit):
            for bounds in edit.boxes:
                page.insert_link({"kind": pdf.LINK_URI, "from": pdf.Rect(bounds), "uri": edit.url})
            continue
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
            elif isinstance(mark, HighlightComment):
                if mark.text:
                    page.load_annot(mark.xref).set_info(content=mark.text)
                else:
                    # set_info ignores empty content. Remove the PDF key to clear the comment.
                    source.xref_set_key(mark.xref, "Contents", "null")


def apply_document_edits(document, marks):
    for mark in marks:
        if isinstance(mark, HighlightDeletion) and mark.xref is not None:
            page = document[mark.page]
            annotation = page.load_annot(mark.xref)
            if annotation is None or annotation.type[0] != pdf.PDF_ANNOT_HIGHLIGHT:
                raise ValueError("削除するハイライトが見つかりませんでした。")
            page.delete_annot(annotation)
    deleted = deleted_highlights(marks)
    colors = {(mark.page, mark.xref): mark.color for mark in marks
              if isinstance(mark, HighlightColor) and mark.xref is not None
              and (mark.page, mark.xref, None) not in deleted}
    for (number, xref), color in colors.items():
        page = document[number]
        annotation = page.load_annot(xref)
        if annotation is None or annotation.type[0] != pdf.PDF_ANNOT_HIGHLIGHT:
            raise ValueError("変更するハイライトが見つかりませんでした。")
        annotation.set_colors(stroke=HIGHLIGHTS[color][1])
        annotation.update(blend_mode="Multiply")
    apply_text_edits(document, marks)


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
                comment = mark.comment if len(boxes) == len(mark.boxes) else ""
                add_highlight(page, Mark(mark.page, mark.tool, boxes, comment), pdf.Identity)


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
                apply_document_edits(source, marks)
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
