"""Compare PDF2zh layout from two local Git revisions using deterministic offline text."""

import argparse
import hashlib
import ipaddress
import json
import multiprocessing
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import ExitStack
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
DPI = 144
MARKUP = re.compile(r"(\{\s*v\s*\d+\s*\}|<[^<>]*>)")
LATIN = re.compile(r"[A-Za-z]{2,}")
PROSE = "研究结果在相关实验设置中得到验证具体过程如图所示"
ENGINE_OPTIONS = {
    "enhance_compatibility": True, "auto_enable_ocr_workaround": True,
    "auto_extract_glossary": False, "save_auto_extracted_glossary": False,
    "pool_max_workers": 2, "qps": 2,
}


class FixedProse:
    """Replace Latin words without touching the engine's formula and style placeholders."""

    name = model = "fixed-prose-v1"
    lang_in, lang_out = "en", "zh-CN"

    def __init__(self):
        self.calls = 0
        self.empty_clauses = set()

    def do_llm_translate(self, text, **kwargs):
        raise NotImplementedError  # BabelDOC probes this to select its ordinary text callback.

    def llm_translate(self, text, **kwargs):
        raise RuntimeError("An LLM callback is not part of an offline replay")

    def get_formular_placeholder(self, slot):
        return f"{{v{slot}}}", rf"\{{\s*v\s*{slot}\s*\}}"

    def get_rich_text_left_placeholder(self, slot):
        return f"<style id='{slot}'>", rf"<\s*style\s*id\s*=\s*'{slot}'\s*>"

    def get_rich_text_right_placeholder(self, slot):
        return "</style>", r"<\s*/\s*style\s*>"

    def translate(self, text, **kwargs):
        self.calls += 1
        # A renderer can preserve every glyph but place several expressions in
        # one placeholder before a prose word. The now empty clauses expose it
        # at the callback boundary, before any language model can smooth it over.
        if re.search(r"\{\s*v\s*\d+\s*\}", text) and re.search(r"[,;，；]\s*[,;，；]", text):
            self.empty_clauses.add(text)

        def word(match):
            value = match[0].lower()
            start = sum(map(ord, value)) % len(PROSE)
            return (PROSE + PROSE)[start : start + min(6, (len(value) + 2) // 3)]

        return "".join(
            part if i % 2 else LATIN.sub(word, part)
            for i, part in enumerate(MARKUP.split(text))
        )


def offline_network():
    # Windows asyncio uses a loopback socket pair. Block external names before DNS
    # and IP connections before connect(), including asset-download fallbacks.
    def local(host):
        if host in (None, "", "localhost", b"localhost"):
            return True
        try:
            if isinstance(host, bytes):
                host = host.decode("ascii")
            return ipaddress.ip_address(host).is_loopback
        except (UnicodeError, ValueError):
            return False

    resolve = socket.getaddrinfo

    def getaddrinfo(host, *args, **kwargs):
        if not local(host):
            raise OSError("Offline replay: external DNS is disabled; check cached BabelDOC assets")
        return resolve(host, *args, **kwargs)

    def guard(native):
        def connect(sock, addr):
            if sock.family in (socket.AF_INET, socket.AF_INET6) and not local(addr[0]):
                raise OSError("Offline replay: external connections are disabled")
            return native(sock, addr)
        return connect

    socket.getaddrinfo = getaddrinfo
    socket.socket.connect = guard(socket.socket.connect)
    socket.socket.connect_ex = guard(socket.socket.connect_ex)
    for key in list(os.environ):
        if key.lower() in {"http_proxy", "https_proxy", "all_proxy"}:
            del os.environ[key]
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "*"


def page_numbers(spec, total):
    if total < 1:
        raise ValueError("The input PDF contains no pages")
    if spec.strip().lower() == "all":
        return list(range(1, total + 1))
    pages = set()
    for part in spec.split(","):
        match = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", part)
        if not match:
            raise ValueError(f"Invalid page selection: {part!r}")
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= total:
            raise ValueError(f"Page range {part!r} is outside 1..{total} or reversed")
        pages.update(range(first, last + 1))
    return sorted(pages)


def sha256_file(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def demo_pdf(path):
    """Synthetic source with separate paint runs, reproducible without any paper library."""
    import pymupdf as pdf

    with pdf.open() as doc:
        page = doc.new_page(width=440, height=240)
        font = pdf.Font("tiro")
        page.insert_font(fontname="Body", fontbuffer=font.buffer, set_simple=True)
        page.insert_text((20, 32), "Preserving the final term of an expression", fontname="Body", fontsize=15)
        for index, expression in enumerate(("F(x)=g(y)+h(z)", "F(x)=g(y)/(h(z)-k(w))", "p(a|s)*h(z)")):
            y = 75 + 42 * index
            page.insert_text((20, y), "We consider", fontname="Body", fontsize=10)
            letters = []
            x = 80
            for char in expression:
                letters.append((x, char))
                x += font.text_length(char, fontsize=10) + 0.25
            for x_pos, char in sorted(letters, key=lambda item: item[1].isalpha()):
                page.insert_text((x_pos, y), char, fontname="Body", fontsize=10)
            page.insert_text((x + 8, y), "in the following example.", fontname="Body", fontsize=10)
        doc.save(path, garbage=2, deflate=True, no_new_id=True)


def snapshot(ref, folder):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(ROOT), *args],
                                       env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})

    obj = git("rev-parse", "--verify", "--end-of-options", ref + "^{}").decode().strip()
    tree = git("rev-parse", "--verify", obj + ":server").decode().strip()
    # Export only tracked server sources. No checkout, fetch, live Zotero profile or API config.
    with ZipFile(BytesIO(git("archive", "--format=zip", obj, "--", "server"))) as archive:
        archive.extractall(folder)
    return {"ref": ref, "object": obj, "server_tree": tree}


