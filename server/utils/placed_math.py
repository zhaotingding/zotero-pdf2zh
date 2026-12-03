"""Read the boundaries of small, independently typeset expressions from a PDF page."""

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import pairwise

import pymupdf as pdf
from utils.inline_math import (
    MATH_RELATIONS,
    Glyph,
    _line_text,
    math_ranges,
    script_lines,
)
from utils.visual_math import Formula, VisualGlyph, _prose_boundary


@dataclass
class PlacedFormula(Formula):
    # Effective source ink, including rules and filled pieces of a radical.
    paths: tuple = ()
    clip: pdf.Rect | None = None


def _rectangles(page, drawings):
    clips = {}
    for draw in drawings:
        if draw["type"] != "clip":
            continue
        items = draw["items"]
        if len(items) != 1 or items[0][0] != "re":
            continue
        box = items[0][1] & draw["scissor"] & page.rect
        if 2 < box.width <= page.rect.width and 2 < box.height <= 64:
            clips[tuple(round(n, 2) for n in box)] = box
    return clips.values()


def painted_paths(drawings):
    """Yield the path skeleton, its stroked extent, and the active rectangular clip."""
    clips = []
    for draw in drawings:
        level = draw.get("level", 0)
        while clips and clips[-1][0] >= level:
            clips.pop()
        if draw["type"] == "clip":
            items = draw["items"]
            rect = draw["scissor"] if len(items) == 1 and items[0][0] == "re" else None
            clips.append((level, rect))
            continue
        if draw["type"] not in ("s", "f", "fs"):
            continue
        skeleton = draw["rect"]
        ink = pdf.Rect(skeleton)
        if draw["type"] in ("s", "fs") and draw.get("width"):
            r = draw["width"] / 2
            dx = r if skeleton.height else 0
            dy = r if skeleton.width else 0
            ink = ink + (-dx, -dy, dx, dy)
        yield draw, skeleton, ink, clips[-1][1] if clips else None


def _body_anchor(glyphs):
    """Find the writing baseline of the enclosing expression, including a tall fraction."""
    ordinary = [g for g in glyphs if g.char not in "∑∏∫∬∮√"] or glyphs
    operands = [g for g in ordinary if g.char.isalnum() or g.char in MATH_RELATIONS]
    if operands:
        largest = max(g.size for g in operands)
        body = [g for g in operands if g.size >= 0.90 * largest]
        # 一个有自身操作数或关系符的正文字号优先。分子、分母、脚标的字数
        # 相加可能更多，但不能据此把整式送到分子或分母的基线上。
        if len(body) >= 2 or any(g.char in MATH_RELATIONS for g in body):
            ordinary = body
    sizes = Counter(round(g.size, 1) for g in ordinary)
    size = max(sizes, key=lambda s: (sizes[s], s))
    full = [g for g in ordinary if abs(g.size - size) <= max(0.12, 0.05 * size)]
    relations = [g for g in full if g.char in MATH_RELATIONS]
    baseline = Counter(round(g.origin[1], 1) for g in (relations or full)).most_common(1)[0][0]
    return min(full, key=lambda g: (abs(g.origin[1] - baseline), g.origin[0]))


