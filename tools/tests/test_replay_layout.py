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
