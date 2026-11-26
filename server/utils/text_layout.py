"""Keep complete source words when two detector boxes describe the same paragraph."""

import string

import pymupdf as pdf


def latin_words(page):
    for x0, y0, x1, y1, text, *_ in page.get_text(
        "words", delimiters=string.punctuation
    ):
        if len(text) >= 3 and text.isascii() and text.isalpha():
            yield pdf.Rect(x0, y0, x1, y1), text


def align_text_boxes(page, layout):
    if page.rotation or page.cropbox != page.rect:
        return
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
