from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

import pymupdf as pdf
from PIL import Image

from ai_edits import parse_proposal
from pdf_document import (
    HIGHLIGHTS, HighlightColor, HighlightComment, HighlightDeletion, Mark, TextEditBatch, apply_text_edits,
    document_info_for_chat, editable_lines,
    export_pdf, file_signature, highlight_notes,
    make_text_edit, page_text_for_chat, preview_highlights, search_document,
    select_page_text, selected_text_line, text_in_highlight, text_line_at, word_highlight_at,
)


class PdfExportTest(unittest.TestCase):
    def source(self, *, rotated=False):
        with pdf.open() as document:
            page = document.new_page(width=300, height=220)
            page.insert_text((30, 50), "CONFIDENTIAL")
            page.insert_text((30, 110), "Visible text")
            page.add_text_annot(pdf.Point(180, 170), "hidden comment")
            document.embfile_add("private.txt", b"hidden attachment")
            if rotated:
                page.set_cropbox(pdf.Rect(10, 10, 290, 210))
                page.set_rotation(90)
            return document.tobytes()

    def test_highlights_preserve_text_and_save_all_four_colors(self):
        source = self.source()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "highlights.pdf"
            marks = tuple(
                Mark(0, color, ((29, 39 + 15 * n, 116, 53 + 15 * n),))
                for n, color in enumerate(HIGHLIGHTS)
            )
            export_pdf(source, None, marks, path)
            with pdf.open(path) as output:
                page = output[0]
                self.assertIn("Visible text", page.get_text())
                annotations = list(page.annots(types=(pdf.PDF_ANNOT_HIGHLIGHT,)))
                self.assertEqual(len(annotations), 4)
                for annotation, (_, expected) in zip(annotations, HIGHLIGHTS.values(), strict=True):
                    self.assertEqual(annotation.blendmode, "Multiply")
                    for actual, component in zip(annotation.colors["stroke"], expected, strict=True):
                        self.assertAlmostEqual(actual, component, places=5)

    def test_highlight_lookup_uses_only_unmasked_text_on_rotated_page(self):
        with pdf.open() as document:
            page = document.new_page(width=300, height=220)
            page.insert_text((30, 50), "Before: Alpha Beta. After.")
            page.insert_text((30, 90), "A separate line")
            page.set_rotation(90)
            transform = page.rotation_matrix
            boxes = (tuple(page.search_for("Alpha Beta")[0] * transform),)
            mask = (tuple(page.search_for("Beta")[0] * transform),)
            self.assertEqual(text_in_highlight(page, boxes, ()), "Alpha Beta")
            self.assertEqual(text_in_highlight(page, boxes, (Mark(0, "墨消し", mask),)), "Alpha")
            page.add_redact_annot(page.search_for("Beta")[0])
            self.assertEqual(text_in_highlight(page, boxes, ()), "Alpha")

    def test_word_highlight_uses_clicked_token_and_skips_punctuation(self):
        with pdf.open() as document:
            page = document.new_page(width=320, height=220)
            page.insert_text((30, 50), "Before B-trees, after.")
            page.insert_text((30, 90), "研究のアルゴリズムを確認", fontname="japan")
            page.set_rotation(90)
            transform = page.rotation_matrix

            def center(text):
                area = page.search_for(text)[0] * transform
                point = (area.tl + area.br) / 2
                return point.x, point.y

            for glyph, expected in (("-", "B-trees"), ("ゴ", "アルゴリズム"), ("研", "研究")):
                boxes = word_highlight_at(page, center(glyph), ())
                self.assertEqual(text_in_highlight(page, boxes, ()), expected)
            self.assertEqual(word_highlight_at(page, center(","), ()), ())
            mask = (tuple(page.search_for("trees")[0] * transform),)
            self.assertEqual(word_highlight_at(page, center("-"), (Mark(0, "墨消し", mask),)), ())

    def test_rotated_redaction_removes_pixels_and_hidden_source_data(self):
        source = self.source(rotated=True)
        with pdf.open(stream=source) as original:
            page = original[0]
            transform = page.rotation_matrix
            rectangle = (page.search_for("CONFIDENTIAL")[0] + (-3, -3, 3, 3)) * transform
            visible = page.search_for("Visible text")[0] * transform
            before = page.get_pixmap()
        marks = (
            Mark(0, "墨消し", (tuple(rectangle),)),
            Mark(0, "黄", (tuple(visible),)),
            Mark(0, "緑", (tuple(rectangle), tuple(visible))),
            HighlightComment(0, "keep this comment", mark_index=1),
            HighlightComment(0, "remove this comment", mark_index=2),
        )
        with TemporaryDirectory() as folder:
            path = Path(folder) / "redacted.pdf"
            export_pdf(source, None, marks, path)
            with pdf.open(path) as output:
                page = output[0]
                after = page.get_pixmap(annots=False)
                self.assertEqual(page.get_text(), "")
                self.assertEqual(output.embfile_count(), 0)
                self.assertEqual(output.metadata["title"], "")
                highlights = list(highlight_notes(output, ()))
                self.assertEqual([note.text for note in highlights], ["keep this comment", ""])
                center_x = int((rectangle.x0 + rectangle.x1) / 2)
                center_y = int((rectangle.y0 + rectangle.y1) / 2)
                self.assertEqual(after.pixel(center_x, center_y), (0, 0, 0))
                self.assertEqual(after.pixel(10, 10), before.pixel(10, 10))
                self.assertEqual(len(page.get_images()), 1)
                image_xref = page.get_images()[0][0]
                image = pdf.Pixmap(output, image_xref)
                mask_in_image = pdf.Rect(
                    rectangle.x0 * image.width / page.rect.width,
                    rectangle.y0 * image.height / page.rect.height,
                    rectangle.x1 * image.width / page.rect.width,
                    rectangle.y1 * image.height / page.rect.height,
                ).irect
                self.assertEqual(
                    set(image.pixel(x, y) for x in range(mask_in_image.x0, mask_in_image.x1)
                        for y in range(mask_in_image.y0, mask_in_image.y1)),
                    {(0, 0, 0)},
                )
            for marker in (b"CONFIDENTIAL", b"hidden comment", b"hidden attachment", b"remove this comment"):
                self.assertNotIn(marker, path.read_bytes())

    def test_highlight_comments_round_trip_and_can_be_updated_or_cleared(self):
        source = self.source(rotated=True)
        with pdf.open(stream=source) as original:
            page = original[0]
            box = tuple(page.search_for("Visible text")[0] * page.rotation_matrix)
            marks = (Mark(0, "青", (box,)), HighlightComment(0, "確認済み\nReview complete", mark_index=0))
            pending = list(highlight_notes(original, marks))
            self.assertEqual([(note.mark_index, note.text) for note in pending], [(0, marks[1].text)])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "notes.pdf"
            export_pdf(source, None, marks, path)
            for new_text, previous_text in (("修正後", marks[1].text), ("", "修正後")):
                with pdf.open(path) as document:
                    note, = highlight_notes(document, ())
                    self.assertEqual(note.text, previous_text)
                    for expected, actual in zip(box, note.boxes[0], strict=True):
                        self.assertAlmostEqual(expected, actual, places=3)
                    update = HighlightComment(0, new_text, xref=note.xref)
                export_pdf(path.read_bytes(), None, (update,), path)
            with pdf.open(path) as document:
                note, = highlight_notes(document, ())
                self.assertEqual(note.text, "")
                self.assertIn("Visible text", document[0].get_text())

    def test_highlight_deletion_removes_only_targeted_notes(self):
        with TemporaryDirectory() as folder, pdf.open() as source:
            page = source.new_page()
            page.insert_text((30, 40), "Text protected from annotation deletion")
            removed = page.add_highlight_annot(pdf.Rect(30, 27, 60, 44))
            retained = page.add_highlight_annot(pdf.Rect(150, 27, 180, 44))
            retained.set_info(content="keep")
            before = page.get_text()
            marks = (
                Mark(0, "青", ((80, 27, 130, 44),), "pending"),
                HighlightComment(0, "comment before deletion", xref=removed.xref),
                HighlightDeletion(0, xref=removed.xref),
                HighlightDeletion(0, mark_index=0),
            )
            data = source.tobytes()
            with pdf.open(stream=data) as reopened:
                self.assertEqual([note.text for note in highlight_notes(reopened, marks)], ["keep"])
            destination = Path(folder) / "saved.pdf"
            export_pdf(data, None, marks, destination)
            with pdf.open(destination) as saved:
                self.assertEqual([note.text for note in highlight_notes(saved, ())], ["keep"])
                self.assertEqual(saved[0].get_text(), before)

    def test_recolor_updates_saved_and_pending_highlights_without_losing_comments(self):
        with TemporaryDirectory() as folder, pdf.open() as source:
            page = source.new_page()
            original = page.add_highlight_annot(pdf.Rect(25, 30, 85, 50))
            original.set_info(content="saved comment")
            original.update()
            xref = original.xref
            new = Mark(0, "黄", ((25, 60, 85, 80),), "pending comment")
            marks = (new, HighlightColor(0, "赤", xref=xref), HighlightColor(0, "緑", mark_index=0))
            output = Path(folder) / "recolored.pdf"
            export_pdf(source.tobytes(), None, marks, output)
            with pdf.open(output) as reopened:
                notes = list(highlight_notes(reopened, ()))
                self.assertEqual([(note.color, note.text) for note in notes],
                                 [("赤", "saved comment"), ("緑", "pending comment")])

            deleted = (*marks, HighlightDeletion(0, xref=xref))
            export_pdf(source.tobytes(), None, deleted, output)
            with pdf.open(output) as reopened:
                self.assertEqual([note.text for note in highlight_notes(reopened, ())], ["pending comment"])

    def test_japanese_highlight_snaps_to_characters(self):
        with pdf.open() as source:
            page = source.new_page()
            page.insert_text((30, 60), "一二三四", fontname="japan", fontsize=16)
            text, boxes = select_page_text(page, (48, 55), (60, 55), (), text_start_only=True)
            self.assertEqual(text, "二")
            self.assertEqual(len(boxes), 1)
            self.assertAlmostEqual(boxes[0][0], 46, places=1)
            self.assertAlmostEqual(boxes[0][2], 62, places=1)

    def test_multiply_preview_and_saved_annotation_preserve_black(self):
        mark = Mark(0, "緑", ((20, 20, 60, 60),))
        base = Image.new("RGB", (80, 80), "white")
        base.putpixel((40, 40), (0, 0, 0))
        preview = preview_highlights(base, [mark], 1)
        self.assertEqual(preview.getpixel((40, 40)), (0, 0, 0))
        self.assertNotEqual(preview.getpixel((21, 40)), (255, 255, 255))
        self.assertEqual(preview.getpixel((70, 70)), (255, 255, 255))
        with pdf.open() as original, TemporaryDirectory() as folder:
            page = original.new_page(width=80, height=80)
            page.draw_rect(pdf.Rect(30, 30, 50, 50), fill=(0, 0, 0), color=None)
            path = Path(folder) / "multiply.pdf"
            export_pdf(original.tobytes(), None, [mark], path)
            with pdf.open(path) as rendered:
                pixels = rendered[0].get_pixmap()
                self.assertEqual(pixels.pixel(40, 40), (0, 0, 0))
                self.assertNotEqual(pixels.pixel(23, 40), (255, 255, 255))

    def test_search_and_chat_skip_pending_redaction_on_rotated_page(self):
        with pdf.open(stream=self.source(rotated=True)) as source:
            page = source[0]
            hidden = page.search_for("CONFIDENTIAL")[0] * page.rotation_matrix
            masks = [Mark(0, "墨消し", (tuple(hidden),))]
            self.assertEqual(list(search_document(source, "confidential", masks)), [])
            found = list(search_document(source, "Visible", masks))
            self.assertEqual(found[0][0], 0)
            self.assertIn("Visible", found[0][2])
            self.assertIn("Visible", page_text_for_chat(page, masks))
            self.assertNotIn("CONFIDENTIAL", page_text_for_chat(page, masks))

    def test_pdf_chat_attachment_includes_other_pages_and_filters_redactions(self):
        with pdf.open() as source:
            source.new_page().insert_text((25, 50), "Opening text")
            source.new_page().insert_text((25, 50), "Other page")
            page = source[1]
            page.insert_text((25, 80), "HIDDEN EXISTING")
            page.add_redact_annot(page.search_for("EXISTING")[0])
            marks = [Mark(1, "墨消し", (tuple(page.search_for("HIDDEN")[0]),))]
            source.new_page()

            info = document_info_for_chat(source, "sample.pdf", 1, marks)
            self.assertEqual(info["filename"], "sample.pdf")
            self.assertEqual(info["page_count"], 3)
            self.assertEqual(info["current_page"], 2)
            self.assertFalse(info["truncated"])
            self.assertEqual(info["pages"], [{"page": 1, "text": "Opening text"},
                                             {"page": 2, "text": "Other page"}])

            for limit in ({"max_chars": 10}, {"max_pages": 1}):
                partial = document_info_for_chat(source, "sample.pdf", 1, marks, **limit)
                self.assertTrue(partial["truncated"])
                self.assertEqual(partial["pages"], [{"page": 2, "text": "Other page"}])

    def test_overwrite_refuses_to_replace_externally_modified_file(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "overwrite.pdf"
            original = self.source()
            path.write_bytes(original)
            expected = file_signature(path.stat())
            path.write_bytes(b"new external content")
            with self.assertRaises(OSError):
                export_pdf(original, None, [], path, expected)
            self.assertEqual(path.read_bytes(), b"new external content")
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_text_selection_keeps_line_breaks_and_omits_masked_glyphs(self):
        with pdf.open() as source:
            page = source.new_page()
            page.insert_text((25, 50), "Read this first")
            page.insert_text((25, 70), "SECRET then this")
            page.set_rotation(90)
            transform = page.rotation_matrix
            first = page.search_for("this first")[0] * transform
            second = page.search_for("then this")[0] * transform
            hidden = page.search_for("SECRET")[0] * transform
            text, boxes = select_page_text(
                page, ((first.x0 + first.x1) / 2, first.y0 + 0.2),
                ((second.x0 + second.x1) / 2, second.y1 - 0.2),
                [Mark(0, "墨消し", (tuple(hidden),))],
            )
            self.assertEqual(" ".join(text.split()), "this first then this")
            self.assertIn("\n", text)
            self.assertEqual(len(boxes), 2)
            self.assertTrue(all(not pdf.Rect(box).intersects(hidden) for box in boxes))

    def test_body_edit_stays_searchable_and_preserves_adjacent_text(self):
        with pdf.open() as original, TemporaryDirectory() as folder:
            page = original.new_page(width=300, height=240)
            page.insert_text((20, 72), "Line we will edit", fontsize=14)
            page.insert_text((20, 90), "This line stays", fontsize=14)
            page.set_rotation(90)
            center = page.search_for("will")[0] * page.rotation_matrix
            point = tuple((center.tl + center.br) / 2)
            line = text_line_at(page, point, [])
            edit = make_text_edit(0, line, "修正済み")
            data = original.tobytes()
            with pdf.open(stream=data) as preview:
                apply_text_edits(preview, [edit])
                self.assertTrue(preview[0].search_for("修正済み"))
            path = Path(folder) / "edited.pdf"
            export_pdf(data, None, [edit], path)
            with pdf.open(path) as saved:
                text = saved[0].get_text()
                self.assertIn("修正済み", text)
                self.assertIn("This line stays", text)
                self.assertNotIn("Line we will edit", text)
            self.assertIn("Line we will edit", original[0].get_text())

    def test_ai_edits_validate_line_numbers_and_keep_other_lines(self):
        with pdf.open() as source:
            page = source.new_page(width=300, height=240)
            page.insert_text((20, 72), "Change the title", fontsize=14)
            page.insert_text((20, 100), "Leave this unchanged", fontsize=14)
            lines = editable_lines(page, [])
            for payload in (
                '{"edits":[{"line":3,"text":"wrong"}]}',
                '{"edits":[{"line":1,"text":"one"},{"line":1,"text":"two"}]}',
                '{"edits":[{"line":1,"text":"a\\nb"}]}',
            ):
                with self.assertRaises(ValueError):
                    parse_proposal(payload, 0, lines)
            self.assertIn("Change the title", page.get_text())
            edits, preview, _ = parse_proposal('{"edits":[{"line":1,"text":"New title"}]}', 0, lines)
            self.assertIn("変更前　Change the title", preview)
            self.assertIn("変更後　New title", preview)
            apply_text_edits(source, [TextEditBatch(0, tuple(edits))])
            self.assertIn("New title", source[0].get_text())
            self.assertIn("Leave this unchanged", source[0].get_text())

    def test_ai_links_cover_wrapped_title_and_preserve_text(self):
        title = "Efficient locking for concurrent operations on B-trees"
        url = "https://doi.org/10.1145/319628.319663"
        with pdf.open() as source:
            page = source.new_page(width=420, height=300)
            page.insert_text((20, 70), "[20] Efficient locking for concurrent")
            page.insert_text((20, 93), "operations on B-trees. ACM Transactions.")
            page.set_rotation(90)
            before = page.get_text()
            mask = tuple(page.search_for("B-trees")[0] * page.rotation_matrix)
            for label, target, marks in (
                (title, "javascript:alert(1)", ()),
                (title, url, (Mark(0, "墨消し", (mask,)),)),
                ("A different title", url, ()),
            ):
                with self.assertRaises(ValueError):
                    parse_proposal(json.dumps({"links": [{"text": label, "url": target}]}),
                                   0, [], page=page, marks=marks)
            edits, preview, _ = parse_proposal(
                json.dumps({"links": [{"text": title, "url": url}]}), 0, [], page=page,
            )
            self.assertEqual(len(edits[0].boxes), 2)
            self.assertIn(url, preview)
            self.assertGreater(edits[0].boxes[0][0], page.search_for("[20]")[0].x1)
            self.assertLess(edits[0].boxes[1][2], page.search_for("ACM")[0].x0)
            with TemporaryDirectory() as folder:
                saved_path = Path(folder) / "linked.pdf"
                export_pdf(source.tobytes(), None, (TextEditBatch(0, tuple(edits)),), saved_path)
                with pdf.open(saved_path) as saved:
                    result = saved[0]
                    self.assertEqual(result.get_text(), before)
                    self.assertEqual([link["uri"] for link in result.get_links()], [url, url])
                    with self.assertRaises(ValueError):
                        parse_proposal(json.dumps({"links": [{"text": title, "url": url}]}),
                                       0, [], page=result)

    def test_replacement_of_selected_text_preserves_rest_of_line(self):
        with pdf.open() as source:
            page = source.new_page()
            page.insert_text((25, 50), "Keep old phrase here")
            page.insert_text((25, 78), "Next line")
            page.set_rotation(90)
            target = page.search_for("old phrase")[0] * page.rotation_matrix
            x = (target.x0 + target.x1) / 2
            line, left, right = selected_text_line(page, (x, target.y1 - .2), (x, target.y0 + .2), [])
            self.assertEqual(line[0][left:right], "old phrase")
            replacement = line[0][:left] + "new text" + line[0][right:]
            apply_text_edits(source, [make_text_edit(0, line, replacement)])
            self.assertIn("Keep new text here", source[0].get_text())
            self.assertIn("Next line", source[0].get_text())


if __name__ == "__main__":
    unittest.main()