def child(action, *args, script=None):
    runner = script or Path(__file__).resolve()
    subprocess.run([sys.executable, "-B", str(runner), action, *map(str, args)], check=True)


def run_engine(source, output, work, layout):
    from babeldoc.docvision.base_doclayout import DocLayoutModel
    from babeldoc.format.pdf.high_level import translate
    from babeldoc.format.pdf.translation_config import (
        TranslationConfig,
        WatermarkOutputMode,
    )
    from utils.text_layout import align_text_boxes

    renderer = FixedProse()
    model = DocLayoutModel.load_available()
    native_layout = model.handle_document

    def aligned(pages, document, *args, **kwargs):
        for page, boxes in native_layout(pages, document, *args, **kwargs):
            align_text_boxes(document[page.page_number], boxes)
            yield page, boxes

    model.handle_document = aligned
    settings = TranslationConfig(
        renderer, source, "en", "zh-CN", model,
        output_dir=output, working_dir=work / "engine", no_dual=layout == "mono",
        use_rich_pbar=False, watermark_output_mode=WatermarkOutputMode.NoWatermark, **ENGINE_OPTIONS,
    )
    result = translate(settings)
    paths = {"mono": str(result.mono_pdf_path)}
    if layout == "lr":
        paths["LR"] = str(result.dual_pdf_path)
    write_json(work / "engine.json", {"paths": paths, "calls": renderer.calls,
                                      "empty_math_clauses": sorted(renderer.empty_clauses)})


def run_backend(checkout, source, output, work, layout):
    from server import PDFTranslator

    def native(prepared, _config, _task=None):
        # Production launches the engine in a child process. Windows must release
        # its PDF handles before the preprocessing contexts remove temporary files.
        child("_engine", checkout, prepared, output, work, layout)
        return list(json.loads((work / "engine.json").read_bytes())["paths"].values())

    config = SimpleNamespace(
        skip_last_pages=0, dual_mode="LR", no_dual=layout == "mono",
        trans_first=False, enhance_compatibility=ENGINE_OPTIONS["enhance_compatibility"],
        sourceLang="en", targetLang="zh-CN",
    )
    backend = PDFTranslator(SimpleNamespace(enable_venv=False))
    try:
        backend._run_pdf2zh_next = native
        delivered = backend.translate_pdf_next(str(source), config)
    finally:
        backend.jobs.shutdown()
        backend.wenyi.close()

    engine = json.loads((work / "engine.json").read_bytes())
    if set(delivered) != set(engine["paths"].values()):
        raise RuntimeError("Returned files did not match the requested engine outputs")
    result = {
        kind: {"file": Path(path).name, "sha256": sha256_file(path)}
        for kind, path in engine["paths"].items()
    }
    write_json(work / "backend.json", {
        "files": result, "fixed_text_calls": engine["calls"], "warnings": config.layout_warnings,
        "empty_math_clauses": engine["empty_math_clauses"],
    })


