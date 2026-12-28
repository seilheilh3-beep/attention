"""Native, zoomable diagram. All operations go through the same Board API."""
from PyQt5.QtCore import Qt, QRectF, QPointF, pyqtSignal, QTimer
from PyQt5.QtGui import (
    QColor,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QLinearGradient,
    QRadialGradient,
    QPixmap,
    QFontMetrics,
    QTransform,
    QPolygonF,
)
from PyQt5.QtWidgets import QWidget, QLabel
from random import Random
from copy import copy
from .theme import font, tint, mix, ui
from .model import STATUS, RELATIONS
from attention_core import summarize


def status_mark(p, x, y, status):
    c = ui.status[status]
    p.setBrush(tint(c, 34))
    p.setPen(QPen(QColor(c), 1.35))
    p.drawEllipse(QPointF(x, y), 6, 6)
    p.setPen(QPen(QColor(c), 1.65, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if status == "done":
        p.drawPolyline(
            QPolygonF([QPointF(x - 2.7, y), QPointF(x - 0.7, y + 2), QPointF(x + 3, y - 2)])
        )
    elif status == "active":
        p.setBrush(QColor(c))
        p.drawEllipse(QPointF(x, y), 1.7, 1.7)
    elif status == "paused":
        for dx in (-1.45, 1.45):
            p.drawLine(QPointF(x + dx, y - 2), QPointF(x + dx, y + 2))
    elif status in ("review", "blocked"):
        p.drawLine(QPointF(x, y - 3), QPointF(x, y + 0.15))
        p.drawPoint(QPointF(x, y + 2.7))


def planet(p, x, y, color, index):
    p.save()
    p.translate(x, y)
    p.rotate(-28 if index % 2 else 25)
    c = QColor(color)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(tint(c, 168), 1.1))
    p.drawEllipse(QRectF(-15, -5.3, 30, 10.6))
    light = QRadialGradient(-3, -5, 17)
    light.setColorAt(0, QColor(mix(color, "#FFFFFF", 0.66)))
    light.setColorAt(0.42, c)
    light.setColorAt(1, QColor(mix(color, "#263358", 0.75)))
    p.setPen(Qt.NoPen)
    p.setBrush(light)
    p.drawEllipse(QPointF(), 9.6, 9.6)
    p.setPen(QPen(QColor(mix(color, "#FFFFFF", 0.57)), 1.35))
    p.drawArc(QRectF(-15, -5.3, 30, 10.6), 180 * 16, 180 * 16)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(mix(color, "#FFFFFF", 0.38)))
    p.drawEllipse(QPointF(11, -9), 1.55, 1.55)
    p.restore()


def draw_relation(p, path, kind, color, active=False, scale=1):
    if kind == "idea":
        color = ui.branches[2]
    elif kind == "fork":
        color = ui.accent
    ink = tint(color, 250 if active else 192)
    pen = QPen(
        ink, max(2.1 if active else 1.65, 1.15 / scale), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin
    )
    if kind == "idea":
        pen.setDashPattern([3, 3])
    p.setBrush(Qt.NoBrush)
    p.setPen(pen)
    p.drawPath(path)
    p.setPen(Qt.NoPen)
    p.setBrush(ink)
    if kind == "fork":
        mid = path.pointAtPercent(0.5)
        p.drawPolygon(
            QPolygonF([mid + QPointF(x, y) for x, y in ((0, -5), (5, 0), (0, 5), (-5, 0))])
        )


class Legend(QLabel):
    """Use the existing hint area, including when the canvas is zoomed out."""

    def paintEvent(self, event):
        if self.text():
            return super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(font(12))
        x, y = 1, self.height() / 2
        for kind in ("next", "idea", "fork"):
            text = RELATIONS[kind]
            width = p.fontMetrics().horizontalAdvance(text)
            if x + width + 30 > self.width():
                break
            path = QPainterPath(QPointF(x, y))
            path.lineTo(x + 22, y)
            draw_relation(p, path, kind, ui.branches[0])
            p.setPen(QColor(ui.text))
            p.drawText(QRectF(x + 29, 0, width + 2, self.height()), Qt.AlignVCenter, text)
            x += width + 46
        p.end()


