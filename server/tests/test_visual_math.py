"""Disordered paint runs must survive as a complete, movable expression."""

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf as pdf

from utils.compound_math import _same_ink, prepare_compound_math
from utils.inline_fractions import finalize_inline_fonts
from utils.layout_audit import PageInk, inspect_page
from utils.layout_repair import check_output
from utils.visual_math import _ranges_at, find_visual_formulas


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


def expression_page(doc, expression, *, source=True, offset=0):
    """Punctuation and variables may be emitted by different PDF text shows."""
    page = doc.new_page(width=420, height=140)
    font = pdf.Font("tiro")
    page.insert_font(fontname="Body", fontbuffer=font.buffer, set_simple=True)
    if source:
        page.insert_text((15, 28), "The following equation gives the combined result.", fontname="Body")
    else:
        page.insert_text((15, 28), "下式给出合并后的计算结果。", fontname="china-s")
    x = 60
    chars = []
    for char in expression:
        chars.append((x, char))
        x += font.text_length(char, fontsize=10) + 0.25
    for x, char in sorted(chars, key=lambda c: c[1].isalpha()) if source else chars:
        page.insert_text((x, 62 + offset), char, fontname="Body", fontsize=10)
    return page


class VisualMathTests(unittest.TestCase):
    def test_visual_math_includes_every_connected_term(self):
        cases = (
            ("F(x)=g(y)+h(z)", "F(x)=g(y)"),
            ("F(x)=g(y)-h(z)*k(w)", "F(x)=g(y)-h(z)"),
            ("F(x)=g(y)/(h(z)-k(w))", "F(x)=g(y)"),
            ("F(x)=(g(y)+h(z))", "F(x)=(g(y))"),
            ("u(z)/F(x)=g(y)", "F(x)=g(y)"),
            ("F(x)=g(y)^2", "F(x)=g(y)"),
            ("F(x)=g(y)+2.5h(z)-2xy", "F(x)=g(y)+2.5h(z)"),
            ("F(x)=g(y)×h(z)÷k(w)", "F(x)=g(y)×h(z)"),
            ("F(x)=g(y)h(z)", "F(x)=g(y)"),
            ("F(x)=g(y) x", "F(x)=g(y)"),
            ("F(x)=g(y)+2 x", "F(x)=g(y)+2"),
            ("p(a|s)*h(z)", "p(a|s)"),
        )
        for expression, truncated in cases:
            with self.subTest(expression=expression), pdf.open() as src, pdf.open() as good, pdf.open() as bad:
                original = expression_page(src, expression)
                full = expression_page(good, expression, source=False, offset=20)
                lost = expression_page(bad, truncated, source=False)
                self.assertEqual([v.text for v in find_visual_formulas(original)], [expression.replace(" ", "")])
                self.assertFalse(inspect_page(PageInk(original), PageInk(full)))
                self.assertIn("行内公式整体", [i.kind for i in inspect_page(PageInk(original), PageInk(lost))])

    def test_unicode_operators_and_balanced_groups_do_not_absorb_prose(self):
        for operator in ("⊗", "⊕", "∧", "∘", "±"):
            expr = f"F(x)=g(y){operator}h(k(z))²"
            line = f"We obtain {expr}, as expected."
            spans = list(_ranges_at(line, line.index("=")))
            self.assertEqual([(line[a:b], reason) for a, b, reason in spans], [(expr, "")])
        for relation in ("<=", "!=", "≡", "≥"):
            expr = f"F(x){relation}g(y)−h(z)"
            spans = list(_ranges_at(expr, expr.index(relation)))
            self.assertEqual([(expr[a:b], reason) for a, b, reason in spans], [(expr, "")])
        expr = "F(x)=g(y) αβ"
        self.assertEqual(list(_ranges_at(expr, expr.index("="))), [(0, len(expr), "")])
        prose = "F(x)=g(y) a result worth checking."
        self.assertEqual(list(_ranges_at(prose, prose.index("="))), [(0, len("F(x)=g(y)"), "")])

    def test_incomplete_continuation_never_becomes_a_protected_prefix(self):
        for expression in ("F(x)=g(y)+", "F(x)=g(y)/(h(z)", "F(x)=g(y)*unresolved_word", "F(x)=g(y)@h(z)"):
            with self.subTest(expression=expression), TemporaryDirectory() as tmp:
                source = Path(tmp, "formula.pdf")
                with pdf.open() as src, pdf.open() as out:
                    original = expression_page(src, expression)
                    truncated = expression_page(out, "F(x)=g(y)", source=False)
                    issues = inspect_page(PageInk(original), PageInk(truncated))
                    self.assertIn("行内公式边界", [i.kind for i in issues])
                    src.save(source)
                with prepare_compound_math(str(source)) as (_, maps):
                    self.assertFalse(maps)

    def test_terminal_superscript_run_after_closing_parenthesis(self):
        expr = "F(x)=g(y)+h(z)"
        with pdf.open() as src, pdf.open() as dst:
            original = expression_page(src, expr)
            x = max(s["bbox"][2] for s in original.get_texttrace() if s["bbox"][1] > 40)
            original.insert_text((x + 0.2, 58.5), "n+1", fontname="Body", fontsize=6)
            target = expression_page(dst, expr, source=False)
            self.assertEqual([f.text for f in find_visual_formulas(original)], [expr + "n+1"])
            self.assertIn("行内公式整体", [i.kind for i in inspect_page(PageInk(original), PageInk(target))])

    def test_geometry_only_prose_space_ends_a_complete_equation(self):
        expr = "F(x)=g(y)+h(z)"
        with pdf.open() as doc:
            page = expression_page(doc, expr)
            x = max(s["bbox"][2] for s in page.get_texttrace() if s["bbox"][1] > 40)
            page.insert_text((x + 5, 62), "in this example.", fontname="Body", fontsize=10)
            self.assertEqual([(f.text, f.boundary_warning) for f in find_visual_formulas(page)], [(expr, "")])

    def test_protected_slot_and_restored_ink_include_the_suffix(self):
        expr = "F(x)=g(y)/(h(z)-k(w))"
        with TemporaryDirectory() as tmp:
            source, final = Path(tmp, "source.pdf"), Path(tmp, "result.pdf")
            with pdf.open() as src:
                expression_page(src, expr)
                src.save(source)
            with prepare_compound_math(str(source)) as (prepared, maps):
                self.assertEqual(len(maps), 1)
                with pdf.open(prepared) as proxy:
                    symbols = [c[0] for s in proxy[0].get_texttrace() for c in s["chars"] if c[2][1] > 40]
                    self.assertEqual(symbols, [0xE000])
                shutil.copyfile(prepared, final)
                finalize_inline_fonts([str(final)], maps)
            with pdf.open(source) as original, pdf.open(final) as restored:
                self.assertTrue(_same_ink(original[0], restored[0]))
                self.assertIn(expr, restored[0].get_text())

    def test_delivered_pdf_with_only_the_last_term_missing_is_flagged(self):
        expression = "F(x)=g(y)+h(z)"
        with TemporaryDirectory() as tmp:
            source, output = Path(tmp, "source.pdf"), Path(tmp, "mono.pdf")
            with pdf.open() as doc:
                expression_page(doc, expression)
                doc.save(source)
            for terms, expected in ((expression, {}), ("F(x)=g(y)", {1: ["行内公式整体"]}), ("", {1: ["行内公式整体"]})):
                with self.subTest(terms=terms), pdf.open() as doc:
                    expression_page(doc, terms, source=False, offset=19)
                    doc.save(output)
                    self.assertEqual(check_output(source, output, repair=False), (0, expected))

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
