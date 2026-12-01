"""Exercise word boundaries in overlapping detector boxes and in the emitted PDF."""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pymupdf as pdf

from utils.layout_audit import PageInk, _fraction_features, inspect_page


class ProseLayoutTests(unittest.TestCase):
    def test_duplicate_heading_uses_separator_before_the_first_body_word(self):
        from utils.text_layout import align_text_boxes

        with pdf.open() as doc:
            page = doc.new_page(width=270, height=145)
            page.insert_text((35, 50), "Results on the held out data", fontname="hebo", fontsize=10)
            page.insert_text((35, 61), "To evaluate our method, we compare all systems.", fontsize=9)
            heading = SimpleNamespace(xyxy=np.asarray([34, 40, 151, 52.9]), cls=0)
            duplicate = SimpleNamespace(xyxy=np.asarray([34, 40, 167, 53.2]), cls=0)
            body = SimpleNamespace(xyxy=np.asarray([34, 54.8, 251, 100]), cls=1)
            layout = SimpleNamespace(boxes=[heading, duplicate, body], names={0: "title", 1: "plain text"})
            align_text_boxes(page, layout)
            self.assertEqual(len(layout.boxes), 2)
            self.assertGreater(body.xyxy[1] - heading.xyxy[3], 1)
            self.assertLess(body.xyxy[1], 54.8)
            self.assertGreaterEqual(heading.xyxy[2], 167)

    def test_two_translated_lines_at_the_same_baseline_are_reported(self):
        with pdf.open() as source, pdf.open() as output:
            original = source.new_page()
            placed = output.new_page()
            original.insert_text((22, 70), "This paragraph has an intact first line.", fontsize=10)
            placed.insert_text((22, 70), "这些结果支持这个结论", fontsize=10, fontname="china-s")
            placed.insert_text((31, 72), "这是第二个重叠的译文", fontsize=10, fontname="china-s")
            self.assertIn("译侧正文叠印", [v.kind for v in inspect_page(PageInk(original), PageInk(placed))])

    def test_managed_engine_runs_filter_in_its_selected_python_and_keeps_cli_options(
        self,
    ):
        from utils import execute

        with TemporaryDirectory() as folder:
            interpreter = Path(folder, Path(sys.executable).name)
            interpreter.touch()
            cli_args = ["paper.pdf", "--pages", "4"]
            manager = Mock()
            manager.get_command_and_env.return_value = (
                [str(interpreter), "-u", "-m", "pdf2zh_next", *cli_args],
                {},
            )
            exec_name = (
                "_execute_with_inherit"
                if sys.platform == "win32"
                else "_execute_with_pty"
            )
            with patch.object(execute, exec_name) as run:
                execute.execute_with_progress(
                    ["pdf2zh_next", *cli_args],
                    None,
                    SimpleNamespace(enable_venv=True),
                    manager,
                )
            actual = run.call_args.args[0]
            self.assertEqual(actual[:2], [str(interpreter), "-u"])
            self.assertEqual(
                Path(actual[2]), Path(execute.__file__).with_name("text_layout.py")
            )
            self.assertEqual(actual[3:], cli_args)

    def test_citation_and_footnote_marker_do_not_make_the_separator_a_fraction(self):
        with pdf.open() as doc:
            page = doc.new_page(width=250, height=130)
            page.insert_text(
                (18, 73), "The 2020 estimate depends on sampling.", fontsize=10
            )
            page.insert_text((24, 84), "1", fontsize=6)
            page.insert_text(
                (28, 88), "Several results continue on this line.", fontsize=9
            )
            end = 28 + pdf.get_text_length("Several results cont", fontsize=9)
            page.draw_line((18, 79), (end, 79), width=0.45)
            ink = PageInk(page)
            self.assertIsNone(_fraction_features(ink, ink.bars[0]))

    def test_only_duplicate_text_box_that_splits_a_word_is_removed(self):
        from utils.text_layout import align_text_boxes

        with pdf.open() as doc:
            page = doc.new_page(width=250, height=120)
            page.insert_text(
                (20, 40), "Several independent results agree.", fontsize=10
            )
            page.insert_text((20, 52), "Both estimates are bounded.", fontsize=10)

            def box(coords, cls=0):
                return SimpleNamespace(xyxy=coords, cls=cls)

            outer = box((18, 29, 180, 55))
            cut = box((32, 30, 177, 54))
            caption = box(cut.xyxy, cls=1)
            column = box((80, 30, 176, 54))
            other_line = box((18, 40, 180, 55))
            whitespace = box((18, 30, 177, 54))
            boxes = [cut, caption, column, outer, other_line, whitespace]
            layout = SimpleNamespace(
                boxes=boxes, names={0: "plain text", 1: "figure_caption"}
            )
            align_text_boxes(page, layout)
            self.assertEqual(
                layout.boxes, [caption, column, outer, other_line, whitespace]
            )

    def test_a_partial_original_word_at_the_start_of_chinese_is_reported(self):
        with pdf.open() as src, pdf.open() as dst:
            a, b = src.new_page(), dst.new_page()
            for page in (a, b):
                page.insert_text((35, 80), "Python", fontsize=10)
            a.insert_text((35, 52), "provided examples", fontsize=10)
            b.insert_text((35, 52), "provi", fontsize=10)
            x = 35 + pdf.get_text_length("provi", fontsize=10)
            b.insert_text((x, 52), "给定", fontname="china-s", fontsize=10)
            b.insert_text((70, 80), "程序", fontname="china-s", fontsize=10)
            issues = inspect_page(PageInk(a), PageInk(b))
            self.assertEqual([v.kind for v in issues], ["正文单词截断"])
            self.assertFalse(issues[0].repairable)
            self.assertEqual(inspect_page(PageInk(a), PageInk(a)), [])
