"""Measure vertical clearance at the same x and plan small translations of complete text rows."""

from collections import Counter
from dataclasses import dataclass, field
from math import sqrt

import numpy as np
import pymupdf as pdf
from pypdf.generic import ContentStream, DecodedStreamObject, FloatObject, NameObject
from utils.placed_math import find_placed_formulas

KIND = "公式与邻行重叠"
ZOOM = 5  # 360 dpi，横向逐列比较两行墨迹，不把行框的白角当作笔画。


@dataclass
class Row:
    area: pdf.Rect
    y: float
    size: float
    origins: set
    prose: list
    characters: Counter = field(default_factory=Counter)
    math: list = field(default_factory=list)
    program: list = field(default_factory=list)
    top: np.ndarray | None = None
    bottom: np.ndarray | None = None


@dataclass
class Contact:
    area: pdf.Rect
    box_gap: float
    ink_gap: float | None
    moves: dict | None = None
    swept: tuple = ()


def _origin(point):
    return tuple(round(v, 2) for v in point)


def positioned_text(page, moves, *, moved_only=False):
    # 回读整行的字符，包括标点、英文及一个复合字形展开的多个 Unicode 字符。
    found = Counter()
    for block in page.get_text("rawdict", flags=pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES)[
        "blocks"
    ]:
        for line in block.get("lines", ()):
            for span in line["spans"]:
                for c in span["chars"]:
                    key = _origin(c["origin"])
                    if moved_only and key not in moves:
                        continue
                    dx, dy = moves.get(key, (0.0, 0.0))
                    found[c["c"], round(c["origin"][0] + dx, 1), round(c["origin"][1] + dy, 1)] += 1
    return found


def _rows(page, atoms, gutter=None):
    # 字体框只用于挑出需要量墨迹的相邻行。公式所在行自身的字母与脚标不参与互撞判定。
    rows = []
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", ()):
            if line["dir"] != (1, 0):
                continue
            spans = line["spans"]
            if not spans:
                continue
            coords = {_origin(c["origin"]) for s in spans for c in s["chars"]}
            letters = [
                (c, s["size"])
                for s in spans
                if not s["font"].startswith("Type3")
                for c in s["chars"]
                if c["c"].isalpha()
            ]
            prose = [pdf.Rect(c["bbox"]) for c, _ in letters] if len(letters) >= 3 else []
            y = (
                float(np.median([c["origin"][1] for c, _ in letters]))
                if prose
                else spans[0]["origin"][1]
            )
            size = float(np.median([v for _, v in letters])) if prose else spans[0]["size"]
            row = Row(pdf.Rect(line["bbox"]), y, size, coords, prose)
            row.characters = Counter(
                (c["c"], *[round(v, 1) for v in c["origin"]])
                for s in spans
                if s.get("alpha", 255)
                for c in s["chars"]
                if c["c"].strip() and c["c"] != "\x01"
            )
            # 同一印刷行可能被读成并排的几个文本块。把同栏、同基线的片段
            # 一起移动，避免只抬高公式右侧或左侧的半行文字。
            peer = next(
                (
                    r
                    for r in reversed(rows)
                    if abs(r.y - y) < 0.30 * min(r.size, size)
                    and -0.2 * size
                    < max(r.area.x0, row.area.x0) - min(r.area.x1, row.area.x1)
                    < 1.6 * size
                    and not (
                        gutter is not None
                        and (r.area.x1 <= gutter <= row.area.x0 or row.area.x1 <= gutter <= r.area.x0)
                    )
                ),
                None,
            )
            if peer is None:
                rows.append(row)
            else:
                peer.area |= row.area
                peer.origins.update(coords)
                peer.prose.extend(prose)
                peer.characters.update(row.characters)
    by_origin = {key: r for r in rows for key in r.origins}
    for box, x, y, size in atoms:
        row = by_origin.get(_origin((x, y)))
        if row is None or (
            abs(row.y - y) > 0.55 * size
            and any(min(c.x1, box.x1) - max(c.x0, box.x0) > 0.25 for c in row.prose)
        ):
            # 重叠很重时提取器可能把两行挤成同一行。保留公式自己的基线。
            row = Row(pdf.Rect(box), y, size, set(), [])
            rows.append(row)
        row.math.append(box)
        row.area |= box
    return sorted(rows, key=lambda row: row.y)


