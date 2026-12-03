"""Check the rendered translation against math, grid lines and backgrounds in its source."""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise

import numpy as np
import pymupdf as pdf
from PIL import Image, ImageFilter
from utils import formula_clearance
from utils.compound_math import (
    COMPOUND_RIGHT_PAD,
    COMPOUND_VERTICAL_PAD,
    inline_blanks,
    is_math_face,
    is_math_text,
    math_words_only,
)
from utils.inline_script_audit import misplaced_scripts
from utils.placed_math import (
    FlowFormula,
    FlowNote,
    PlacedFormula,
    find_flow_formulas,
    find_placed_formulas,
)
from utils.table_audit import header_offsets, rules_match, table_features
from utils.text_layout import latin_words
from utils.vector_figures import CAPTION, _lines
from utils.visual_math import find_visual_formulas


@dataclass(frozen=True)
class Glyph:
    face: str
    char: str
    x: float
    y: float
    size: float
    right: float = 0.0
    name: str = ""


@dataclass
class Mark:
    area: pdf.Rect
    kind: str
    color: tuple = ()
    text: str = ""


@dataclass
class Issue:
    kind: str
    box: pdf.Rect
    destination: pdf.Rect | None = None
    erase_rule: bool = False
    repairable: bool = True
    detail: str = ""
    shifts: dict | None = None
    page_level: bool = False
    swept: tuple = ()


def _horizontal(draw):
    """Use visible source paths, independently of the preparer's operator matching."""
    box = draw["rect"]
    if len(draw["items"]) != 1 or box.width < 1 or box.height > 1.5:
        return None
    if (
        draw["type"] == "s"
        and draw["items"][0][0] == "l"
        and box.height < 0.01
        and draw["stroke_opacity"] == 1
        and draw["color"] in ((0.0,), (0.0, 0.0, 0.0))
        and 0 < draw["width"] <= 1.5
    ):
        return box + (0, -draw["width"] / 2, 0, draw["width"] / 2)
    if (
        draw["type"] == "f"
        and draw["items"][0][0] == "re"
        and draw["fill_opacity"] == 1
        and draw["fill"] in ((0.0,), (0.0, 0.0, 0.0))
        and box.height > 0
    ):
        return box
    return None


def _colored(draw):
    fill = draw["fill"]
    return (
        draw["type"] in ("f", "fs")
        and fill
        and len(fill) == 3
        and max(fill) - min(fill) > 0.08
        and draw["fill_opacity"] == 1
        and len(draw["items"]) == 1
        and draw["items"][0][0] == "re"
    )


