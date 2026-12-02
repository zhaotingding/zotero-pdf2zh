"""Recover strong math expressions from visual order before the PDF text is reflowed."""

from collections import defaultdict
from dataclasses import dataclass
import re

import pymupdf as pdf

from utils.inline_math import MATH_RELATIONS, math_connector, math_ranges, mathematical_word

_RELATION_MARKS = MATH_RELATIONS | {"∼", ":", "!"}
_ANCHORS = MATH_RELATIONS | {"∼", "|", "∣"}
_FUNCTION_START = re.compile(r"[A-Za-zα-ωΑ-Ω]\s*\(")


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
    boundary_warning: str = ""


def _tokens(row, em):
    """Separate body words and columns while retaining operator spacing."""
    letters = []
    previous = None
    for glyph in row:
        if previous:
            gap = glyph.origin[0] - previous.right
            if gap > 0.85 * em:
                join = gap <= 1.7 * em and (math_connector(previous.char) or math_connector(glyph.char))
                letters.append((" " if join else "\n", None))
        letters.append((glyph.char, glyph))
        previous = glyph
    return letters


def _prose_boundary(fragment, *, left=False, measured_space=False):
    """Only an end, sentence divider or separated prose word establishes a boundary."""
    trimmed = fragment.strip()
    if not trimmed:
        return True
    edge = trimmed[-1] if left else trimmed[0]
    separated = measured_space or (fragment[-1].isspace() if left else fragment[0].isspace())
    if edge == "." and (trimmed.endswith("..") if left else trimmed.startswith("..")):
        return False
    if not left and edge == "." and re.match(r"\.\s*(?:\d|[A-Za-zα-ωΑ-Ω]\s*\()", trimmed):
        return False
    if edge in ".,;:?!，。；：、！？“”‘’":
        return True
    if not separated or not edge.isalpha():
        return False
    token = re.search(r"\w+$", trimmed) if left else re.match(r"\w+", trimmed)
    word = token[0]
    if len(word) == 1:
        context = trimmed[:token.start()] if left else trimmed[token.end():]
        return word in ("a", "I") and bool(re.search(r"[^\W\d_]{2,}", context))
    return word.isalpha() and not mathematical_word(word)


def _ranges_at(line, offset, gaps=()):
    """The relation or conditional is an anchor, never the end of the expression."""
    if not 0 <= offset < len(line) or "(" not in line or ")" not in line:
        return
    ranges = list(math_ranges(line, connected=True))
    # Keep the established trigger (a function relation or conditional);
    # surrounding mathematical operands can have any supported spelling.
    calls = [(a, b) for kind, a, b in ranges if kind == "call"]
    for kind, start, end in ranges:
        if kind == "call" or not start <= offset < end:
            continue
        inside = [(a, b) for a, b in calls if start <= a and b <= end]
        if line[offset] in "|∣":
            enclosing = [(a, b) for a, b in inside if a < offset < b]
            if not enclosing:
                continue
            a, b = max(enclosing)
            match = _FUNCTION_START.match(line, a)
            eligible = match and any(c.isalnum() for c in line[match.end() : offset]) and any(
                c.isalnum() for c in line[offset + 1 : b]
            )
        else:
            simple = [(a, b) for a, b in inside if _FUNCTION_START.match(line, a)]
            first, last = offset, offset + 1
            while first > start and line[first - 1] in _RELATION_MARKS:
                first -= 1
            while last < end and line[last] in _RELATION_MARKS:
                last += 1
            eligible = (
                any(b <= first and not line[b:first].strip(" )]}") for _, b in simple)
                and any(a >= last and not line[last:a].strip(" ([{+-−±√") for a, _ in simple)
            )
        if not eligible:
            continue
        # Look for affirmative evidence of a boundary, including for notation
        # the atom parser has never seen. An unknown mark is not a separator.
        bounded = _prose_boundary(line[:start], left=True, measured_space=start in gaps) and _prose_boundary(
            line[end:], measured_space=end in gaps
        )
        warning = "" if bounded else "相邻数学内容的边界无法完整确定"
        yield start, end, warning


