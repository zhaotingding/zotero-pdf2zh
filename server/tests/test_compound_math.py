"""Round-trip native layout inputs, including a fraction printed in ordinary type."""

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pymupdf as pdf

from utils.compound_math import _same_ink, prepare_compound_math, restore_dual_source
from utils.inline_fractions import finalize_inline_fonts
from utils.layout_audit import PageInk, inspect_page


def fraction_page(doc):
    page = doc.new_page(width=235, height=130)
    page.insert_font(
        fontname="Body", fontbuffer=pdf.Font("tiro").buffer, set_simple=True
    )
    page.insert_text((12, 49), "Given the ratio", fontname="Body", fontsize=10)
    page.insert_text((86, 44), "n", fontname="Body", fontsize=8)
    page.draw_line((85, 46), (92, 46), width=0.45)
    page.insert_text((85.5, 53), "m", fontname="Body", fontsize=8)
    page.insert_text((100, 49), "we obtain the result.", fontname="Body", fontsize=10)
    page.draw_line((12, 71), (155, 71), width=0.5)


class CompoundTests(unittest.TestCase):
    def test_blank_is_a_movable_character_but_an_underline_on_text_is_not(self):
        with TemporaryDirectory() as folder:
            source = Path(folder, "prompt.pdf")
            with pdf.open() as doc:
                page = doc.new_page(width=260, height=120)
                page.insert_text((20, 51), "Choose,", fontsize=10)
                start = 20 + pdf.get_text_length("Choose,", fontsize=10) + 2
                page.draw_line((start, 52.3), (start + 26, 52.3), width=0.45)
                page.insert_text((start + 26, 51), ". Next example.", fontsize=10)
                page.insert_text((20, 80), "Underlined", fontsize=10)
                page.draw_line((20, 81.4), (65, 81.4), width=0.45)
                doc.save(source)
            with prepare_compound_math(str(source)) as (prepared, maps):
                self.assertEqual(len(maps), 1)
                out = Path(folder, "output.pdf")
                shutil.copyfile(prepared, out)
                finalize_inline_fonts([str(out)], maps)
                with pdf.open(source) as orig, pdf.open(out) as restored:
                    self.assertTrue(_same_ink(orig[0], restored[0]))
                    self.assertIn("_", restored[0].get_text())
                    with pdf.open() as translated:
                        page = translated.new_page(width=260, height=160)
                        page.show_pdf_page(pdf.Rect(0, 25, 260, 145), restored, 0)
                        self.assertNotIn(
                            "填空横线",
                            [
                                v.kind
                                for v in inspect_page(PageInk(orig[0]), PageInk(page))
                            ],
                        )
                        page.insert_text(
                            (start, 51), "额外文字", fontname="china-s", fontsize=10
                        )
                        page.draw_line((start, 52.3), (start + 26, 52.3), width=0.45)
                        self.assertIn(
                            "填空横线",
                            [
                                v.kind
                                for v in inspect_page(PageInk(orig[0]), PageInk(page))
                            ],
                        )

    def test_word_operands_on_both_sides_of_a_rule_remain_one_glyph(self):
        with TemporaryDirectory() as directory:
            source = Path(directory, "conditional.pdf")
            with pdf.open() as doc:
                page = doc.new_page(width=220, height=110)
                font = pdf.Font("tiro")
                page.insert_font(fontname="T", fontbuffer=font.buffer, set_simple=True)
                upper, lower = "p(success|group)", "p(failure|group)"
                width = font.text_length(upper, fontsize=8)
                page.insert_text(
                    (12, 50), "Compare the odds", fontname="T", fontsize=10
                )
                for baseline, text in ((46, upper), (54, lower)):
                    left = 110 + (width - font.text_length(text, fontsize=8)) / 2
                    page.insert_text((left, baseline), text, fontname="T", fontsize=8)
                page.draw_line((110, 48), (110 + width, 48), width=0.45)
                page.insert_text(
                    (12, 69),
                    "Keep these words in the paragraph.",
                    fontname="T",
                    fontsize=10,
                )
                doc.save(source)
            with prepare_compound_math(str(source)) as (prepared, maps):
                self.assertEqual(len(maps), 1)
                with pdf.open(prepared) as doc:
                    self.assertIn("Keep these words", doc[0].get_text())
                    self.assertNotIn("success", doc[0].get_text())
                restored = Path(directory, "restored.pdf")
                shutil.copyfile(prepared, restored)
                finalize_inline_fonts([str(restored)], maps)
                with pdf.open(source) as original, pdf.open(restored) as doc:
                    self.assertTrue(_same_ink(original[0], doc[0]))

    def test_upright_label_on_a_nested_script_moves_with_its_fraction(self):
        with TemporaryDirectory() as directory:
            path = Path(directory, "stacked.pdf")
            with pdf.open() as doc:
                page = doc.new_page(width=210, height=100)
                page.insert_font(
                    fontname="Body", fontbuffer=pdf.Font("tiro").buffer, set_simple=True
                )
                for x, y, value, size in [
                    (15, 50, "Compare", 10),
                    (83, 44, "T", 8),
                    (75, 53, "C", 8),
                    (80.5, 51, "n", 5),
                    (83.1, 49.4, "eval", 5),
                    (115, 50, "ordinary eval text.", 10),
                ]:
                    page.insert_text((x, y), value, fontname="Body", fontsize=size)
                page.draw_line((75, 46), (91, 46), width=0.45)
                doc.save(path)
            with prepare_compound_math(str(path)) as (prepared, maps):
                self.assertTrue(maps)
                with pdf.open(prepared) as proxy:
                    self.assertIn("ordinary eval text", proxy[0].get_text())
                    self.assertEqual(proxy[0].get_text().count("eval"), 1)
                finalize_inline_fonts([prepared], maps)
                with pdf.open(prepared) as restored:
                    self.assertIn("TCneval", restored[0].get_text())

    def test_dual_keeps_the_authored_page_and_the_correct_translation_in_either_order(
        self,
    ):
        with TemporaryDirectory() as directory:
            source = Path(directory, "source.pdf")
            with pdf.open() as doc:
                fraction_page(doc)
                doc.save(source)
            with prepare_compound_math(str(source)) as (prepared, maps):
                self.assertTrue(maps)
                with pdf.open(prepared) as marked, pdf.open() as translation:
                    marked[0].insert_text((20, 98), "Temporary source mark")
                    page = translation.new_page(width=255, height=138)
                    page.insert_text((15, 65), "Translated paragraph")
                    for mode in ("LR", "TB"):
                        for first in (False, True):
                            with self.subTest(mode=mode, translated_first=first):
                                target = Path(directory, f"{mode}-{first}.dual.pdf")
                                pair = (
                                    (translation, marked)
                                    if first
                                    else (marked, translation)
                                )
                                with pdf.open() as out:
                                    if mode == "LR":
                                        page = out.new_page(width=490, height=138)
                                        left = 0
                                        for doc in pair:
                                            right = left + doc[0].rect.width
                                            page.show_pdf_page(
                                                pdf.Rect(left, 0, right, 138), doc, 0
                                            )
                                            left = right
                                    else:
                                        for doc in pair:
                                            out.insert_pdf(doc)
                                    out.set_toc([[1, "Section", 1]])
                                    out.save(target)
                                options = SimpleNamespace(
                                    dual_mode=mode,
                                    trans_first=first,
                                    enhance_compatibility=False,
                                )
                                restore_dual_source(source, [target], options)
                                with (
                                    pdf.open(source) as original,
                                    pdf.open(target) as result,
                                ):
                                    self.assertEqual(
                                        result.get_toc(), [[1, "Section", 1]]
                                    )
                                    self.assertEqual(
                                        sum(
                                            p.get_text().count("Translated paragraph")
                                            for p in result
                                        ),
                                        1,
                                    )
                                    self.assertFalse(
                                        any(
                                            "Temporary source mark" in p.get_text()
                                            for p in result
                                        )
                                    )
                                    if mode == "LR":
                                        left = 255 if first else 0
                                        region = pdf.Rect(left, 4, left + 235, 134)
                                        image = result[0].get_pixmap(clip=region)
                                    else:
                                        image = result[int(first)].get_pixmap()
                                    self.assertEqual(
                                        image.digest, original[0].get_pixmap().digest
                                    )

    def test_fraction_is_one_measured_unit_and_original_ink_returns_on_both_sides(self):
        try:
            from babeldoc.rust_parser_service import parse_pdf_to_il
        except ImportError:
            self.skipTest("BabelDOC parser is in a separate translation environment")
        with TemporaryDirectory() as directory:
            source = Path(directory, "paper.pdf")
            with pdf.open() as doc:
                fraction_page(doc)
                fraction_page(doc)
                doc.save(source)
            with prepare_compound_math(str(source), skip_last=1) as (prepared, maps):
                self.assertEqual(len(maps), 1)
                page = parse_pdf_to_il(prepared, pages="1").page[0]
                marks = [g for g in page.pdf_character if g.char_unicode == "\ue000"]
                self.assertEqual(len(marks), 1)
                glyph = marks[0]
                self.assertAlmostEqual(glyph.pdf_style.font_size, 8, places=2)
                self.assertAlmostEqual(glyph.visual_bbox.box.x, glyph.box.x, places=2)
                self.assertAlmostEqual(
                    glyph.visual_bbox.box.x2 - glyph.box.x, glyph.advance, places=2
                )
                self.assertLess(glyph.visual_bbox.box.y2 - glyph.visual_bbox.box.y, 6)
                mono, dual = [
                    Path(directory, name + ".pdf") for name in ("mono", "dual")
                ]
                shutil.copyfile(prepared, mono)
                with pdf.open(prepared) as work, pdf.open() as out:
                    page = out.new_page(width=470, height=130)
                    page.show_pdf_page(pdf.Rect(0, 0, 235, 130), work, 1)
                    page.show_pdf_page(pdf.Rect(235, 0, 470, 130), work, 0)
                    out.save(dual)
                finalize_inline_fonts([mono, dual], maps)
                with (
                    pdf.open(source) as original,
                    pdf.open(mono) as restored,
                    pdf.open(dual) as spread,
                ):
                    self.assertTrue(_same_ink(original[0], restored[0]))
                    self.assertEqual(
                        original[1].get_pixmap().digest, restored[1].get_pixmap().digest
                    )
                    self.assertIn("we obtain the result", restored[0].get_text())
                    self.assertNotIn("\ue000", restored[0].get_text())
                    # The copy inside the dual is reached through nested Forms.
                    right = spread[0].get_pixmap(clip=pdf.Rect(235, 0, 470, 130))
                    self.assertEqual(right.digest, restored[0].get_pixmap().digest)