def page_signature(page):
    pix = page.get_pixmap(dpi=DPI, alpha=False, annots=False)
    return {
        "size": [pix.width, pix.height], "pixels": hashlib.sha256(pix.samples).hexdigest(),
        "text": hashlib.sha256(page.get_text().encode("utf-8")).hexdigest(),
    }


def compare(run, source, numbers, sides, candidate_checkout):
    import pymupdf as pdf

    # Both sets of output PDFs are measured with the SAME candidate-side checker.
    sys.path.insert(0, str(candidate_checkout / "server"))
    from utils import layout_audit
    from utils.layout_audit import PageInk, _missing_formula_groups, _overlapping_prose
    from utils.layout_repair import _page_slot, _run_page
    from utils.visual_math import find_visual_formulas

    rows = []
    with ExitStack() as stack:
        outputs = {
            (side, kind): stack.enter_context(pdf.open(run / side / meta["file"]))
            for side, info in sides.items() for kind, meta in info["files"].items()
        }
        if any(len(doc) != len(numbers) for doc in outputs.values()):
            raise ValueError("Output pages cannot be mapped to the selected source pages")
        for i, number in enumerate(numbers):
            src = source[i]
            row = {"source_page": number, "layouts": {}}
            for kind in sides["candidate"]["files"]:
                entries = {side: page_signature(outputs[side, kind][i]) for side in sides}
                old, new = entries["baseline"], entries["candidate"]
                entries["pixels_equal"] = old["size"] == new["size"] and old["pixels"] == new["pixels"]
                entries["text_equal"] = old["text"] == new["text"]
                if kind == "LR":  # Enhanced compatibility puts the source on the right.
                    source_text = "".join(src.get_text().split())
                    for side in sides:
                        page = outputs[side, kind][i]
                        x = page.rect.width - src.rect.width
                        y = (page.rect.height - src.rect.height) / 2
                        clip = pdf.Rect(x, y, x + src.rect.width, y + src.rect.height)
                        entries[side]["source_side_text_equal"] = "".join(page.get_text(clip=clip).split()) == source_text
                row["layouts"][kind] = entries
            if src.rotation or src.cropbox != src.rect:
                row["geometry_skipped"] = "Source page has rotated or cropped coordinates"
                rows.append(row)
                continue
            src_ink = PageInk(src)
            formulas = src_ink.source_formulas if hasattr(src_ink, "source_formulas") else find_visual_formulas(src)
            row["source_groups"] = len(formulas)
            row["source_formulas"] = [
                {"text": f.text, "box": [round(v, 3) for v in f.box],
                 "evidence": type(f).__name__,
                 "boundary_warning": getattr(f, "boundary_warning", "")} for f in formulas
            ]
            for side in sides:
                page = outputs[side, "mono"][i]
                dst_ink = PageInk(page)
                problems = list(_missing_formula_groups(src_ink, dst_ink)) if formulas else []
                if hasattr(layout_audit, "_scattered_formula_issues"):
                    problems.extend(layout_audit._scattered_formula_issues(src_ink, dst_ink))
                gaps = []
                if hasattr(layout_audit, "_empty_clause_issues"):
                    problems.extend(layout_audit._empty_clause_issues(src_ink, dst_ink))
                    contacts=layout_audit.formula_clearance.measure(dst_ink,metrics=gaps)
                    problems.extend(layout_audit.Issue(layout_audit.formula_clearance.KIND,c.area)
                                    for c in contacts)
                overlaps = list(_overlapping_prose(page))
                row[side] = {
                    "formula_issues": dict(Counter(issue.kind for issue in problems)),
                    "formula_issue_boxes": [
                        {"kind": i.kind, "box": [round(v, 3) for v in i.box]} for i in problems
                    ],
                    "overlapping_prose": len(overlaps),
                    "overlap_boxes": [[round(v, 3) for v in i.box] for i in overlaps],
                    "line_clearance": gaps,
                    "min_ink_gap_pt": min((g["ink_gap_pt"] for g in gaps),default=None),
                }
                if (side, "LR") in outputs:
                    dual = outputs[side, "LR"]
                    slot = _page_slot(dual, i, src, "LR", True)
                    if slot is None:
                        row[side]["LR_formula_issues"] = {"未能定位双语译侧": 1}
                        continue
                    # Read the translated Form and verify its ink in the final
                    # spread. The original half must never be a positive witness.
                    issues, _, _ = _run_page(dual, source, i, src_ink, slot, False, "en", "zh-CN")
                    lr_overlaps = [v.box for v in issues if v.kind == "译侧正文叠印"]
                    row[side]["LR_overlapping_prose"] = len(lr_overlaps)
                    row[side]["LR_overlap_boxes"] = [[round(x, 3) for x in box] for box in lr_overlaps]
                    row[side]["LR_formula_issues"] = dict(
                        Counter(
                            issue.kind
                            for issue in issues
                            if issue.kind
                            in {
                                "行内公式整体",
                                "行内公式边界",
                                "独立排印公式",
                                "正文混排公式",
                                "译侧公式字符离散",
                                "公式位置待核对",
                                "数学分句缺项",
                                "公式与邻行重叠",
                            }
                        )
                    )
            rows.append(row)
    return rows


