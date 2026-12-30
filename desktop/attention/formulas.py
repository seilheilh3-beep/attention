"""Offline math rendering for Qt documents. Logs are data, never JavaScript or HTML."""
from functools import lru_cache
import gzip
import math
from pathlib import Path
import re

from PyQt5.QtCore import QRectF, Qt, QUrl
from PyQt5.QtGui import (
    QImage, QPainter, QTextCharFormat, QTextDocument, QTextImageFormat,
)

from .math_text import math_spans


def protect(text):
    """Keep TeX intact while Qt parses Markdown, then replace markers in order."""
    pending, pieces = {}, []
    prefix = "\ue100"
    while prefix in text:
        prefix += "\ue100"
    pos = 0
    for start, end, tex, display in math_spans(text):
        marker = prefix + str(len(pending)) + "\ue101"
        pending[marker] = (text[start:end], tex, display)
        pieces.append(text[pos:start])
        if display:
            left = text[max(0, start - 2):start]
            right = text[end:end + 2]
            if left:
                pieces.append("\n" * (2 - len(left) + len(left.rstrip("\n"))))
            pieces.append(marker)
            if right:
                pieces.append("\n" * (2 - len(right) + len(right.lstrip("\n"))))
        else:
            pieces.append(marker)
        pos = end
    pieces.append(text[pos:])
    return "".join(pieces), pending


@lru_cache(maxsize=1)
def _renderer():
    from PyQt5.QtQml import QJSEngine

    engine = QJSEngine()
    bundle = Path(__file__).with_name("mathjax") / "tex-svg.js.gz"
    with gzip.open(bundle, "rt", encoding="utf-8") as f:
        engine.evaluate(f.read())
    return engine, engine.globalObject().property("renderFormula")


@lru_cache(maxsize=128)
def _svg(tex, display):
    if not tex or len(tex) > 4096 or tex.count("{") > 300:
        return None
    try:
        from PyQt5.QtQml import QJSValue

        engine, render = _renderer()
        result = render.call([QJSValue(tex), QJSValue(display)])
        if not result.isString():
            return None
        svg = result.toString()
        if (svg.startswith("<svg ") and 'data-mml-node="merror"' not in svg
                and len(svg) <= 800000 and "href=" not in svg and "<image" not in svg):
            return svg
    except (OSError, ImportError, RuntimeError, UnicodeError):
        pass
    return None


def _image(tex, display, color):
    svg = _svg(tex, display)
    if not svg:
        return None
    try:
        from PyQt5.QtSvg import QSvgRenderer
    except ImportError:
        return None

    renderer = QSvgRenderer(svg.replace("currentColor", color).encode("utf-8"))
    box = renderer.viewBoxF()
    if not renderer.isValid() or box.isEmpty():
        return None
    # MathJax measures glyphs in thousandths of an em. Render at 2x for high DPI.
    scale = 0.018 if display else 0.016
    w, h = box.width() * scale, box.height() * scale
    if not (0 < w <= 2400 and 0 < h <= 900 and w * h < 400000):
        return None
    image = QImage(2 * (math.ceil(w) + 4), 2 * (math.ceil(h) + 4), QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    renderer.render(painter, QRectF(4, 4, 2 * w, 2 * h))
    painter.end()
    return image


def restore(doc, pending, color):
    """Insert only locally generated images. Preserve the source on all failures."""
    pos = 0
    widest = 0
    for index, (marker, (source, tex, display)) in enumerate(pending.items()):
        cursor = doc.find(marker, pos)
        if cursor.isNull():
            continue
        image = _image(tex, display, color) if index < 128 else None
        if image is None:
            cursor.insertText(source)
        else:
            url = QUrl("attention-math:" + str(index))
            doc.addResource(QTextDocument.ImageResource, url, image)
            fmt = QTextImageFormat()
            fmt.setName(url.toString())
            fmt.setWidth(image.width() / 2)
            fmt.setHeight(image.height() / 2)
            widest = max(widest, fmt.width())
            fmt.setVerticalAlignment(QTextCharFormat.AlignMiddle)
            fmt.setToolTip(source)
            fmt.setProperty(QTextImageFormat.ImageAltText, source)
            if display:
                block = cursor.blockFormat()
                block.setAlignment(Qt.AlignHCenter)
                cursor.mergeBlockFormat(block)
            cursor.insertImage(fmt)
        pos = cursor.position()
    return widest


def fit_width(doc, width):
    """Slightly shrink wide equations. Very long lines stay scrollable."""
    pos = 0
    while True:
        cursor = doc.find("\ufffc", pos)
        if cursor.isNull():
            return
        pos = cursor.position()
        fmt = cursor.charFormat().toImageFormat()
        if not fmt.name().startswith("attention-math:"):
            continue
        image = doc.resource(QTextDocument.ImageResource, QUrl(fmt.name()))
        if not isinstance(image, QImage) or image.isNull():
            continue
        scale = max(0.72, min(1, (width - 6) * 2 / image.width()))
        if abs(fmt.width() - image.width() * scale / 2) > 0.5:
            fmt.setWidth(image.width() * scale / 2)
            fmt.setHeight(image.height() * scale / 2)
            cursor.setCharFormat(fmt)


def selected_source(cursor):
    """Copy, notes and plain-text access retain the original formula delimiters."""
    text = cursor.selection().toPlainText()
    if "\ufffc" not in text:
        return text
    doc = cursor.document()
    pos, end = cursor.selectionStart(), cursor.selectionEnd()
    formulas = []
    while pos < end:
        obj = doc.find("\ufffc", pos)
        if obj.isNull() or obj.position() > end:
            break
        formulas.append(obj.charFormat().property(QTextImageFormat.ImageAltText) or "\ufffc")
        pos = obj.position()
    sources = iter(formulas)
    return re.sub("\ufffc", lambda _: next(sources, "\ufffc"), text)