def _ink_edges(page, rows):
    """Render only the suspected rows with their actual embedded fonts and text matrices."""
    positions = {}
    for i, r in enumerate(rows):
        for p in r.origins:
            positions[p] = i if p not in positions else None
    with pdf.open() as scratch:
        scratch.insert_pdf(
            page.parent, from_page=page.number, to_page=page.number, links=False, annots=False
        )
        surface = scratch[0]
        stream = DecodedStreamObject()
        stream.set_data(surface.read_contents())
        ops = ContentStream(stream, None, forced_encoding="bytes").operations
        ctm, stack, tm = pdf.Matrix(1, 1), [], None
        font, size = None, 0
        for i, (args, op) in enumerate(ops):
            if op == b"q":
                stack.append((ctm, font, size))
            elif op == b"Q" and stack:
                ctm, font, size = stack.pop()
            elif op == b"cm":
                ctm = pdf.Matrix(*map(float, args)) * ctm
            elif op == b"Tf":
                font, size = str(args[0]), float(args[1])
            elif op == b"Tm":
                tm = pdf.Matrix(*map(float, args)) * ctm
            elif op in (b"Tj", b"TJ") and tm is not None:
                at = pdf.Point(tm.e, tm.f) * surface.transformation_matrix
                line = positions.get(_origin(at))
                if line is not None and font and i + 1 < len(ops) and ops[i + 1][1] == b"ET":
                    # 保留真实字节与字距。源码包含相对定位或连续显示时留给告警路径。
                    rows[line].program.extend(
                        [
                            ([], b"BT"),
                            ([NameObject(font), FloatObject(size)], b"Tf"),
                            ([FloatObject(v) for v in tm], b"Tm"),
                            (args, op),
                            ([], b"ET"),
                        ]
                    )
                tm = None
            elif op in (b"BT", b"ET", b"Td", b"TD", b"T*", b"'", b'"'):
                tm = None
        # 超大图纸按量测区限制采样尺寸；普通论文采用 360 dpi。
        area = max((r.area.get_area() for r in rows), default=1)
        zoom = min(
            ZOOM, 8192 / max(surface.rect.width, surface.rect.height, 1), sqrt(9_000_000 / max(1, area))
        )
        width = int(np.ceil(surface.rect.width * zoom))
        ref = scratch.get_new_xref()
        scratch.update_object(ref, "<<>>")
        scratch.update_stream(ref, b"")
        surface.set_contents(ref)
        for row in rows:
            if not row.program:
                continue
            stream = ContentStream(None, None)
            stream.operations = row.program
            scratch.update_stream(ref, stream.get_data())
            surface = scratch.reload_page(surface)
            box = (row.area + (-1, -2, 1, 2)) & surface.rect
            if box.is_empty:
                continue
            # 一行可能同时含顶层文字和嵌套 Form。只复绘了半行不能证明净空，
            # 也不能据此移动整行，改用保守的框交叠告警。
            if row.characters - positioned_text(surface, {}):
                continue
            pix = surface.get_pixmap(
                matrix=pdf.Matrix(zoom, zoom), clip=box, colorspace=pdf.csGRAY, annots=False
            )
            mask = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width) < 155
            active = np.flatnonzero(mask.any(axis=0))
            if not len(active):
                continue
            x = active + pix.x
            valid = (x >= 0) & (x < width)
            x, active = x[valid], active[valid]
            row.top = np.full(width, np.inf)
            row.bottom = np.full(width, -np.inf)
            row.top[x] = (pix.y + np.argmax(mask[:, active], axis=0)) / zoom
            row.bottom[x] = (pix.y + pix.height - np.argmax(mask[::-1, active], axis=0)) / zoom


def _ink_gap(a, b):
    if a.bottom is None or b.top is None:
        return None
    overlap = np.isfinite(a.bottom) & np.isfinite(b.top)
    return float(np.min(b.top[overlap] - a.bottom[overlap])) if overlap.any() else float("inf")


def _box_gap(a, b):
    gaps = [
        lo.y0 - hi.y1
        for upper, lower in ((a.math, b.prose), (a.prose, b.math))
        for hi in upper
        for lo in lower
        if min(hi.x1, lo.x1) - max(hi.x0, lo.x0) > 0.25
    ]
    return min(gaps, default=float("inf"))


def _solve(rows, pairs, movable):
    # 同栏相邻行形成有向约束。先从下往上求上限，再从上往下选最接近原位的可行位置。
    low = [-min(5.0, r.size * 0.65) if i in movable else 0.0 for i, r in enumerate(rows)]
    high = [-v for v in low]
    for i, j, need in reversed(pairs):
        high[i] = min(high[i], high[j] - need)
    out = []
    for i in range(len(rows)):
        if low[i] > high[i] + 1e-6:
            return {}
        out.append(min(high[i], max(low[i], 0.0)))
        for first, j, need in pairs:
            if first == i:
                low[j] = max(low[j], out[i] + need)
    return {i: y for i, y in enumerate(out) if abs(y) > 0.01}