def strict_regressions(report):
    """Compare warnings by layout, physical page and category, including unchanged-output defects."""

    def warning_keys(side):
        return {
            (layout, int(page), kind)
            for layout, pages in side["warnings"].items()
            for page, kinds in pages.items()
            for kind in kinds
        }

    sides = report["sides"]
    warnings = sorted(warning_keys(sides["candidate"]) - warning_keys(sides["baseline"]))
    overlaps = []
    for row in report["pages"]:
        if row.get("geometry_skipped"):
            continue
        for layout, key in (("mono", "overlapping_prose"), ("LR", "LR_overlapping_prose")):
            box_key = "LR_overlap_boxes" if layout == "LR" else "overlap_boxes"
            old = list(row["baseline"].get(box_key, ()))
            added = row["candidate"].get(key, 0) > row["baseline"].get(key, 0)
            for x0, y0, x1, y1 in row["candidate"].get(box_key, ()):
                # 同页旧叠印消失且别处新出现时，单比较数量会把两处抵消。
                match = next(
                    (
                        i
                        for i, (a, b, c, d) in enumerate(old)
                        if min(c, x1) - max(a, x0) >= 0.5 * min(x1 - x0, c - a)
                        and abs((b + d - y0 - y1) / 2) <= max(1.0, 0.5 * max(d - b, y1 - y0))
                    ),
                    None,
                )
                if match is None:
                    added = True
                    break
                old.pop(match)
            if added:
                overlaps.append((layout, row["source_page"]))
    return {"new_layout_warnings": warnings, "increased_prose_overlaps": overlaps}


def exit_status(report, *, strict, identical):
    return int(
        bool(
            report["source_side_mismatch_pages"]
            or identical
            and report["different_pages"]
            or strict
            and (
                report["unresolved_formula_pages"]
                or not report["source_formula_groups"]
                or report["sides"]["candidate"]["empty_math_clauses"]
                or any(report["regressions"].values())
            )
        )
    )


def select_source(path, page_spec, output_root):
    import pymupdf as pdf

    fingerprint = sha256_file(path)
    with pdf.open(path) as original:
        numbers = page_numbers(page_spec, len(original))
        output_root.mkdir(parents=True, exist_ok=True)
        run = Path(tempfile.mkdtemp(prefix=path.stem[:48].rstrip() + "-", dir=output_root.resolve()))
        print(f"Replay output: {run}", flush=True)
        source = run / "source.pdf"
        original.select([n - 1 for n in numbers])
        original.save(source, garbage=2, deflate=True, no_new_id=True)
    if sha256_file(path) != fingerprint:
        raise ValueError("The source PDF changed while its pages were being selected")
    return run, source, {"name": path.name, "sha256": fingerprint, "pages": numbers,
                         "selected_pdf_sha256": sha256_file(source)}


