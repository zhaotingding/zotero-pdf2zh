"""Move the original glyphs and rules of a stacked TeX expression as one PDF glyph."""

import hashlib
import re
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pymupdf as pdf
from PIL import ImageFilter
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from pypdf.generic import (
    ArrayObject,
    ByteStringObject,
    ContentStream,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
)
from utils.inline_accents import restore_glyph_metrics
from utils.inline_math import _cmap, apply_paint_edits
from utils.placed_math import (
    FlowFormula,
    FlowNote,
    PlacedFormula,
    find_flow_formulas,
    find_placed_formulas,
    painted_paths,
)
from utils.visual_math import find_visual_formulas

# Operators/symbols and upright companion faces are separate in TeX's PDF fonts.
_MATH = re.compile(
    r"(?:CM(?:MI|SY|EX|BSY|BX|R|TI)\d+|MS[AB]M\d+|"
    r"LM(?:Math|Roman)|(?:STIX.*|Cambria|XITS|Asana)Math|"
    r".*Math(?:Italic|Symbol|Extension))",
    re.IGNORECASE,
)
_WORD = re.compile(r"[a-zA-Z]{2,}")
_FUNCTIONS = {
    "log",
    "ln",
    "lim",
    "min",
    "max",
    "sin",
    "cos",
    "tan",
    "exp",
    "sup",
    "inf",
    "arg",
    "det",
}
_LARGE = re.compile(r"(?:CMEX|MathExtension)", re.IGNORECASE)
_SPECIAL = set("∑∏∫∬∮√˜ˆ¯ˉ")
_N = NameObject
COMPOUND_RIGHT_PAD = 160
COMPOUND_VERTICAL_PAD = 220


def is_math_face(name):
    return bool(_MATH.match(name.split("+")[-1]))


def math_words_only(value):
    """Latin words in this run are named math functions or single operands."""
    return all(word.lower() in _FUNCTIONS for word in _WORD.findall(value))


def is_math_text(family, value):
    family = family.split("+")[-1]
    roman = re.match(r"(?:CM(?:R|BX|TI)\d|LMRoman)", family, re.IGNORECASE)
    return is_math_face(family) and (
        not roman or math_words_only(value)
    )


def _stream(writer, data):
    value = DecodedStreamObject()
    value.set_data(data)
    return writer._add_object(value)


def _numbers(values):
    return ArrayObject(FloatObject(x) for x in values)


@dataclass
class Paint:
    index: int
    font: str
    size: float
    xscale: float
    yscale: float
    data: bytes
    glyphs: list
    advance: float
    spacing: tuple = (0.0, 0.0)
    color: tuple = ()

    @property
    def box(self):
        result = pdf.Rect(self.glyphs[0][3])
        for glyph in self.glyphs[1:]:
            result |= pdf.Rect(glyph[3])
        return result

    @property
    def text(self):
        return "".join(chr(c[0]) for c in self.glyphs)


@dataclass
class Rule:
    operations: tuple
    box: pdf.Rect
    ctm: pdf.Matrix
    polygon: tuple = ()
    clip: pdf.Rect | None = None

    @property
    def index(self):
        return self.operations[0]


def _trace(page):
    traces = defaultdict(list)
    for span in page.get_texttrace():
        family = span["font"].split("+")[-1]
        visible = (
            span["dir"] == (1, 0)
            and span["type"] == 0
            and span["opacity"] == 1
        )
        color = span["color"]
        color = (color,) if isinstance(color, (int, float)) else tuple(color or ())
        traces[family].extend(
            (char, color if visible and 0 <= char[0] <= 0x10FFFF else ()) for char in span["chars"]
        )
    return traces


def _script_position(base, script, *, nested=False, large=False):
    if base is None or script is None:
        return False
    last = base.glyphs[-1]
    x, y = script.glyphs[0][2]
    em = base.size * base.yscale
    return (
        0.38 <= script.size * script.yscale / em <= (1.02 if nested else 0.90)
        and -0.23 * em <= x - last[3][2] <= 0.35 * em
        and 0.075 * em <= abs(y - last[2][1]) <= (1.30 if large else 0.85) * em
    )


