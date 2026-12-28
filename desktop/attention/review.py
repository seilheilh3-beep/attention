"""Read a handful of turning points next to the original turn, without relinking it."""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QWidget,
    QComboBox,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QHBoxLayout,
    QSizePolicy,
    QButtonGroup,
)
from .theme import ui, mix, font


def caption(text, kind):
    w = QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setText(text)
    w.setWordWrap(True)
    w.setObjectName(kind)
    w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    w.setAttribute(Qt.WA_TransparentForMouseEvents)
    return w


class Point(QPushButton):
    opened = pyqtSignal()

    def __init__(self, index, total, node):
        super().__init__()
        self.index, self.total = index, total
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.setAccessibleName(f"{index}. {node['title']}")
        self.setToolTip("单击看这一轮问答，双击回到原对话")
        self.setObjectName("point")
        col = QVBoxLayout(self)
        col.setContentsMargins(64, 12, 18, 12)
        col.setSpacing(5)
        col.addWidget(caption(node["title"], "heading"))
        if node.get("summary"):
            col.addWidget(caption(node["summary"], "body"))

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.click()
            self.opened.emit()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        x, y = 31, 24
        tone = ui.accent if self.isChecked() else ui.branches[0]
        p.setPen(QPen(QColor(mix(ui.sky, tone, 0.42)), 1.4))
        if self.index > 1:
            p.drawLine(x, 0, x, y - 14)
        if self.index < self.total:
            p.drawLine(x, y + 14, x, self.height())
        p.setPen(QPen(QColor(tone), 1))
        p.setBrush(QColor(tone if self.isChecked() else ui.sky))
        p.drawEllipse(x - 14, y - 14, 28, 28)
        p.setPen(QColor(ui.sky if self.isChecked() else tone))
        p.setFont(font(13, True))
        p.drawText(x - 14, y - 14, 28, 28, Qt.AlignCenter, str(self.index))


class Review(QWidget):
    chosen = pyqtSignal(str)
    read_point = pyqtSignal(str)
    opened = pyqtSignal(str)
    back = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("canvasBar")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 15, 16, 14)
        header = QHBoxLayout()
        header.addWidget(caption("脉络回顾", "sub"))
        self.picker = QComboBox()
        self.picker.setAccessibleName("切换回顾主题")
        self.picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.picker.activated[str].connect(self.populate)
        header.addWidget(self.picker, 2)
        back = QPushButton("在图中定位")
        back.setCursor(Qt.PointingHandCursor)
        back.clicked.connect(self.back)
        header.addWidget(back)
        layout.addLayout(header)
        self.heading = caption("", "title")
        layout.addWidget(self.heading)
        layout.addSpacing(8)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll, 1)
        footer = QHBoxLayout()
        self.activity = caption("", "sub")
        self.activity.setWordWrap(False)
        self.activity.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.activity.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        footer.addWidget(self.activity, 1)
        self.latest = QPushButton("最新一轮")
        self.latest.setCursor(Qt.PointingHandCursor)
        footer.addWidget(self.latest)
        layout.addLayout(footer)
        self.snapshot = None

    def load(self, board, selected, *, redraw=False):
        self.topics = board.reviews()
        self.board = board
        names = list(self.topics)
        topic = board.nodes.get(selected, {}).get("review")
        if not topic:
            topic = self.picker.currentText()
        if topic not in self.topics:
            topic = names[0]
        self.picker.clear()
        self.picker.addItems(names)
        self.picker.setVisible(len(names) > 1)
        self.picker.setCurrentText(topic)
        if redraw:
            self.snapshot = None
        self.populate(topic, selected)

    def populate(self, topic, selected=None):
        keys = self.topics[topic]
        items = [(k, self.board.nodes[k].copy()) for k in keys]
        current = selected if selected in keys else keys[0]
        # Keep reading position while the monitor appends unrelated turns.
        if self.snapshot != items:
            self.snapshot = items
            self.heading.setText(topic)
            content = QWidget()
            content.setObjectName("canvasBar")
            group = QButtonGroup(content)
            rows = QVBoxLayout(content)
            rows.setSpacing(0)
            rows.setContentsMargins(0, 0, 8, 0)
            self.points = {}
            for index, (key, node) in enumerate(items, 1):
                point = Point(index, len(keys), node)
                point.clicked.connect(lambda _, k=key: self.chosen.emit(k))
                point.clicked.connect(lambda _, k=key: self.read_point.emit(k))
                point.opened.connect(lambda k=key: self.opened.emit(k))
                self.points[key] = point
                group.addButton(point)
                rows.addWidget(point)
            rows.addStretch()
            self.scroll.setWidget(content)
        elif self.points[current].isChecked() and selected == current:
            return
        self.points[current].setChecked(True)
        self.scroll.ensureWidgetVisible(self.points[current])
        self.chosen.emit(current)
