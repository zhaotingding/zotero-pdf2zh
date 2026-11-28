"""Compare the relative baselines of independent variables and their scripts."""

from collections import defaultdict

import numpy as np
import pymupdf as pdf
from scipy.optimize import linear_sum_assignment
from utils.inline_math import script_side

# 距离张量每个候选占用三个 float64。密集图表中同名字形太多时保留复核提示。
_MAX_PAIR_MATCHES = 500_000


def _bases(ink):
    for i, g in enumerate(ink.glyphs):
        if (
            g.size <= 0
            or not g.char.isalpha()
            or not (g.char.isupper() or g.char.islower())
        ):
            continue
        # 排除普通词末的脚注，以及词内与相邻字母偶然靠近的小字形。
        prev = ink.glyphs[i - 1] if i else None
        if (
            prev
            and prev.char.isalpha()
            and prev.face == g.face
            and abs(prev.y - g.y) < 0.1 * g.size
            and abs(prev.size - g.size) < 0.1 * g.size
            and prev.x <= g.x
            and -0.12 * g.size <= g.x - prev.right < 0.15 * g.size
        ):
            continue
        yield g


def _geometry(base, script):
    return (
        (script.x - base.x) / base.size,
        (script.y - base.y) / base.size,
        script.size / base.size,
    )


def _pair_box(base, script):
    return pdf.Rect(
        base.x,
        min(base.y - base.size, script.y - script.size),
        max(base.right, script.right, script.x + script.size * 0.45),
        max(base.y, script.y) + script.size * 0.2,
    )


def misplaced_scripts(src, dst):
    expected = defaultdict(list)
    for base in _bases(src):
        em = base.size
        if base.right <= base.x:
            continue
        around = pdf.Rect(
            base.right - 0.2 * em,
            base.y - 0.82 * em,
            base.right + 0.23 * em,
            base.y + 0.76 * em,
        )
        for sub in src.band(around):
            if script_side(base, sub):
                expected[base.char, sub.char].append((base, sub))
    if not expected:
        return

    bases = defaultdict(list)
    for g in _bases(dst):
        bases[g.char].append(g)
    for (letter, mark), originals in expected.items():
        shapes = np.array([_geometry(b, s) for b, s in originals])
        x_min, x_max = max(0, shapes[:, 0].min() - 0.55), shapes[:, 0].max() + 0.55
        size_min, size_max = shapes[:, 2].min() - 0.15, shapes[:, 2].max() + 0.15
        candidates = []
        limit = _MAX_PAIR_MATCHES // len(originals)
        for base in bases[letter]:
            em = base.size
            near = pdf.Rect(
                base.x + x_min * em,
                base.y - 1.1 * em,
                base.x + x_max * em,
                base.y + 1.1 * em,
            )
            for sub in dst.band(near):
                if (
                    sub.char == mark
                    and sub is not base
                    and size_min < sub.size / em < size_max
                ):
                    candidates.append((base, sub))
            if len(candidates) > limit:
                break
        if not candidates:
            continue
        if len(candidates) > limit:
            yield (
                _pair_box(*originals[0]),
                None,
                "同页同形字形过多，无法可靠核对上下标归属",
            )
            continue
        actual = np.array([_geometry(b, s) for b, s in candidates])
        distance = abs(shapes[:, None, :] - actual[None, :, :])
        compatible = (distance[:, :, 0] < 0.55) & (distance[:, :, 2] < 0.15)
        dy = shapes[:, 1, None]
        got = actual[None, :, 1]
        lost_height = (abs(dy) >= 0.12) & (
            (dy * got <= 0) | (abs(got) <= 0.4 * abs(dy))
        )
        too_far = abs(got) > np.maximum(1.8 * abs(dy), abs(dy) + 0.30)
        suspect = lost_height | too_far | (distance[:, :, 0] > 0.33)
        cost = np.where(compatible, distance.sum(axis=2) + 4 * suspect, 100.0)
        # 同一目标脚标可能靠近不止一个主字。按脚标本身分列，优先匹配正常关系，
        # 同一个正确字形只能为一处原式作证。所有距离均以主字字号为单位。
        by_script = defaultdict(list)
        for j, (_, sub) in enumerate(candidates):
            by_script[sub].append(j)
        best = np.column_stack(
            [np.asarray(js)[cost[:, js].argmin(axis=1)] for js in by_script.values()]
        )
        costs = np.take_along_axis(cost, best, axis=1)
        for i, col in zip(*linear_sum_assignment(costs), strict=True):
            j = best[i, col]
            if not compatible[i, j] or not suspect[i, j]:
                continue
            reason = (
                f"{letter} 的 {mark} 相对位置由 ({shapes[i, 0]:.2f}, {shapes[i, 1]:.2f}) "
                f"变为 ({actual[j, 0]:.2f}, {actual[j, 1]:.2f}) em"
            )
            if len(by_script[candidates[j][1]]) > 1 or len(candidates) > len(originals):
                yield (
                    _pair_box(*originals[i]),
                    None,
                    "存在多个同形候选，需核对。" + reason,
                )
            else:
                yield _pair_box(*originals[i]), _pair_box(*candidates[j]), reason
