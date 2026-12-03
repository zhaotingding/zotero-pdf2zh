"""Publisher clips, ordinary justified text, and final visible PDF ink."""

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf as pdf
from utils import compound_math
from utils.inline_fractions import finalize_inline_fonts
from utils.layout_audit import (
    PageInk,
    _missing_formula_groups,
    _scattered_formula_issues,
)
from utils.placed_math import FlowNote, find_flow_formulas, find_placed_formulas
from utils.text_layout import align_text_boxes


def with_clip(doc, page, program):
    ref = doc.get_new_xref()
    doc.update_object(ref, "<<>>")
    doc.update_stream(ref, page.read_contents() + b"\n" + program)
    page.set_contents(ref)


def clipped_sample(doc):
    page = doc.new_page(width=240, height=120)
    page.insert_font(fontname="B", fontbuffer=pdf.Font("tiro").buffer, set_simple=True)
    page.insert_text((10, 55), "A ratio of", fontname="B", fontsize=10)
    page.insert_text((137, 55), "remains useful.", fontname="B", fontsize=10)
    # Rules, identifiers and punctuation are separate jobs; one script is even
    # drawn outside the graphics-state scope, but inside the same printed box.
    with_clip(
        doc,
        page,
        b"""
q 68 54 59 24 re W n 0 g
83 63 21 0.6 re f  108 59 m 109 59 l 111 65 l 110 65 l h f
BT /B 10 Tf 1 0 0 1 72 63 Tm (=) Tj 1 0 0 1 114 63 Tm <29> Tj ET Q
BT /B 5 Tf 1 0 0 1 98 56 Tm (k) Tj ET
q 68 54 59 24 re W n BT /B 8 Tf 1 0 0 1 88 66 Tm (J) Tj
1 0 0 1 91 58 Tm (K) Tj ET Q
""",
    )
    return page


