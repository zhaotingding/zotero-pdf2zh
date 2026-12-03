"""Native regression for two physical rows in one translatable sentence."""

import os
import re
import shutil
import subprocess
import sys
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))


def run_fixture(directory):
    from unittest.mock import patch

    import numpy as np
    import pymupdf as pdf
    import replay_layout as replay
    from babeldoc.docvision.base_doclayout import DocLayoutModel, YoloBox, YoloResult

    sys.path.insert(0, str(ROOT / "server"))
    from utils.compound_math import prepare_compound_math
    from utils.inline_fractions import prepare_inline_fractions

    replay.offline_network()
    font = pdf.Font("tiro")
    source = directory / "wrapped.pdf"
    with pdf.open() as d:
        cover = d.new_page(width=300, height=180)
        cover.insert_font(fontname="Body", fontbuffer=font.buffer, set_simple=True)
        cover.insert_text((15, 40), "Previous page uses the same font.", fontname="Body", fontsize=10)
        p = d.new_page(width=300, height=180)
        p.insert_font(fontname="Body", fontbuffer=font.buffer, set_simple=True)

        def write(x, y, text, size=10):
            p.insert_text((x, y), text, fontname="Body", fontsize=size)
            return x + font.text_length(text, fontsize=size)

        x = write(15, 40, "Because we update ")
        x = write(x, 40, "Z")
        x = write(x, 41.6, "i", 7)
        write(x, 40, "(x) = Z(x,")
        write(15, 52, "y) + z; this term dampens noise.")
        write(15, 100, "At each step t <= L,")
        x = write(15, 112, "N")
        x = write(x, 113.6, "r", 7)
        write(x, 112, "(s, a) = F(s,a) + z; the update is stable.")
        d.save(source)

    calls = []

    class Reorder(replay.FixedProse):
        def translate(self, text, **kwargs):
            calls.append(text)
            slots = re.findall(r"\{v\d+\}", text)
            if "dampens noise" in text:
                return "这项抑制噪声，因为我们更新" + "".join(slots) + "。"
            if "update is stable" in text:
                return "更新保持稳定，在每一步" + "".join(slots) + "。"
            return super().translate(text, **kwargs)

    class Model:
        def handle_document(self, pages, document, config, save_debug_image):
            for page in pages:
                # 只固定段落检测器的输入，物理行识别、占位符分组和送译均走原生引擎。
                coords = (
                    [(10, 20, 280, 62), (10, 79, 280, 127)] if page.page_number else [(10, 20, 280, 62)]
                )
                boxes = [YoloBox(xyxy=c, conf=np.float32(1), cls=0) for c in coords]
                yield page, YoloResult({0: "plain text"}, boxes=boxes)

    out = directory / "out"
    out.mkdir()
    engine_input = directory / "input.pdf"
    with (
        prepare_compound_math(source) as (prepared, _),
        prepare_inline_fractions(prepared) as (marked, _),
    ):
        shutil.copyfile(marked, engine_input)
    with (
        patch.object(replay, "FixedProse", Reorder),
        patch.object(DocLayoutModel, "load_available", return_value=Model()),
    ):
        replay.run_engine(engine_input, out, directory, "mono")
    for start, end in (
        ("Because we update", "dampens noise"),
        ("At each step", "update is stable"),
    ):
        received = [t for t in calls if start in t or end in t]
        assert len(received) == 1 and start in received[0] and end in received[0], received
        slots = re.findall(r"\{v\d+\}", received[0])
        assert len(set(slots)) >= 2, received
    with pdf.open(next(out.glob("*mono.pdf"))) as result:
        text = "".join(result[1].get_text().split()).replace("\x01", "")
        assert "这项抑制噪声" in text and "更新保持稳定" in text, text


class NativeSentenceTests(unittest.TestCase):
    @unittest.skipUnless(
        find_spec("babeldoc") and find_spec("pdf2zh_next"), "requires the project PDF engine"
    )
    def test_reordered_sentence_keeps_independent_formula_slots(self):
        from babeldoc.assets.embedding_assets_metadata import get_font_family
        from babeldoc.const import CACHE_FOLDER

        fonts = {name for group in get_font_family("zh-CN").values() for name in group}
        if any(not (CACHE_FOLDER / "fonts" / name).is_file() for name in fonts):
            self.skipTest("原生离线回放所需的中文字库尚未缓存")
        with TemporaryDirectory() as temp:
            subprocess.run(
                [sys.executable, "-B", __file__, "native-fixture", temp],
                check=True,
                env={**os.environ, "PYTHONUTF8": "1"},
            )


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "native-fixture":
        run_fixture(Path(sys.argv[2]))
    else:
        unittest.main()
