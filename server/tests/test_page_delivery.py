"""Exercise delivery warnings against the PDF bytes a reader actually renders."""

import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf as pdf
from utils.layout_repair import check_output


def paper(
    path, body="", *, cover=False, rotate=False, illustration=False, more_pages=()
):
    with pdf.open() as doc:
        for part in (body, *more_pages):
            p = doc.new_page(width=300, height=150)
            if illustration:
                pix = pdf.Pixmap(pdf.csRGB, pdf.IRect(0, 0, 120, 60), 0)
                pix.clear_with(128)
                p.insert_image(pdf.Rect(10, 10, 250, 130), pixmap=pix)
            for i, line in enumerate(part.splitlines()):
                face = "china-s" if not line.isascii() else "helv"
                p.insert_text((25, 48 + 18 * i), line, fontname=face, fontsize=12)
            if cover:
                p.draw_rect(p.rect, color=None, fill=(1, 1, 1))
            if rotate:
                p.set_rotation(90)
        doc.save(path)


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = Path(self.tmp.name, "source.pdf")
        self.out = Path(self.tmp.name, "out.pdf")

    def test_short_prose_with_missing_hidden_untranslated_or_one_character_output(self):
        paper(self.src, "The estimate uses")
        for body, hidden, kind in (
            ("估计使用", False, None),
            ("", False, "译侧正文不可见"),
            ("估计使用", True, "译侧正文不可见"),
            ("The estimate uses", False, "译侧疑似保留原文"),
            ("估", False, "译侧正文疑似缺失"),
        ):
            with self.subTest(body=body, hidden=hidden):
                paper(self.out, body, cover=hidden)
                if hidden:
                    with pdf.open(self.out) as doc:
                        self.assertIn("估计", doc[0].get_text())
                        self.assertEqual(min(doc[0].get_pixmap().samples), 255)
                digest = sha256(self.out.read_bytes()).digest()
                for repair in (False, True):
                    self.assertEqual(
                        check_output(self.src, self.out, repair=repair),
                        (0, {1: [kind]} if kind else {}),
                    )
                self.assertEqual(sha256(self.out.read_bytes()).digest(), digest)

    def test_controls_for_figures_names_references_and_language(self):
        for body, art in [
            ("", False),
            ("", True),
            ("Fig. 1. The original diagram labels", True),
            ("The source domain", True),
            ("Jane Smith", False),
            ("x = y + z", False),
            ("References\n[1] A study of language models. 2022.", False),
            (
                "[12] Authors. Language models in education. 2020.\n[13] Editors. Using them in practice. 2021.",
                False,
            ),
        ]:
            with self.subTest(body=body):
                paper(self.src, body, illustration=art)
                paper(self.out, body, illustration=art)
                self.assertEqual(
                    check_output(self.src, self.out, repair=False), (0, {})
                )
        paper(self.src, "The estimate uses")
        paper(self.out, "Die Schätzung verwendet")
        self.assertEqual(
            check_output(self.src, self.out, target_lang="de", repair=False), (0, {})
        )
        paper(self.out, "The estimate uses")
        self.assertEqual(
            check_output(self.src, self.out, target_lang="en", repair=False), (0, {})
        )
        paper(self.src, "这已经是中文正文")
        paper(self.out, "这已经是中文正文")
        self.assertEqual(check_output(self.src, self.out, repair=False), (0, {}))
        paper(self.out, "估计使用", rotate=True)
        self.assertEqual(
            check_output(self.src, self.out, repair=False),
            (0, {1: ["无法核对该页的译文坐标"]}),
        )

    def test_real_translated_side_in_both_orders_and_skipped_tail(self):
        paper(self.src, "The estimate uses", more_pages=("The last page is skipped.",))
        other = Path(self.tmp.name, "translated.pdf")
        paper(other, "估计使用", more_pages=("The last page is skipped.",))
        for mode in ("LR", "TB"):
            for first in (True, False):
                with self.subTest(mode=mode, first=first):
                    with (
                        pdf.open(self.src) as orig,
                        pdf.open(other) as zh,
                        pdf.open() as doc,
                    ):
                        for i in range(2):
                            for side, part in enumerate(
                                (zh, orig) if first else (orig, zh)
                            ):
                                if mode == "LR":
                                    if not side:
                                        p = doc.new_page(width=600, height=150)
                                    box = pdf.Rect(side * 300, 0, (side + 1) * 300, 150)
                                    p.show_pdf_page(box, part, i)
                                else:
                                    doc.insert_pdf(part, from_page=i, to_page=i)
                                    p = doc[-1]
                                    box = p.rect
                                if part is zh and i == 0:
                                    # Outside the translated Form on LR spreads.
                                    p.draw_rect(box, color=None, fill=(1, 1, 1))
                        doc.save(self.out)
                    self.assertEqual(
                        check_output(self.src, self.out, mode, first, 1),
                        (0, {1: ["译侧正文不可见"]}),
                    )

    def test_original_painted_over_live_chinese_text(self):
        paper(
            self.src, "We measure the response.\nThe estimate uses three observations."
        )
        with pdf.open(self.src) as orig, pdf.open() as doc:
            p = doc.new_page(width=300, height=150)
            p.insert_text((25, 70), "我们测量了响应", fontname="china-s")
            p.insert_image(p.rect, pixmap=orig[0].get_pixmap())
            doc.save(self.out)
        self.assertEqual(
            check_output(self.src, self.out, repair=False),
            (0, {1: ["译侧疑似保留原文"]}),
        )
