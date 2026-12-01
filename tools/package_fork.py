"""Prepare the reviewed main branch's three downloads and Zotero update manifest."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from package_server import ROOT, build

RAW = "https://raw.githubusercontent.com/zhaotingding/zotero-pdf2zh/main"
DOCKER_FILES = ("Dockerfile", "engine-entry.sh", "docker-compose.yaml", "update.sh", "update.ps1", "README.md")


def prepare(root):
    root = Path(root)
    pkg = json.loads((root / "plugin/package.json").read_text(encoding="utf-8"))
    version = pkg["version"]
    server = (root / "server/server.py").read_text(encoding="utf-8")
    if not re.search(rf'^__version__\s*=\s*["\']{re.escape(version)}["\']', server, re.M):
        raise ValueError("Plugin and Server versions must match")
    folder = root / "plugin/build"
    name = f"d-{version}-zotero-pdf2zh.xpi"
    xpi = folder / name
    zotero_version = f"{version}.{pkg['forkRevision']}"
    addon_id = pkg["config"]["addonID"]
    with zipfile.ZipFile(xpi) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    app = manifest["applications"]["zotero"]
    updates = json.loads((folder / "update.json").read_text(encoding="utf-8"))
    update, = updates["addons"][addon_id]["updates"]
    if (app["id"] != addon_id or app["update_url"] != f"{RAW}/plugin/update.json"
            or manifest["name"] != f"{pkg['config']['addonName']} (d-{version})"
            or manifest["version"] != zotero_version or update["version"] != zotero_version
            or update["update_link"] != f"{RAW}/{name}"
            or update["update_hash"] != "sha512:" + hashlib.sha512(xpi.read_bytes()).hexdigest()):
        raise ValueError("Rebuild the personal XPI and its matching update manifest first")
    # Build all files from explicit inputs before replacing any checked-in download.
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        staged = Path(scratch)
        build(root, staged / "server.zip")
        with zipfile.ZipFile(staged / "docker.zip", "w", zipfile.ZIP_DEFLATED) as archive:
            for item in DOCKER_FILES:
                info = zipfile.ZipInfo("docker/" + item)
                info.create_system = 3
                info.external_attr = (0o100755 if item.endswith(".sh") else 0o100644) << 16
                archive.writestr(info, (root / "docker" / item).read_bytes(), zipfile.ZIP_DEFLATED)
        shutil.copyfile(xpi, staged / name)
        shutil.copyfile(folder / "update.json", staged / "update.json")
        for item in ("server.zip", "docker.zip", name):
            os.replace(staged / item, root / item)
        os.replace(staged / "update.json", root / "plugin/update.json")


if __name__ == "__main__":
    prepare(ROOT)