class PageInk:
    def __init__(self, page, render=None, final_view=None):
        self.page = page
        self.render = render
        self.final_view = final_view
        # 普通论文按 216 dpi 核对，超大页面限制整页光栅内存。
        self.zoom = min(
            3.0,
            math.sqrt(9_000_000 / max(1, page.rect.get_area())),
            8192 / max(1, page.rect.width, page.rect.height),
        )
        self.draws = page.get_drawings()
        self.boxes = []  # math glyph paint bounds and paint order, including Type 3 runs
        self.glyphs = []
        self.outer_bars = [r for d in self.draws if (r := _horizontal(d)) is not None]
        self.bars = list(self.outer_bars)
        self.blank_bars = []
        self.by_key = defaultdict(list)
        self.bins = defaultdict(list)
        self.rows = defaultdict(list)
        self._compound = {}
        self.inline_extents = []  # 恢复后公式的原稿字形框及译侧基线，剔除 Type 3 字体的留白。
        self._glyph_names = {}
        self._fonts = {}
        font_refs = defaultdict(set)
        for row in page.get_fonts(full=True):
            font_refs[row[3].split("+")[-1]].add(row[0])
        for span in page.get_texttrace():
            if (
                span["type"] not in (0, 1)
                or span["opacity"] <= 0
                or span["size"] <= 0
                or span["dir"] != (1, 0)
            ):
                continue
            face = span["font"].split("+")[-1]
            if face.startswith("Type3 (") and self._expand(span):
                continue
            simple_math = is_math_face(face) or math_words_only(
                "".join(chr(c[0]) for c in span["chars"] if 0 <= c[0] <= 0x10FFFF)
            )
            run = []
            for code, gid, (x, y), box in span["chars"]:
                if not 0 <= code <= 0x10FFFF or chr(code).isspace():
                    continue
                char = chr(code)
                name = ""
                if face.startswith("CMEX") and len(font_refs[face]) == 1 and gid >= 0:
                    if face not in self._fonts:
                        data = page.parent.extract_font(next(iter(font_refs[face])))[-1]
                        self._fonts[face] = pdf.Font(fontbuffer=data) if data else None
                    if self._fonts[face] is not None:
                        if (face, gid) not in self._glyph_names:
                            self._glyph_names[face, gid] = (
                                pdf.mupdf.fz_get_glyph_name2(
                                    self._fonts[face].this, gid
                                )
                                or ""
                            )
                        name = self._glyph_names[face, gid]
                self._add(Glyph(face, char, x, y, span["size"], box[2], name))
                if simple_math and not "\u3400" <= char <= "\u9fff":
                    if run and (
                        abs(y - run[-1][2]) > 0.3
                        or x < run[-1][1] - 0.2 * span["size"]
                        or x > run[-1][0].x1 + 0.8 * span["size"]
                    ):
                        self._record_run(run, span["seqno"], face)
                        run = []
                    run.append((pdf.Rect(box), x, y))
            if run:
                self._record_run(run, span["seqno"], face)

    def _record_run(self, run, seqno, face):
        # 一个 Tj 可以从单元格外开始，在格内结束。按整段的墨迹选中其绘制起点，
        # 同时保留相邻独立 Tj 的起点，防止恢复后在格外残留半个公式。
        bounds = pdf.Rect(run[0][0])
        for box, _, _ in run[1:]:
            bounds |= box
        self.boxes.extend((bounds, x, y, seqno, face) for _, x, y in run)

    def _add(self, g):
        self.glyphs.append(g)
        self.by_key[g.face, g.char].append(g)
        self.bins[g.face, g.char, math.floor(g.x / 4), math.floor(g.y / 4)].append(g)
        self.rows[math.floor(g.y / 12)].append(g)

    def _font_program(self, ref):
        doc = self.page.parent
        if doc.xref_get_key(ref, "BaseFont")[1] != "/CMMICompound":
            return None
        kind, cmap = doc.xref_get_key(ref, "ToUnicode")
        if kind != "xref" or b"/CMapName /CompoundUnicode" not in doc.xref_stream(
            int(cmap.split()[0])
        ):
            return None
        key, val = doc.xref_get_key(ref, "CharProcs/formula")
        if key != "xref":
            return None
        lines = doc.xref_stream(int(val.split()[0])).splitlines()
        # Read the final paint program. Its text origins and filled rules are
        # relative to the single movable glyph, with original embedded fonts.
        unit = None
        glyphs = []
        bars = []
        names = {}
        for line in lines:
            a = line.split()
            if line.startswith(b"q ") and line.endswith(b" cm") and len(a) == 8:
                unit = float(a[1]) / 1000
            elif line.endswith(b" Tf") and len(a) == 3:
                name = a[0][1:].decode("ascii")
                if name not in names:
                    names[name] = (
                        doc.xref_get_key(ref, "Resources/Font/" + name + "/BaseFont")[1]
                        .lstrip("/")
                        .split("+")[-1]
                    )
                face, em = names[name], float(a[1])
            elif len(a) == 9 and a[6] == b"Tm" and a[-1] == b"Tj":
                # For a horizontal run MuPDF's texttrace size follows the text
                # x-axis. Justified body fonts can scale x independently of y.
                glyphs.append((face, float(a[4]), -float(a[5]), em * float(a[0])))
            elif len(a) == 6 and a[-2:] == [b"re", b"f"]:
                x, y, w, h = map(float, a[:4])
                bars.append(pdf.Rect(x, -y - h, x + w, -y))
        bounds = doc.xref_get_key(ref, "FontBBox")[1].strip("[]").split()
        return (
            (unit, glyphs, bars, tuple(map(float, bounds)))
            if unit and (glyphs or bars) and len(bounds) == 4
            else None
        )

    def _expand(self, span):
        match = re.fullmatch(r"Type3 \((\d+) 0 R\)", span["font"])
        if not match:
            return False
        ref = int(match[1])
        if ref not in self._compound:
            self._compound[ref] = self._font_program(ref)
        program = self._compound[ref]
        if not program:
            return False
        unit, glyphs, bars, bounds = program
        chars = span["chars"]
        stride = len(glyphs) or 1
        if len(chars) % stride:
            return False
        scale = span["size"] * unit
        for start in range(0, len(chars), stride):
            char = chars[start]
            x, y = char[2]
            # The single character's nominal bbox omits protruding scripts. Use
            # the restored paint bounds when removing that indivisible show.
            fs = span["size"] / 1000
            inkbox = pdf.Rect(
                x + fs * bounds[0],
                y - fs * bounds[3],
                x + fs * bounds[2],
                y - fs * bounds[1],
            )
            self.boxes.append((inkbox, x, y, span["seqno"], span["font"]))
            if glyphs:
                measured = pdf.Rect(x, inkbox.y0 + COMPOUND_VERTICAL_PAD * fs,
                                    inkbox.x1 - COMPOUND_RIGHT_PAD * fs, inkbox.y1 - COMPOUND_VERTICAL_PAD * fs)
                if measured.height > 1.15 * span["size"]:
                    self.inline_extents.append((measured, x, y, span["size"]))
            for c, (face, dx, dy, em) in zip(
                chars[start : start + len(glyphs)], glyphs, strict=True
            ):
                if 0 <= c[0] <= 0x10FFFF:
                    self._add(
                        Glyph(
                            face, chr(c[0]), x + scale * dx, y + scale * dy, em * scale
                        )
                    )
            for b in bars:
                self.bars.append(
                    pdf.Rect(
                        x + b.x0 * scale,
                        y + b.y0 * scale,
                        x + b.x1 * scale,
                        y + b.y1 * scale,
                    )
                )
                if not glyphs:
                    kind, value = self.page.parent.xref_get_key(
                        ref, "PDF2zhBlankSource"
                    )
                    if kind == "array":
                        origin = tuple(map(float, value.strip("[]").split()))
                        if len(origin) == 4:
                            self.blank_bars.append(
                                (origin, self.bars[-1], y, span["size"])
                            )
        return True

    def band(self, box, padding=0):
        return [
            g
            for k in range(
                math.floor((box.y0 - padding) / 12),
                math.floor((box.y1 + padding) / 12) + 1,
            )
            for g in self.rows.get(k, ())
            if box.x0 - padding <= g.x <= box.x1 + padding
            and box.y0 - padding <= g.y <= box.y1 + padding
        ]

    def near(self, g, x, y, scale, tol):
        ix, iy = math.floor(x / 4), math.floor(y / 4)
        return any(
            abs(p.x - x) <= tol
            and abs(p.y - y) <= tol
            and abs(p.size - g.size * scale) <= max(0.18, 0.045 * p.size)
            for i in range(ix - 1, ix + 2)
            for j in range(iy - 1, iy + 2)
            for p in self.bins.get((g.face, g.char, i, j), ())
        )

    @cached_property
    def source_formulas(self):
        placed = find_placed_formulas(self.page)
        groups = placed + [
            f
            for f in find_flow_formulas(self.page, placed, audit_math_face=is_math_face)
            if not isinstance(f, FlowNote)
        ]
        claimed = {g.key for f in groups for g in f.glyphs}
        return groups + [
            f for f in find_visual_formulas(self.page) if not all(g.key in claimed for g in f.glyphs)
        ]

    @cached_property
    def clearance(self):
        return formula_clearance.measure(self)

    @cached_property
    def table_features(self):
        return table_features(self)

    @cached_property
    def prose_lines(self):
        lines = []
        for block in self.page.get_text("dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)[
            "blocks"
        ]:
            for line in block.get("lines", ()):
                if line["dir"] != (1.0, 0.0):
                    continue
                text = "".join(
                    s["text"] if not s["font"].startswith("Type3") else "◇"
                    for s in line["spans"]
                    if s.get("alpha", 255)
                )
                if sum(c.isalpha() for c in text) >= 3:
                    lines.append((pdf.Rect(line["bbox"]), text))
        return lines

    @cached_property
    def gutter(self):
        # 只有左右各有多行正文且在相同高度同时出现，才认定存在双栏。
        width = self.page.rect.width
        lines = [b for b, _ in self.prose_lines if 0.13 * width < b.width < 0.57 * width]
        if len(lines) < 4:
            return None
        best = None
        edges = sorted(
            {round(v, 1) for b in lines for v in (b.x0, b.x1) if 0.2 * width < v < 0.8 * width}
        )
        for start, end in pairwise(edges):
            if end - start < 2:
                continue
            x = (start + end) / 2
            left = [b for b in lines if b.x1 < x - 1]
            right = [b for b in lines if b.x0 > x + 1]
            if min(len(left), len(right)) < 2:
                continue
            close = lambda a, b: abs(a.y0 - b.y0) < max(12.0, 1.5 * max(a.height, b.height))
            # 避免把不同高度的两段缩进正文当成左右栏。
            pairs = min(
                sum(any(close(a, b) for b in right) for a in left),
                sum(any(close(a, b) for a in left) for b in right),
            )
            straddling = len(lines) - len(left) - len(right)
            score = (pairs - 2 * straddling, -abs(x - width / 2))
            if pairs >= 2 and score[0] > 0 and (best is None or score > best[0]):
                best = score, (max(b.x1 for b in left) + min(b.x0 for b in right)) / 2
        return best[1] if best else None

    @cached_property
    def reference_lines(self):
        labels = defaultdict(list)
        for box, text in self.prose_lines:
            for tag in set(re.findall(r"\[\s*\d+(?:\s*[-,–]\s*\d+)*\s*\]|\b[A-Z][A-Z\d-]{2,}\b", text)):
                labels["".join(tag.split())].append(box)
        return {tag: boxes[0] for tag,boxes in labels.items() if len(boxes)==1}

    def nearby_references(self, area, baseline):
        return {tag for tag,line in self.reference_lines.items()
                if line.y0-1 <= baseline <= line.y1+1
                and min(line.x1,area.x1)-max(line.x0,area.x0)>=-max(18,1.5*line.height)}

    @cached_property
    def words(self):
        return list(latin_words(self.page))

    @cached_property
    def pixels(self):
        if self.render is not None:
            return self.render()
        return np.asarray(
            self.page.get_pixmap(
                matrix=pdf.Matrix(self.zoom, self.zoom),
                colorspace=pdf.csRGB,
                annots=False,
            )
            .pil_image()
            .convert("L")
        )

    def has_bar(self, r):
        # A geometrically registered rule must also be visible in the final raster.
        y = (r.y0 + r.y1) / 2
        if not any(
            abs(b.x0 - r.x0) < 0.75
            and abs(b.x1 - r.x1) < 0.75
            and abs((b.y0 + b.y1) / 2 - y) < 0.55
            for b in self.bars
        ):
            return False
        x0, x1 = (
            max(0, math.ceil(self.zoom * r.x0)),
            min(self.pixels.shape[1], math.floor(self.zoom * r.x1)),
        )
        lo, hi = (
            max(0, math.floor(self.zoom * y) - 1),
            min(self.pixels.shape[0], math.ceil(self.zoom * y) + 2),
        )
        a = self.pixels[lo:hi, x0:x1]
        return bool(a.size and np.mean(a.min(axis=0) < 236) > 0.85)