def find_placed_formulas(page):
    """Find clips whose visible letters and operators were painted in separate passes.

    A return in paint order on the same row gives independent evidence of a
    composite expression. Text blocks and figure panels have their own layout.
    """
    drawings = page.get_drawings(extended=True)
    clips = _rectangles(page, drawings)
    if not clips:
        return []
    rows = defaultdict(list)
    spans = page.get_texttrace()
    order = 0
    for i, span in enumerate(spans):
        if span["type"] not in (0, 1) or span["opacity"] <= 0:
            continue
        for code, _, origin, bounds in span["chars"]:
            if 0 <= code <= 0x10FFFF and not chr(code).isspace():
                glyph = VisualGlyph(chr(code), origin, bounds[2], bounds, span["size"], order)
                order += 1
                center = (pdf.Point(bounds[:2]) + pdf.Point(bounds[2:])) / 2
                rows[int(center.y // 12)].append((glyph, center, i))
    paths = list(painted_paths(drawings))
    images = [pdf.Rect(i["bbox"]) for i in page.get_image_info()]
    prose_words = [
        pdf.Rect(word[:4])
        for word in page.get_text("words")
        if re.fullmatch(r"[A-Za-z]{3,}[.,;:]?", word[4])
    ]
    found = []
    for clip in sorted(clips, key=lambda b: b.get_area()):
        if any(clip.intersects(im) for im in images):
            continue
        entries = [
            entry
            for row in range(int(clip.y0 // 12), int(clip.y1 // 12) + 1)
            for entry in rows[row]
            if clip.contains(entry[1])
        ]
        glyphs = sorted((g for g, _, _ in entries), key=lambda g: g.order)
        if len(glyphs) < 3:
            continue
        if any(spans[i]["dir"] != (1, 0) for _, _, i in entries):
            continue
        em = max(g.size for g in glyphs)
        if not 3 <= em <= 36 or clip.height > 7 * em:
            continue
        # Positive evidence of a math run and returning to a previous x-position.
        # Reject prose (including a paragraph clipped into a table cell).
        operators = any(unicodedata.category(g.char) == "Sm" or g.char in "()[]{}" for g in glyphs)
        scripts = all(g.char.isalnum() for g in glyphs) and min(g.size for g in glyphs) < 0.85 * em
        if not operators and not scripts:
            continue
        if not any(
            a.origin[0] - b.origin[0] > 0.32 * em and abs(a.origin[1] - b.origin[1]) < 0.85 * em
            for a, b in pairwise(glyphs)
        ):
            continue
        if sum(clip.contains(r) for r in prose_words) >= 4 or any(
            re.search(
                r"[^\W\d_]{2,}\s+[^\W\d_]{2,}",
                "".join(
                    chr(c[0])
                    for c in spans[i]["chars"]
                    if 0 <= c[0] <= 0x10FFFF
                    and clip.contains((pdf.Point(c[3][:2]) + pdf.Point(c[3][2:])) / 2)
                ),
            )
            for i in {i for _, _, i in entries}
        ):
            continue
        keys = {g.key for g in glyphs}
        if len(keys) != len(glyphs):
            continue
        anchor = _body_anchor(glyphs)
        box = pdf.Rect()
        for g in glyphs:
            box |= pdf.Rect(g.bounds)
        # 斜钩的中心线可以恰在裁剪边界，不能因半个线宽越界就漏掉整笔。
        member = [
            (ink, c)
            for _, skeleton, ink, c in paths
            if (clip + (-0.03, -0.03, 0.03, 0.03)).contains(skeleton)
        ]
        strokes = tuple(ink for ink, _ in member)
        if any(b.get_area() > 0.60 * clip.get_area() for b in strokes):
            continue  # Boxed figure panel or a background, not an inline equation.
        for ink, active in member:
            box |= ink & active if active is not None else ink
        # 外框已独立通过数学表达式和散文排除检查，完整分式可吸收分母子框。
        nested = [(f, k) for f, k in found if k & keys]
        if any(not clip.contains(f.clip) or not k <= keys for f, k in nested):
            continue
        if nested:
            intervals = sorted(
                [(g.origin[0], g.right) for g in glyphs] + [(r.x0, r.x1) for r in strokes]
            )
            right = intervals[0][1]
            connected = True
            for x, x1 in intervals[1:]:
                if x - right > 2 * anchor.size:
                    connected = False
                    break
                right = max(right, x1)
            if not connected:
                continue
        if len(nested) > 1:
            extra = keys - set.union(*(k for _, k in nested))
            if not any(unicodedata.category(chr(code)) == "Sm" for code, _, _ in extra):
                continue
        if nested:
            found = [(f, k) for f, k in found if not (k & keys)]
        glyphs.sort(key=lambda g: (g.origin[0], g.origin[1]))
        found.append(
            (
                PlacedFormula(
                    glyphs, anchor, box, "".join(g.char for g in glyphs), paths=strokes, clip=clip
                ),
                keys,
            )
        )
    return [f for f, _ in found]


@dataclass
class FlowFormula(Formula):
    """One physical line of a complete, multi-font inline relation."""

    starts_row: bool = False


@dataclass
class FlowNote(FlowFormula):
    line_y: float = 0
    line_size: float = 0


def _raised_notes(line, visual):
    """Give a raised prose reference the proxy baseline of its own printed row."""
    chars = [g for group in line for g in group]
    i = 2
    while i < len(chars):
        prev, base, first = chars[i - 2 : i + 1]
        if not (
            prev.char.isalpha()
            and base.char.isalpha()
            and abs(prev.y - base.y) < 0.2
            and (first.char.isalnum() or first.char in "*†‡")
            and 0.40 <= first.size / base.size <= 0.85
            and 0.18 * base.size <= base.y - first.y <= 0.8 * base.size
            and -0.15 * base.size < first.x - base.right < 0.4 * base.size
        ):
            i += 1
            continue
        end = i + 1
        while end < len(chars):
            g = chars[end]
            if (
                not (g.char.isalnum() or g.char in ",–-†‡*")
                or abs(g.y - first.y) > 0.2
                or abs(g.size - first.size) > 0.2
                or g.x - chars[end - 1].right > 0.3 * g.size
            ):
                break
            end += 1
        glyphs = [visual[g.offset] for g in chars[i:end]]
        box = pdf.Rect()
        for g in glyphs:
            box |= pdf.Rect(g.bounds)
        yield FlowNote(
            glyphs,
            glyphs[0],
            box,
            "".join(g.char for g in glyphs),
            line_y=base.y,
            line_size=base.size,
        )
        i = end


def _continues_math(text, following):
    # 参数列表里的逗号可以换行。顶层逗号划分分句，两侧表达式分别处理。
    text, following = text.rstrip(), following.lstrip()
    if not text or not following:
        return False
    opened = []
    pairs = {")": "(", "]": "[", "}": "{"}
    for char in text:
        if char in "([{":
            opened.append(char)
        elif char in pairs and opened and opened[-1] == pairs[char]:
            opened.pop()
    if opened:
        return text[-1] not in ".;:!?"
    if text[-1] in ",.;:!?":
        return False
    return (
        unicodedata.category(text[-1]) == "Sm"
        or text[-1] in "+-*/^"
        or unicodedata.category(following[0]) == "Sm"
        or following[0] in "+-*/^)]}"
    )


def find_flow_formulas(page, placed, *, audit_math_face=None):
    """Recover a relation printed in ordinary running text, including a wrapped operand."""
    chars, visual = [], []
    prose_faces = set()
    for span in page.get_texttrace():
        if span["dir"] != (1, 0) or span["type"] != 0 or span["opacity"] != 1 or span["size"] <= 0:
            continue
        face = span["font"]
        run = []
        for code, _, pos, box in span["chars"]:
            ch = chr(code) if 0 <= code <= 0x10FFFF else "\ufffd"
            index = len(chars)
            chars.append(Glyph(ch, face, index, *pos, box[2], span["size"]))
            visual.append(VisualGlyph(ch, pos, box[2], box, span["size"], index))
            run.append(ch)
        if re.search(r"\b[^\W\d_]{3,}\s+[^\W\d_]{2,}\b", "".join(run)):
            prose_faces.add(face)
    if not prose_faces and audit_math_face is None:
        return []
    lines = list(script_lines(chars))
    claimed = {g.key for f in placed for g in f.glyphs}
    found, wrapped_lines = [], set()
    for i, line in enumerate(lines):
        text, places = _line_text(line)
        if not any(c in MATH_RELATIONS or "ARROW" in unicodedata.name(c, "") for c in text):
            continue
        limit = len(text)
        # A closing bracket or the last term may live on the next printed line.
        # Parse both together, but keep each movable part at its source baseline.
        if i + 1 < len(lines):
            next_line = lines[i + 1]
            origin, following = line[0][0], next_line[0][0]
            if (
                0.65 * origin.size < following.y - origin.y < 2.1 * origin.size
                and abs(following.x - origin.x) < 2.5 * origin.size
            ):
                tail, tail_places = _line_text(next_line)
                if _continues_math(text, tail):
                    text += " " + tail
                    places += [(), *tail_places]
        ranges = list(math_ranges(text, connected=True))
        calls = {a for kind, a, _ in ranges if kind == "call"}
        for kind, a, b in ranges:
            if kind == "call" or a >= limit:
                continue
            if not any(c in MATH_RELATIONS or "ARROW" in unicodedata.name(c, "") for c in text[a:b]):
                continue
            bounded = _prose_boundary(text[:a], left=True) and _prose_boundary(text[b:])
            warning = "" if bounded else "混排关系式与相邻内容之间没有可验证的边界"
            groups = [g for group in places[a:b] for g in group if not g.char.isspace()]
            count_calls = sum(a <= c < b for c in calls)
            scripted = any(len(group) > 1 for group in places[a:b])
            mixed = count_calls >= 2 and scripted and any(g.font in prose_faces for g in groups)
            # 单调用带脚标的关系式和独立 TeX 数学字体也加入只读核对集。
            # 只有原有强证据的混排组才参与改写，单个边界含糊的前缀不能销账。
            audit = (
                audit_math_face is not None
                and bounded
                and groups
                and ((scripted and count_calls >= 1) or all(audit_math_face(g.font) for g in groups))
            )
            if not (mixed or audit):
                continue
            if any(visual[g.offset].key in claimed for g in groups):
                continue
            for start, end in ((a, min(b, limit)), (max(a, limit + 1), b)):
                glyphs = [
                    visual[g.offset]
                    for group in places[start:end]
                    for g in group
                    if not g.char.isspace()
                ]
                if not glyphs:
                    continue
                anchor = max(glyphs, key=lambda g: g.size)
                box = pdf.Rect()
                for g in glyphs:
                    box |= pdf.Rect(g.bounds)
                flow = FlowFormula(glyphs, anchor, box, "".join(g.char for g in glyphs), warning)
                row = i + int(start > limit)
                first = next((g for col in lines[row] for g in col if not g.char.isspace()), None)
                flow.starts_row = bool(row and first and first.offset == glyphs[0].order)
                found.append(flow)
                claimed.update(g.key for g in glyphs)
            if bounded and b > limit:
                wrapped_lines.add(i + 1)
    # A raised reference on the continuation row can make the paragraph finder
    # unite both physical lines, combining formulas across intervening prose.
    for i in sorted(wrapped_lines):
        for note in _raised_notes(lines[i], visual):
            if claimed.isdisjoint(g.key for g in note.glyphs):
                found.append(note)
                claimed.update(g.key for g in note.glyphs)
    return found
