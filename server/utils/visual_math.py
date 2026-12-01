"""Recover strong math expressions from visual order before the PDF text is reflowed."""

from collections import defaultdict
from dataclasses import dataclass
import re

import pymupdf as pdf


_LETTER = r"[a-zA-Zα-ωΑ-Ω]"
_VALUE = rf"(?:{_LETTER}|\d+(?:\.\d+)?)"
_ARGUMENT = rf"{_VALUE}(?:\s*[-+−×·*/]\s*{_VALUE})*"
_CALL = rf"{_LETTER}\s*\(\s*{_ARGUMENT}(?:\s*[,|∣]\s*{_ARGUMENT})*\s*\)"
_OPERATOR = "=≈≠≤≥∼≃∝"
_EXPRESSION = re.compile(
    rf"(?<!\w)(?:{_CALL}(?:\s*[{_OPERATOR}]\s*{_CALL})+"
    rf"|{_LETTER}\s*\(\s*{_ARGUMENT}\s*[|∣]\s*{_ARGUMENT}\s*\))(?!\w)"
)


@dataclass(frozen=True)
class VisualGlyph:
    char: str
    origin: tuple[float, float]
    right: float
    bounds: tuple[float, float, float, float]
    size: float
    order: int

    @property
    def key(self):
        return ord(self.char), *self.origin


@dataclass
class Formula:
    glyphs: list[VisualGlyph]
    anchor: VisualGlyph
    box: pdf.Rect
    text: str


def _tokens(row, em):
    """Separate body words and columns while retaining operator spacing."""
    letters = []
    previous = None
    for glyph in row:
        if previous and glyph.origin[0] - previous.right > 0.85 * em:
            letters.append(("\n", None))
        letters.append((glyph.char, glyph))
        previous = glyph
    return letters


def _formula(row, nearby, anchor):
    em = anchor.size
    tokens = _tokens(row, em)
    text = "".join(ch for ch, _ in tokens)
    for line in re.finditer(r"[^\n]+", text):
        for match in _EXPRESSION.finditer(line[0]):
            left = line[0][: match.start()].rstrip()
            right = line[0][match.end() :].lstrip()
            # Keep just the complete expression. An adjacent operator can
            # indicate a larger equation we do not know how to isolate.
            if (left and left[-1] in _OPERATOR + "|∣[") or (
                right and right[0] in _OPERATOR + "|∣["
            ):
                continue
            start = line.start() + match.start()
            end = line.start() + match.end()
            base = [g for ch, g in tokens[start:end] if g and not ch.isspace()]
            if anchor not in base or all(a.order < b.order for a, b in zip(base, base[1:])):
                continue
            if any(b.origin[0] < a.right - 0.32 * em for a, b in zip(base, base[1:])):
                continue
            if base[-1].right - base[0].origin[0] > 26 * em:
                continue
            # Scripts can be separate paint runs. Include them only inside the
            # expression's width and close enough to one of its preceding symbols.
            possible_scripts = [
                g
                for g in nearby
                if not g.char.isspace()
                and (g.char.isalnum() or g.char in "*⁎∗′″'−+")
                and 0.30 * em <= g.size < 0.89 * em
                and 0.07 * em < abs(g.origin[1] - anchor.origin[1]) <= 0.82 * em
                and base[0].origin[0] <= g.origin[0] <= base[-1].right + 0.08 * em
            ]
            scripts = []
            for g in sorted(possible_scripts, key=lambda a: a.origin[0]):
                if any(
                    lead.char.isalpha()
                    and lead.origin[0] <= g.origin[0]
                    and -0.23 * lead.size <= g.origin[0] - lead.right <= 0.37 * lead.size
                    and 0.07 <= abs(g.origin[1] - lead.origin[1]) / lead.size <= 0.85
                    and g.size <= 0.90 * lead.size
                    for lead in base + scripts
                ):
                    scripts.append(g)
            glyphs = sorted(base + scripts, key=lambda g: (g.origin[0], g.origin[1]))
            box = pdf.Rect()
            for glyph in glyphs:
                box |= pdf.Rect(glyph.bounds)
            keys = {g.key for g in glyphs}
            if len(keys) != len(glyphs):
                continue
            if any(
                not g.char.isspace() and g.key not in keys
                and box.x0 + 0.13 * em < g.origin[0] < box.x1 - 0.13 * em
                and abs(g.origin[1] - anchor.origin[1]) < 0.7 * em
                for g in nearby
            ):
                continue
            return Formula(glyphs, anchor, box, "".join(g.char for g in glyphs))
    return None


def find_visual_formulas(page):
    """Find complete, visually ordered expressions whose ink was painted out of order."""
    spans = page.get_texttrace()
    rows = defaultdict(list)
    anchors = []
    order = 0
    for span in spans:
        if (
            span["type"] != 0
            or span["opacity"] != 1
            or span["dir"] != (1, 0)
            or not 4 <= span["size"] <= 32
        ):
            continue
        for code, _, origin, bounds in span["chars"]:
            if not 0 <= code <= 0x10FFFF:
                continue
            glyph = VisualGlyph(chr(code), origin, bounds[2], bounds, span["size"], order)
            rows[int(origin[1] // 8)].append(glyph)
            if glyph.char in _OPERATOR + "|∣":
                anchors.append(glyph)
            order += 1
    found = {}
    for anchor in anchors:
        y = anchor.origin[1]
        em = anchor.size
        nearby = [
            glyph
            for row in range(int((y - em) // 8), int((y + em) // 8) + 1)
            for glyph in rows.get(row, ())
            if abs(glyph.origin[0] - anchor.origin[0]) < 26 * em
        ]
        baseline = sorted(
            (
                glyph for glyph in nearby
                if abs(glyph.origin[1] - y) < 0.16 * em
                and 0.79 * em <= glyph.size <= 1.25 * em
            ),
            key=lambda g: (g.origin[0], g.order),
        )
        formula = _formula(baseline, nearby, anchor)
        if formula:
            found[tuple(g.key for g in formula.glyphs)] = formula
    used = set()
    disjoint = []
    for keys, formula in sorted(found.items(), key=lambda item: -len(item[0])):
        if used.isdisjoint(keys):
            disjoint.append(formula)
            used.update(keys)
    return disjoint