def _math_only(chars):
    if len(chars) < 3:
        return False
    # 避免只凭公式字体名吞掉单元格里的自然语言。按字号、基线和字距断开单词；
    # 普通字体里形如 x+y=z 的内容也可用运算符和孤立操作数识别。
    if not any(g.char in "=+−/∑∏∂∇∈≤≥√" for g in chars) and not (
        len({g.face for g in chars if is_math_face(g.face)}) > 1
        and any(g.char.isdigit() for g in chars)
    ):
        return False
    em = max(g.size for g in chars)
    word = ""
    prev = None
    for g in [*chars, None]:
        if (
            not g
            or not g.char.isalpha()
            or (
                prev
                and (
                    g.face != prev.face
                    or abs(g.y - prev.y) > 0.3
                    or g.x - prev.right > 0.18 * g.size
                    or g.x < prev.x
                )
            )
        ):
            if word and (
                any("\u3400" <= c <= "\u9fff" for c in word)
                or (
                    len(word) > 1
                    and not is_math_text(prev.face, word)
                    and not math_words_only(word)
                    and prev.size > 0.9 * em
                )
            ):
                return False
            word = ""
        if g and g.char.isalpha():
            word += g.char
        prev = g
    return True


def _grid_cells(ink):
    """Follow full and partial rules to find individual cells, including merged rows."""
    captions = [
        b
        for b, s in _lines(ink.page)
        if (m := CAPTION.match(s)) and m[1].lower() in ("table", "表")
    ]
    if not captions:
        return
    horizontals = [r for r in ink.bars if r.width > ink.page.rect.width * 0.19]
    verticals = [
        d["rect"]
        for d in ink.draws
        if len(d["items"]) == 1 and d["rect"].width < 1 and d["rect"].height >= 3
    ]
    for cap in captions:
        edges = [
            r
            for r in horizontals
            if r.x0 < (cap.x0 + cap.x1) / 2 < r.x1
            and min(abs(r.y0 - cap.y1), abs(r.y1 - cap.y0)) < 29
        ]
        if not edges:
            continue
        anchor = min(edges, key=lambda r: min(abs(r.y0 - cap.y1), abs(r.y1 - cap.y0)))
        left, right = anchor.x0, anchor.x1
        near = [
            r
            for r in horizontals
            if r.x0 >= left - 1
            and r.x1 <= right + 1
            and (abs(r.x0 - left) < 1 or abs(r.x1 - right) < 1)
        ]
        direction = 1 if anchor.y0 > cap.y0 else -1
        levels = sorted(
            {round((r.y0 + r.y1) / 2, 2) for r in near}, reverse=direction < 0
        )
        a = round((anchor.y0 + anchor.y1) / 2, 2)
        band = [a]
        for y in levels[levels.index(a) + 1 :]:
            if not 3 < abs(y - band[-1]) < 55:
                break
            band.append(y)
        # A short partial rule inside the next paragraph cannot close a table.
        full = {
            round((r.y0 + r.y1) / 2, 2)
            for r in near
            if abs(r.x0 - left) < 1 and abs(r.x1 - right) < 1
        }
        stop = max((i for i, y in enumerate(band) if y in full), default=0)
        for top, bottom in pairwise(sorted(band[: stop + 1])):
            mid = (top + bottom) / 2
            xs = sorted(
                {
                    round(r.x0, 1)
                    for r in verticals
                    if left + 1 < r.x0 < right - 1 and r.y0 < mid < r.y1
                }
            )
            if not xs:
                continue
            for x0, x1 in pairwise([left, *xs, right]):
                cell = pdf.Rect(x0, top, x1, bottom)
                chars = ink.band(cell)
                if _math_only(chars):
                    yield Mark(cell, "表格数学单元格")


