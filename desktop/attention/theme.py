"""Colour, type and hand-drawn symbols shared by the window and the map."""
from PyQt5.QtCore import QPointF, Qt, QRectF
from PyQt5.QtGui import QColor, QFont, QPainter, QPen, QIcon, QPixmap, QPainterPath, QPolygonF


class Theme:
    def __init__(self, light=False):
        self.apply(light)

    def apply(self, light):
        self.light = light
        if light:
            self.sky, self.surface, self.node = "#F2F5FA", "#FFFFFF", "#FFFFFF"
            self.edge, self.stroke, self.hover = "#DEE4EE", "#CDD6E4", "#E9EFF6"
            self.ink, self.text, self.quiet = "#192840", "#33465B", "#576D84"
            self.accent, self.action, self.on_action = "#087A72", "#147D75", "#FFFFFF"
            self.branches = ["#7250BF", "#09887D", "#BF6139", "#476DD1", "#B04778"]
            self.status = dict(
                done="#14816D",
                active="#087976",
                paused="#7759BD",
                todo="#65778C",
                blocked="#B33850",
                review="#A4650C",
                answered="#4269AE",
            )
        else:
            self.sky, self.surface, self.node = "#0F1523", "#161D2D", "#202B40"
            self.edge, self.stroke, self.hover = "#293346", "#3A465C", "#263249"
            self.ink, self.text, self.quiet = "#F1F5FD", "#CED8E9", "#98A9C3"
            self.accent, self.action, self.on_action = "#72DFCE", "#80E3D1", "#102D31"
            self.branches = ["#B19AFB", "#6ADCCD", "#FFA879", "#87ACFF", "#F698C2"]
            self.status = dict(
                done="#77CBB7",
                active="#71E4CD",
                paused="#BAA6F7",
                todo="#A8B5CB",
                blocked="#FF8DA1",
                review="#F7C879",
                answered="#92B8F9",
            )

    def css(self):
        return f"""
        QWidget {{background:{self.surface};color:{self.ink};font-size:14px;}}
        QWidget#header {{border-bottom:1px solid {self.edge};}}
        QWidget#canvasBar {{background:{self.sky};}}
        QWidget#inspector {{border-left:1px solid {self.edge};}}
        QLabel {{background:transparent;}}
        QLabel#brand {{font-family:'Segoe UI';font-size:22px;font-weight:700;}}
        QLabel#heading {{font-size:17px;font-weight:bold;}}
        QLabel#topic {{font-size:16px;font-weight:bold;color:{self.accent};}}
        QLabel#title {{font-size:25px;font-weight:bold;}}
        QLabel#small {{font-size:12px;color:{self.quiet};}}
        QLabel#sub {{font-size:13px;color:{self.quiet};}}
        QLabel#body {{font-size:14px;color:{self.text};}}
        QLabel#section {{font-size:13px;font-weight:bold;color:{self.text};}}
        QFrame#rule {{background:{self.edge};border:0;}}
        QPushButton,QLineEdit,QPlainTextEdit,QComboBox {{
            color:{self.text};padding:7px 12px;border:1px solid {self.stroke};
            border-radius:8px;background:{self.surface};min-height:19px;
        }}
        QPushButton {{background:transparent;font-size:13px;}}
        QPushButton#visit {{padding:0;background:{mix(self.sky,self.ink,.045)};
            border:1px solid {self.edge};border-radius:15px;}}
        QPushButton#visit:hover {{background:{self.hover};border-color:{self.stroke};}}
        QPushButton#flat,QPushButton#icon,QComboBox#projects {{
            background:transparent;border:1px solid transparent;padding:6px 9px;
        }}
        QPushButton#icon {{padding:4px;}}
        QPushButton:hover,QPushButton#icon:hover,QPushButton#flat:hover,QComboBox:hover,
        QComboBox#projects:hover {{background:{self.hover};color:{self.ink};}}
        QPushButton:disabled {{color:{self.quiet};}}
        QPushButton:checked {{background:{self.hover};border-color:{self.accent};color:{self.accent};}}
        QPushButton#point {{padding:0;border:1px solid transparent;border-radius:12px;}}
        QPushButton#point:checked {{background:{mix(self.sky,self.accent,.09)};
            border-color:{mix(self.sky,self.accent,.40)};}}
        QPushButton#point:focus {{border-color:{self.accent};}}
        QPushButton#main {{background:{self.action};color:{self.on_action};
            border:1px solid {self.action};font-weight:bold;padding:8px 14px;}}
        QPushButton#main:hover {{background:{mix(self.action,self.ink,.15)};}}
        QPushButton#main[segment="new"] {{border-top-right-radius:0;border-bottom-right-radius:0;
            padding-left:11px;padding-right:10px;}}
        QPushButton#main[segment="workspace"] {{border-top-left-radius:0;border-bottom-left-radius:0;
            border-left:1px solid {mix(self.action,self.on_action,.23)};padding:8px 6px;}}
        QPushButton#main[segment]:disabled {{background:{self.edge};color:{self.quiet};border-color:{self.stroke};}}
        QPushButton#branch {{padding:10px 14px;font-size:14px;font-weight:bold;color:{self.ink};}}
        QPushButton:focus,QPushButton#icon:focus,QPushButton#flat:focus,
        QComboBox:focus,QComboBox#projects:focus,QLineEdit:focus,QPlainTextEdit:focus {{
            border:1px solid {self.accent};
        }}
        QComboBox,QComboBox#projects {{padding-right:26px;}}
        QComboBox#projects {{font-size:14px;color:{self.ink};padding-right:7px;}}
        QComboBox::drop-down {{border:0;width:24px;}}
        QComboBox::down-arrow {{image:none;}}
        QComboBox QAbstractItemView,QMenu {{
            selection-background-color:{self.hover};selection-color:{self.ink};
            background:{self.surface};border:1px solid {self.stroke};padding:6px;outline:0;
        }}
        QMenu::item {{padding:8px 18px;}}
        QMenu::item:selected {{background:{self.hover};color:{self.accent};}}
        QScrollArea {{border:0;}}
        QScrollBar:vertical {{width:7px;background:{self.surface};}}
        QScrollBar::handle:vertical {{background:{self.stroke};border-radius:3px;min-height:35px;}}
        QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;}}
        QToolTip {{background:{self.node};color:{self.ink};padding:6px;border:1px solid {self.stroke};}}
        """