class PlacedMathTests(unittest.TestCase):
    def test_local_roundtrip_failure_keeps_the_other_placed_equation(self):
        with TemporaryDirectory() as tmp, pdf.open() as doc:
            p = doc.new_page(width=250, height=125)
            p.insert_font(fontname="B", fontbuffer=pdf.Font("tiro").buffer, set_simple=True)
            for x, letter in ((18, "x"), (135, "y")):
                with_clip(
                    doc,
                    p,
                    (
                        f"q {x} 55 50 23 re W n BT /B 10 Tf "
                        f"1 0 0 1 {x + 15} 64 Tm <28> Tj 1 0 0 1 {x + 29} 64 Tm <29> Tj "
                        f"1 0 0 1 {x + 7} 64 Tm ({letter}) Tj 1 0 0 1 {x + 20} 64 Tm (t) Tj ET Q"
                    ).encode(),
                )
            self.assertEqual(len(find_placed_formulas(p)), 2)
            src = Path(tmp, "source.pdf")
            doc.save(src)
            make = compound_math._compound_font

            def displaced(writer, fonts, paints, rules, box, *args, **kwargs):
                alias, width = make(writer, fonts, paints, rules, box, *args, **kwargs)
                if box.x0 < 80:
                    paint = fonts[alias]["/PDF2zhSourcePaint"]
                    header, data = paint.get_data().split(b"\n", 1)
                    paint.set_data(header + b"\nq 1 0 0 1 350 0 cm\n" + data + b"\nQ")
                return alias, width

            with (
                patch.object(compound_math, "_compound_font", displaced),
                compound_math.prepare_compound_math(str(src)) as (prepared, maps),
            ):
                self.assertEqual(len(maps), 1)
                self.assertIn("0079002800740029", next(iter(maps.values()))[1].decode().lower())
                final = Path(tmp, "recovered.pdf")
                shutil.copyfile(prepared, final)
                finalize_inline_fonts([str(final)], maps)
                with pdf.open(final) as out:
                    self.assertTrue(compound_math._same_ink(p, out[0]))

    def test_enclosing_clip_supersedes_only_its_contained_derivative(self):
        with pdf.open() as doc:
            page = doc.new_page(width=210, height=120)
            page.insert_font(fontname="B", fontbuffer=pdf.Font("tiro").buffer, set_simple=True)
            with_clip(
                doc,
                page,
                rb"""
q 45 41 94 44 re W n 0 g
BT /B 10 Tf 1 0 0 1 57 59 Tm (=) Tj 1 0 0 1 85 67 Tm (M) Tj ET
79 63 28 0.5 re f
q 75 44 42 18 re W n
BT /B 6 Tf 1 0 0 1 97 49 Tm (k) Tj /B 9 Tf 1 0 0 1 82 53 Tm (N) Tj
1 0 0 1 104 53 Tm (s) Tj ET Q Q""",
            )
            groups = find_placed_formulas(page)
            self.assertEqual(len(groups), 1)
            self.assertEqual(set(groups[0].text), set("=MNks"))
            self.assertEqual(len(groups[0].paths), 1)

    def test_stroked_radical_on_the_clip_edge_is_preserved(self):
        with TemporaryDirectory() as tmp, pdf.open() as doc:
            page = clipped_sample(doc)
            with_clip(doc, page, b"q 68 54 59 24 re W n 0 G 0.6 w 68 58 m 72 65 l S Q")
            (formula,) = find_placed_formulas(page)
            self.assertEqual(len(formula.paths), 3)
            path = Path(tmp, "radical.pdf")
            doc.save(path)
            with compound_math.prepare_compound_math(str(path)) as (marked, maps):
                self.assertEqual(len(maps), 1)
                restored = Path(tmp, "result.pdf")
                shutil.copyfile(marked, restored)
                finalize_inline_fonts([str(restored)], maps)
                with pdf.open(restored) as result:
                    self.assertTrue(compound_math._same_ink(page, result[0]))

    def test_large_operator_does_not_set_the_text_baseline(self):
        with pdf.open() as doc:
            p = doc.new_page(width=195, height=110)
            p.insert_font(fontname="B", fontbuffer=pdf.Font("tiro").buffer, set_simple=True)
            symbol = pdf.Font("symb")
            p.insert_font(fontname="Op", fontbuffer=symbol.buffer)
            gid = symbol.has_glyph(ord("∑"))
            self.assertGreater(gid, 0)
            with_clip(
                doc,
                p,
                (
                    f"q 30 29 100 38 re W n BT /Op 15 Tf 1 0 0 1 70 44 Tm <{gid:04x}> Tj "
                    "/B 9.5 Tf 1 0 0 1 42 50 Tm (x+y) Tj ET Q"
                ).encode(),
            )
            (formula,) = find_placed_formulas(p)
            self.assertIn("∑", formula.text)
            self.assertAlmostEqual(formula.anchor.size, 9.5, places=2)
            self.assertAlmostEqual(formula.anchor.origin[1], 60, places=2)

    def test_dense_fraction_terms_do_not_move_the_enclosing_relation_baseline(self):
        with pdf.open() as doc:
            page = doc.new_page(width=210, height=110)
            page.insert_font(fontname="B", fontbuffer=pdf.Font("tiro").buffer, set_simple=True)
            with_clip(
                doc, page,
                rb"""q 30 31 115 42 re W n
BT /B 6.5 Tf 1 0 0 1 68 54 Tm (a+b+c+d) Tj 1 0 0 1 68 43 Tm (p+q+r+s) Tj
/B 10 Tf 1 0 0 1 35 48 Tm (z=) Tj ET
66 51 31 0.45 re f Q""",
            )
            (formula,) = find_placed_formulas(page)
            self.assertAlmostEqual(formula.anchor.size, 10, places=2)
            self.assertAlmostEqual(formula.anchor.origin[1], 62, places=2)

    def test_intact_formula_cannot_be_claimed_by_a_different_referenced_sentence(self):
        with pdf.open() as marks, pdf.open() as left, pdf.open() as right:
            clipped_sample(marks)

            def draw(doc, offset):
                p = doc.new_page(width=260, height=210)
                p.insert_text((16, 57), "Section [11] defines", fontsize=9)
                p.insert_text((16, 112), "Section [22] compares", fontsize=9)
                p.show_pdf_page(
                    pdf.Rect(104, 42 + offset, 163, 66 + offset),
                    marks,
                    0,
                    clip=pdf.Rect(68, 42, 127, 66),
                )
                return PageInk(p)

            src = draw(left, 0)
            self.assertTrue(src.source_formulas)
            self.assertIn(
                "公式位置待核对", [v.kind for v in _missing_formula_groups(src, draw(right, 55))]
            )

    def test_intact_formula_in_another_column_or_distant_sentence_is_flagged(self):
        with pdf.open() as marks, pdf.open() as srcdoc:
            clipped_sample(marks)

            def build(doc, dx, dy):
                page = doc.new_page(width=520, height=330)
                page.show_pdf_page(pdf.Rect(dx, dy, 240 + dx, 120 + dy), marks, 0)
                for left in (12, 275):
                    for y in (135, 150, 165):
                        page.insert_text((left, y), "A full line of text in this column.", fontsize=10)
                return PageInk(page)

            source = build(srcdoc, 0, 0)
            self.assertEqual(len(source.source_formulas), 1)
            for x, y, expected in [(20, 16, False), (265, 0, True), (10, 185, True)]:
                with self.subTest(x=x, y=y), pdf.open() as dst:
                    target = build(dst, x, y)
                    issues = list(_missing_formula_groups(source, target))
                    self.assertEqual("公式位置待核对" in [v.kind for v in issues], expected, issues)

    def test_single_call_single_empty_pair_and_lost_clause_are_checked_in_production(self):
        from utils.layout_audit import inspect_page

        with pdf.open() as srcdoc, pdf.open() as dst:
            page = srcdoc.new_page(width=310, height=130)
            font = pdf.Font("tiro")
            page.insert_font(fontname="Body", fontbuffer=font.buffer, set_simple=True)
            x = 12
            for s, script in [
                ("We define L", False),
                ("i", True),
                (" = f(x", False),
                ("i", True),
                (", y", False),
                ("i", True),
                (") + z", False),
                ("i", True),
                (" in this example.", False),
            ]:
                em = 7 if script else 10
                page.insert_text((x, 51.6 if script else 50), s, fontname="Body", fontsize=em)
                x += font.text_length(s, fontsize=em)
            source = PageInk(page)
            self.assertTrue(
                any("f(" in f.text and f.text.endswith("zi") for f in source.source_formulas)
            )
            output = dst.new_page(width=310, height=130)
            output.insert_text(
                (12, 50), "第一句给出定义，；公式已错位。", fontname="china-s", fontsize=9
            )
            output.insert_text((12, 68), "() = x y z.    [] = a b.", fontsize=10)
            issues = [v.kind for v in inspect_page(source, PageInk(output))]
            self.assertIn("正文混排公式", issues)
            self.assertIn("数学分句缺项", issues)
            self.assertEqual(issues.count("译侧公式字符离散"), 2)

    def test_tall_fraction_and_adjacent_prose_are_checked_on_the_saved_page(self):
        from utils.formula_clearance import KIND
        from utils.layout_repair import check_output

        with TemporaryDirectory() as folder:
            src = Path(folder, "source.pdf")
            with pdf.open() as original:
                clipped_sample(original)
                original.save(src)
            with compound_math.prepare_compound_math(str(src)) as (prepared, maps):
                restored = Path(folder, "source-glyph.pdf")
                shutil.copyfile(prepared, restored)
                finalize_inline_fonts([str(restored)], maps)
            for label, distance in (("crowded", 9.5), ("blocked", 9.5), ("clear", 29)):
                with self.subTest(label=label), pdf.open(restored) as doc:
                    p = doc[0]
                    alias = next(f[4] for f in p.get_fonts() if f[3] == "CMMICompound")
                    ref = doc.get_new_xref()
                    doc.update_object(ref, "<<>>")
                    doc.update_stream(ref, f"BT /{alias} 10 Tf 1 0 0 1 72 63 Tm <01> Tj ET".encode())
                    p.set_contents(ref)
                    p.insert_text((12, 57), "本行给出", fontname="china-s", fontsize=10)
                    p.insert_text(
                        (12, 57 + distance),
                        "下一行正文文本用于检查公式分母的位置",
                        fontname="china-s",
                        fontsize=10,
                    )
                    if label == "blocked":
                        p.draw_line((2, 66), (230, 66), width=0.5)
                    path = Path(folder, label + ".pdf")
                    doc.save(path)
                _, initial = check_output(src, path, repair=False)
                self.assertEqual(KIND in initial.get(1, []), label != "clear")
                if label == "crowded":
                    fixes, pending = check_output(src, path)
                    self.assertGreater(fixes, 0)
                    self.assertNotIn(KIND, pending.get(1, []))
                    self.assertNotIn(KIND, check_output(src, path, repair=False)[1].get(1, []))
                if label == "blocked":
                    self.assertIn(KIND, check_output(src, path)[1][1])

    def test_visible_scattering_is_reported_even_without_a_source_clip(self):
        with pdf.open() as original, pdf.open() as translated:
            src, dst = original.new_page(), translated.new_page()
            src.insert_text((20, 42), "Keep the operands with their functions.")
            dst.insert_text((20, 42), "The result is () + () Q a s.")
            self.assertFalse(PageInk(src).source_formulas)
            self.assertEqual(
                [v.kind for v in _scattered_formula_issues(PageInk(src), PageInk(dst))],
                ["译侧公式字符离散"],
            )
            src.insert_text((20, 82), "Literal example: () + () Q a s.")
            self.assertFalse(list(_scattered_formula_issues(PageInk(src), PageInk(dst))))

    def test_unknown_notation_moves_as_one_object_with_its_visible_rules(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp, "source.pdf")
            with pdf.open() as doc:
                clipped_sample(doc)
                doc.save(source)
            with pdf.open(source) as original:
                formulas = find_placed_formulas(original[0])
                self.assertEqual(len(formulas), 1)
                self.assertEqual(set(formulas[0].text), set("=JKk)"))
                self.assertEqual(len(formulas[0].paths), 2)
                with compound_math.prepare_compound_math(str(source)) as (marked, maps):
                    self.assertEqual(len(maps), 1)
                    restored = Path(tmp, "mono.pdf")
                    shutil.copyfile(marked, restored)
                    finalize_inline_fonts([str(restored)], maps)
                    with pdf.open(restored) as doc, pdf.open() as translated:
                        self.assertTrue(compound_math._same_ink(original[0], doc[0]))
                        page = translated.new_page(width=260, height=150)
                        page.show_pdf_page(pdf.Rect(10, 15, 250, 135), doc, 0)
                        src = PageInk(original[0])
                        self.assertFalse(list(_missing_formula_groups(src, PageInk(page))))
                        with pdf.open() as spread:
                            side = spread.new_page(width=520, height=150)
                            side.show_pdf_page(pdf.Rect(260, 0, 520, 150), translated, 0)
                            side.draw_rect((352.7, 70.8, 374.3, 72.5), color=None, fill=(1, 1, 1))
                            final = PageInk(page, final_view=lambda: (side, pdf.Point(260, 0)))
                            self.assertIn(
                                "独立排印公式",
                                [i.kind for i in _missing_formula_groups(src, final)],
                            )
                        # Leave ALL text and the reported draw operations present;
                        # actually cover only the fraction bar with opaque white.
                        page.draw_rect((92.7, 70.8, 114.3, 72.5), color=None, fill=(1, 1, 1))
                        self.assertIn(
                            "独立排印公式",
                            [i.kind for i in _missing_formula_groups(src, PageInk(page))],
                        )

    def test_a_clip_containing_two_lines_of_prose_is_not_a_formula(self):
        with pdf.open() as doc:
            p = doc.new_page(width=250, height=120)
            p.insert_font(fontname="B", fontbuffer=pdf.Font("tiro").buffer, set_simple=True)
            with_clip(
                doc,
                p,
                b"q 10 10 230 40 re W n BT /B 9 Tf 1 0 0 1 12 39 Tm "
                rb"(Measured results in the first group \(a\)) Tj "
                b"1 0 0 1 12 26 Tm (Another column contains values.) Tj ET Q",
            )
            self.assertFalse(find_placed_formulas(p))

    def test_wrapped_relation_preserves_scripts_and_surrounding_prose(self):
        with TemporaryDirectory() as tmp, pdf.open() as original:
            p = original.new_page(width=225, height=105)
            p.insert_font(fontname="B", fontbuffer=pdf.Font("tiro").buffer, set_simple=True)
            with_clip(
                original,
                p,
                rb"""
0.13 g BT /B 10 Tf 1.04 0 0 1 12 70 Tm (We update a value:  ) Tj
(Z) Tj /B 7 Tf 1.04 0 0 1 102 68.5 Tm (i) Tj
/B 10 Tf 1.04 0 0 1 105 70 Tm [(\(x\) = Z\(x,) -3] TJ
1.04 0 0 1 12 58 Tm (y\) + z; this term remains in the paragraph) Tj ET
""",
            )
            edge = p.get_texttrace()[-1]["chars"][-1][3][2]
            # A bibliographic superscript on the continuation line crosses the
            # space between lines. Its temporary baseline belongs to the prose.
            with_clip(original, p, f"BT /B 6 Tf 1 0 0 1 {edge:.3f} 61 Tm (27) Tj ET".encode())
            flows = find_flow_formulas(p, [])
            self.assertEqual(
                [f.text for f in flows if not isinstance(f, FlowNote)], ["Zi(x)=Z(x,", "y)+z"]
            )
            self.assertEqual(
                [(f.text, f.line_y) for f in flows if isinstance(f, FlowNote)], [("27", 47)]
            )
            src = Path(tmp, "source.pdf")
            original.save(src)
            with compound_math.prepare_compound_math(str(src)) as (marked, maps):
                self.assertEqual(len(maps), 3)
                with pdf.open(marked) as preview:
                    article = SimpleNamespace(cls=0, xyxy=(9, 16, 217, 85))
                    layout = SimpleNamespace(boxes=[article], names=["plain text"])
                    align_text_boxes(preview[0], layout)
                    self.assertEqual(layout.boxes, [article])
                    self.assertEqual(article.xyxy, (9, 16, 217, 85))
                target = Path(tmp, "mono.pdf")
                shutil.copyfile(marked, target)
                finalize_inline_fonts([str(target)], maps)
                with pdf.open(target) as result:
                    self.assertTrue(compound_math._same_ink(p, result[0]))
                    self.assertIn("this term remains", result[0].get_text())
                    self.assertFalse(list(_missing_formula_groups(PageInk(p), PageInk(result[0]))))

    def test_failed_new_round_trip_keeps_previous_fraction_protection(self):
        with TemporaryDirectory() as tmp, pdf.open() as doc:
            p = doc.new_page(width=200, height=90)
            p.insert_font(fontname="B", fontbuffer=pdf.Font("tiro").buffer, set_simple=True)
            p.insert_text((65, 38), "n", fontname="B", fontsize=8)
            p.draw_line((63, 40), (73, 40), width=0.45)
            p.insert_text((65, 47), "m", fontname="B", fontsize=8)
            src = Path(tmp, "ratio.pdf")
            doc.save(src)
            real = compound_math._unchanged_pages
            calls = []

            def reject_first(*args):
                calls.append(1)
                return set() if len(calls) == 1 else real(*args)

            with (
                patch.object(compound_math, "_unchanged_pages", reject_first),
                compound_math.prepare_compound_math(str(src)) as (_, maps),
            ):
                self.assertTrue(maps)
            self.assertEqual(len(calls), 2)

    def test_nested_uneditable_formula_is_not_cleared_by_rendering_just_its_adjacent_prose(self):
        from utils.formula_clearance import KIND
        from utils.layout_repair import check_output

        with TemporaryDirectory() as tmp, pdf.open() as original:
            clipped_sample(original)
            src = Path(tmp, "source.pdf")
            original.save(src)
            with compound_math.prepare_compound_math(str(src)) as (marked, maps):
                vector = Path(tmp, "typeset.pdf")
                shutil.copyfile(marked, vector)
                finalize_inline_fonts([str(vector)], maps)
            target = Path(tmp, "nested.pdf")
            with pdf.open(vector) as source, pdf.open() as d:
                page = d.new_page(width=240, height=120)
                page.show_pdf_page(page.rect, source, 0)
                page.insert_text(
                    (12, 66), "下一行文字接触嵌套公式中的分母。", fontname="china-s", fontsize=10
                )
                d.save(target)
            fixed, warnings = check_output(src, target)
            self.assertEqual(fixed, 0)
            self.assertIn(KIND, warnings[1])


if __name__ == "__main__":
    unittest.main()