def _score_text(ink, box):
    return "".join(
        g.char
        for g in sorted(ink.band(box), key=lambda g: g.x)
        if g.char > " " and g.char != "\ufffd" and not g.char.isspace()
    )


def fixed_regions(ink):
    found = {tuple(m.area): m for m in _grid_cells(ink)}
    for box in ink.table_features[1]:
        found[tuple(box)] = Mark(box, "数值与脚标", text=_score_text(ink, box))
    for d in ink.draws:
        if not _colored(d):
            continue
        b = d["rect"]
        if b.width < 2.5 * b.height or not 5 < b.height < 45:
            continue
        chars = ink.band(b)
        if not _math_only(chars):
            continue
        found[tuple(b)] = Mark(b, "彩底公式", d["fill"])
    return list(found.values())


def _region_problem(src, dst, mark):
    box = mark.area + (0.55, 0.45, -0.55, -0.45)
    if box.is_empty:
        return False
    if mark.kind == "数值与脚标":

        def digits(ink):
            return sorted(
                (g.char, round(g.x, 1), round(g.y, 1), round(g.size, 1))
                for g in ink.band(mark.area)
                if g.char.isalnum()
            )

        if digits(src) != digits(dst):
            return True
    # Both crops start at exactly the same device pixel, also at fractional PDF coordinates.
    x, y, x1, y1 = (box * pdf.Matrix(src.zoom, src.zoom)).irect
    a, b = src.pixels[y:y1, x:x1], dst.pixels[y:y1, x:x1]
    if not a.size or a.shape != b.shape:
        return True
    if np.array_equal(a, b):
        return False
    bg = float(np.percentile(a, 85))
    left, right = a < bg * 0.60, b < bg * 0.60
    if mark.kind == "彩底公式":
        if abs(float(np.percentile(b, 85)) - bg) > 15:
            return True
        above = [
            d["seqno"]
            for d in dst.draws
            if _colored(d)
            and max(abs(u - v) for u, v in zip(d["rect"], mark.area)) < 0.65
        ]
        obscured = bool(above) and any(
            n < max(above) and rect.intersects(box) and box.y0 <= yy <= box.y1
            for rect, _, yy, n, _ in dst.boxes
        )
        return bool(
            left.sum() > 12
            and (
                right.sum() < 0.60 * left.sum()
                or (obscured and right.sum() < 0.87 * left.sum())
            )
        )
    # On a fixed cell the author already typeset the entire expression. Allow
    # one pixel of hinting, but never flow formulas into the adjoining label.
    delta = sum(
        np.count_nonzero(
            (one < bg * 0.60)
            & (
                np.asarray(Image.fromarray(other).filter(ImageFilter.MinFilter(3)))
                > bg * 0.85
            )
        )
        for one, other in ((a, b), (b, a))
    )
    return delta > max(6, 0.013 * (left.sum() + right.sum()))


def registered(dst, mark):
    box = mark.area
    # 被挤入数学区域的译文不能作为背景一并盖掉。
    if any(
        "\u3400" <= g.char <= "\u9fff" and box.y0 < g.y - 0.3 * g.size < box.y1
        for g in dst.band(box, padding=2)
        if box.x0 < g.x + 0.4 * g.size < box.x1
    ):
        return False
    if mark.kind == "彩底公式":
        return any(
            _colored(d)
            and max(abs(u - v) for u, v in zip(d["rect"], box)) < 0.75
            and max(abs(u - v) for u, v in zip(mark.color, d["fill"])) < 0.03
            for d in dst.draws
        )
    if mark.kind == "数值与脚标":
        return (
            rules_match(dst, box, (box.y0 - 0.6, box.y1 + 0.6))
            and _score_text(dst, box) == mark.text
        )
    return all(
        any(
            abs((b.y0 + b.y1) / 2 - y) < 0.65
            and b.x0 <= box.x0 + 1
            and b.x1 >= box.x1 - 1
            for b in dst.bars
        )
        for y in (box.y0, box.y1)
    ) and any(
        d["rect"].width < 1
        and d["rect"].y0 < (box.y0 + box.y1) / 2 < d["rect"].y1
        and min(abs(d["rect"].x0 - x) for x in (box.x0, box.x1)) < 0.75
        for d in dst.draws
    )


def _fraction_features(src, r):
    if not 2 < r.width < 160:
        return None
    cy = (r.y0 + r.y1) / 2
    glyphs = src.band(pdf.Rect(r.x0 - 0.3, cy - 13, r.x1 + 0.1, cy + 16))
    math = [g for g in glyphs if is_math_face(g.face) or g.char.isdigit()]
    top = [g for g in math if 0.20 < cy - g.y < min(8, g.size * 0.85)]
    bottom = [g for g in math if 0.15 < g.y - cy < min(13, g.size * 1.50)]
    if top:
        nearest = min(cy - g.y for g in top)
        top = [g for g in top if cy - g.y < nearest + 0.48 * g.size]
    if not top or not bottom:
        return None
    # 引文年份和脚注编号也可能一上一下。边缘只有脚注标记、脚注正文跨过
    # 长横线的端点时，这条线属于段落分隔，不应要求它跟随数字移动。
    if len(bottom) == 1 and all(g.char.isdigit() for g in top):
        mark = bottom[0]
        if (
            (mark.char.isdigit() or mark.char in "*∗†‡")
            and r.width > 8 * mark.size
            and mark.x < r.x0 + 0.25 * r.width
        ):
            words = [b for b, _ in src.words if b.y0 < mark.y < b.y1 and b.x0 >= mark.x]
            if any(b.x1 < r.x1 for b in words) and any(
                b.x0 < r.x1 < b.x1 for b in words
            ):
                return None
    return top, bottom


