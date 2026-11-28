"""Independent baseline checks on real painted glyphs in finished translations."""

import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pymupdf as pdf
from utils.layout_repair import check_output


def variables(
    path,
    offsets,
    *,
    translated=False,
    scale=1,
    face="tiit",
    symbol="g",
    word=False,
    gap=7,
):
    with pdf.open() as doc:
        page = doc.new_page(width=330, height=220)
        page.insert_text(
            (20, 32),
            "我们测量了响应" if translated else "The estimate uses",
            fontname="china-s" if translated else "helv",
            fontsize=11,
        )
        for i, offset in enumerate(offsets):
            x = 46 + 63 * translated
            y = 68 + 42 * i + 15 * translated
            page.insert_text(
                (x, y), "box" if word else "x", fontname=face, fontsize=12 * scale
            )
            w = pdf.get_text_length("box", fontname=face, fontsize=12) if word else gap
            page.insert_text(
                (x + w * scale, y + offset * scale),
                symbol,
                fontname=face,
                fontsize=8 * scale,
            )
        doc.save(path)


class InlineScriptAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = Path(self.tmp.name, "source.pdf")
        self.out = Path(self.tmp.name, "out.pdf")

    def test_flattened_or_inverted_subscripts_and_superscripts_are_reported(self):
        for src_y, bad_y, symbol, face in [
            (5, 0, "g", "tiit"),
            (-5, 0, "2", "helv"),
            (-5, 5, "t", "tibo"),
        ]:
            with self.subTest(src_y=src_y, bad_y=bad_y):
                variables(self.src, [src_y], symbol=symbol, face=face)
                variables(
                    self.out,
                    [bad_y],
                    translated=True,
                    scale=0.82,
                    symbol=symbol,
                    face=face,
                )
                digest = sha256(self.out.read_bytes()).digest()
                for repair in (True, False):
                    self.assertEqual(
                        check_output(self.src, self.out, repair=repair),
                        (0, {1: ["行内上下标位置"]}),
                    )
                self.assertEqual(sha256(self.out.read_bytes()).digest(), digest)

    def test_correct_reflow_and_distinct_instances_of_the_same_variable(self):
        variables(self.src, [5, -5, 5])
        variables(self.out, [-5, 5, 5], translated=True, scale=1.17)
        self.assertEqual(check_output(self.src, self.out), (0, {}))
        variables(self.out, [-5, 5, 0], translated=True, scale=1.17)
        self.assertEqual(check_output(self.src, self.out), (0, {1: ["行内上下标位置"]}))

    def test_word_ending_with_a_footnote_is_not_a_math_variable(self):
        variables(self.src, [-5], symbol="1", word=True)
        variables(self.out, [0], symbol="1", translated=True, word=True)
        self.assertEqual(check_output(self.src, self.out), (0, {}))

    def test_extra_ambiguous_candidates_report_an_unverified_relation(self):
        from utils.layout_audit import PageInk, inspect_page

        variables(self.src, [5])
        variables(self.out, [0, 0], translated=True)
        with pdf.open(self.src) as a, pdf.open(self.out) as b:
            (issue,) = [
                v
                for v in inspect_page(PageInk(a[0]), PageInk(b[0]))
                if v.kind == "行内上下标位置"
            ]
            self.assertFalse(issue.repairable)
            self.assertIsNone(issue.destination)
            self.assertIn("多个同形候选", issue.detail)

    def test_dense_repetitions_are_reviewed_without_allocating_an_unbounded_matrix(
        self,
    ):
        variables(self.src, [5, 5, 5])
        variables(self.out, [5, 5, 5], translated=True)
        with patch("utils.inline_script_audit._MAX_PAIR_MATCHES", 6):
            self.assertEqual(
                check_output(self.src, self.out), (0, {1: ["行内上下标位置"]})
            )

    def test_shifted_sideways_or_too_high_after_font_substitution(self):
        variables(self.src, [-4], symbol="2")
        for offset, gap in ((-4, 12), (-10, 7)):
            with self.subTest(offset=offset, gap=gap):
                variables(
                    self.out,
                    [offset],
                    translated=True,
                    face="heit",
                    symbol="2",
                    gap=gap,
                )
                self.assertEqual(
                    check_output(self.src, self.out), (0, {1: ["行内上下标位置"]})
                )