def _fraction_labels(paints, rules, faces):
    # 分数的两行都要有数学符号，并且文字要完整落在横线宽度内。
    # 在这个范围内，带括号的正体单词也是操作数，和横线一起移动。
    rows = defaultdict(list)
    for p in paints:
        if p:
            y = p.glyphs[0][2][1]
            rows[int(y // 16)].append((p, p.box, y))
    labels = set()
    for rule in rules:
        bar = rule.box
        if not 2 < bar.width < 160:
            continue
        cy = (bar.y0 + bar.y1) / 2
        sides = [[], []]
        for row in range(int((cy - 16) // 16), int((cy + 22) // 16) + 1):
            for p, box, y in rows.get(row, ()):
                em = p.size * p.yscale
                if box.x0 < bar.x0 - 0.6 or box.x1 > bar.x1 + 0.6:
                    continue
                if 0.15 < cy - y < 0.90 * em:
                    sides[0].append(p)
                elif 0.15 < y - cy < 1.50 * em:
                    sides[1].append(p)
        if all(
            any(
                is_math_text(faces[p.font], p.text)
                or any(c in "()|=+−∣" for c in p.text)
                for p in side
            )
            for side in sides
        ):
            labels.update(p.index for side in sides for p in side)
    return labels


def _paints(page, ops, fonts, known_math, rules, collect_visual=False, *, flow=False):
    # Match simple-font bytes to the actual glyphs in paint order. A different count
    # (e.g. a nested Form reusing the face) disqualifies the face on this page.
    traces = _trace(page)
    faces = {}
    for name, resource in fonts.items():
        font = resource.get_object()
        if isinstance(font, DictionaryObject):
            faces[name] = str(font.get("/BaseFont", "")).split("+")[-1].lstrip("/")
    offsets = Counter()
    text_shows = []
    visual_shows = []
    upright_labels = set()
    text_operands = set()
    ctm = tm = pdf.Matrix(1, 1)
    font, size = None, 0
    params = {b"Tc": 0.0, b"Tw": 0.0, b"Tz": 100.0, b"Ts": 0.0, b"Tr": 0.0}
    defaults = params.copy()
    stack = []
    for i, (args, op) in enumerate(ops):
        if op == b"q":
            stack.append((ctm, font, size, params.copy()))
        elif op == b"Q" and stack:
            ctm, font, size, params = stack.pop()
        elif op == b"cm":
            ctm = pdf.Matrix(*map(float, args)) * ctm
        elif op == b"BT":
            tm = pdf.Matrix(1, 1)
        elif op == b"Tm":
            tm = pdf.Matrix(*map(float, args))
        elif op == b"Tf":
            font, size = args[0], float(args[1])
        elif op in params:
            params[op] = float(args[0])
        elif op in (b"Tj", b"TJ", b"'", b'"'):
            if op == b'"':
                params[b"Tw"], params[b"Tc"] = map(float, args[:2])
            parts = args[0] if op == b"TJ" else args[-1:]
            data = b"".join(v for v in parts if isinstance(v, bytes))
            family = faces.get(font)
            start = offsets[family]
            offsets[family] += len(data)
            glyphs = traces.get(family, ())[start : start + len(data)]
            colors = {color for _, color in glyphs}
            color = next(iter(colors)) if len(colors) == 1 else ()
            plain = bool(color) and max(color) == 0
            mx = tm * ctm
            paint = None
            ordinary_spacing = params == defaults
            if (
                data
                and len(glyphs) == len(data)
                and (plain or flow and color and max(color) < 0.5)
                and (
                    ordinary_spacing
                    or collect_visual
                    and all(params[key] == defaults[key] for key in (b"Tz", b"Ts", b"Tr"))
                )
                and size > 0
                and mx.a > 0
                and mx.d > 0
                and abs(mx.b) + abs(mx.c) < 1e-6
                and op in (b"Tj", b"TJ")
                and fonts[font].get("/Subtype") in ("/Type1", "/TrueType")
            ):
                chars = [g for g, ok in glyphs]
                value = "".join(chr(g[0]) for g in chars)
                math = is_math_text(family, value)
                if not known_math:
                    # Some publishers use ordinary embedded faces for every
                    # operand. Text alone is insufficient evidence on those pages.
                    math = (
                        bool(value.strip())
                        and math_words_only(value)
                        and "\ufffd" not in value
                    )
                label = not math and re.fullmatch(r"[^\W\d_][\w-]*", value)
                possible_operand = bool(rules and not math and _WORD.search(value))
                legacy = plain and ordinary_spacing and (
                    math
                    or label
                    or possible_operand
                    or value.strip() in {"=", ":=", "≤", "≥", "+", "−"}
                )
                if legacy or collect_visual:
                    face = fonts[font]
                    widths = face.get("/Widths")
                    if widths is not None:
                        # pypdf leaves indirect arrays unresolved when accessed via get().
                        widths = widths.get_object()
                    first = int(face.get("/FirstChar", 0))
                    if isinstance(widths, ArrayObject) and all(
                        0 <= b - first < len(widths) for b in data
                    ):
                        delta = sum(float(widths[b - first]) for b in data) - sum(
                            float(v) for v in parts if not isinstance(v, bytes)
                        )
                        tc, tw = params[b"Tc"], params[b"Tw"]
                        # An empty TJ has no character/word spacing. Preserve
                        # the full advance of the original show in font units.
                        delta += 1000 * (tc * len(data) + tw * data.count(b" ")) / size
                        candidate = Paint(i, font, size, mx.a, mx.d, data, chars, delta,
                                          (tc, tw), color)
                        if collect_visual:
                            visual_shows.append((family, candidate))
                        if legacy:
                            paint = candidate
                            if label:
                                upright_labels.add(i)
                            if possible_operand:
                                text_operands.add(i)
            text_shows.append((family, paint))
        elif op in (b"Do", b"BI", b"INLINE IMAGE"):
            text_shows.append((None, None))
    paints = [
        paint if offsets[face] == len(traces.get(face, ())) else None
        for face, paint in text_shows
    ]
    in_fraction = _fraction_labels(paints, rules, faces) if text_operands else set()
    # 横线以外只接受基线、字号能证实的正体上下标。其余单词仍交给正文翻译。
    for i, paint in enumerate(paints):
        if paint is None or paint.index in in_fraction:
            continue
        if paint.index not in upright_labels:
            if paint.index in text_operands:
                paints[i] = None
            continue
        base = paints[i - 1] if i else None
        # TeX 在最小脚注字号下可用同一字号继续嵌套一层上标，再比较一次基线。
        nested = i >= 2 and _script_position(paints[i - 2], base)
        # 大型运算符的字形原点可能在常规基线上方，侧边下限会离原点超过一 em。
        large = (
            base is not None
            and len(base.glyphs) == 1
            and bool(_LARGE.match(faces[base.font]))
        )
        if not _script_position(base, paint, nested=nested, large=large):
            paints[i] = None
    return paints, faces, [
        paint for face, paint in visual_shows if offsets[face] == len(traces[face])
    ]


def _rules(page, ops, *, filled_paths=None):
    # Use MuPDF's effective stroke width/color, and only remove the matched path
    # operators. Longer table borders and multipart paths stay in the source.
    drawings = {}
    polygons = {}
    line_strokes = {}
    draws=page.get_drawings(extended=filled_paths is not None)
    for draw,skeleton,extent,clip in painted_paths(draws):
        if (filled_paths is not None and draw["type"] == "f"
                and draw["fill"] == (0.0, 0.0, 0.0) and draw["fill_opacity"] == 1
                and draw["items"] and all(item[0] == "l" for item in draw["items"])):
            polygons[tuple(round(v, 3) for v in draw["rect"])] = draw
        if len(draw["items"]) != 1 or draw["dashes"] not in (None, "[] 0"):
            continue
        r = draw["rect"]
        if draw["type"] == "s" and draw["items"][0][0] == "l":
            if (
                not 0 < draw["width"] < 1.6
                or any(draw["lineCap"])
                or draw["stroke_opacity"] != 1
                or draw["color"] != (0.0, 0.0, 0.0)
            ):
                continue
            if r.height >= 0.005:
                if filled_paths is not None:
                    _,a,b=draw["items"][0]
                    key=tuple(sorted(tuple(round(v,3) for v in pt) for pt in (a,b)))
                    normal=pdf.Point(a.y-b.y,b.x-a.x)*(draw["width"]/(2*abs(b-a)))
                    line_strokes[key]=(extent,(a+normal,b+normal,b-normal,a-normal),clip)
                continue
            ink = extent
        elif (
            draw["type"] == "f"
            and draw["items"][0][0] == "re"
            and 0 < r.height < 1.6
            and draw["fill_opacity"] == 1
            and draw["fill"] == (0.0, 0.0, 0.0)
        ):
            ink = r
        else:
            continue
        if r.width >= 1:
            drawings[tuple(round(v, 2) for v in r)] = ink,clip
    rules = []
    ctm, stack, path = pdf.Matrix(1, 1), [], []
    for i, (args, op) in enumerate(ops):
        if op == b"q":
            stack.append(ctm)
        elif op == b"Q" and stack:
            ctm = stack.pop()
        elif op == b"cm":
            ctm = pdf.Matrix(*map(float, args)) * ctm
        elif op in (b"m", b"re", b"l", b"c", b"v", b"y", b"h", b"W", b"W*"):
            path.append((i, op, args, ctm))
        elif op in (b"S", b"s", b"n", b"f", b"f*", b"F", b"B", b"B*", b"b", b"b*"):
            commands = [item[1] for item in path]
            if op in (b"S", b"s") and commands in ([b"m", b"l"], [b"m", b"l", b"h"]):
                a, b = [pdf.Point(*item[2]) * item[3] for item in path[:2]]
                key=tuple(sorted(tuple(round(v,3) for v in (pt*page.transformation_matrix)) for pt in (a,b)))
                if key in line_strokes:
                    ink,outline,clip=line_strokes[key]
                    filled_paths.append(Rule((*[item[0] for item in path],i),ink,ctm,outline,clip))
                    path.clear()
                    continue
                rect = pdf.Rect(a, b).normalize()
            elif op in (b"f", b"f*", b"F") and commands == [b"re"]:
                x, y, width, height = map(float, path[0][2])
                rect = pdf.Rect(x, y, x + width, y + height).normalize() * path[0][3]
            elif (polygons and op in (b"f", b"f*", b"F") and commands[:1] == [b"m"]
                  and all(cmd == b"l" for cmd in commands[1:] if cmd != b"h")
                  and b"h" not in commands[:-1]):
                points = tuple(pdf.Point(*item[2]) * item[3] * page.transformation_matrix
                               for item in path if item[1] != b"h")
                rect = pdf.Rect(min(p.x for p in points), min(p.y for p in points),
                                max(p.x for p in points), max(p.y for p in points))
                if tuple(round(v, 3) for v in rect) in polygons:
                    filled_paths.append(Rule((*[item[0] for item in path], i), rect, ctm, points))
                path.clear()
                continue
            else:
                path.clear()
                continue
            rect = rect * page.transformation_matrix
            matched = drawings.get(tuple(round(v, 2) for v in rect))
            if matched is not None:
                ink,clip=matched
                rules.append(Rule((*[item[0] for item in path], i), ink, ctm,clip=clip))
            path.clear()
    return rules


def inline_blanks(page, bars):
    """Find a rule spanning empty space between two characters on the same baseline."""
    if not bars:
        return {}
    rows = defaultdict(list)
    for span in page.get_texttrace():
        if span["type"] not in (0, 1) or span["opacity"] <= 0 or span["dir"] != (1, 0):
            continue
        for code, _, (x, y), box in span["chars"]:
            if not 0 <= code <= 0x10FFFF or chr(code).isspace():
                continue
            rows[int(y // 12)].append((x, box[2], y, span["size"]))
    found = {}
    for i, bar in enumerate(bars):
        cy = (bar.y0 + bar.y1) / 2
        near = [
            g
            for row in range(int(cy // 12) - 1, int(cy // 12) + 2)
            for g in rows.get(row, ())
        ]
        for x, _, y, em in near:
            if not (
                1.2 * em <= bar.width <= 12 * em
                and 0.03 * em < cy - y < 0.38 * em
                and -0.08 * em <= x - bar.x1 <= 0.65 * em
            ):
                continue
            line = [g for g in near if abs(g[2] - y) <= 0.18 * em]
            if any(
                -0.08 * em <= bar.x0 - right <= 0.75 * em for _, right, _, _ in line
            ) and not any(
                a < bar.x1 - 0.1 * em
                and b > bar.x0 + 0.1 * em
                and y - 0.85 * em < baseline < y + 0.55 * em
                for a, b, baseline, _ in near
            ):
                found[i] = y, em
                break
    return found


def _groups(paints):
    group, box = [], pdf.Rect()
    for paint in [*paints, None]:
        if paint:
            r = paint.box
            em = max(
                paint.size * paint.yscale,
                group[0].size * group[0].yscale if group else 0,
            )
        if group and (
            paint is None
            or r.x0 > box.x1 + 1.65 * em
            or r.x1 < box.x0 - 0.8 * em
            or r.y0 > box.y1 + 0.5 * em
            or r.y1 < box.y0 - 0.5 * em
            or (
                r.x1 < group[-1].box.x0 - 2 * em
                and abs(paint.glyphs[0][2][1] - group[-1].glyphs[-1][2][1]) > 1.35 * em
            )
        ):
            yield group, box
            group, box = [], pdf.Rect()
        if paint:
            group.append(paint)
            box |= r


def _has_numerator_and_denominator(rule, group, em):
    box = rule.box
    ys = [
        y
        for paint in group
        for _, _, (x, y), _ in paint.glyphs
        if box.x0 - 0.2 * em <= x < box.x1
    ]
    return any(box.y0 - em < y < box.y0 for y in ys) and any(
        box.y1 < y < box.y1 + 1.6 * em for y in ys
    )


def _compound_font(writer, fonts, paints, rules, box, baseline, em, originals, text=None):
    # All original font outlines, glyph positions and the actual thickness of
    # every rule share a single coordinate system inside the Type 3 glyph.
    scale = 1000 / em
    width = box.width * scale
    bounds = (
        -em * scale * 0.12,
        (baseline - box.y1) * scale - COMPOUND_VERTICAL_PAD,
        width + COMPOUND_RIGHT_PAD,
        (baseline - box.y0) * scale + COMPOUND_VERTICAL_PAD,
    )
    coords = " ".join(f"{f:.6f}" for f in bounds)
    # Even-odd fill of two identical rectangles paints no ink. It makes the
    # native parser measure the full advance, including nested text at the
    # left of the first radical or rule, when reflowing surrounding prose.
    extent = f"0 0 {width:.6f} 1 re"
    metrics = f"{width:.6f} 0 {coords} d1"
    # 外层用 Ts 让整式落在正文基线上。CharProc 内再画子字形时不能继承同一次抬升。
    parts = [f"q {scale:.9f} 0 0 {scale:.9f} 0 0 cm", "BT", "0 Ts", "100 Tz", "0 Tc", "0 Tw"]
    used = DictionaryObject()
    letters = [
        (glyph, byte, paint)
        for paint in paints
        for byte, glyph in zip(paint.data, paint.glyphs, strict=True)
        if not text or not chr(glyph[0]).isspace()
    ]
    if text:
        # The Unicode mapping and the PDF glyph positions must use the same
        # visual order. The round-trip check still guards the rendered ink.
        letters.sort(key=lambda item: item[0][2])
    previous = None
    for glyph, byte, paint in letters:
        if paint is not previous:
            used[paint.font] = fonts.raw_get(paint.font)
            parts.append(f"{paint.font} {paint.size:.7f} Tf")
            previous = paint
        x, y = glyph[2]
        parts.append(
            f"{paint.xscale:.7f} 0 0 {paint.yscale:.7f} {x - box.x0:.7f} {baseline - y:.7f} Tm <{byte:02x}> Tj"
        )
    parts.append("ET")
    for rule in rules:
        r = rule.box
        clipped=rule.clip is not None and not rule.clip.contains(r)
        if clipped:
            c=rule.clip
            parts.append(f"q {c.x0-box.x0:.7f} {baseline-c.y1:.7f} {c.width:.7f} {c.height:.7f} re W n")
        if rule.polygon:
            for j, p in enumerate(rule.polygon):
                parts.append(f"{p.x - box.x0:.7f} {baseline - p.y:.7f} {'l' if j else 'm'}")
            parts.append("h f")
        else:
            parts.append(f"{r.x0 - box.x0:.7f} {baseline - r.y1:.7f} {r.width:.7f} {r.height:.7f} re f")
        if clipped:
            parts.append("Q")
    parts.append("Q")
    # The empty measurement path is only for the parser. Some viewers
    # antialias its edges as a hairline even with even-odd cancellation.
    actual = _stream(writer, "\n".join([metrics, *parts]).encode("ascii"))
    # Flat inline metrics leave a gap between consecutive printed lines. A
    # tall fraction otherwise causes BabelDOC to merge both lines' formulas,
    # even across intervening prose. Only the temporary input uses this face.
    bottom, top = bounds[1], bounds[3]
    sy = 620 / (top - bottom)
    proxy = [
        metrics,
        f"q 1 0 0 {sy:.9f} 0 {-bottom * sy:.8f} cm",
        f"{extent} {extent} f*",
        *parts,
        "Q",
    ]
    glyph = _stream(writer, "\n".join(proxy).encode("ascii"))
    logical = text or "".join(p.text for p in paints) or "_"
    fingerprint = hashlib.sha256(logical.encode()).hexdigest()[:20]
    original = _cmap({b"\x01": logical}, "CompoundUnicode" + fingerprint)
    marked = _cmap({b"\x01": "\ue000"}, "PDF2zhInlineCompound" + fingerprint)
    face = _N("/CMMICompound")
    alias = _N(f"/PDF2zhCompound{glyph.idnum}")
    while alias in fonts:
        alias = _N(str(alias) + "X")
    fonts[alias] = writer._add_object(
        DictionaryObject(
            {
                _N("/Type"): _N("/Font"),
                _N("/Subtype"): _N("/Type3"),
                _N("/BaseFont"): face,
                # The native paragraph detector derives Type 3 point size from the
                # global ascent minus descent. Use one em while classifying the text,
                # then restore the true paint bounds (also declared by d1) on export.
                _N("/FontBBox"): _numbers((bounds[0], -200, bounds[2], 800)),
                _N("/PDF2zhPaintBounds"): _numbers(bounds),
                _N("/PDF2zhSourcePaint"): actual,
                _N("/FontMatrix"): _numbers((0.001, 0, 0, 0.001, 0, 0)),
                _N("/CharProcs"): DictionaryObject({_N("/formula"): glyph}),
                _N("/Encoding"): DictionaryObject(
                    {
                        _N("/Type"): _N("/Encoding"),
                        _N("/Differences"): ArrayObject(
                            [NumberObject(1), _N("/formula")]
                        ),
                    }
                ),
                _N("/FirstChar"): NumberObject(1),
                _N("/LastChar"): NumberObject(1),
                _N("/Widths"): _numbers([width]),
                _N("/Resources"): DictionaryObject({_N("/Font"): used}),
                _N("/ToUnicode"): _stream(writer, marked),
            }
        )
    )
    originals[(alias[1:], face[1:])] = marked, original
    return alias, width


def _protect_group(writer, fonts, group, strokes, box, baseline, em, originals, edits, text=None):
    alias, width = _compound_font(
        writer, fonts, group, strokes, box, baseline, em, originals, text
    )
    for paint in group:
        edits[paint.index] = (1, [([_numbers([-paint.advance])], b"TJ")])
    for stroke in strokes:
        for index in stroke.operations:
            edits[index] = (1, [])
    first = group[0]
    x, y = first.glyphs[0][2]
    fs = em / first.yscale
    lead = (x - box.x0) * 1000 / em
    tail = width - lead
    slot = [
        ([alias, FloatObject(fs)], b"Tf"),
        ([FloatObject(100 * first.yscale / first.xscale)], b"Tz"),
        ([FloatObject((y - baseline) / first.yscale)], b"Ts"),
        ([ArrayObject([FloatObject(lead), ByteStringObject(b"\x01"), FloatObject(tail)])], b"TJ"),
        ([NumberObject(0)], b"Ts"),
        ([NumberObject(100)], b"Tz"),
        ([first.font, FloatObject(first.size)], b"Tf"),
    ]
    tc, tw = first.spacing
    if tc or tw:
        slot[:0] = [([NumberObject(0)], b"Tc"), ([NumberObject(0)], b"Tw")]
        slot.extend([([FloatObject(tc)], b"Tc"), ([FloatObject(tw)], b"Tw")])
    edits[first.index][1][:0] = slot
    return alias


def _visual_groups(formulas, paints, rules, edits):
    # Every visible glyph must belong to a complete editable text operator.
    # Losing just a comma, script or neighbouring word disqualifies the rewrite.
    glyphs = defaultdict(list)
    by_index = {}
    for paint in paints:
        by_index[paint.index] = paint
        for code, _, (x, y), _ in paint.glyphs:
            if not chr(code).isspace():
                glyphs[code, x, y].append(paint.index)
    spaces = [p for p in paints if p.text.isspace()]
    for formula in formulas:
        if formula.boundary_warning:
            continue
        expected = {g.key for g in formula.glyphs}
        operators = [glyphs.get(key, ()) for key in expected]
        if any(len(found) != 1 for found in operators):
            continue
        indexes = sorted({found[0] for found in operators})
        if any(i in edits for i in indexes):
            continue
        strokes = []
        if hasattr(formula, "paths"):
            # The rendered source is the inventory. Never silently omit a path
            # that the writer cannot represent, even when all its letters match.
            for path in formula.paths:
                matches = [r for r in rules if max(abs(a-b) for a,b in zip(r.box, path)) < 0.05
                           and r.index not in edits]
                if len(matches) != 1:
                    break
                strokes.append(matches[0])
            if len(strokes) != len(formula.paths):
                continue
        elif any(rule.box.intersects(formula.box) for rule in rules):
            continue
        group = [by_index[i] for i in indexes]
        if len({p.color for p in group}) != 1:
            continue
        used = {
            (code, x, y)
            for paint in group
            for code, _, (x, y), _ in paint.glyphs
            if not chr(code).isspace()
        }
        if used == expected:
            if isinstance(formula, (PlacedFormula, FlowFormula)):
                # Spacing shows within the source equation must move too. A
                # second row of leftover spaces can join unrelated formula slots.
                group.extend(p for p in spaces if p.index not in edits and all(
                    formula.box.contains((pdf.Point(b[:2]) + pdf.Point(b[2:])) / 2)
                    for _, _, _, b in p.glyphs))
            yield formula, group, strokes


def _split_text_shows(ops, paints, formulas):
    """Keep TJ kerning and advancing prose on both sides of a formula boundary."""
    owners = {g.key: i for i, f in enumerate(formulas) for g in f.glyphs}
    pieces = {}
    for paint in paints:
        labels = [owners.get((code, *pos)) for code, _, pos, _ in paint.glyphs]
        if len(set(labels)) <= 1:
            continue
        args, op = ops[paint.index]
        chunks, run = [], ArrayObject()
        offset = 0
        for part in args[0] if op == b"TJ" else args:
            if not isinstance(part, bytes):
                run.append(part)
                continue
            for byte in part:
                if offset and labels[offset] != labels[offset-1] and run:
                    chunks.append(([run], b"TJ"))
                    run = ArrayObject()
                if run and isinstance(run[-1], bytes):
                    run[-1] = ByteStringObject(run[-1] + bytes([byte]))
                else:
                    run.append(ByteStringObject(bytes([byte])))
                offset += 1
        if run:
            chunks.append(([run], b"TJ"))
        pieces[paint.index] = chunks
    for i in sorted(pieces, reverse=True):
        ops[i:i+1] = pieces[i]
    return bool(pieces)


def _rewrite(writer, page, visual, originals, *, structured=True, exclude=(), regions=None):
    if "/Resources" not in page or "/Contents" not in page or visual.rotation:
        return False
    resources = DictionaryObject(page["/Resources"])
    if "/Font" not in resources:
        return False
    fonts = DictionaryObject(resources["/Font"])
    content = ContentStream(page["/Contents"], writer, forced_encoding="bytes")
    ops = content.operations
    placed = find_placed_formulas(visual) if structured else []
    flow = find_flow_formulas(visual, placed) if structured else []
    polygons = []
    rules = _rules(visual, ops, filled_paths=polygons if placed else None)
    known_math = any(is_math_face(face[3]) for face in visual.get_fonts())
    formulas = find_visual_formulas(visual)
    if not (known_math or rules or formulas or placed or flow):
        return False
    collect = bool(formulas or placed or flow)
    paints, faces, visual_paints = _paints(visual, ops, fonts, known_math, rules, collect, flow=bool(flow))
    if flow and _split_text_shows(ops, visual_paints, flow):
        polygons.clear()
        rules = _rules(visual, ops, filled_paths=polygons if placed else None)
        paints, faces, visual_paints = _paints(visual, ops, fonts, known_math, rules, collect, flow=True)
    edits = {}
    # The publisher's complete placed expression takes precedence over a
    # recognisable subset (for example only the numerator or first function).
    distinct_line_metrics = False
    for formula, group, strokes in _visual_groups(placed + flow, visual_paints, rules + polygons, edits):
        bounds=tuple(formula.box)
        if bounds in exclude:
            continue
        if regions is not None:
            regions.add(bounds)
        y, size = (formula.line_y, formula.line_size) if isinstance(formula, FlowNote) else (
            formula.anchor.origin[1], formula.anchor.size)
        _protect_group(writer, fonts, group, strokes, formula.box, y, size,
                       originals, edits, formula.text)
        if isinstance(formula, FlowFormula) and formula.starts_row:
            distinct_line_metrics = True
    # 用有真实宽度的字形替代画在绝对坐标上的填空线。译文换行时整条线随段落移动。
    for i, (baseline, em) in inline_blanks(visual, [r.box for r in rules]).items():
        rule = rules[i]
        if rule.index in edits:
            continue
        alias, _ = _compound_font(
            writer, fonts, [], [rule], rule.box, baseline, em, originals
        )
        fonts[alias][_N("/PDF2zhBlankSource")] = _numbers(rule.box)
        origin = pdf.Point(rule.box.x0, baseline) * ~visual.transformation_matrix
        matrix = pdf.Matrix(1, 0, 0, 1, origin.x, origin.y) * ~rule.ctm
        for index in rule.operations:
            edits[index] = (1, [])
        edits[rule.operations[-1]] = (
            1,
            [
                ([], b"q"),
                ([NumberObject(0)], b"g"),
                ([], b"BT"),
                ([alias, FloatObject(em)], b"Tf"),
                (_numbers(matrix), b"Tm"),
                ([NumberObject(0)], b"Ts"),
                ([NumberObject(100)], b"Tz"),
                ([NumberObject(0)], b"Tr"),
                ([ByteStringObject(b"\x01")], b"Tj"),
                ([], b"ET"),
                ([], b"Q"),
            ],
        )
    for group, box in _groups([p if p is None or p.index not in edits else None for p in paints]):
        first = group[0]
        em = max(p.size * p.yscale for p in group)
        strokes = [
            r
            for r in rules
            if r.index not in edits
            and box.x0 - 0.25 * em <= r.box.x0
            and r.box.x1 <= box.x1 + 0.25 * em
            and box.y0 - 0.18 * em <= (r.box.y0 + r.box.y1) / 2 <= box.y1 + 0.18 * em
            and first.index - 12 <= r.index <= group[-1].index + 12
        ]
        special = any(
            _LARGE.match(faces[p.font]) or not _SPECIAL.isdisjoint(p.text)
            for p in group
        )
        if not known_math:
            has_root = strokes and any("√" in p.text for p in group)
            if not has_root and not any(
                _has_numerator_and_denominator(r, group, em) for r in strokes
            ):
                continue
        # Indexes and relational signs can otherwise be detached altogether at
        # the next line or silently left at their original English location.
        indexed = len({round(p.size * p.yscale, 1) for p in group}) > 1
        relation = any(not set("=:≤≥≈∈").isdisjoint(p.text) for p in group)
        if not (strokes or special or indexed or relation) or len(group) < 2:
            continue
        for stroke in strokes:
            box |= stroke.box
        # A dominant full-size baseline places fractions and leading root glyphs
        # on the neighbouring text line even when the numerator was painted first.
        baselines = Counter(
            round(g[2][1], 2)
            for p in group
            if p.size * p.yscale >= 0.95 * em
            for g in p.glyphs
            if chr(g[0]) not in _SPECIAL and not _LARGE.match(faces[p.font])
        )
        baseline = (
            baselines.most_common(1)[0][0]
            if baselines
            else (box.y0 + box.y1) / 2 + em * 0.25
        )
        _protect_group(writer, fonts, group, strokes, box, baseline, em, originals, edits)
    for formula, group, _ in _visual_groups(formulas, visual_paints, rules, edits):
        _protect_group(
            writer, fonts, group, [], formula.box, formula.anchor.origin[1],
            formula.anchor.size, originals, edits, formula.text
        )
    if distinct_line_metrics:
        # BabelDOC 0.7.1 对从前页复用的字体会把下降部记为零。空格等小字形
        # 因而跨过行间隙，段内的两个物理行被归为同一行。字典按页独立，
        # 轮廓、宽度、编码仍共用原资源，原段落与送译上下文完整保留。
        for name in dict.fromkeys(a[0] for a, op in ops if op == b"Tf"):
            if name not in fonts or fonts[name].get("/Subtype") == "/Type3":
                continue
            font = DictionaryObject(fonts[name])
            font[_N("/PDF2zhPageFont")] = NumberObject(page.indirect_reference.idnum)
            fonts[name] = writer._add_object(font)
    if edits:
        page[_N("/Contents")] = _stream(writer, apply_paint_edits(content, edits))
        resources[_N("/Font")] = fonts
        page[_N("/Resources")] = resources
    return bool(edits)


def restore_compound(doc, ref):
    # 双语拼版可能共用字体。若引擎只保留了临时形状，不能将其当成最终公式交付。
    kind, bounds = doc.xref_get_key(ref, "PDF2zhPaintBounds")
    if kind != "array":
        kind, value = doc.xref_get_key(ref, "ToUnicode")
        if kind == "xref" and b"/CMapName /PDF2zhInlineCompound" in doc.xref_stream(
            int(value.split()[0])
        ):
            raise ValueError("输出缺少复合公式的原始边界")
        return False
    kind, source = doc.xref_get_key(ref, "PDF2zhSourcePaint")
    if kind != "xref":
        raise ValueError("输出缺少复合公式的原始字形")
    doc.xref_set_key(ref, "CharProcs/formula", source)
    doc.xref_set_key(ref, "FontBBox", bounds)
    doc.xref_set_key(ref, "PDF2zhPaintBounds", "null")
    doc.xref_set_key(ref, "PDF2zhSourcePaint", "null")
    restore_glyph_metrics(doc, ref, "formula")
    return True


def restore_dual_source(source, outputs, config):
    """Use the actual publisher page on the original side of a bilingual PDF."""
    for path in outputs:
        if not str(path).lower().endswith(".dual.pdf"):
            continue
        with pdf.open(source) as original, pdf.open(path) as doc:
            before = config.trans_first or config.enhance_compatibility
            alternating = config.dual_mode == "TB"
            count = len(doc) // 2 if alternating else len(doc)
            if count > len(original) or (alternating and len(doc) % 2):
                raise ValueError("双语译本与原稿页数不匹配")
            for i in range(count):
                page = doc[2 * i + int(before) if alternating else i]
                if not any(ft[3] == "CMMICompound" for ft in page.get_fonts(full=True)):
                    continue
                rect = page.rect
                if alternating:
                    # Retain the page object, destinations and annotation links.
                    ref = doc.get_new_xref()
                    doc.update_object(ref, "<<>>")
                    doc.update_stream(ref, b"")
                    page.set_contents(ref)
                    page.show_pdf_page(rect, original, i)
                else:
                    # BabelDOC allocates each side its own page width and centers
                    # the shorter page vertically when their heights differ.
                    size = original[i].rect
                    x = rect.width - size.width if before else 0
                    y = (rect.height - size.height) / 2
                    region = pdf.Rect(x, y, x + size.width, y + size.height)
                    wrappers = [
                        ref
                        for ref, _, parent, box in page.get_xobjects()
                        if not parent
                        and max(
                            abs(a - b)
                            for a, b in zip(
                                pdf.Rect(box) * page.transformation_matrix, region
                            )
                        )
                        < 0.05
                    ]
                    if len(wrappers) != 1:
                        raise ValueError(f"不能确认双语译本第 {i + 1} 页的原文位置")
                    # Swap the whole original Form: copying the page over the
                    # old one would leave the temporary text selectable underneath.
                    scratch = doc.new_page(width=rect.width, height=rect.height)
                    scratch.show_pdf_page(region, original, i)
                    wrapper = next(x[0] for x in scratch.get_xobjects() if x[2] == 0)
                    doc.xref_copy(wrapper, wrappers[0])
                    doc.delete_page(-1)
            doc.saveIncr()


def _same_ink(source, restored, regions=(), hits=None):
    # Compare the actual paint that each reader will display after extraction.
    # Subpixel font hinting may change, while displaced glyphs or rules may not.
    def gray(page):
        return page.get_pixmap(matrix=pdf.Matrix(2, 2), colorspace=pdf.csGRAY, annots=False).pil_image()

    left, right = gray(source), gray(restored)
    if left.size != right.size:
        return False
    same = True
    for a, b in ((left, right), (right, left)):
        displaced = (np.asarray(a) < 110) & (np.asarray(b.filter(ImageFilter.MinFilter(3))) > 200)
        if displaced.sum() > 2:
            if hits is None:
                return False
            same = False
            for bounds in regions:
                box = (pdf.Rect(bounds) + (-1, -1, 1, 1)) & source.rect
                x, y, x1, y1 = (box * pdf.Matrix(2, 2)).irect
                if displaced[y:y1, x:x1].any():
                    hits.add(bounds)
    return same


def _write(source, path, doc, indexes, legacy=(), exclude=None, regions=None):
    originals, changed = {}, []
    with (
        PdfReader(source) as reader,
        closing(PdfWriter(reader, incremental=True)) as writer,
    ):
        for i in indexes:
            if _rewrite(
                writer,
                writer.pages[i],
                doc[i],
                originals,
                structured=i not in legacy,
                exclude=exclude.get(i, ()) if exclude else (),
                regions=regions.setdefault(i, set()) if regions is not None else None,
            ):
                changed.append(i)
        if changed:
            writer.write(path)
    return originals, changed


def _unchanged_pages(doc, path, indexes, regions=None, failed=None):
    accepted, seen = set(), set()
    with pdf.open(path) as check:
        for i in indexes:
            for ref, _, kind, name, *_ in check[i].get_fonts():
                if kind == "Type3" and name == "CMMICompound" and ref not in seen:
                    restore_compound(check, ref)
                    seen.add(ref)
            if _same_ink(
                doc[i],
                check[i],
                regions.get(i, ()) if regions else (),
                failed.setdefault(i, set()) if failed is not None else None,
            ):
                accepted.add(i)
    return accepted


def _local_exclusions(source, probe, doc, i, regions, hits):
    """Retest just the failing page. A neighbouring good object may share the damaged pixels."""

    def valid(omit):
        _, changed = _write(source, probe, doc, [i], exclude={i: omit})
        return not changed or i in _unchanged_pages(doc, probe, [i])

    omit = set(hits)
    if not valid(omit):
        omit = set(regions)
        if not valid(omit):
            return None
    if len(omit) > 1:
        # 成批放回可疑组；只有整批无法通过时才拆开复测。
        pending = [sorted(omit)]
        while pending:
            block = pending.pop()
            if valid(omit - set(block)):
                omit.difference_update(block)
            elif len(block) > 1:
                mid = len(block) // 2
                pending.extend((block[:mid], block[mid:]))
    return omit


@contextmanager
def prepare_compound_math(source, skip_last=0):
    with TemporaryDirectory(prefix="pdf2zh-compound-") as temp:
        path = Path(temp) / Path(source).name
        with pdf.open(source) as doc:
            regions, failed = {}, {}
            try:
                maps, changed = _write(
                    source, path, doc, range(max(0, len(doc) - skip_last)), regions=regions
                )
            except PdfReadError as exc:
                # 原流程可以用 MuPDF 打开部分无法用 pypdf 拆解的内容流。
                print(f"复合公式预处理沿用原稿：{exc}")
                maps, changed = {}, []
            if changed:
                rejected = set(changed) - _unchanged_pages(doc, path, changed, regions, failed)
                if rejected:
                    exclude, legacy = {}, set()
                    with TemporaryDirectory(dir=temp) as trial:
                        for i in sorted(rejected):
                            hits = failed.get(i) or regions[i]
                            omit = (
                                _local_exclusions(
                                    source, Path(trial) / "page.pdf", doc, i, regions[i], hits
                                )
                                if hits
                                else None
                            )
                            if omit is None or omit == regions[i]:
                                legacy.add(i)
                            else:
                                exclude[i] = omit
                    maps, fallback = _write(source, path, doc, changed, legacy=legacy, exclude=exclude)
                    retry = rejected.intersection(fallback)
                    lost = retry - _unchanged_pages(doc, path, sorted(retry)) if retry else set()
                    if lost - legacy:
                        legacy.update(lost)
                        maps, fallback = _write(
                            source, path, doc, changed, legacy=legacy, exclude=exclude
                        )
                        retry = lost.intersection(fallback)
                        lost = retry - _unchanged_pages(doc, path, sorted(retry)) if retry else set()
                    if lost:
                        print("复合公式预处理沿用原稿的页码：", sorted(i + 1 for i in lost))
                        maps, _ = _write(
                            source,
                            path,
                            doc,
                            [i for i in fallback if i not in lost],
                            legacy=legacy,
                            exclude=exclude,
                        )
        yield (str(path), maps) if maps else (source, {})