def measure(ink, *, metrics=None):
    atoms = list(ink.inline_extents)
    if not atoms:
        atoms = [
            (f.box, *f.anchor.origin, f.anchor.size)
            for f in find_placed_formulas(ink.page)
            if f.box.height > 1.15 * f.anchor.size
        ]
    if not atoms:
        return []
    rows = _rows(ink.page, atoms, ink.gutter)
    near = []
    possible = []
    for i, a in enumerate(rows):
        for j in range(i + 1, len(rows)):
            b = rows[j]
            if b.y - a.y > 3 * max(a.size, b.size) + 4:
                if b.area.y0 > a.area.y1 + 20:
                    break
                continue
            if (
                b.y - a.y < 0.45 * min(a.size, b.size)
                or min(a.area.x1, b.area.x1) - max(a.area.x0, b.area.x0) < 1
            ):
                continue
            gap = _box_gap(a, b)
            near.append((i, j, gap))
            if gap < (max(a.size, b.size) if metrics is not None else 0.6):
                possible.append((i, j, gap))
    if not possible:
        return []
    suspects = {k for i, j, g in possible if g < 0.6 for k in (i, j)}
    # 将局部位移限制在同栏、字号相近且行距连续的正文。需要多于一行的
    # 余量时允许在这段内分配，外部段落、图表与页面边界固定。
    candidates = set(suspects)
    queue = list(candidates)
    while queue:
        k = queue.pop()
        for direction in (-1, 1):
            peers = [
                j if k == i else i
                for i, j, _ in near
                if (k == i and direction == 1) or (k == j and direction == -1)
            ]
            if not peers:
                continue
            peer = min(peers, key=lambda m: abs(rows[m].y - rows[k].y))
            a, b = rows[k], rows[peer]
            if (
                peer not in candidates
                and b.prose
                and 0.8 * a.size <= b.size <= 1.25 * a.size
                and (
                    abs(a.y - b.y) <= 1.9 * max(a.size, b.size)
                    and min(a.area.x1, b.area.x1) - max(a.area.x0, b.area.x0)
                    > 0.45 * min(a.area.width, b.area.width)
                )
            ):
                candidates.add(peer)
                queue.append(peer)
    nearby = {k for i, j, _ in near if i in candidates or j in candidates for k in (i, j)}
    if metrics is not None:
        nearby.update(k for i, j, _ in possible for k in (i, j))
    _ink_edges(ink.page, [rows[i] for i in sorted(nearby)])
    contacts = []
    edges = []
    for i, j, g in near:
        relevant = i in candidates or j in candidates
        if not relevant and (metrics is None or i not in nearby or j not in nearby):
            continue
        a, b = rows[i], rows[j]
        visible = _ink_gap(a, b)
        space = max(1.0, min(1.8, 0.20 * min(a.size, b.size)))
        if metrics is not None and np.isfinite(g) and visible is not None and np.isfinite(visible):
            metrics.append(
                {
                    "upper_baseline": round(a.y, 3),
                    "lower_baseline": round(b.y, 3),
                    "x": round(max(a.area.x0, b.area.x0), 3),
                    "box_gap_pt": round(g, 3),
                    "ink_gap_pt": round(visible, 3),
                }
            )
        if not relevant:
            continue
        # 字体方框相交不等于字形压在一起。实墨间距至多约一个显示像素时
        # 才触发避让，修复目标留出额外余量。无法完整复绘的显著交叠仍报告。
        crowded = min(1.0, 0.14 * min(a.size, b.size))
        if g < 0.6 and (
            visible is None and g < -0.35 or visible is not None and visible <= crowded + 1e-6
        ):
            contacts.append((i, j, Contact(a.area | b.area, g, visible)))
            edges.append((i, j, max(0.65 - g, space + 0.55 - (visible if visible is not None else g))))
        else:
            gap = visible if visible is not None else b.area.y0 - a.area.y1
            reserve = space + 0.6 if np.isfinite(g) else 1.0
            edges.append((i, j, min(0.0, reserve - gap)))
    if not contacts:
        return []
    obstacles = [pdf.Rect(o["bbox"]) for o in ink.page.get_image_info()]
    for d in ink.draws:
        if d["type"] in ("f", "s", "fs"):
            pad = max(0.1, (d.get("width") or 0) / 2)
            obstacles.append(d["rect"] + (-pad, -pad, pad, pad))
    movable = {i for i in candidates if rows[i].top is not None}
    # 两栏独立求解。一处没有可用余量时，不阻止另一处安全的微移。
    while movable:
        component = {next(iter(movable))}
        while True:
            more = {
                k
                for i, j, need in edges
                if need >= -10 and (i in component or j in component)
                for k in (i, j)
                if k in movable
            }
            if more <= component:
                break
            component.update(more)
        movable -= component
        local = [c for a, b, c in contacts if a in component or b in component]
        if not local or any(c.ink_gap is None for c in local):
            continue
        shifts = _solve(rows, [e for e in edges if e[0] in component or e[1] in component], component)
        moves = {}
        swept = []
        for i, dy in shifts.items():
            r = rows[i]
            target = r.area + (0, dy, 0, dy)
            area = r.area | target
            if not ink.page.rect.contains(target) or any(area.intersects(b) for b in obstacles):
                break
            swept.append(area)
            for origin in r.origins:
                moves[origin] = (0.0, dy)
        else:
            if moves:
                for contact in local:
                    contact.moves = moves
                    contact.swept = tuple(swept)
    return [c for _, _, c in contacts]