def _root_features(src, r):
    # TeX draws the radical hook and its overbar separately. Match their
    # junction rather than borrowing a numerator from the preceding line.
    cy = (r.y0 + r.y1) / 2
    left = src.band(pdf.Rect(r.x0 - 23, cy - 4, r.x0, cy + 5))
    heads = [
        g
        for g in left
        if (g.char == "√" or g.name.startswith("radical"))
        and abs(g.right - r.x0) < 0.75
    ]
    if len(heads) != 1:
        return None
    head = heads[0]
    inside = [
        g
        for g in src.band(
            pdf.Rect(r.x0 - 0.15, cy - 1, r.x1 + 0.1, cy + 2.2 * head.size)
        )
        if is_math_face(g.face) and 0.1 < g.y - cy < 2 * head.size
    ]
    return ([head], inside) if inside else None


def _unchanged_patch(src, dst, box):
    box = (box + (-1.5, -3, 1.5, 5)) & src.page.rect
    x, y, x1, y1 = (box * pdf.Matrix(src.zoom, src.zoom)).irect
    a, b = src.pixels[y:y1, x:x1], dst.pixels[y:y1, x:x1]
    return _same_shape(a, b)


def _same_shape(a, b):
    if a.shape != b.shape or not a.size:
        return False
    if np.max(np.abs(a.astype(np.int16) - b)) < 30:
        return True
    count = ((a < 140) | (b < 140)).sum()
    if count < 8:
        return False
    for one, other in ((a, b), (b, a)):
        if np.count_nonzero(
            (one < 125)
            & (
                np.asarray(Image.fromarray(other).filter(ImageFilter.MinFilter(3)))
                > 190
            )
        ) > max(1, 0.015 * count):
            return False
    return True


def _visual_witness(src, dst, r, claimed, root):
    # A font may be substituted or have no Unicode mapping. Verify the actual
    # numerator/denominator (or radicand) against visible rules at their new scale.
    cy = (r.y0 + r.y1) / 2
    features = root or _fraction_features(src, r)
    em = max(g.size for side in features for g in side)
    region = pdf.Rect(r.x0, cy - (0.18 if root else 1.2) * em, r.x1, cy + 1.4 * em)

    def crop(ink, box):
        x, y, x1, y1 = (box * pdf.Matrix(ink.zoom, ink.zoom)).irect
        return ink.pixels[max(0, y) : max(0, y1), max(0, x) : max(0, x1)]

    sample = crop(src, region)
    if not sample.size or (sample < 140).sum() < 8:
        return None
    for b in sorted(dst.bars, key=lambda b: abs(b.y0 - r.y0) + 0.1 * abs(b.x0 - r.x0)):
        k = b.width / r.width
        if tuple(b) in claimed or not 0.35 <= k <= 1.65 or abs(b.y0 - r.y0) > 96:
            continue
        y = (b.y0 + b.y1) / 2
        target = crop(
            dst,
            pdf.Rect(b.x0, y + (region.y0 - cy) * k, b.x1, y + (region.y1 - cy) * k),
        )
        if (
            target.size
            and _same_shape(
                sample,
                np.asarray(
                    Image.fromarray(target).resize(
                        (sample.shape[1], sample.shape[0]), Image.Resampling.BILINEAR
                    )
                ),
            )
            and dst.has_bar(b)
        ):
            return b
    return None


RULE_KINDS = {"分数线", "根号横线"}


def _placements(dst, r, top, bottom):
    chars = top + bottom
    # Use a relatively uncommon symbol on each side so a missing script cannot
    # prevent the other original characters from locating the fraction.
    seeds = [
        min(row, key=lambda g: len(dst.by_key[g.face, g.char]) or 10**8)
        for row in (top, bottom)
    ]
    candidates = {}
    cy = (r.y0 + r.y1) / 2
    for g in seeds:
        for target in dst.by_key[g.face, g.char]:
            scale = target.size / g.size
            if not 0.3 <= scale <= 2 or abs(target.y - g.y) > 96:
                continue
            x = target.x + (r.x0 - g.x) * scale
            y = target.y + (cy - g.y) * scale
            key = (round(x * 2), round(y * 2), round(scale * 20))
            if key in candidates:
                continue
            tol = max(0.35, 0.075 * target.size)
            hits = [
                sum(
                    dst.near(
                        ch,
                        x + (ch.x - r.x0) * scale,
                        y + (ch.y - cy) * scale,
                        scale,
                        tol,
                    )
                    for ch in row
                )
                for row in (top, bottom)
            ]
            if not min(hits) or sum(hits) < max(2, len(chars) * 0.65):
                continue
            point = pdf.Rect(
                x,
                y - r.height * scale / 2,
                x + r.width * scale,
                y + r.height * scale / 2,
            )
            candidates[key] = (sum(hits), point)
    if not candidates:
        return []
    best = max(hits for hits, _ in candidates.values())
    found = []
    for hits, box in candidates.values():
        if hits == best and not any(
            max(abs(a - b) for a, b in zip(box, v)) < 0.9 for v in found
        ):
            found.append(box)
    return found


def _split_words(src, dst):
    if not any("\u3400" <= g.char <= "\u9fff" for g in dst.glyphs):
        return
    for box, word in src.words:
        # 只报警原文留在原坐标的半个词，且丢掉的字母位置已被中文占用。
        source = sorted(src.band(box, 0.15), key=lambda g: g.x)
        if "".join(g.char for g in source) != word:
            continue
        kept = [dst.near(g, g.x, g.y, 1, 0.25) for g in source]
        if (
            sum(kept) < 2
            or len(set(kept)) == 1
            or sum(a != b for a, b in pairwise(kept)) != 1
        ):
            continue
        em = source[0].size
        nearby = [g for g in dst.band(box, em) if "\u3400" <= g.char <= "\u9fff"]
        if any(
            abs(c.y - g.y) < 0.35 * em and c.x < (g.x + g.right) / 2 < c.right
            for g, present in zip(source, kept)
            if not present
            for c in nearby
        ):
            yield Issue(
                "正文单词截断",
                box,
                repairable=False,
                detail="原文字母残留在原坐标，词内出现了中文",
            )