def _formula(row, nearby, anchor):
    em = anchor.size
    tokens = _tokens(row, em)
    text = "".join(ch for ch, _ in tokens)
    anchor_offset = next((i for i, (_, g) in enumerate(tokens) if g is anchor), -1)
    for line in re.finditer(r"[^\n]+", text):
        if not line.start() <= anchor_offset < line.end():
            continue
        # At an expression boundary, prose can start after a word-sized gap
        # without a literal space. Do not insert spaces inside mathematical names.
        places = [g for _, g in tokens[line.start() : line.end()]]
        gaps = {
            i for i, (prev, cur) in enumerate(zip(places, places[1:]), 1)
            if prev and cur and cur.origin[0] - prev.right > 0.16 * em
        }
        for a, b, warning in _ranges_at(line[0], anchor_offset - line.start(), gaps):
            start, end = line.start() + a, line.start() + b
            # A large gap may be column whitespace or may precede another
            # operator. Never silently accept just one side in this case.
            if not warning:
                left, right = text[:start].rstrip(), text[end:].lstrip()
                for adjacent in (left[-1:], right[:1]):
                    if adjacent and math_connector(adjacent) and adjacent not in ":!":
                        warning = "分隔处仍有数学运算符，无法确定整式边界"
                        break
            base = [g for ch, g in tokens[start:end] if g and not ch.isspace()]
            if anchor not in base or all(a.order < b.order for a, b in zip(base, base[1:])):
                continue
            if any(b.origin[0] < a.right - 0.32 * em for a, b in zip(base, base[1:])):
                continue
            if base[-1].right - base[0].origin[0] > 26 * em:
                warning = "整式跨度过大，需核对排版边界"
            # Scripts can be separate paint runs. Include them only inside the
            # expression's width and close enough to one of its preceding symbols.
            possible_scripts = [
                g
                for g in nearby
                if not g.char.isspace()
                and (g.char.isalnum() or g.char in "*⁎∗′″'−+")
                and 0.30 * em <= g.size < 0.89 * em
                and 0.07 * em < abs(g.origin[1] - anchor.origin[1]) <= 0.82 * em
                and base[0].origin[0] <= g.origin[0]
            ]
            scripts = []
            script_limit = base[-1].right + 0.37 * em
            for g in sorted(possible_scripts, key=lambda a: a.origin[0]):
                if g.origin[0] > script_limit:
                    break
                attached = any(
                    (lead.char.isalnum() or lead.char in ")]}")
                    and lead.origin[0] <= g.origin[0]
                    and -0.23 * lead.size <= g.origin[0] - lead.right <= 0.37 * lead.size
                    and 0.07 <= abs(g.origin[1] - lead.origin[1]) / lead.size <= 0.85
                    and g.size <= 0.90 * lead.size
                    for lead in base + scripts
                )
                # A raised/lowered final operand may itself have several
                # characters (e.g. a power n+1 after a closing parenthesis).
                continues_script = any(
                    abs(g.size - last.size) < 0.1 * last.size
                    and abs(g.origin[1] - last.origin[1]) < 0.1 * last.size
                    and -0.15 * last.size <= g.origin[0] - last.right < 0.25 * last.size
                    for last in scripts
                )
                if attached or continues_script:
                    scripts.append(g)
                    script_limit = max(script_limit, g.right + 0.37 * g.size)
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
                warning = "公式区域内有无法归属的字形"
            return Formula(glyphs, anchor, box, "".join(g.char for g in glyphs), warning)
    return None


def find_visual_formulas(page):
    """Find disordered expressions; candidates with an uncertain boundary are audit-only."""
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
            if glyph.char in _ANCHORS:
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
            key = tuple(g.key for g in formula.glyphs)
            if key not in found or formula.boundary_warning:
                found[key] = formula
    used = set()
    disjoint = []
    for keys, formula in sorted(found.items(), key=lambda item: -len(item[0])):
        if used.isdisjoint(keys):
            disjoint.append(formula)
            used.update(keys)
    return disjoint
