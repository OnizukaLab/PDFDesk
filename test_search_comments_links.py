from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
import unittest

import pymupdf as pdf

from pdf_document import (
    HighlightComment, HighlightDeletion, LinkEdit, Mark, TextEditBatch,
    group_comment_notes, highlight_notes, initialize_search_worker,
    search_document, search_page, search_page_order, search_worker_pages, web_link_at,
)


class SearchCommentsLinksTest(unittest.TestCase):
    def test_group_duplicate_comments_without_losing_individual_annotations(self):
        with pdf.open() as doc:
            text = '"iiwa" is not in the English dictionary. Open it to look for suggestions, or add it to your dictionary if it is a name or technical term.'
            other = '"another" is not in the English dictionary.'
            for number in range(3):
                page = doc.new_page()
                page.insert_text((20, 40), "iiwa another")
                annot = page.add_highlight_annot(page.search_for("iiwa"))
                annot.set_info(content=text)
            page = doc[2]
            annot = page.add_highlight_annot(page.search_for("another"))
            annot.set_info(content=other)
            pending = Mark(2, "黄", (tuple(page.search_for("iiwa")[0]),), text)
            groups = group_comment_notes(doc, (pending,))
            self.assertEqual([len(group) for group in groups], [4, 1])
            self.assertEqual([note.page for note in groups[0]], [0, 1, 2, 2])
            self.assertEqual(len(list(highlight_notes(doc, (pending,)))), 5)
            removed = groups[0][0]
            edited = groups[0][1]
            changes = (pending, HighlightDeletion(removed.page, xref=removed.xref),
                       HighlightComment(edited.page, "different comment", xref=edited.xref))
            self.assertEqual([len(group) for group in group_comment_notes(doc, changes)], [1, 2, 1])

    def test_generic_comments_group_only_same_text_and_target(self):
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((25, 40), "alpha")
            page.insert_text((25, 80), "beta")
            page.insert_text((25, 120), "alpha")
            for rect in page.search_for("alpha") + page.search_for("beta"):
                annot = page.add_highlight_annot(rect)
                annot.set_info(content="Review spelling")
            self.assertEqual([len(group) for group in group_comment_notes(doc, ())], [2, 1])

    def test_search_page_priority_and_spawn_worker_with_redactions(self):
        with pdf.open() as doc:
            for number in range(4):
                page = doc.new_page()
                page.insert_text((20, 40), f"needle page {number}")
                if number == 2:
                    page.set_rotation(90)
                if number == 3:
                    page.add_redact_annot(page.search_for("needle")[0])
            page = doc[0]
            mask = Mark(0, "墨消し", (tuple(page.search_for("needle")[0]),))
            marks = (mask,)
            order = list(search_page_order(doc.page_count, 2))
            self.assertEqual(order, [2, 3, 0, 1])
            first = list(search_page(doc[2], "needle", marks))
            self.assertEqual([hit[0] for hit in first], [2])
            with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"),
                                     initializer=initialize_search_worker,
                                     initargs=(doc.tobytes(), None, marks)) as executor:
                remaining = executor.submit(search_worker_pages, tuple(order[1:]), "needle").result(timeout=15)
            self.assertEqual([hit[0] for hit in remaining], [1])
            self.assertEqual(sorted(first + remaining, key=lambda hit: hit[0]),
                             list(search_document(doc, "needle", marks)))
            self.assertEqual(list(search_page(doc[2], "", marks)), [])

    def test_link_hit_rotation_mask_and_unsafe_uri(self):
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((30, 40), "safe link")
            page.insert_text((30, 80), "unsafe link")
            page.insert_text((30, 120), "pending link")
            safe = page.search_for("safe link")[0]
            unsafe = page.search_for("unsafe link")[0]
            pending = page.search_for("pending link")[0]
            page.insert_link({"kind": pdf.LINK_URI, "from": safe, "uri": "https://example.org"})
            page.insert_link({"kind": pdf.LINK_URI, "from": unsafe, "uri": "file:///tmp/test"})
            page.set_rotation(90)
            page = doc.reload_page(page)
            matrix = page.rotation_matrix
            point = lambda box: ((box.tl + box.br) / 2) * matrix
            self.assertEqual(web_link_at(page, point(safe)), "https://example.org")
            self.assertIsNone(web_link_at(page, point(unsafe)))
            self.assertIsNone(web_link_at(page, pdf.Point(0, 0)))
            mark = Mark(0, "墨消し", (tuple(safe * matrix),))
            self.assertIsNone(web_link_at(page, point(safe), (mark,)))
            edit = TextEditBatch(0, (LinkEdit(0, (tuple(pending),), "https://example.net"),))
            self.assertEqual(web_link_at(page, point(pending), (edit,)), "https://example.net")
            page.add_redact_annot(pending)
            self.assertIsNone(web_link_at(page, point(pending), (edit,)))


if __name__ == "__main__":
    unittest.main()
