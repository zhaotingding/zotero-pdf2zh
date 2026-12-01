import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf as pdf

from utils.layout_audit import PageInk, inspect_page
from utils.layout_repair import check_output


class ScoreTableTests(unittest.TestCase):
    def test_numeric_footnotes_in_a_table_with_plain_headers(self):
        with pdf.open() as source, pdf.open() as translated:
            for doc, flatten in [(source, False), (translated, True)]:
                page = doc.new_page(width=230, height=130)
                for y in (24, 49, 73):
                    page.draw_line((10, y), (220, y), width=0.55)
                for x, title, value in [(77, "Small", "5.2"), (150, "Large", "8.3")]:
                    page.insert_text((x, 42), title, fontsize=9)
                    page.insert_text((x, 65), value, fontsize=10)
                    page.insert_text(
                        (x + 16, 65 if flatten else 61),
                        "c",
                        fontsize=9 if flatten else 7,
                    )

            def scores():
                return [
                    v
                    for v in inspect_page(PageInk(source[0]), PageInk(translated[0]))
                    if v.kind == "数值与脚标"
                ]

            self.assertTrue(scores()[0].repairable)
            translated[0].insert_text((104, 65), "other", fontsize=7)
            self.assertFalse(scores()[0].repairable)

    def test_translated_directions_center_over_their_scores_and_footnotes_stay_raised(
        self,
    ):
        with TemporaryDirectory() as folder:
            source, out = (
                Path(folder, name) for name in ("source.pdf", "output.mono.pdf")
            )
            for path, translated in [(source, False), (out, True)]:
                with pdf.open() as doc:
                    p = doc.new_page(width=360, height=180)
                    for y in [28, 51, 76, 98]:
                        p.draw_line((12, y), (341, y), width=0.6)
                    p.insert_text(
                        (15, 44),
                        "设置" if translated else "Setting",
                        fontname="china-s" if translated else "helv",
                        fontsize=9,
                    )
                    for j, (en, zh, num, mark) in enumerate(
                        [
                            ("En→Fr", "英→法", "21.7", "a"),
                            ("Fr→De", "法→德", "36.5", "b"),
                            ("De→En", "德→英", "42.3", "c"),
                        ]
                    ):
                        x = 106 + j * 82
                        p.insert_text(
                            (106 + j * 39 if translated else x, 44),
                            zh if translated else en,
                            fontname="china-s",
                            fontsize=10,
                        )
                        if translated:
                            p.insert_text(
                                (x + 4, 62),
                                num + " " + mark,
                                fontname="helv",
                                fontsize=7,
                            )
                        else:
                            p.insert_text(
                                (x + 4, 68), num, fontname="helv", fontsize=10
                            )
                            p.insert_text(
                                (x + 25, 64), mark, fontname="heit", fontsize=7
                            )
                        p.insert_text((x + 4, 89), "22.2", fontsize=10)
                    p.insert_text(
                        (15, 67),
                        "基线" if translated else "Base",
                        fontname="china-s" if translated else "helv",
                        fontsize=9,
                    )
                    p.insert_text((12, 119), "Table 3. Scores", fontsize=9)
                    doc.save(path)
            with pdf.open(source) as a, pdf.open(out) as b:
                self.assertEqual(
                    {v.kind for v in inspect_page(PageInk(a[0]), PageInk(b[0]))},
                    {"表头列对齐", "数值与脚标"},
                )
            count, warnings = check_output(source, out)
            self.assertEqual((count, warnings), (2, {}))
            self.assertEqual(check_output(source, out, repair=False), (0, {}))
            with pdf.open(source) as a, pdf.open(out) as b:
                self.assertIn("基线", b[0].get_text())
                self.assertEqual(
                    a[0].get_pixmap(clip=pdf.Rect(100, 52, 329, 75)).digest,
                    b[0].get_pixmap(clip=pdf.Rect(100, 52, 329, 75)).digest,
                )
