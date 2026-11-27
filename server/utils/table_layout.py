"""Register translated direction labels and annotated scores to ruled table columns."""

import re
from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

import pymupdf as pdf

ARROWS = "→←↔"
DIRECTION = re.compile(r"([^\W\d_]+)\s*([→←↔])\s*([^\W\d_]+)")
NUMBER = re.compile(r"[+−-]?\d+(?:[.,]\d+)?%?")


@dataclass
class Label:
    terms: tuple
    box: pdf.Rect
    origins: list

    @property
    def center(self):
        return (self.box.x0 + self.box.x1) / 2


@dataclass
class Header:
    labels: list
    header: pdf.Rect
    borders: tuple


def labels_in(page, region):
    flags = pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    result = []
    for block in page.get_text("rawdict", flags=flags, clip=region)["blocks"]:
        for line in block.get("lines", ()):
            chars = [c for s in line["spans"] for c in s["chars"]]
            text = "".join(
                " " if c["c"] < " " or c["c"] == "\ufffd" else c["c"] for c in chars
            )
            for match in DIRECTION.finditer(text):
                group = chars[match.start() : match.end()]
                box = pdf.Rect()
                for c in group:
                    box |= pdf.Rect(c["bbox"])
                result.append(
                    Label(
                        match.groups(),
                        box,
                        [c["origin"] for c in group if not c.get("synthetic")],
                    )
                )
    return sorted(result, key=lambda label: label.center)


def score_row(ink, region):
    """Identify the uninterrupted run of numeric cells to the right of a row label."""
    chunks = []
    for g in sorted(ink.band(region), key=lambda g: g.x):
        if not chunks or g.x - chunks[-1][-1].right > max(g.size, chunks[-1][-1].size):
            chunks.append([])
        chunks[-1].append(g)
    cells = []
    has_notes = False
    for chunk in reversed(chunks):
        base = chunk[0]
        split = next(
            (
                i
                for i, g in enumerate(chunk)
                if g.size < 0.91 * base.size and g.y < base.y - 0.08 * base.size
            ),
            len(chunk),
        )
        normal, suffix = chunk[:split], chunk[split:]
        if not NUMBER.fullmatch("".join(g.char for g in normal)):
            break
        if any(abs(g.y - base.y) > 0.18 * base.size for g in normal) or any(
            not (
                g.size < 0.91 * base.size
                and g.y < base.y - 0.08 * base.size
                and (g.char.isalnum() or g.char in "*†‡")
            )
            for g in suffix
        ):
            return None
        cells.append(chunk)
        has_notes |= bool(suffix)
    if len(cells) < 2 or max(c[0].y for c in cells) - min(c[0].y for c in cells) > 1.2:
        return None
    cells.reverse()
    return cells, has_notes


def table_features(ink):
    rules = defaultdict(set)
    for bar in ink.outer_bars:
        if bar.width > ink.page.rect.width * 0.22:
            rules[round(bar.x0), round(bar.x1)].add(round((bar.y0 + bar.y1) / 2, 2))
    headers, scores = [], []
    for (left, right), lines in rules.items():
        ys = sorted(lines)
        if len(ys) < 3:
            continue
        for i, (divider, bottom) in enumerate(pairwise(ys)):
            if not 5 < bottom - divider < 48:
                continue
            parsed = score_row(ink, pdf.Rect(left, divider, right, bottom))
            if not parsed:
                continue
            cells, notes = parsed
            if notes:
                first, last = cells[0][0], cells[-1][-1]
                # 只还原数值列，左侧的模型名、设置和后方的图题继续使用译文。
                scores.append(
                    pdf.Rect(
                        max(left, first.x - 0.6 * first.size),
                        divider + 0.6,
                        min(right, last.right + 0.6 * cells[-1][0].size),
                        bottom - 0.6,
                    )
                )
            if i == 0 or not 5 < divider - ys[i - 1] < 48:
                continue
            top = ys[i - 1]
            row = pdf.Rect(left, top, right, divider)
            if sum(g.char in ARROWS for g in ink.band(row)) < 2:
                continue
            labels = labels_in(ink.page, row)
            if len(labels) != len(cells) or any(
                a.box.x1 >= b.box.x0 for a, b in pairwise(labels)
            ):
                continue
            centers = [v.center for v in labels]
            edges = [
                max(left, centers[0] - (centers[1] - centers[0]) / 2),
                *((a + b) / 2 for a, b in pairwise(centers)),
                min(right, centers[-1] + (centers[-1] - centers[-2]) / 2),
            ]
            if all(
                a <= cell[0].x and cell[-1].right <= b
                for (a, b), cell in zip(pairwise(edges), cells, strict=True)
            ):
                headers.append(
                    Header(
                        labels,
                        pdf.Rect(edges[0], top, edges[-1], divider),
                        (top, divider),
                    )
                )
    return headers, scores


def rules_match(ink, box, ys):
    return all(
        any(
            abs((bar.y0 + bar.y1) / 2 - y) < 0.8
            and bar.x0 <= box.x0 + 1
            and bar.x1 >= box.x1 - 1
            for bar in ink.outer_bars
        )
        for y in ys
    )


def header_offsets(table, dst):
    """Return verified character shifts, or None if the cell mapping is ambiguous."""
    if not rules_match(dst, table.header, table.borders):
        return None
    # 读目标字形的原点。第一列译文偶尔稍向左伸出，不能因裁在列边界上而截掉首字。
    labels = labels_in(dst.page, table.header + (-2, 0, 2, 0))
    if len(labels) != len(table.labels):
        return None
    letters = {(round(x, 2), round(y, 2)) for label in labels for x, y in label.origins}
    if any(
        (g.char.isalnum() or g.char in ARROWS)
        and (round(g.x, 2), round(g.y, 2)) not in letters
        for g in dst.band(table.header)
    ):
        return None
    mapping, shifts = {}, {}
    for original, target in zip(table.labels, labels, strict=True):
        if original.terms[1] != target.terms[1]:
            return None
        for a, b in zip(original.terms[::2], target.terms[::2], strict=True):
            if mapping.setdefault(a, b) != b:
                return None
        dx = original.center - target.center
        if abs(dx) > 0.8:
            shifts.update({(round(x, 2), round(y, 2)): dx for x, y in target.origins})
    moved = [
        s.box + (o.center - s.center, 0, o.center - s.center, 0)
        for o, s in zip(table.labels, labels)
    ]
    if any(a.x1 + 0.5 > b.x0 for a, b in pairwise(moved)):
        return None
    return shifts
