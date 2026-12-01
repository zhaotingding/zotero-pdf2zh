"""Disordered paint runs must survive as a complete, movable expression."""

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf as pdf

from utils.compound_math import _same_ink, prepare_compound_math
from utils.inline_fractions import finalize_inline_fonts
from utils.layout_audit import PageInk, inspect_page
from utils.visual_math import find_visual_formulas


def make_page(doc, *, visual_order=False):
    page = doc.new_page(width=330, height=140)
    body = pdf.Font("tiro")
    page.insert_font(fontname="Body", fontbuffer=body.buffer, set_simple=True)
    page.insert_text((14, 51), "The relation is", fontname="Body", fontsize=10)
    coords = []
    x = 100
    for char in "F(x)=g(y)":
        coords.append((x, 51, char, 10))
        x += body.text_length(char, fontsize=10) + 0.30
        if char == "g":
            coords.append((x, 53, "t", 6))
            x += 3.5
    paint = coords if visual_order else sorted(coords, key=lambda c: c[2].isalpha())
    for left, baseline, char, size in paint:
        page.insert_text((left, baseline), char, fontname="Body", fontsize=size)
    page.insert_text((x + 11, 51), "keeps the source terms.", fontname="Body", fontsize=10)
    return page


class VisualMathTests(unittest.TestCase):
    def test_whole_disordered_expression_survives_relocation_and_readback(self):
        with TemporaryDirectory() as folder:
            source = Path(folder, "separate-paints.pdf")
            result = Path(folder, "result.pdf")
            with pdf.open() as doc:
                self.assertEqual([f.text for f in find_visual_formulas(make_page(doc))],
                                 ["F(x)=gt(y)"])
                doc.save(source)
            with prepare_compound_math(str(source)) as (prepared, maps):
                self.assertEqual(len(maps), 1)
                shutil.copyfile(prepared, result)
                finalize_inline_fonts([str(result)], maps)
            with pdf.open(source) as original, pdf.open(result) as restored, pdf.open() as out:
                self.assertTrue(_same_ink(original[0], restored[0]))
                self.assertIn("keeps the source terms", restored[0].get_text())
                self.assertIn("F(x)=gt(y)", restored[0].get_text())
                page = out.new_page(width=330, height=140)
                page.show_pdf_page(pdf.Rect(0, 20, 330, 160), restored, 0)
                self.assertNotIn("行内公式整体", [i.kind for i in inspect_page(PageInk(original[0]), PageInk(page))])

    def test_no_matching_formula_reports_a_warning(self):
        with pdf.open() as original, pdf.open() as result:
            source = make_page(original)
            target = result.new_page(width=330, height=140)
            target.insert_text((18, 74), "数学公式尚未正确恢复", fontname="china-s", fontsize=10)
            issues = inspect_page(PageInk(source), PageInk(target))
            self.assertIn("行内公式整体", [item.kind for item in issues])

    def test_normal_source_paint_order_passes_through(self):
        with pdf.open() as doc:
            self.assertEqual(find_visual_formulas(make_page(doc, visual_order=True)), [])
