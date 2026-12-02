"""Keep complete source words when two detector boxes describe the same paragraph."""

import string
from copy import copy

import pymupdf as pdf


def latin_words(page):
    for x0, y0, x1, y1, text, *_ in page.get_text(
        "words", delimiters=string.punctuation
    ):
        if len(text) >= 3 and text.isascii() and text.isalpha():
            yield pdf.Rect(x0, y0, x1, y1), text


def _align_heading_boundary(page, layout):
    titles = [box for box in layout.boxes if layout.names[box.cls] == "title"]
    if len(titles) < 2:
        return
    duplicates = set()
    lines = None
    for title in titles:
        if id(title) in duplicates:
            continue
        a = pdf.Rect(*title.xyxy)
        peers = [
            other for other in titles
            if other is not title and id(other) not in duplicates
            and abs(a.x0 - other.xyxy[0]) < 2
            and abs(a.y0 - other.xyxy[1]) < 1
            and abs(a.y1 - other.xyxy[3]) < 1.5
            and a.intersects(pdf.Rect(*other.xyxy))
        ]
        if not peers:
            continue
        bounds = pdf.Rect(a)
        for peer in peers:
            bounds |= pdf.Rect(*peer.xyxy)
        below = [
            other for other in layout.boxes
            if layout.names[other.cls] == "plain text"
            and abs(other.xyxy[0] - bounds.x0) <= 4
            and -0.3 <= other.xyxy[1] - bounds.y1 <= 0.45 * bounds.height
            and other.xyxy[2] >= bounds.x1 - 2
        ]
        if len(below) != 1:
            continue
        body = below[0]
        body_box = pdf.Rect(*body.xyxy)
        if lines is None:
            # Texttrace gives a tighter ink boundary than the font ascent box.
            lines = [
                (pdf.Rect(s["bbox"]), s["chars"][0][2][1], s["size"])
                for s in page.get_texttrace()
                if s["type"] == 0 and s["opacity"] == 1
                and s["dir"] == (1, 0) and len(s["chars"]) >= 5
            ]
        heading = [
            (box, y, em) for box, y, em in lines
            if abs(box.x0 - bounds.x0) <= 4 and bounds.y0 < y < bounds.y1
            and bounds.x1 - 10 <= box.x1 <= bounds.x1 + 8
        ]
        if len(heading) != 1:
            continue
        ink, baseline, size = heading[0]
        body_ink = [
            box for box, y, em in lines
            if abs(box.x0 - body_box.x0) <= 4
            and 0.75 * size <= y - baseline <= 1.55 * size
            and 0 < box.y0 - ink.y1 <= 0.45 * em
        ]
        if not body_ink:
            continue
        # BabelDOC rounds and pads detector bounds before assigning glyphs.
        # End the title box inside the heading to keep its expanded lower edge
        # out of the following capitals. Keep the complete first body line.
        separator = (ink.y1 + min(box.y0 for box in body_ink)) / 2
        title_end = max(baseline, separator - 1.6)
        right = min(max(box.x1 for box in body_ink) + 0.4, body_box.x1 + 0.45 * size)
        title.xyxy = (bounds.x0, bounds.y0, max(bounds.x1, ink.x1 + 0.4), title_end)
        body.xyxy = (body_box.x0, separator, max(body_box.x1, right), body_box.y1)
        duplicates.update(map(id, peers))
    if duplicates:
        layout.boxes = [box for box in layout.boxes if id(box) not in duplicates]


def _separate_formula_rows(page, layout):
    # The native paragraph finder sometimes puts the end of one printed line
    # and its mathematical continuation into a single disjoint placeholder.
    candidates = {}
    for ref, _, kind, face, *_ in page.get_fonts():
        if kind == "Type3" and face == "CMMICompound":
            key, value = page.parent.xref_get_key(ref, "PDF2zhFlowBreak")
            if key == "array":
                fields = value.strip("[]").split()
                if len(fields) == 3:
                    try:
                        candidates[f"Type3 ({ref} 0 R)"] = tuple(map(float, fields))
                    except ValueError:
                        continue
    if not candidates:
        return
    # A shared font dictionary may contain markers belonging to another page.
    breaks = set()
    for span in page.get_texttrace():
        marker = candidates.get(span["font"])
        if marker and span["type"] == 0 and span["opacity"] > 0:
            x, top, bottom = marker
            if any(
                abs(pos[0] - x) < 0.5 * span["size"]
                and bottom < pos[1] < bottom + 1.5 * span["size"]
                for _, _, pos, _ in span["chars"]
            ):
                breaks.add(marker)
    for x, top, bottom in sorted(breaks, key=lambda b: b[1]):
        owners = [
            b
            for b in layout.boxes
            if layout.names[b.cls] == "plain text"
            and b.xyxy[0] - 2 <= x < b.xyxy[2]
            and b.xyxy[1] + 3 < top < bottom < b.xyxy[3] - 3
        ]
        if len(owners) != 1:
            continue
        above = owners[0]
        left, y0, right, y1 = above.xyxy
        below = copy(above)
        above.xyxy = (left, y0, right, top)
        below.xyxy = (left, bottom, right, y1)
        layout.boxes.insert(layout.boxes.index(above) + 1, below)


def align_text_boxes(page, layout):
    if page.rotation or page.cropbox != page.rect:
        return
    _align_heading_boundary(page, layout)
    plain = [
        (i, pdf.Rect(*box.xyxy))
        for i, box in enumerate(layout.boxes)
        if layout.names[box.cls] == "plain text"
    ]
    words = None
    remove = set()
    # 同一组行有两个近乎包含的正文框时，以真正的单词边界决定取舍。
    # 置信度本身不能区分重复框；不同栏、不同类型和正常缩进都各自保留。
    for i, inner in plain:
        for _, outer in plain:
            if not (0.80 * outer.width <= inner.width < outer.width - 1):
                continue
            dy = max(1, 0.12 * inner.height)
            if (
                abs(inner.y0 - outer.y0) > dy
                or abs(inner.y1 - outer.y1) > dy
                or inner.x0 < outer.x0 - 1
                or inner.x1 > outer.x1 + 1
            ):
                continue
            if words is None:
                words = [rect for rect, _ in latin_words(page)]
            if any(
                max(inner.y0, outer.y0) < (w.y0 + w.y1) / 2 < min(inner.y1, outer.y1)
                and outer.x0 <= w.x0 + 0.5
                and w.x1 <= outer.x1 + 0.5
                and any(
                    w.x0 + 0.75 < edge < w.x1 - 0.75 for edge in (inner.x0, inner.x1)
                )
                for w in words
            ):
                remove.add(i)
                break
    if remove:
        layout.boxes = [box for i, box in enumerate(layout.boxes) if i not in remove]
    _separate_formula_rows(page, layout)


def _install_layout_filter():
    from pdf2zh_next import high_level

    create_config = high_level.create_babeldoc_config

    def configure(*args, **kwargs):
        config = create_config(*args, **kwargs)
        detect = config.doc_layout_model.handle_document

        def aligned(pages, mupdf_doc, *args, **kwargs):
            for page, layout in detect(pages, mupdf_doc, *args, **kwargs):
                align_text_boxes(mupdf_doc[page.page_number], layout)
                yield page, layout

        config.doc_layout_model.handle_document = aligned
        return config

    high_level.create_babeldoc_config = configure


# Windows 会用 spawn 在新解释器里创建实际翻译配置。只给本次 CLI 及其子进程安装过滤器。
if __name__ in ("__main__", "__mp_main__"):
    _install_layout_filter()
    if __name__ == "__main__":
        from pdf2zh_next.main import cli

        cli()