ui = Theme()


def font(size=14, bold=False):
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(size)
    f.setBold(bold)
    return f


def tint(color, opacity):
    c = QColor(color)
    c.setAlpha(opacity)
    return c


def mix(a, b, t):
    a, b = QColor(a), QColor(b)
    return QColor(
        *(round((1 - t) * x + t * y) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))
    ).name()


def icon(name, color=None):
    """24-unit strokes, rasterized at high resolution to stay sharp on HiDPI."""
    pix = QPixmap(96, 96)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(4, 4)
    p.setPen(QPen(QColor(color or ui.text), 1.75, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))

    def line(*pts):
        p.drawPolyline(QPolygonF([QPointF(*pt) for pt in pts]))

    def circle(x, y, r):
        p.drawEllipse(QPointF(x, y), r, r)

    def curve(start, *segments):
        path = QPainterPath(QPointF(*start))
        for s in segments:
            path.cubicTo(*s)
        p.drawPath(path)

    if name == "mark":
        p.translate(12, 12)
        p.rotate(-36)
        for c, dx in [(ui.branches[0], -3.2), (ui.accent, 3.2)]:
            p.setPen(QPen(QColor(c), 1.95))
            p.drawEllipse(QRectF(-10.6, dx - 5.2, 21.2, 10.4))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ui.ink))
        circle(0, 0, 2.45)
    elif name in ("import", "export"):
        line((4, 15), (4, 20), (20, 20), (20, 15))
        if name == "import":
            line((12, 3), (12, 15))
            line((7, 10), (12, 15), (17, 10))
        else:
            line((12, 15), (12, 3))
            line((7, 8), (12, 3), (17, 8))
    elif name == "plus" or name == "minus":
        line((5, 12), (19, 12))
        if name == "plus":
            line((12, 5), (12, 19))
    elif name in ("undo", "redo"):
        if name == "redo":
            p.translate(24, 0)
            p.scale(-1, 1)
        line((9, 5), (4, 10), (9, 15))
        line((4, 10), (14, 10))
        curve((14, 10), (18, 10, 20, 12, 20, 17))
    elif name == "connect":
        circle(5, 18, 2.5)
        circle(19, 6, 2.5)
        curve((5, 15.5), (5, 7, 19, 17, 19, 8.5))
    elif name == "branch":
        circle(6, 5, 2.5)
        circle(6, 19, 2.5)
        line((6, 8), (6, 16))
        curve((6, 14), (7, 11, 15, 15, 15, 9))
        line((12, 5), (20, 5))
        line((16, 1), (16, 9))
    elif name == "edit":
        line((4, 20), (5, 15), (17, 3), (21, 7), (9, 19), (4, 20))
        line((14, 6), (18, 10))
    elif name == "sun":
        circle(12, 12, 4)
        p.translate(12, 12)
        for _ in range(8):
            line((0, -8), (0, -10))
            p.rotate(45)
    elif name == "moon":
        curve((20, 14), (20, 15, 18, 21, 11, 21), (0, 21, 0, 4, 12, 3), (9, 7, 11, 16, 20, 14))
    elif name == "down":
        line((6, 9), (12, 15), (18, 9))
    elif name == "source":
        line((14, 4), (20, 4), (20, 10))
        line((20, 4), (10, 14))
        line((10, 5), (4, 5), (4, 20), (19, 20), (19, 14))
    elif name == "next":
        circle(12, 12, 9)
        line((8, 12), (16, 12))
        line((13, 9), (16, 12), (13, 15))
    elif name == "summary":
        line((4, 6), (20, 6))
        line((4, 12), (20, 12))
        line((4, 18), (14, 18))
    elif name == "quote":
        line((4, 5), (20, 5), (20, 16), (10, 16), (5, 20), (5, 16), (4, 16), (4, 5))
        line((8, 10), (16, 10))
    elif name == "fit":
        p.translate(12, 12)
        for _ in range(4):
            line((-4, -9), (-9, -9), (-9, -4))
            p.rotate(90)
    elif name == "map":
        circle(12, 5, 2.75)
        circle(5, 18, 2.75)
        circle(19, 18, 2.75)
        line((12, 8), (12, 11))
        line((5, 15), (5, 11), (19, 11), (19, 15))
    p.end()
    result = QIcon(pix)
    faded = QPixmap(pix.size())
    faded.fill(Qt.transparent)
    painter = QPainter(faded)
    painter.setOpacity(0.34)
    painter.drawPixmap(0, 0, pix)
    painter.end()
    result.addPixmap(faded, QIcon.Disabled)
    return result
