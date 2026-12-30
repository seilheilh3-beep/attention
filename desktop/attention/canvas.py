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
from functools import lru_cache
from math import ceil, sqrt
from copy import copy
from .theme import font, tint, mix, ui
from .focus import focus_sections
from .model import STATUS, RELATIONS
from attention_core import summarize


@lru_cache(maxsize=512)
def title_lines(text, width, size):
    """Balance two lines, preferring whole Latin words and one last ellipsis."""
    metrics = QFontMetrics(font(size, True))
    measure = metrics.horizontalAdvance
    text = " ".join(text.split())
    if measure(text) <= width:
        return (text,)
    text = metrics.elidedText(text, Qt.ElideRight, width * 2)
    options = []
    for i in range(1, len(text)):
        a, b = text[:i].rstrip(), text[i:].lstrip()
        left, right = measure(a), measure(b)
        if left > width:
            break
        word = all(c.isascii() and c.isalnum() for c in text[i - 1:i + 1])
        score = abs(left - right) + 3 * max(0, right - width)
        if right <= width and (text[i - 1].isspace() or b.startswith(("与", "和", "及"))):
            score -= width * .4
        if word or b.startswith(("，", "。", "、", "？", ")", "）", "》", "」")):
            score += width * .6
        options.append((score, -i, a, b))
    if not options:
        return (metrics.elidedText(text, Qt.ElideRight, width),)
    _, _, first, last = min(options)
    return first, metrics.elidedText(last, Qt.ElideRight, width)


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
    expandLine = pyqtSignal(str)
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
        self.topic_titles = {}
        self.thinking = set()
        self.opened = set()
        self.show_all = False
        self.orbs, self.orb_for = {}, {}
        self.unread = set()
        self.activity_labels = {}
        self.fork_heads = set()
        self.pointer = QPointF()
        self._sky_key = None
        self.current = self.drag = self.hover = self.pending = None
        self.skip_activation = False
        self.orb_press = None
        self.preview = None
        self.dwell = QTimer(self)
        self.dwell.setSingleShot(True)
        self.dwell.timeout.connect(self.show_preview)
        self.linking = False
        self.zoom = 1
        self.offset = QPointF()

    def display_title(self, key):
        if len(self.g.groups[key]) == 1 and key in self.topic_titles:
            return self.topic_titles[key]
        return self.board.title(key)

    def set_board(self, board, selected, reset=False):
        self.hide_preview()
        self._sky_key = None
        self.opened.intersection_update(board.nodes)
        if board.folded and self.thinking:
            # Show the active path temporarily without overwriting manual folds.
            board = copy(board)
            board.folded = board.folded.copy()
            owner = board.owner()
            for uid in self.thinking.intersection(owner):
                board.reveal(owner[uid])
        self.board, self.g, self.current = board, board.graph(), selected
        self.fork_heads = {b for (_, b), kinds in self.g.relations.items() if "fork" in kinds}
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
        self.sections, self.orbs, self.orb_for = diagram.sections, {}, {}
        if not self.show_all:
            self.sections, self.orbs, self.orb_for = focus_sections(
                board, self.g, diagram, self.thinking, self.opened
            )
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
                    title = stage.title if stage else self.display_title(k)
                    self.titles[k] = title
                    self.states[k] = board.status(k)
                    root = k in self.root_no
                    parent = next((p for p in diagram.parents[k] if p in self.tones), None)
                    color = self.tones.get(
                        parent, ui.branches[(self.root_no.get(k, 1) - 1) % len(ui.branches)]
                    )
                    self.tones[k] = ui.branches[3] if len(self.g.groups[k]) > 1 else color
                    # Leave room for the larger type used when fitting a small window.
                    size = (23 if root else 20) if board.nodes[k].get("turn") else (20 if root else 16)
                    width = QFontMetrics(font(size, True)).horizontalAdvance(title)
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
                    h = 58 if root else 46
                    if board.nodes[k].get("turn"):
                        space = width - (100 if stage else 76 if root else 60 if self.g.children[k] else 44)
                        if len(title_lines(title, int(space), size)) > 1:
                            h = 70 if root else 60
                    self.rects[k] = QRectF(x - width / 2, y - h / 2, width, h)
                    height = max(height, y + 52)
            x0 += span + 18
        graph_width = max(360, x0 - 2)
        self.bounds = QRectF(-8, 0, graph_width, height)
        if self.orbs:
            self.place_orbs(x0, height)
        stroker = QPainterPathStroker()
        stroker.setWidth(16)
        for idx, pair in enumerate(self.g.edges + self.g.returns):
            a, b = (self.anchors.get(k, k) for k in pair)
            if a == b or a in self.orbs or b in self.orbs or a not in self.rects or b not in self.rects:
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
                left = min(x, z) < graph_width / 2
                gutter = (
                    self.bounds.left() + 4 + idx % 3 * 5
                    if left
                    else graph_width - 12 - idx % 3 * 5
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

    def place_orbs(self, x0, height):
        count = len(self.orbs)
        if x0:
            columns = max(1, ceil(sqrt(count / 3)))
            width, step = 244, 218
        else:
            columns = min(count, round(sqrt(count * 1.4)))
            if count == 3:
                columns = 3
            width, step = (302, 274) if count <= 2 else (264, 232)
        rows = ceil(count / columns)
        gallery = rows * step + 28
        if gallery > height and self.rects:
            shift = (gallery - max(r.bottom() for r in self.rects.values()) - 40) / 2
            for rect in self.rects.values():
                rect.translate(0, shift)
        height = max(height, gallery)
        # Keep the gallery close to the working end even on long timelines.
        y0 = (height - rows * step) / 2 if not x0 else height - rows * step - 14
        for i, key in enumerate(self.orbs):
            row, column = divmod(i, columns)
            row_size = min(columns, count - row * columns)
            x = x0 + (column + (columns - row_size) / 2) * width
            self.rects[key] = QRectF(x + 6, y0 + row * step + 5, width - 12, step - 10)
            self.titles[key] = self.display_title(key)
            self.tones[key] = ui.branches[(self.root_no[key] - 1) % len(ui.branches)]
        self.bounds = QRectF(0, 0, x0 + columns * width, height)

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
        if self.orbs:
            # Compensate for fit-to-window zoom. Allocate label space before
            # sizing the artwork so dense projects still have readable titles.
            self.orb_size = min(32, max(20, round(17 / self.scale)))
            self.meta_size = min(22, max(13, round(12 / self.scale)))
            # Use all of each cell, keeping at least nine screen pixels between titles.
            inset = max(0, ceil(9 / self.scale) - 12)
            self.orb_lines = {
                k: title_lines(self.titles[k], int(self.rects[k].width() - inset), self.orb_size)
                for k in self.orbs
            }
            self.orb_line_height = QFontMetrics(font(self.orb_size, True)).height()
            self.orb_title_height = self.orb_line_height * max(map(len, self.orb_lines.values()))
            self.orb_meta_height = QFontMetrics(font(self.meta_size)).height() + 2
        t = QTransform()
        t.translate(self.width() / 2 + self.offset.x(), self.height() / 2 + self.offset.y())
        t.scale(self.scale, self.scale)
        t.translate(-self.bounds.center().x(), -self.bounds.center().y())
        self.trans = t
        self.zoomChanged.emit(round(100 * self.scale))
        self.update()

    def reveal(self, key):
        key = self.orb_for.get(key, key)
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

    def draw_orb(self, p, key, rect):
        line = self.orbs[key]
        color = self.tones[key]
        selected = self.orb_for.get(self.current) == key
        hovered = self.hover == key
        p.save()
        radius = (rect.height() - self.orb_title_height - self.orb_meta_height - 24) / 2
        p.translate(rect.center().x(), rect.top() + radius + 6)
        p.save()
        p.scale(radius / 60, radius / 60)
        p.rotate(-19 if self.root_no[key] % 2 else 16)
        glow = QRadialGradient(0, 0, 96)
        glow.setColorAt(0.45, tint(color, 80 if hovered else 54 if selected else 29))
        glow.setColorAt(1, tint(color, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(), 96, 96)
        ring = QRectF(-86, -25, 172, 50)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(tint(color, 140), 1.2))
        p.drawEllipse(ring)
        base = mix(color, "#FFFFFF", 0.24) if ui.light else color
        body = QRadialGradient(-26, -35, 103)
        for pos, shade in (
            (0, mix(base, "#FFFFFF", .75)),
            (.25, mix(base, "#FFFFFF", .34)),
            (.52, base),
            (.82, mix(base, "#142552", .73)),
            (.96, mix(base, "#101D39", .85)),
            (1, mix(base, "#25355D", .44)),
        ):
            body.setColorAt(pos, QColor(shade))
        p.setPen(QPen(tint(base, 220), 1))
        p.setBrush(body)
        p.drawEllipse(QPointF(), 60, 60)
        p.save()
        mask = QPainterPath()
        mask.addEllipse(QPointF(), 60, 60)
        p.setClipPath(mask)
        # Soft curved bands on the sunlit side of the planet.
        p.setBrush(Qt.NoBrush)
        for y, width, opacity in ((-34, 7, 25), (-23, 2, 38), (3, 14, 16), (11, 2, 19)):
            p.setPen(QPen(tint("#FFFFFF", opacity), width))
            p.drawEllipse(QRectF(-85, y - 55, 170, 63))
        p.restore()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(tint(mix(base, "#FFFFFF", .48), 220), 2.4))
        p.drawArc(ring, 180 * 16, 180 * 16)
        p.setPen(QPen(tint(base, 152), 1))
        p.drawArc(ring.adjusted(-6, -5, 6, 5), 214 * 16, 126 * 16)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(mix(base, "#FFFFFF", .35)))
        p.drawEllipse(QPointF(79, -10), 4.4, 4.4)
        if hovered or selected:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(tint(color, 190 if hovered else 105), 1.4))
            p.drawEllipse(QPointF(), 68, 68)
        p.restore()
        p.setPen(QColor(ui.accent if hovered else ui.ink))
        p.setFont(font(self.orb_size, True))
        w = rect.width()
        area = QRectF(-w / 2, radius + 13, w, self.orb_title_height)
        p.drawText(area, Qt.AlignCenter, "\n".join(self.orb_lines[key]))
        meta = [self.board.nodes[key]["agent"], f"{len(line.members)} 轮"]
        if line.forks:
            meta.append(f"{line.forks} 分叉")
        status = next((self.activity_labels[k] for k in line.members if k in self.activity_labels), "")
        if status:
            meta.append(status)
        p.setFont(font(self.meta_size))
        p.setPen(QColor(ui.accent if status else ui.quiet))
        p.drawText(QRectF(-w / 2, area.bottom() + 4, w, self.orb_meta_height), Qt.AlignCenter,
                   p.fontMetrics().elidedText("  ·  ".join(meta), Qt.ElideRight, int(w)))
        unread = sum(k in self.unread for k in line.members)
        if unread:
            p.setFont(font(12, True))
            caption = f"{unread} 未读"
            badge = QRectF(radius * .55, -radius, p.fontMetrics().horizontalAdvance(caption) + 18, 23)
            p.setPen(QPen(QColor(ui.sky), 2))
            p.setBrush(QColor(ui.action))
            p.drawRoundedRect(badge, 12, 12)
            p.setPen(QColor(ui.on_action))
            p.drawText(badge, Qt.AlignCenter, caption)
        p.restore()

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
        normal = 20 if root else 16
        size = min(23 if root else 20, max(normal, round((17 if root else 15) / self.scale)))
        width = int(text_rect.width() - 2)
        if r.height() >= 60:
            text = "\n".join(title_lines(self.titles[k], width, size))
        else:
            text = QFontMetrics(font(size, True)).elidedText(self.titles[k], Qt.ElideRight, width)
        p.setFont(font(size, True))
        p.setPen(QColor(ui.ink))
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
        size = min(20, max(16, round(15 / self.scale)))
        p.setFont(font(size, True))
        p.setPen(QColor(ink))
        p.drawText(rect.adjusted(13, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, "+")
        count = f"{len(stage.members)} 轮"
        right = p.fontMetrics().horizontalAdvance(count) + 14
        p.drawText(rect.adjusted(0, 0, -13, 0), Qt.AlignVCenter | Qt.AlignRight, count)
        p.setFont(font(size, True))
        p.setPen(QColor(ui.ink))
        area = rect.adjusted(34, 0, -right - 8, 0)
        width = int(area.width())
        if rect.height() >= 60:
            text = "\n".join(title_lines(stage.title, width, size))
        else:
            text = p.fontMetrics().elidedText(stage.title, Qt.ElideRight, width)
        p.drawText(area, Qt.AlignVCenter | Qt.AlignLeft, text)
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

    def set_activity(self, activity):
        """Pin live work to the visible end of its line, including collapsed groups."""
        owner = self.board.owner()
        lines = {}
        for uid, status in activity:
            key = owner.get(uid)
            seen = set()
            while key and key not in self.g.visible and key not in seen:
                seen.add(key)
                key = next(iter(self.g.parents[key]), None)
            key = self.anchors.get(key, key)
            if key in self.rects or key in self.orb_for:
                lines.setdefault(key, []).append(status)
        labels = {}
        for key, items in lines.items():
            status = next((s for s in items if "思考中" in s), items[0])
            labels[key] = status if len(items) == 1 else f"{status} +{len(items) - 1}"
        if labels != self.activity_labels:
            self.activity_labels = labels
            self.update()

    def draw_badge(self, p, rect, caption, live):
        p.save()
        p.setFont(font(min(17, max(12, round(11 / self.scale))), True))
        width = p.fontMetrics().horizontalAdvance(caption) + 19
        height = p.fontMetrics().height() + 5
        y = rect.bottom() - 6 if live else rect.top() - height + 8
        x = rect.right() - width - 3 if live else rect.left() + 3
        badge = QRectF(x, y, width, height)
        p.setPen(QPen(QColor(ui.accent), 1))
        p.setBrush(QColor(ui.action if live else ui.surface))
        p.drawRoundedRect(badge, height / 2, height / 2)
        p.setPen(QColor(ui.on_action if live else ui.accent))
        p.drawText(badge, Qt.AlignCenter, caption)
        p.restore()

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.sky())
        if not self.board:
            return
        p.setRenderHint(QPainter.Antialiasing)
        if not self.rects:
            p.setPen(QColor(ui.quiet))
            p.setFont(font(17))
            p.drawText(self.rect(), Qt.AlignCenter, "接入已有对话，或在 Codex / DSH 新建")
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
            if k in self.orbs:
                self.draw_orb(p, k, r)
                continue
            self.draw_node(p, k, r, k == target)
            if k in self.fork_heads:
                self.draw_badge(p, r, "分叉", False)
            if k in self.activity_labels:
                self.draw_badge(p, r, self.activity_labels[k], True)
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
        if key in self.orbs and len(self.g.groups[key]) == 1:
            latest = self.orbs[key].latest
            line = self.board.nodes[latest]
            text = line.get("summary") or line["title"]
            return self.titles[key] + "  ·  最近一轮　" + " ".join(text.split())
        if key in self.stages:
            stage = self.stages[key]
            return f"{stage.title} · 点击展开 {len(stage.members)} 轮"
        if key in self.g.relations:
            kind = self.g.describe(key) + (" · 回到上游" if key in self.g.returns else "")
            labels = self.board.edge_labels
            notes = [labels[p] for p in self.g.edge_pairs[key] if p in labels]
            if len(notes) > 1:
                return f"{kind} · {len(notes)} 条说明 · {notes[0]}"
            return kind + (" · " + notes[0] if notes else "")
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
        if src in self.orbs or target in self.orbs:
            return "点击星球展开后，再操作具体节点"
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
        self.orb_press = None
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
        pressed, self.orb_press = self.orb_press, None
        if pressed is not None and (event.pos() - pressed).manhattanLength() < 7:
            if self.current in self.rects:
                self.activated.emit(self.current)
            return
        pt = self.world(event.pos())
        key = self.node_at(pt)
        if key in self.orbs:
            if len(self.orbs[key].members) == len(self.g.groups[key]):
                self.activated.emit(key)
            else:
                self.expandLine.emit(key)
            return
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
        if src in self.orbs or (d["moving"] and dest in self.orbs):
            self.skip_activation = d["moving"]
            if d["moving"]:
                self.hint.emit("点击星球展开后，再操作具体节点")
            else:
                self.orb_press = e.pos()
                self.set_link(False)
                self.expandLine.emit(src)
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
