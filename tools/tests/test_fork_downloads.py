"""Check the files a fresh clone or a Zotero updater actually receives."""

import hashlib
import json
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from package_fork import DOCKER_FILES, RAW
from package_server import ROOT, allowed


class ForkDownloadsTests(unittest.TestCase):
    def test_stable_manifest_describes_the_forks_checked_in_plugin(self):
        package = json.loads((ROOT / "plugin/package.json").read_text(encoding="utf-8"))
        addon_id = package["config"]["addonID"]
        update, = json.loads((ROOT / "plugin/update.json").read_text(encoding="utf-8"))["addons"][addon_id]["updates"]
        label = f"d-{package['version']}"
        xpi = ROOT / f"{label}-zotero-pdf2zh.xpi"
        self.assertCountEqual(ROOT.glob("*.xpi"), [xpi])
        self.assertIn(f"[{xpi.name}]({RAW}/{xpi.name})", (ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(update["version"], f"{package['version']}.{package['forkRevision']}")
        self.assertGreater(int(package["forkRevision"]), 0)
        self.assertEqual(update["update_link"], f"{RAW}/{xpi.name}")
        self.assertEqual(update["update_hash"], "sha512:" + hashlib.sha512(xpi.read_bytes()).hexdigest())
        with zipfile.ZipFile(xpi) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["name"], f"d-Zotero PDF2zh ({label})")
            self.assertEqual(manifest["version"], update["version"])
            self.assertEqual(addon_id, "pdf2zh@guaguastandup.com")
            self.assertIn("zhaotingding", manifest["author"])
            self.assertIn(f'"version":"{label}"', archive.read("content/preferences.xhtml").decode())
            self.assertEqual(manifest["applications"]["zotero"]["id"], addon_id)
            self.assertEqual(manifest["applications"]["zotero"]["update_url"], RAW + "/plugin/update.json")
            self.assertIn(b"operation-progress-file-done-review", archive.read("content/scripts/pdf2zh.js"))

    def test_server_and_docker_downloads_contain_current_sources_only(self):
        tracked = subprocess.check_output(["git", "ls-files", "-z", "--", "server"], cwd=ROOT).decode().split("\0")
        expected = {name for name in tracked if name and allowed(name)}
        for name, members in (("server.zip", expected), ("docker.zip", {"docker/" + p for p in DOCKER_FILES})):
            with self.subTest(name=name), zipfile.ZipFile(ROOT / name) as archive:
                self.assertCountEqual(archive.namelist(), members)
                for member in members:
                    actual = archive.read(member)
                    source = (ROOT / member).read_bytes()
                    if member.endswith((".py", ".md", ".yaml", ".sh", ".ps1", ".bat", ".example", ".html", ".json", ".txt", "Dockerfile")):
                        actual = actual.replace(b"\r\n", b"\n")
                        source = source.replace(b"\r\n", b"\n")
                    self.assertEqual(hashlib.sha256(actual).digest(), hashlib.sha256(source).digest(), member)
