import os
import socket
import subprocess
import sys
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import replay_layout as replay


class ReplayTests(unittest.TestCase):
    def test_require_complete_math_fails_when_candidate_introduces_new_layout_warnings(self):
        sides = {
            k: {"warnings": {"mono": {1: ["已有提示"]}}, "empty_math_clauses": []}
            for k in ("baseline", "candidate")
        }
        page = {
            "source_page": 3,
            "baseline": {"overlapping_prose": 1, "LR_overlapping_prose": 0},
            "candidate": {"overlapping_prose": 1, "LR_overlapping_prose": 0},
        }
        report = {
            "sides": sides,
            "pages": [page],
            "source_side_mismatch_pages": [],
            "different_pages": [],
            "unresolved_formula_pages": [],
            "source_formula_groups": 2,
        }

        def code():
            report["regressions"] = replay.strict_regressions(report)
            return replay.exit_status(report, strict=True, identical=False)

        self.assertEqual(code(), 0)
        sides["candidate"]["warnings"]["mono"][1].append("分数线")
        self.assertEqual(code(), 1)
        self.assertEqual(report["regressions"]["new_layout_warnings"], [("mono", 1, "分数线")])
        sides["candidate"]["warnings"]["mono"][1].pop()
        page["candidate"]["LR_overlapping_prose"] = 1
        self.assertEqual(code(), 1)
        self.assertEqual(report["regressions"]["increased_prose_overlaps"], [("LR", 3)])
        self.assertEqual(replay.exit_status(report, strict=False, identical=True), 0)
        page["candidate"]["LR_overlapping_prose"] = 0
        page["baseline"]["overlap_boxes"] = [[5, 10, 60, 19]]
        page["candidate"]["overlap_boxes"] = [[7, 72, 61, 81]]
        self.assertEqual(code(), 1)
        self.assertEqual(report["regressions"]["increased_prose_overlaps"], [("mono", 3)])

    @unittest.skipUnless(find_spec("pymupdf"), "PDF run-time required")
    def test_lr_scattering_is_checked_when_source_and_mono_have_no_formula(self):
        import pymupdf as pdf

        with TemporaryDirectory() as tmp, pdf.open() as original:
            path = Path(tmp)
            p = original.new_page(width=230, height=100)
            p.insert_text((15, 42), "A short paragraph without mathematical notation.")
            sides = {}
            for side in ("baseline", "candidate"):
                directory = path / side
                directory.mkdir()
                sides[side] = {"files": {"mono": {"file": "mono.pdf"}, "LR": {"file": "dual.pdf"}}}
                with pdf.open() as translated, pdf.open() as spread:
                    t = translated.new_page(width=230, height=100)
                    t.insert_text((14, 42), "这里是译文。", fontname="china-s", fontsize=10)
                    translated.save(directory / "mono.pdf")
                    if side == "candidate":
                        t.insert_text((14, 69), "() = x y z", fontsize=11)
                    lr = spread.new_page(width=460, height=100)
                    lr.show_pdf_page(pdf.Rect(0, 0, 230, 100), translated, 0)
                    lr.show_pdf_page(pdf.Rect(230, 0, 460, 100), original, 0)
                    spread.save(directory / "dual.pdf")
            (row,) = replay.compare(path, original, [1], sides, replay.ROOT)
            self.assertEqual(row["source_groups"], 0)
            self.assertFalse(row["candidate"]["formula_issues"])
            self.assertFalse(row["baseline"]["LR_formula_issues"])
            self.assertEqual(row["candidate"]["LR_formula_issues"], {"译侧公式字符离散": 1})

    def test_physical_pages_are_sorted_unique_and_checked_before_expansion(self):
        self.assertEqual(replay.page_numbers(" 5, 2-4, 2 ", 5), [2, 3, 4, 5])
        self.assertEqual(replay.page_numbers("all", 2), [1, 2])
        for spec in ("0", "3-1", "2-999999999", "1,,2", "p3", ""):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                replay.page_numbers(spec, 5)

    def test_word_replacement_is_deterministic_and_preserves_engine_markers(self):
        text = "Given <style id='3'>the ratio {v7}</style> plus { v 12 }."
        a, b = replay.FixedProse(), replay.FixedProse()
        output = a.translate(text)
        self.assertNotEqual(text, output)
        self.assertEqual(output, b.translate(text))
        for marker in ("<style id='3'>", "{v7}", "</style>", "{ v 12 }"):
            self.assertEqual(output.count(marker), 1)
        with self.assertRaises(RuntimeError):
            a.llm_translate(text)

    def test_offline_guard_rejects_external_hosts_before_any_native_call(self):
        with (
            patch.object(socket, "getaddrinfo") as resolve,
            patch.object(socket.socket, "connect") as connect,
            patch.object(socket.socket, "connect_ex") as connect_ex,
            patch.dict(os.environ, {"HTTPS_PROXY": "http://localhost:9999"}),
        ):
            replay.offline_network()
            with self.assertRaises(OSError):
                socket.getaddrinfo("cdn.invalid", 443)
            resolve.assert_not_called()
            with socket.socket() as sock:
                with self.assertRaises(OSError):
                    sock.connect(("192.0.2.7", 443))
                with self.assertRaises(OSError):
                    sock.connect_ex(("192.0.2.7", 443))
                connect.assert_not_called()
                connect_ex.assert_not_called()
                sock.connect_ex(("127.0.0.1", 12345))
                connect_ex.assert_called_once()
            self.assertNotIn("HTTPS_PROXY", os.environ)

    def test_empty_math_slots_are_observed_before_the_translator_rewrites_prose(self):
        renderer = replay.FixedProse()
        intact = "With {v1} observations, {v2}; {v3}; this avoids bias."
        missing = "With {v1} observations, ; ; this avoids bias."
        for paragraph in (intact, missing, "Two adjacent delimiters: , ;"):
            renderer.translate(paragraph)
        self.assertEqual(renderer.empty_clauses, {missing})

    def test_checkout_uses_the_requested_git_object_and_only_server_sources(self):
        with TemporaryDirectory() as tmp:
            repo = Path(tmp, "source")
            repo.mkdir()

            def git(*args):
                return subprocess.check_output(["git", "-C", str(repo), *args]).decode().strip()

            git("init", "-q")
            (repo / "server").mkdir()
            file = repo / "server/code.py"
            file.write_text("reviewed\n", encoding="utf-8")
            (repo / "outside.txt").write_text("outside", encoding="utf-8")
            git("add", "--", "server/code.py", "outside.txt")
            git("-c", "user.name=Test", "-c", "user.email=example@invalid.example", "commit", "-qm", "fixture")
            file.write_text("local change\n", encoding="utf-8")
            (repo / "server/private.json").write_text("{}", encoding="utf-8")
            exported = Path(tmp, "replay")
            with patch.object(replay, "ROOT", repo):
                metadata = replay.snapshot("HEAD", exported)
            self.assertEqual(metadata["server_tree"], git("rev-parse", "HEAD:server"))
            self.assertEqual((exported / "server/code.py").read_text(), "reviewed\n")
            self.assertFalse((exported / "server/private.json").exists())
            self.assertFalse((exported / "outside.txt").exists())

    @unittest.skipUnless(find_spec("pymupdf"), "The demo source uses the PDF runtime")
    def test_demo_is_a_repeatable_source_and_outputs_get_separate_run_directories(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            first, second = folder / "first.pdf", folder / "second.pdf"
            replay.demo_pdf(first)
            replay.demo_pdf(second)
            self.assertEqual(replay.sha256_file(first), replay.sha256_file(second))
            a, _, info = replay.select_source(first, "1", folder / "runs")
            b, _, _ = replay.select_source(first, "all", folder / "runs")
            self.assertNotEqual(a, b)
            self.assertEqual(info["sha256"], replay.sha256_file(first))
            self.assertEqual(info["pages"], [1])