class Canvas(QWidget):
    selected = pyqtSignal(object)
    activated = pyqtSignal(str)
    expandPhase = pyqtSignal(str)
    operation = pyqtSignal(str, object)
    hint = pyqtSignal(str)
    zoomChanged = pyqtSignal(int)
    linked = pyqtSignal(bool)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 260)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.board = None
        self.stages = {}
        self.pointer = QPointF()
        self._sky_key = None
        self.current = self.drag = self.hover = self.pending = None
        self.skip_activation = False
        self.preview = None
        self.dwell = QTimer(self)
        self.dwell.setSingleShot(True)
        self.dwell.timeout.connect(self.show_preview)
        self.linking = False
        self.zoom = 1
        self.offset = QPointF()

    def set_board(self, board, selected, reset=False):
        self.hide_preview()
        self._sky_key = None
        self.board, self.g, self.current = board, board.graph(), selected
        self.anchors = {k: head for head, stage in self.stages.items() for k in stage.members}
        # Only layout sees these groups. Edge hits, edits and navigation retain real IDs.
        diagram = self.g
        if self.stages:
            sketch = copy(board)
            sketch.merges = board.merges + [
                [head, k] for k, head in self.anchors.items() if head != k
            ]
            diagram = sketch.graph()
        self.drag = self.hover = self.pending = None
        if reset:
            self.zoom, self.offset = 1, QPointF()
        self.rects, self.titles, self.tones, self.states = {}, {}, {}, {}
        self.paths, self.hits = {}, {}
        self.root_no = {k: i + 1 for i, k in enumerate(self.g.roots)}
        x0, height = 0, 250
        self.sections = diagram.sections
        for section, rows in enumerate(self.sections):
            span = max(sum(370 if k in self.stages else 198 for k in row) for row in rows) + 24
            if any(board.nodes[k].get("turn") for row in rows for k in row):
                span = max(468, span)
            for level, row in enumerate(rows):
                unit = (span - 172 * sum(k in self.stages for k in row)) / len(row)
                left = x0
                for k in row:
                    stage = self.stages.get(k)
                    cell = unit + (172 if stage else 0)
                    title = stage.title if stage else board.title(k)
                    self.titles[k] = title
                    self.states[k] = board.status(k)
                    root = k in self.root_no
                    parent = next((p for p in diagram.parents[k] if p in self.tones), None)
                    color = self.tones.get(
                        parent, ui.branches[(self.root_no.get(k, 1) - 1) % len(ui.branches)]
                    )
                    self.tones[k] = ui.branches[3] if len(self.g.groups[k]) > 1 else color
                    width = QFontMetrics(font(17 if root else 14, root)).horizontalAdvance(title)
                    room = min(330, cell - 12) if root else 194
                    if board.nodes[k].get("turn"):
                        room = min(450, cell - 16)
                        width = max(width, min(width * 1.4, 145))
                    if stage:
                        width += 46
                    width = min(
                        room,
                        max(
                            168 if root else 108,
                            width + (95 if root else 75 if self.g.children[k] else 57),
                        ),
                    )
                    x = left + cell / 2
                    left += cell
                    y = 64 + level * 98
                    h = 54 if root else 42
                    self.rects[k] = QRectF(x - width / 2, y - h / 2, width, h)
                    height = max(height, y + 52)
            x0 += span + 18
        self.bounds = QRectF(-8, 0, max(360, x0 - 2), height)
        stroker = QPainterPathStroker()
        stroker.setWidth(16)
        for idx, pair in enumerate(self.g.edges + self.g.returns):
            a, b = (self.anchors.get(k, k) for k in pair)
            if a == b:
                continue
            r, s = self.rects[a], self.rects[b]
            delta = s.center().x() - r.center().x()
            x = r.center().x() + max(-15, min(delta * 0.15, 15))
            z = s.center().x() - max(-15, min(delta * 0.15, 15))
            parents = diagram.parents[b]
            if len(parents) > 1 and a in parents:
                ordered = sorted(
                    parents, key=lambda k: self.rects[k].center().x() if k in self.rects else 0
                )
                step = min(24, (s.width() - 44) / (len(ordered) - 1))
                z = s.center().x() + (ordered.index(a) - (len(ordered) - 1) / 2) * step
            top, bottom = r.bottom() + 1, s.top() - 3
            path = QPainterPath(QPointF(x, top))
            if diagram.rank[b] - diagram.rank[a] != 1:
                left = min(x, z) < self.bounds.center().x()
                gutter = (
                    self.bounds.left() + 4 + idx % 3 * 5
                    if left
                    else self.bounds.right() - 4 - idx % 3 * 5
                )
                path.lineTo(x, top + 18)
                path.lineTo(gutter, top + 18)
                path.lineTo(gutter, bottom - 15)
                path.lineTo(z, bottom - 15)
                path.lineTo(z, bottom)
            else:
                # Tangent to the node at both ends so converging paths remain legible.
                bend = (bottom - top) * 0.60
                path.cubicTo(x, top + bend, z, bottom - bend, z, bottom)
            self.paths[pair] = path
            self.hits[pair] = stroker.createStroke(path)
        self.transform_view()

    def transform_view(self):
        if not self.board:
            return
        self.hide_preview()
        self.hover = None
        fit = min(
            1.08,
            (self.width() - 18) / self.bounds.width(),
            (self.height() - 12) / self.bounds.height(),
        )
        self.scale = max(0.4, fit) * self.zoom
        t = QTransform()
        t.translate(self.width() / 2 + self.offset.x(), self.height() / 2 + self.offset.y())
        t.scale(self.scale, self.scale)
        t.translate(-self.bounds.center().x(), -self.bounds.center().y())
        self.trans = t
        self.zoomChanged.emit(round(100 * self.scale))
        self.update()

    def reveal(self, key):
        if key in self.rects:
            bounds = self.trans.mapRect(self.rects[key])
            if not self.rect().adjusted(14, 34, -14, -14).contains(bounds.toAlignedRect()):
                self.offset += QPointF(self.rect().center()) - bounds.center()
                self.transform_view()

    def frame_branch(self, key):
        """When returning from a review, keep the surrounding branch in view if legible."""
        for rows in self.sections:
            if not any(key in row for row in rows):
                continue
            bounds = QRectF()
            for row in rows:
                for member in row:
                    bounds = bounds.united(self.rects[member])
            bounds = bounds.adjusted(-16, -41, 16, 16)
            scale = min(1.08, self.width() / bounds.width(), self.height() / bounds.height())
            if scale >= 0.78:
                self.zoom_by(scale / self.scale)
                self.offset = (self.bounds.center() - bounds.center()) * self.scale
                self.transform_view()
            return

    def resizeEvent(self, event):
        self.transform_view()

    def zoom_by(self, factor, anchor=None):
        if not factor:
            self.zoom, self.offset = 1, QPointF()
        else:
            old = self.zoom
            self.zoom = max(0.55, min(5, old * factor))
            pos = (anchor or QPointF(self.rect().center())) - QPointF(self.rect().center())
            self.offset = pos - (pos - self.offset) * (self.zoom / old)
        self.transform_view()

    def wheelEvent(self, e):
        self.zoom_by(1.13 if e.angleDelta().y() > 0 else 1 / 1.13, e.position())

    def draw_node(self, p, k, r, target):
        if k in self.stages:
            self.draw_stage(p, k, r)
            return
        selected = self.current == k or self.pending == k
        active = selected or target or self.hover == k
        root, color = k in self.root_no, self.tones[k]
        merged = len(self.g.groups[k])
        x, y = r.center().x(), r.center().y()
        compact = self.scale < 0.89
        if root:
            caption = STATUS[self.states[k]]
            if merged > 1:
                caption += "   /   %d 项合并" % merged
            p.setFont(font(14 if compact else 12, True))
            width = p.fontMetrics().horizontalAdvance(caption)
            status_mark(p, x - width / 2 - 8, r.top() - 18, self.states[k])
            p.setPen(QColor(color))
            p.drawText(
                QRectF(x - width / 2 + 5, r.top() - 30, width + 3, 24), Qt.AlignCenter, caption
            )
        p.setPen(Qt.NoPen)
        radius = r.height() / 2
        # Diffuse shadow and a narrow focus halo. No animation while reading.
        for size in (6, 3, 1):
            p.setBrush(tint("#07112B", 6 if ui.light else 21))
            p.drawRoundedRect(
                r.adjusted(-size, -size + 3, size, size + 3), radius + size, radius + size
            )
        if selected or target:
            for pad, alpha in ((10, 9), (6, 19), (3, 26)):
                p.setBrush(tint(color, alpha))
                p.drawRoundedRect(r.adjusted(-pad, -pad, pad, pad), radius + pad, radius + pad)
        amount = 0.22 if active else 0.13 if root else 0.032
        if ui.light:
            amount *= 0.56
        surface = QLinearGradient(r.topLeft(), r.bottomRight())
        surface.setColorAt(0, QColor(mix(ui.node, color, amount)))
        surface.setColorAt(1, QColor(mix(ui.node, color, amount * 0.38)))
        p.setBrush(surface)
        outline = color if active else mix(ui.stroke, color, 0.65 if root else 0.12)
        p.setPen(
            QPen(QColor(outline), 1.75 if active else 1, Qt.DashLine if target else Qt.SolidLine)
        )
        p.drawRoundedRect(r, radius, radius)
        if root:
            planet(p, r.left() + 29, y, color, self.root_no[k])
        else:
            status_mark(p, r.left() + 19, y, self.states[k])
        has_children = bool(self.g.children[k])
        text_rect = r.adjusted(46 if root else 30, 0, -28 if has_children else -12, 0)
        normal = 17 if root else 14
        size = min(23, max(normal, round(12 / self.scale))) if compact else normal
        p.setFont(font(size, root))
        if compact and p.fontMetrics().horizontalAdvance(self.titles[k]) > text_rect.width():
            available = text_rect.width() / p.fontMetrics().horizontalAdvance(self.titles[k])
            p.setFont(font(max(normal, int(size * available)), root))
        p.setPen(QColor(ui.ink if root or active else mix(ui.ink, ui.text, 0.36)))
        text = p.fontMetrics().elidedText(self.titles[k], Qt.ElideRight, int(text_rect.width()))
        p.drawText(text_rect, Qt.AlignCenter, text)
        if has_children:
            px = r.right() - (21 if root else 17)
            p.setPen(
                QPen(
                    QColor(color if active or root else ui.quiet),
                    1.55,
                    Qt.SolidLine,
                    Qt.RoundCap,
                    Qt.RoundJoin,
                )
            )
            if k in self.board.folded:
                pts = [(px - 2, y - 4), (px + 2, y), (px - 2, y + 4)]
            else:
                pts = [(px - 4, y - 2), (px, y + 2), (px + 4, y - 2)]
            p.drawPolyline(QPolygonF([QPointF(*v) for v in pts]))
        if not root and merged > 1:
            p.setBrush(QColor(color))
            p.setPen(Qt.NoPen)
            p.drawEllipse(r.topRight() + QPointF(-6, 4), 10, 10)
            p.setFont(font(11, True))
            p.setPen(QColor(ui.sky))
            p.drawText(QRectF(r.right() - 16, r.top() - 6, 20, 20), Qt.AlignCenter, str(merged))

    def draw_stage(self, p, key, rect):
        stage = self.stages[key]
        p.save()
        ink = ui.accent
        hot = key in (self.current, self.hover)
        p.setPen(QPen(QColor(ink if hot else mix(ui.stroke, ink, 0.55)), 1.6 if hot else 1.15))
        p.setBrush(QColor(mix(ui.node, ink, 0.16 if hot else 0.07)))
        p.drawRoundedRect(rect.adjusted(5, 5, -5, 5), 19, 19)
        p.drawRoundedRect(rect, 21, 21)
        size = min(20, max(14, round(12 / self.scale)))
        p.setFont(font(size, True))
        p.setPen(QColor(ink))
        p.drawText(rect.adjusted(13, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, "+")
        count = f"{len(stage.members)} 轮"
        right = p.fontMetrics().horizontalAdvance(count) + 14
        p.drawText(rect.adjusted(0, 0, -13, 0), Qt.AlignVCenter | Qt.AlignRight, count)
        p.setFont(font(size))
        p.setPen(QColor(ui.ink))
        area = rect.adjusted(34, 0, -right - 8, 0)
        p.drawText(
            area,
            Qt.AlignVCenter | Qt.AlignLeft,
            p.fontMetrics().elidedText(stage.title, Qt.ElideRight, int(area.width())),
        )
        p.restore()

    def sky(self):
        key = (self.width(), self.height(), self.devicePixelRatioF(), ui.light)
        if self._sky_key == key:
            return self._sky
        self._sky_key = key
        w, h, ratio, _ = key
        layer = QPixmap(round(w * ratio), round(h * ratio))
        layer.setDevicePixelRatio(ratio)
        layer.fill(QColor(ui.sky))
        p = QPainter(layer)
        p.setRenderHint(QPainter.Antialiasing)
        for px, py, r, c in [
            (0.23, 0.22, 0.41, ui.branches[0]),
            (0.74, 0.32, 0.45, ui.branches[1]),
        ]:
            g = QRadialGradient(px * w, py * h, w * r)
            g.setColorAt(0, tint(c, 11 if ui.light else 20))
            g.setColorAt(1, tint(c, 0))
            p.fillRect(self.rect(), g)
        p.setPen(Qt.NoPen)
        rng = Random(31)
        for _ in range(int(w * h / 1550)):
            px, py = rng.random() * w, rng.random() * h
            sz = rng.choice((0.5, 0.6, 0.7, 0.8, 1.1))
            p.setBrush(tint(ui.quiet, rng.randint(35, 105)))
            p.drawEllipse(QPointF(px, py), sz, sz)
        p.end()
        self._sky = layer
        return layer

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.sky())
        if not self.board:
            return
        p.setRenderHint(QPainter.Antialiasing)
        if not self.rects:
            p.setPen(QColor(ui.quiet))
            p.setFont(font(17))
            p.drawText(self.rect(), Qt.AlignCenter, "接入已有对话，或在 Codex 新建")
            return
        p.setTransform(self.trans)
        ancestors = {self.current} if isinstance(self.current, str) else set()
        for key in sorted(self.g.visible, key=self.g.rank.get, reverse=True):
            if key in ancestors:
                ancestors.update(self.g.parents[key])
        for pair, path in self.paths.items():
            a, b = pair
            active = (
                pair == self.current or pair == self.hover or b in ancestors or self.current == a
            )
            color = self.tones[b]
            if active:
                p.setPen(QPen(tint(color, 18), 5, Qt.SolidLine, Qt.RoundCap))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
            kinds = self.g.relations[pair]
            for i, kind in enumerate(kinds):
                dx = (i - (len(kinds) - 1) / 2) * 7
                lane = path.translated(dx, 0) if dx else path
                draw_relation(p, lane, kind, color, active, self.scale)
                at = lane.currentPosition()
                p.drawPolygon(
                    QPolygonF(
                        [at + QPointF(-3.6, -5.5), at + QPointF(0, 1), at + QPointF(3.6, -5.5)]
                    )
                )
        moving = self.drag and self.drag["moving"] and self.drag["source"]
        target = self.node_at(self.drag["end"]) if moving else None
        for k, r in self.rects.items():
            self.draw_node(p, k, r, k == target)
        if self.preview is not None and not self.drag:
            self.draw_preview(p)
        if moving:
            d = self.drag
            p.setPen(QPen(QColor(ui.accent), 2, Qt.DashLine))
            p.drawLine(d["start"], d["end"])
            p.resetTransform()
            text = self.drag_hint(d, target)
            p.setFont(font(13))
            w = p.fontMetrics().horizontalAdvance(text) + 24
            pt = self.trans.map(d["end"])
            box = QRectF(
                max(4, min(self.width() - w - 4, pt.x() - w / 2)),
                pt.y() - 50 if pt.y() > 54 else pt.y() + 18,
                w,
                31,
            )
            p.setBrush(QColor(ui.action))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(box, 8, 8)
            p.setPen(QColor(ui.on_action))
            p.drawText(box, Qt.AlignCenter, text)

    def overview(self, key):
        if key in self.stages:
            stage = self.stages[key]
            return f"{stage.title} · 点击展开 {len(stage.members)} 轮"
        if key in self.paths:
            return self.g.describe(key) + (" · 回到上游" if key in self.g.returns else "")
        members = self.g.groups[key]
        if len(members) > 1:
            titles = (" ".join(self.board.nodes[k]["title"].split()) for k in members)
            return f"合并了 {len(members)} 项 · " + "、".join(titles)
        n = self.board.nodes[key]
        if n.get("summary"):
            return " ".join(n["summary"].split())
        return summarize(n.get("answer", ""), n.get("quote", "")) or " ".join(n["title"].split())

    def hide_preview(self):
        self.dwell.stop()
        self.preview = None

    def show_preview(self):
        if (
            (self.hover in self.rects or self.hover in self.paths)
            and not self.drag
            and not self.linking
        ):
            self.preview = self.hover
            self.update()

    def preview_geometry(self, key):
        # Work in screen pixels so the line stays legible even on a zoomed-out graph.
        if key in self.paths:
            anchor = QRectF(self.pointer.x(), self.pointer.y(), 1, 1)
        else:
            anchor = self.trans.mapRect(self.rects[key])
        metrics = QFontMetrics(font(13))
        text = metrics.elidedText(self.overview(key), Qt.ElideRight, min(550, self.width() - 44))
        w, h = metrics.horizontalAdvance(text) + 26, max(26, metrics.height() + 8)
        x = min(self.width() - 8 - w, max(8, anchor.center().x() - w / 2))
        gap = min(10, max(3, round((56 * self.scale - h) / 2)))
        y = anchor.top() - h - gap
        if y < 6:
            y = anchor.bottom() + gap
        return QRectF(x, min(y, self.height() - h - 6), w, h), text

    def draw_preview(self, p):
        key = self.preview
        box, text = self.preview_geometry(key)
        tone = self.tones[key[1] if key in self.paths else key]
        p.save()
        p.resetTransform()
        p.setPen(Qt.NoPen)
        p.setBrush(tint("#061126", 40))
        p.drawRoundedRect(box.translated(0, 3), 9, 9)
        p.setBrush(QColor(ui.node))
        p.setPen(QPen(QColor(mix(ui.stroke, tone, 0.65)), 1))
        p.drawRoundedRect(box, 9, 9)
        p.setPen(QColor(ui.ink))
        p.setFont(font(13))
        p.drawText(box, Qt.AlignCenter | Qt.TextSingleLine, text)
        p.restore()

    def world(self, pos):
        return self.trans.inverted()[0].map(QPointF(pos))

    def node_at(self, pt):
        return next((k for k, r in self.rects.items() if r.contains(pt)), None)

    def hit(self, pt):
        return self.node_at(pt) or next((k for k, p in self.hits.items() if p.contains(pt)), None)

    def drag_hint(self, d, target):
        src = d["source"]
        if src in self.stages or target in self.stages:
            return "先展开阶段，再操作具体节点"
        if isinstance(src, tuple):
            return "改接连线" if target else "松手断开连线"
        if self.linking:
            return "连接到此处" if target else "拖向终点"
        if target and target != src:
            return "松手合并"
        if not target and len(self.g.groups[src]) > 1:
            return "松手拆开"
        return "拖到节点上合并"

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        self.skip_activation = False
        self.hide_preview()
        self.update()
        self.setFocus()
        pt = self.world(e.pos())
        src = self.hit(pt)
        self.drag = dict(
            source=src, start=pt, end=pt, pos=e.pos(), offset=self.offset, moving=False
        )

    def fold_target(self, key, pt):
        return bool(key and self.g.children[key] and self.rects[key].right() - pt.x() < 28)

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        event.accept()
        if self.skip_activation or self.linking or (self.drag and self.drag["moving"]):
            self.skip_activation = False
            return
        self.drag = None
        pt = self.world(event.pos())
        key = self.node_at(pt)
        if key in self.stages:
            self.expandPhase.emit(key)
            return
        if not key or self.fold_target(key, pt):
            return
        self.hide_preview()
        self.current = key
        self.update()
        self.activated.emit(key)

    def mouseMoveEvent(self, e):
        pt = self.world(e.pos())
        if self.drag:
            d = self.drag
            diff = e.pos() - d["pos"]
            if not d["moving"] and diff.manhattanLength() < 7:
                return
            d["moving"], d["end"] = True, pt
            if not d["source"]:
                self.offset = d["offset"] + QPointF(diff)
                self.transform_view()
        else:
            self.pointer = e.pos()
            hovered = self.hit(pt)
            if hovered != self.hover:
                self.hide_preview()
                self.hover = hovered
                self.setCursor(Qt.PointingHandCursor if hovered else Qt.OpenHandCursor)
                if hovered is not None and not self.linking:
                    self.dwell.start(160)
        self.update()

    def leaveEvent(self, event):
        self.hide_preview()
        self.hover = None
        self.update()

    def set_link(self, enabled):
        self.hide_preview()
        self.linking, self.pending = enabled, None
        self.linked.emit(enabled)
        self.hint.emit("先选起点，再选终点。按 Esc 退出" if enabled else "")
        self.update()

    def cancel(self):
        self.drag = None
        self.set_link(False)
        self.update()

    def mouseReleaseEvent(self, e):
        if not self.drag or e.button() != Qt.LeftButton:
            return
        d, self.drag = self.drag, None
        self.update()
        pt = self.world(e.pos())
        src = d["source"]
        dest = self.node_at(pt)
        if not src or not self.rect().contains(e.pos()):
            return
        if src in self.stages or (d["moving"] and dest in self.stages):
            self.skip_activation = True
            if d["moving"]:
                self.hint.emit("先展开阶段，再操作具体节点")
            else:
                self.set_link(False)
                self.expandPhase.emit(src)
            return
        if d["moving"]:
            self.skip_activation = True
            if src == dest:
                return
            if isinstance(src, tuple):
                if not dest:
                    if self.hit(pt) is None and (e.pos() - d["pos"]).manhattanLength() > 20:
                        self.operation.emit("cut", (src,))
                else:
                    path = self.paths[src]
                    start = path.pointAtPercent(0)
                    end = path.pointAtPercent(1)
                    first = (d["start"] - start).manhattanLength() < (
                        d["start"] - end
                    ).manhattanLength()
                    self.operation.emit(
                        "redirect", (src, (dest, src[1]) if first else (src[0], dest))
                    )
            elif self.linking and dest:
                self.set_link(False)
                self.operation.emit("connect", (src, dest))
            elif not self.linking and dest:
                self.operation.emit("merge", (dest, src))
            elif not self.linking and len(self.g.groups[src]) > 1:
                self.operation.emit("split", (src,))
            return
        if self.linking and isinstance(src, str):
            self.skip_activation = True
            if not self.pending:
                self.pending = src
                self.hint.emit("已选「" + self.titles[src] + "」，请选择终点")
            else:
                a = self.pending
                self.set_link(False)
                if src != a:
                    self.operation.emit("connect", (a, src))
        elif isinstance(src, str) and self.fold_target(src, pt):
            self.skip_activation = True
            self.operation.emit("fold", (src,))
        else:
            self.current = src
            self.selected.emit(src)