def _blank_issues(src, dst, blanks):
    if not blanks:
        return
    raw = {i: dst.outer_bars[i] for i in inline_blanks(dst.page, dst.outer_bars)}
    for index, (_, source_em) in blanks.items():
        bar = src.outer_bars[index]
        # 新字形带有原线的坐标。查实际落点及占用宽度，同时检查旧坐标是否还画着多余的线。
        placements = [
            (r, base, em)
            for origin, r, base, em in dst.blank_bars
            if max(abs(a - b) for a, b in zip(origin, bar)) < 0.08
        ]
        residual = any(
            i not in raw
            and max(abs(a - b) for a, b in zip(r, bar)) < 0.3
            and dst.has_bar(r)
            for i, r in enumerate(dst.outer_bars)
        )
        correct = False
        if len(placements) == 1:
            target, baseline, em = placements[0]
            intersects = any(
                g.char != "\ufffd"
                and abs(g.y - baseline) < 0.65 * em
                and g.x < target.x1 - 0.1 * em
                and g.right > target.x0 + 0.1 * em
                for g in dst.band(target, em)
            )
            correct = (
                not intersects
                and abs(target.width - bar.width * em / source_em) < 0.5
                and dst.has_bar(target)
            )
        elif not placements:
            # 原稿直接保留下来的线也可通过，但每个位置必须唯一且确实仍跨在空隙中。
            candidates = [
                i
                for i, r in raw.items()
                if abs(r.width - bar.width) < 0.5 and abs(r.y0 - bar.y0) < 65 and dst.has_bar(r)
            ]
            exact = [i for i in candidates if max(abs(a - b) for a, b in zip(raw[i], bar)) < 0.3]
            matches = exact or candidates
            if len(matches) == 1:
                del raw[matches[0]]
                correct = True
        if residual or not correct:
            yield Issue("填空横线", bar, repairable=False, detail="填空线没有独占对应的译文空位")


def _placed_ink(src, dst, formula, x, y, scale):
    """Verify actual output ink, including each rule, after translation and scaling."""
    ax, ay = formula.anchor.origin
    area = (formula.box + (-0.4, -0.4, 0.4, 0.4)) & src.page.rect
    if formula.clip is not None:
        area &= formula.clip
    # Render the translated crop at the same effective DPI as the source.
    # Magnifying a previously rasterised small fraction loses its thin rules.
    zoom = 6
    normal = pdf.Matrix(zoom, zoom)

    def crop(ink, factor, dx, dy):
        page, offset = ink.final_view() if ink.final_view else (ink.page, pdf.Point(0, 0))
        tx, ty = dx + offset.x, dy + offset.y
        placement = pdf.Matrix(factor, 0, 0, factor, tx, ty)
        pix = page.get_pixmap(
            matrix=~placement * normal, clip=area * placement, colorspace=pdf.csGRAY, annots=False
        )
        return pdf.IRect(pix.irect), pix.pil_image()

    sa, source = crop(src, 1, 0, 0)
    da, dest = crop(dst, scale, x - ax * scale, y - ay * scale)
    b = area * normal
    bounds = (
        pdf.IRect(math.ceil(b.x0), math.ceil(b.y0), math.floor(b.x1), math.floor(b.y1)) & sa & da
    )
    if bounds.is_empty:
        return False

    def aligned(image, rect):
        return image.crop(
            (bounds.x0 - rect.x0, bounds.y0 - rect.y0, bounds.x1 - rect.x0, bounds.y1 - rect.y0)
        )

    ink = np.asarray(aligned(source, sa)) < 125
    missing = ink & (np.asarray(aligned(dest, da).filter(ImageFilter.MinFilter(3))) > 192)
    # Ignore a bordering prose glyph at a line edge, but check each source
    # component separately. A tiny missing bar cannot hide in a large fraction.
    for rect in [*(g.bounds for g in formula.glyphs), *formula.paths]:
        r = (pdf.Rect(rect) * normal).irect & bounds
        if r.is_empty:
            continue
        v = np.s_[r.y0 - bounds.y0 : r.y1 - bounds.y0, r.x0 - bounds.x0 : r.x1 - bounds.x0]
        if missing[v].sum() > max(2, 0.09 * ink[v].sum()):
            return False
    return True


