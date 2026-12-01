"""Read-only checks on the visible translated side, including short body paragraphs."""

import re

import numpy as np
import pymupdf as pdf
from utils.layout_audit import _unchanged_patch
from utils.vector_figures import CAPTION, _lines

_WORD = re.compile(r"[^\W\d_]+")
# 汉字、假名和谚文分开计数，目标语言来自本次任务。
_HAN = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f"
_SCRIPT = {
    "zh": re.compile(f"[{_HAN}]"),
    "ja": re.compile(f"[{_HAN}\u3040-\u30ff]"),
    "ko": re.compile(r"[\u1100-\u11ff\uac00-\ud7af]"),
}
_REFERENCE = re.compile(r"(?:references|bibliography|参考文献)\s*[:.]?$", re.IGNORECASE)
_ENTRY = re.compile(r"^(?:\[\d+\]|\d+[.)]\s+[A-Z])")


def _body_lines(page):
    """Find evidence of translatable prose, excluding preserved labels and bibliography."""
    blocks = page.get_text(
        "dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    )["blocks"]
    art = [
        pdf.Rect(img["bbox"])
        for img in page.get_image_info()
        if pdf.Rect(img["bbox"]).get_area() < 0.97 * page.rect.get_area()
    ]
    body = []
    entries = 0
    dated_lines = 0
    for block in blocks:
        lines = block.get("lines", ())
        if not lines:
            continue
        first = "".join(s["text"] for s in lines[0]["spans"]).strip()
        if CAPTION.match(first):
            continue
        for line in lines:
            text = "".join(s["text"] for s in line["spans"]).strip()
            if _REFERENCE.fullmatch(text):
                return body
            dated_lines += bool(re.search(r"\b(?:19|20)\d{2}\b", text))
            if _ENTRY.match(text):
                entries += 1
                continue
            box = pdf.Rect(line["bbox"]) & page.rect
            if box.is_empty or any(r.contains(box) for r in art):
                continue
            words = [w for w in _WORD.findall(text) if len(w) > 1]
            # 短句也有正文证据。姓名、孤立变量和单位不能单独触发整页语言判定。
            if (
                len(words) >= 3
                and sum(w.islower() or w.lower() == w.upper() for w in words) >= 2
                or len(_SCRIPT["ja"].findall(text)) >= 4
                or len(_SCRIPT["ko"].findall(text)) >= 4
            ):
                body.append((box, text))
    # 参考文献续页经常没有标题，但会重复出现带年份的文献条目。
    if entries >= 2 and dated_lines >= 2:
        return []
    return body


def _sample(rows):
    if len(rows) <= 12:
        return rows
    return [rows[i * (len(rows) - 1) // 11] for i in range(12)]


def _visible(ink, box):
    rect = (box & ink.page.rect) * pdf.Matrix(ink.zoom, ink.zoom)
    x0, y0, x1, y1 = rect.irect
    tile = ink.pixels[max(0, y0) : y1, max(0, x0) : x1]
    return bool(tile.size and int(tile.max()) - int(tile.min()) >= 30)


def delivery_warning(src, dst, source_lang, target_lang):
    body = _body_lines(src.page)
    visible = [(box, text) for box, text in _sample(body) if _visible(src, box)]
    if not visible:
        return None

    lines = [
        (box, text) for box, text in _lines(dst.page) if any(c.isalpha() for c in text)
    ]
    if not lines:
        return "译侧正文不可见" if int(np.ptp(dst.pixels)) < 30 else "译侧正文无法核对"
    translated = " ".join(t for _, t in lines)
    source = (source_lang or "").lower().split("-")[0]
    target = (target_lang or "").lower().split("-")[0]
    script = _SCRIPT.get(target)
    # 双语正文中已经是目标语言的行无需再次翻译。抽查原语言行的可见墨迹。
    expected = [
        (box, t) for box, t in visible if script is None or not script.search(t)
    ]
    needs_script = source != target and script is not None and bool(expected)
    candidates = [(b, t) for b, t in lines if script.search(t)] if needs_script else []
    if not any(_visible(dst, box) for box, _ in _sample(candidates or lines)):
        return "译侧正文不可见"
    if sum(c.isalpha() for c in translated) <= 1:
        return "译侧正文疑似缺失"
    if not source or not target or source == target:
        return None
    if needs_script:
        n = len(script.findall(translated))
        if n == 0:
            return "译侧疑似保留原文"
        if n == 1:
            return "译侧正文疑似缺失"
    # 文本层可以是中文而最终可见层仍是整张原页。比较原正文行的实际绘制位置。
    if expected and all(_unchanged_patch(src, dst, box) for box, _ in expected):
        return "译侧疑似保留原文"
    return None