def replay(args):
    import pymupdf as pdf

    report = {
        "fixture": {"name": FixedProse.name, "script_sha256": sha256_file(__file__),
                    "dpi": DPI, "layout": args.layout, "engine_options": ENGINE_OPTIONS},
        "versions": {"python": sys.version.split()[0], **{
            name: version(name) for name in ("pdf2zh-next", "BabelDOC", "PyMuPDF")
        }},
        "sides": {},
    }
    with tempfile.TemporaryDirectory(prefix="pdf2zh-replay-") as temp:
        runner = Path(temp) / "replay_layout.py"
        shutil.copyfile(__file__, runner)
        if sha256_file(runner) != report["fixture"]["script_sha256"]:
            raise ValueError("The replay script changed before the snapshots were ready")
        path = args.pdf
        if args.demo:
            path = Path(temp) / "formula-tail-demo.pdf"
            demo_pdf(path)
        run, source, report["input"] = select_source(path, args.pages, args.out)
        numbers = report["input"]["pages"]
        for side, ref in (("baseline", args.baseline), ("candidate", args.candidate)):
            report["sides"][side] = snapshot(ref, Path(temp) / side / "checkout")
        for side, metadata in report["sides"].items():
            private = Path(temp) / side
            checkout, output = private / "checkout", run / side
            output.mkdir()
            print(f"{side}: {metadata['object']}", flush=True)
            child("_backend", checkout, source, output, private, args.layout, script=runner)
            data = json.loads((private / "backend.json").read_bytes())
            # Server warnings use selected-page indexes. Expose original physical pages.
            data["warnings"] = {
                layout: {numbers[int(i) - 1]: kinds for i, kinds in notes.items()}
                for layout, notes in data["warnings"].items()
            }
            metadata.update(data)
        with pdf.open(source) as selected:
            report["pages"] = compare(run, selected, numbers, report["sides"], Path(temp) / "candidate/checkout")
    differences = [
        row["source_page"] for row in report["pages"]
        if any(not (layout["pixels_equal"] and layout["text_equal"]) for layout in row["layouts"].values())
    ]
    report["different_pages"] = differences
    source_mismatches = [
        row["source_page"] for row in report["pages"]
        if "LR" in row["layouts"] and not row["layouts"]["LR"]["candidate"]["source_side_text_equal"]
    ]
    report["source_side_mismatch_pages"] = source_mismatches
    unresolved = [r["source_page"] for r in report["pages"] if r.get("geometry_skipped")
                  or r["candidate"]["formula_issues"] or r["candidate"].get("LR_formula_issues")]
    covered = sum(r.get("source_groups", 0) for r in report["pages"])
    report["unresolved_formula_pages"] = unresolved
    report["source_formula_groups"] = covered
    report["regressions"]=strict_regressions(report)
    write_json(run / "report.json", report)
    print(f"Physical pages with pixel or text differences: {differences}")
    if source_mismatches:
        print(f"LR source-side text mismatches: {source_mismatches}")
    print(f"Source formula groups: {covered}; unresolved or unmeasured pages: {unresolved}")
    print(run / "report.json")
    if any(report["regressions"].values()):
        print(f"New layout warnings or overlaps: {report['regressions']}")
    return exit_status(report,strict=args.require_complete_math,identical=args.expect_identical)


def main():
    if len(sys.argv) > 1 and sys.argv[1] in ("_backend", "_engine"):
        action, root, source, output, work, layout = sys.argv[1:]
        offline_network()
        os.environ.pop("ZOTERO_PDF2ZH_DESKTOP", None)
        work = Path(work)
        os.environ.update(
            ZOTERO_PDF2ZH_DATA_DIR=str(work / "data"),
            ZOTERO_WENYI_DATA_DIR=str(work / "wenyi"),
            ZOTERO_WENYI_CACHE_DIR=str(work / "wenyi-cache"),
        )
        sys.path.insert(0, str(Path(root) / "server"))
        if action == "_engine":
            run_engine(Path(source), Path(output), work, layout)
        else:
            run_backend(Path(root), Path(source), Path(output), work, layout)
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--pdf", type=Path, help="Original local PDF")
    source.add_argument("--demo", action="store_true", help="Generate the included synthetic formula-tail case")
    parser.add_argument("--pages", default="all", help="1-based physical pages, e.g. 3,5-7, or all")
    parser.add_argument("--require-complete-math", action="store_true",
                        help="Require measured formulas, no unresolved formula issues, and no new layout warnings or overlaps")
    parser.add_argument("--baseline", required=True, help="Local baseline Git revision")
    parser.add_argument("--candidate", default="HEAD", help="Local candidate Git revision (default: HEAD)")
    parser.add_argument("--layout", choices=("mono", "lr"), default="mono", help="lr produces mono and side-by-side PDFs")
    parser.add_argument("--out", type=Path, default=ROOT / "dist" / "layout-replays", help="Parent for unique run directories")
    parser.add_argument("--expect-identical", action="store_true", help="Exit nonzero if selected pages differ in pixels or text")
    args = parser.parse_args()
    try:
        return replay(args)
    except (OSError, ValueError, ImportError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f"Replay did not complete: {exc}\n")


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