def _missing_formula_groups(src, dst):
    formulas = src.source_formulas
    if not formulas:
        return
    targets = defaultdict(list)
    for glyph in dst.glyphs:
        targets[glyph.char].append(glyph)
    used = set()
    for formula in sorted(formulas, key=lambda f: -len(f.glyphs)):
        if formula.boundary_warning:
            yield Issue("行内公式边界", formula.box, repairable=False, detail=formula.boundary_warning)
            continue
        ax, ay = formula.anchor.origin
        local_refs=src.nearby_references(formula.box,ay) & dst.reference_lines.keys()
        matched = None
        misplaced = False
        for anchor in sorted(targets[formula.anchor.char], key=lambda g: abs(g.y - ay)):
            if anchor in used:
                continue
            scale = anchor.size / formula.anchor.size
            if not 0.50 <= scale <= 1.5:
                continue
            tol = max(0.45, 0.085 * anchor.size)
            selected = set()
            for g in formula.glyphs:
                x = anchor.x + (g.origin[0] - ax) * scale
                y = anchor.y + (g.origin[1] - ay) * scale
                hit = next(
                    (
                        candidate
                        for candidate in dst.band(pdf.Rect(x - tol, y - tol, x + tol, y + tol))
                        if candidate.char == g.char
                        and abs(candidate.size - g.size * scale) <= tol
                        and candidate not in selected
                        and candidate not in used
                    ),
                    None,
                )
                if hit is None:
                    break
                selected.add(hit)
            else:
                if isinstance(formula, PlacedFormula) and not _placed_ink(
                    src, dst, formula, anchor.x, anchor.y, scale
                ):
                    continue
                # 句内可以换行和调整语序。跨过确有证据的栏沟或移动很远时，
                # 即使轮廓完整也不能用另一段中的公式销账。
                moved_far = abs(anchor.y-ay) > max(120., 0.22*src.page.rect.height)
                gap, target_gap = src.gutter, dst.gutter
                other_column = gap is not None and target_gap is not None and (
                    formula.box.x1 <= gap and anchor.x + (formula.box.x0-ax)*scale > target_gap
                    or formula.box.x0 >= gap and anchor.x + (formula.box.x1-ax)*scale < target_gap
                )
                target_box=pdf.Rect(anchor.x+(formula.box.x0-ax)*scale, anchor.y+(formula.box.y0-ay)*scale,
                                    anchor.x+(formula.box.x1-ax)*scale, anchor.y+(formula.box.y1-ay)*scale)
                foreign=False
                if local_refs:
                    target_refs=dst.nearby_references(target_box,anchor.y) & src.reference_lines.keys()
                    foreign=bool(target_refs and target_refs.isdisjoint(local_refs)
                                 and all(abs(dst.reference_lines[r].y0-anchor.y)>2*anchor.size for r in local_refs))
                if moved_far or other_column or foreign:
                    misplaced = True
                    continue
                matched = selected
                break
        if matched is not None:
            used.update(matched)
        elif not (
            _unchanged_patch(src, dst, formula.box)
            and all(_unchanged_patch(src, dst, pdf.Rect(g.bounds)) for g in formula.glyphs)
            and (not isinstance(formula, PlacedFormula)
                 or _placed_ink(src, dst, formula, ax, ay, 1))
        ):
            # A small terminal glyph can disappear within the whole-box pixel
            # tolerance. The fallback must also witness the ink in each glyph box.
            yield Issue(
                ("公式位置待核对" if misplaced else "独立排印公式" if isinstance(formula, PlacedFormula) else
                 "正文混排公式" if isinstance(formula, FlowFormula) else "行内公式整体"),
                formula.box, repairable=False,
                detail="完整字形的位置与原栏位、段落距离或唯一引文标记不符" if misplaced else "缺少能同时对应全部符号、括号和脚标的译侧公式",
            )


def _overlapping_prose(page):
    blocks = page.get_text("dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)["blocks"]
    rows = []
    for block in blocks:
        for line in block.get("lines", ()):
            if line["dir"] != (1.0, 0.0):
                continue
            spans = []
            for span in line["spans"]:
                if not span.get("alpha", 255):
                    continue
                count = sum("\u3400" <= c <= "\u9fff" for c in span["text"])
                if count:
                    spans.extend([span] * count)
            if len(spans) < 4:
                continue
            middle = sorted(spans, key=lambda span: span["origin"][1])[len(spans) // 2]
            box = pdf.Rect(line["bbox"])
            text = "".join(span["text"] for span in line["spans"])
            rows.append((middle["origin"][1], box, middle["size"], text))
    rows.sort(key=lambda row: row[0])
    for i, (y, box, em, text) in enumerate(rows):
        for j in range(i + 1, len(rows)):
            y2, other, size, other_text = rows[j]
            if y2 - y >= 0.38 * em:
                break
            same_row = abs(y2 - y) < 0.38 * min(em, size)
            overlap = min(box.x1, other.x1) - max(box.x0, other.x0)
            if same_row and overlap > max(3 * min(em, size), 0.34 * min(box.width, other.width)):
                if text == other_text and abs(box.x0 - other.x0) < 0.3 and abs(y2 - y) < 0.3:
                    continue
                yield Issue(
                    "译侧正文叠印", box & other, repairable=False,
                    detail="两行中文的基线过近并占用了相同横向区域",
                )


_SCATTERED = re.compile(
    r"(?:\(\s*\)[()\s=≈±+−*/|∼→←⋅×∝,\-]*\(\s*\)[()\s=≈±+−*/|∼→←⋅×∝,\-]*"
    r"[A-Za-zα-ωΑ-Ω](?:\s+[A-Za-zα-ωΑ-Ω]\b){2,}|"
    r"(?:\(\s*\)|\[\s*\])\s*[=≈≤≥±+−*/∼→←×∝-]\s*"
    r"[A-Za-zα-ωΑ-Ω](?:\s+[A-Za-zα-ωΑ-Ω]\b)+)"
)


def _scattered_runs(ink):
    # Read positions on the printed baseline. PDF stream order alone can make
    # an intact fraction look like empty parentheses followed by loose operands.
    matches = {}
    for lead in ink.glyphs:
        if lead.char not in ("(", "[") or lead.size <= 0:
            continue
        band = pdf.Rect(lead.x - 0.05 * lead.size, lead.y - 0.25 * lead.size,
                        lead.x + 36 * lead.size, lead.y + 0.25 * lead.size)
        row = sorted(ink.band(band), key=lambda g: g.x)
        text, positions, last = [], [], None
        for g in row:
            if last:
                right = last.right or last.x + 0.45 * last.size
                gap = (g.x - right) / lead.size
                if gap > 1.8:
                    break
                if gap > 0.12:
                    text.append(" ")
                    positions.append(None)
            # Some embedded spacer fonts expose an unmapped character instead
            # of a Unicode space. Treat it as a possible separator for this
            # diagnostic only; never remove an output glyph.
            text.append(" " if g.char == "\ufffd" or ord(g.char) < 32 else g.char)
            positions.append(g)
            last = g
        match = _SCATTERED.match("".join(text))
        if match:
            end = positions[match.end()-1]
            bounds = pdf.Rect(lead.x, lead.y-lead.size, end.right or end.x+end.size/2, lead.y+0.25*lead.size)
            signature = "".join(match[0].split())
            if not any(box.contains(bounds) for _, box in matches.values()):
                matches[tuple(bounds)] = signature, bounds
    return list(matches.values())


def _scattered_formula_issues(src, dst):
    suspect = _scattered_runs(dst)
    if not suspect:
        return
    original = Counter(sig for sig, _ in _scattered_runs(src))
    for signature, box in suspect:
        if original[signature]:
            original[signature] -= 1
            continue
        yield Issue("译侧公式字符离散", box, repairable=False,
                    detail="成品同一行出现空括号和游离变量，在原文中无法对应这一处排列")


def _empty_clause_issues(src,dst):
    if not src.source_formulas:
        return
    # 占位符合槽后常在公式附近留下一对分句标点。从实际 PDF 回读，
    # 对原文已有的合法标点组合按次数抵扣。
    separators=re.compile(r"[,;]\s*[,;]")
    normalize=str.maketrans({"，":",","；":";","\x01":" ","\ufffd":" "})
    literal=Counter("".join(m[0].split()) for _,text in src.prose_lines
                    for m in separators.finditer(text.translate(normalize)))
    for box,text in dst.prose_lines:
        for m in separators.finditer(text.translate(normalize)):
            mark="".join(m[0].split())
            if literal[mark]:
                literal[mark]-=1
                continue
            if any(abs(f.anchor.origin[1]-box.y0)<max(64,0.14*src.page.rect.height)
                   and f.box.x1 >= box.x0-12 and f.box.x0 <= box.x1+12
                   for f in src.source_formulas):
                yield Issue("数学分句缺项",box,repairable=False,detail="译文数学上下文的两个分句标点之间没有内容")
                break


def inspect_page(src, dst):
    issues = list(_split_words(src, dst))
    issues.extend(_missing_formula_groups(src, dst))
    issues.extend(_scattered_formula_issues(src, dst))
    issues.extend(_empty_clause_issues(src,dst))
    issues.extend(_overlapping_prose(dst.page))
    for c in dst.clearance:
        label = f"字形框净空 {c.box_gap:.2f} pt"
        if c.ink_gap is not None:
            label += f"，同一横坐标上的墨迹净空 {c.ink_gap:.2f} pt"
        issues.append(Issue(formula_clearance.KIND, c.area, repairable=bool(c.moves),
                            shifts=c.moves, swept=c.swept, detail=label))
    for box, destination, reason in misplaced_scripts(src, dst):
        issues.append(Issue("行内上下标位置", box, destination, repairable=False, detail=reason))
    for table in src.table_features[0]:
        offsets = header_offsets(table, dst)
        if offsets is None or offsets:
            issues.append(
                Issue(
                    "表头列对齐",
                    table.header,
                    repairable=offsets is not None,
                    shifts={k: (dx, 0.) for k, dx in offsets.items()} if offsets else None,
                    detail="" if offsets else "无法确认各列的对应关系",
                )
            )
    claimed = set()
    blanks = inline_blanks(src.page, src.outer_bars)
    issues.extend(_blank_issues(src, dst, blanks))
    blank_boxes = {tuple(src.outer_bars[i]) for i in blanks}
    regions = fixed_regions(src)
    for m in regions:
        if _region_problem(src, dst, m):
            issues.append(Issue(m.kind, m.area, repairable=registered(dst, m)))
    for r in src.bars:
        if tuple(r) in blank_boxes:
            continue
        if any(m.area.contains(r) for m in regions):
            continue
        if _unchanged_patch(src, dst, r):
            claimed.add(tuple(r))
            continue
        if any(
            g.name.startswith("braceh") and abs(g.right - r.x0) < 0.75
            for g in src.band(pdf.Rect(r.x0 - 20, r.y0 - 4, r.x0, r.y1 + 4))
        ):
            continue
        # A partial border of a merged cell can be as short as a fraction bar.
        # Both ends meet vertical rules; it has no numerator or denominator.
        if all(
            any(
                abs(d["rect"].x0 - x) < 0.55
                and d["rect"].width < 0.6
                and d["rect"].height > 3
                and d["rect"].y0 - 1 <= r.y0 <= d["rect"].y1 + 1
                for d in src.draws
            )
            for x in (r.x0, r.x1)
        ):
            continue
        root = _root_features(src, r)
        kind = "根号横线" if root else "分数线"
        features = root or _fraction_features(src, r)
        if not features or not src.has_bar(r):
            continue
        top, bottom = features
        if dst.has_bar(r) and all(
            sum(dst.near(g, g.x, g.y, 1, 0.65) for g in side)
            >= max(1, 0.65 * len(side))
            for side in (top, bottom)
        ):
            claimed.add(tuple(r))
            continue
        places = _placements(dst, r, top, bottom)
        aligned = [p for p in places if max(abs(a - b) for a, b in zip(p, r)) < 0.8]
        residual = not aligned and any(
            max(abs(a - b) for a, b in zip(b, r)) < 0.30 for b in dst.outer_bars
        )
        missing = [p for p in places if not dst.has_bar(p)]
        if len(places) == 1 and (missing or residual):
            p = places[0]
            scale = p.width / r.width
            certain = all(
                dst.near(
                    g,
                    p.x0 + (g.x - r.x0) * scale,
                    p.y0 + (g.y - r.y0) * scale,
                    scale,
                    max(0.35, 0.075 * g.size * scale),
                )
                for g in top + bottom
            )
            issues.append(
                Issue(
                    kind,
                    r,
                    missing[0] if missing else None,
                    residual,
                    certain,
                    "" if certain else "只有部分原文字形能对应",
                )
            )
        elif residual or missing or not places:
            witness = None if residual else _visual_witness(src, dst, r, claimed, root)
            if witness is not None:
                claimed.add(tuple(witness))
            else:
                issues.append(
                    Issue(
                        kind,
                        r,
                        repairable=False,
                        detail="目标位置不唯一" if places else "无法对应原文字形",
                    )
                )
        elif places:
            matched = min(
                places, key=lambda q: abs(q.y0 - r.y0) + 0.1 * abs(q.x0 - r.x0)
            )
            for b in dst.bars:
                if max(abs(a - c) for a, c in zip(b, matched)) < 0.75:
                    claimed.add(tuple(b))
    # 两个不同的原分式若都指向同一个缺线位置，字符相同也不足以证明对应关系。
    unique = {}
    for v in issues:
        unique.setdefault((v.kind, tuple(v.box)), v)
    issues = list(unique.values())
    proposals = [v for v in issues if v.destination is not None and v.repairable]
    for i, v in enumerate(proposals):
        for other in proposals[i + 1 :]:
            if max(abs(a - b) for a, b in zip(v.destination, other.destination)) < 0.65:
                v.repairable = other.repairable = False
                v.detail = other.detail = "多个原式对应同一目标"
    return issues
