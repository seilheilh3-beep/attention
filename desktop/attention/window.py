"""Attention's Qt shell. Data import and graph operations have no Qt dependencies."""
import json
import re
from datetime import datetime
from html import escape
import sqlite3
import sys
import time
from pathlib import Path
from PyQt5.QtCore import Qt, QTimer, QUrl, QSize, QSettings, QRectF, QSaveFile, QIODevice, QPoint
from PyQt5.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QFontDatabase,
    QKeySequence,
    QDesktopServices,
)
from PyQt5.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QDialog,
    QHBoxLayout,
    QVBoxLayout,
    QFormLayout,
    QLineEdit,
    QPlainTextEdit,
    QComboBox,
    QLabel,
    QPushButton,
    QFileDialog,
    QMessageBox,
    QInputDialog,
    QScrollArea,
    QShortcut,
    QDialogButtonBox,
    QSizePolicy,
    QFrame,
    QMenu,
    QButtonGroup,
    QCheckBox,
)
from .model import STATUS
from .canvas import Canvas, Legend
from .focus import Visits, thread_topic
from .phases import phases, read_titles
from .review import Review
from .theme import icon, ui, font, mix
from .landscape import landscape
from .adapters import read_records, normalize
from .store import ROOT
from .native import CODEX, DSH, UUID, Turn
from .dsh import Navigation
from .service import WorkService
from .context_ui import ContextDialog
from .notes import (
    KINDS,
    create_note,
    note_text,
    excerpt_source,
    question_text,
    transcript,
    write_new,
)
from .handoff import directory, new_chat_url, deepseek_title, codex_titles
from .session_ui import (
    Picker,
    ForkDSH,
    Poll,
    show_original,
    ReadTurns,
    ReadDialog,
    TurnText,
    TurnLocation,
)


class Combo(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        icon("down", ui.quiet).paint(painter, self.width() - 23, (self.height() - 16) // 2, 16, 16)


class Scenery(QWidget):
    def __init__(self, accent):
        super().__init__()
        self.accent = accent
        self.setFixedHeight(146)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        art = landscape(self.accent, ui.light, ui.surface)
        # Crop the sky vertically in compact windows so the sun stays round.
        scale = max(self.width() / art.width(), self.height() / art.height())
        width, height = self.width() / scale, self.height() / scale
        source = QRectF((art.width() - width) / 2, (art.height() - height) * 0.52, width, height)
        painter.drawPixmap(QRectF(self.rect()), art, source)


def symbol(name, color=None, size=16):
    w = QLabel()
    w.setFixedSize(size, size)
    w.setScaledContents(True)
    w.setPixmap(icon(name, color).pixmap(QSize(size * 3, size * 3)))
    return w


def divider():
    line = QFrame()
    line.setObjectName("rule")
    line.setFixedSize(1, 21)
    return line


def label(text, kind="", wrap=False):
    w = QLabel()
    w.setTextFormat(Qt.PlainText)
    w.setText(text)
    w.setObjectName(kind)
    w.setWordWrap(wrap)
    if wrap:
        w.setTextInteractionFlags(Qt.TextSelectableByMouse)
        w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return w


def button(text, fn, kind="", tip="", glyph=""):
    b = QPushButton((" " + text) if glyph and text else text)
    b.setObjectName(kind)
    if glyph:
        b.setProperty("glyph", glyph)
        b.setIconSize(QSize(17, 17))
        b.setIcon(icon(glyph, ui.on_action if kind == "main" else ui.text))
    if kind == "icon":
        b.setFixedSize(32, 32)
    b.setAccessibleName(text or tip)
    b.setCursor(Qt.PointingHandCursor)
    if fn is not None:
        b.clicked.connect(lambda _: fn())
    if tip:
        b.setToolTip(tip)
    return b


def strip(height, margin=16):
    w = QWidget()
    w.setFixedHeight(height)
    row = QHBoxLayout(w)
    row.setContentsMargins(margin, 0, margin, 0)
    row.setSpacing(7)
    return w, row


def section(parent, margins=0):
    col = QVBoxLayout(parent)
    col.setContentsMargins(margins, margins, margins, margins)
    col.setSpacing(0)
    return col


def rule(layout):
    line = QFrame()
    line.setFixedHeight(1)
    line.setObjectName("rule")
    layout.addWidget(line)


class NoteWindow(QWidget):
    """A new note keeps its original selection even if a different turn arrives."""

    def __init__(self, parent, root, node, selection, path, imported):
        super().__init__(parent, Qt.Window)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("新增笔记 · Attention")
        self.resize(672, 528)
        self.root, self.project, self.node = root, parent.name, node
        self.log, self.imported = path, imported
        self.highlights = {
            n["turn"]: (n["review"], n["title"], n.get("summary", ""))
            for n in parent.board.nodes.values()
            if n.get("review")
            and n.get("turn")
            and n.get("thread")
            and n["agent"] == node.get("agent")
            and n["thread"] == node.get("thread")
        }
        self.excerpt = excerpt_source(node, selection)
        self.dialog = self.dialog_error = ""
        self.reader = self.saved = self.path = None
        self.now = datetime.now()
        self.labels = {
            "memory": "随手记",
            "sample": (" ".join(selection.split())[:32] or node.get("title") or "知识片段"),
            "dialog": self.project + " · 对话记录",
        }
        layout = section(self, 20)
        layout.setSpacing(12)
        group = QButtonGroup(self)
        self.tabs = {}
        row = QHBoxLayout()
        for kind, name in KINDS.items():
            tab = button(f"{name}  ·  {kind}", lambda k=kind: self.choose(k))
            tab.setCheckable(True)
            group.addButton(tab)
            self.tabs[kind] = tab
            row.addWidget(tab, 1)
        if not path and not imported:
            self.tabs["dialog"].setEnabled(False)
            self.tabs["dialog"].setToolTip("需要接入原会话，或导入带完整问答的对话。")
        layout.addLayout(row)
        self.title = QLineEdit()
        self.title.setClearButtonEnabled(True)
        layout.addWidget(self.title)
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("写下你的想法…")
        layout.addWidget(self.editor, 2)
        self.hint = label("", "sub", True)
        layout.addWidget(self.hint)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName("将附在笔记中的原文")
        layout.addWidget(self.preview, 3)
        self.status = label("", "small", True)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        row.addWidget(button("打开目录", self.open_folder, "flat"))
        row.addStretch()
        self.save_button = button("保存", self.save, "main", "保存笔记  Ctrl+S")
        row.addWidget(self.save_button)
        layout.addLayout(row)
        self.title.textChanged.connect(self.update_status)
        self.editor.textChanged.connect(self.update_status)
        QShortcut(QKeySequence.Save, self, activated=self.save)
        self.choose("sample" if selection.strip() else "memory")
        self.editor.setFocus()

    def choose(self, kind):
        if self.path or not self.tabs[kind].isEnabled():
            return
        self.kind = kind
        self.tabs[kind].setChecked(True)
        self.title.setPlaceholderText("标题（可选）  ·  " + self.labels[kind])
        if kind == "dialog" and not self.dialog and not self.reader:
            if self.log:
                self.reader = ReadDialog(self.node, self.log, self.highlights)
                self.reader.finished.connect(self.loaded)
                self.reader.start()
            else:
                self.dialog = transcript(self.node, self.imported, self.highlights)
        self.update_preview()

    def loaded(self):
        self.dialog, self.dialog_error = self.reader.body, self.reader.error
        self.reader.deleteLater()
        self.reader = None
        if self.kind == "dialog" and not self.path:
            self.update_preview()

    def update_preview(self):
        self.source = {"memory": "", "sample": self.excerpt, "dialog": self.dialog}[self.kind]
        self.preview.setVisible(bool(self.source))
        self.preview.setPlainText(self.source)
        self.preview.verticalScrollBar().setValue(0)
        self.hint.setText(
            {
                "memory": "只记想法和时间，不附带当前问答。",
                "sample": "只附上下面的片段和出处。可在原问答中划选要摘录的文字。" if self.source else "记录一个知识主题。",
                "dialog": (
                    "将保存这条会话的全部已完成问答，包括已折叠的部分。请先检查隐私。"
                    if self.dialog
                    else self.dialog_error or "正在读取本地会话…"
                ),
            }[self.kind]
        )
        self.save_button.setText("保存到 " + self.kind)
        self.update_status()

    def update_status(self):
        ready = bool(self.source or self.editor.toPlainText().strip() or self.title.text().strip())
        self.save_button.setEnabled(ready and (self.kind != "dialog" or bool(self.dialog)))
        if self.path:
            self.status.setText("关闭时自动保存 · " + str(self.path))
        else:
            self.status.setText("保存位置  " + str(self.root / self.kind))

    def open_folder(self):
        folder = self.root / self.kind
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder if folder.is_dir() else self.root)))

    def save(self):
        if not self.save_button.isEnabled():
            return False
        title = self.title.text().strip() or self.labels[self.kind]
        try:
            body = note_text(
                self.kind,
                title,
                self.editor.toPlainText(),
                self.source,
                project=self.project,
                now=self.now,
            )
            if not self.path:
                self.path = create_note(self.root, self.kind, title, body, now=self.now)
                self.setWindowTitle(self.path.name)
                for k, tab in self.tabs.items():
                    tab.setEnabled(k == self.kind)
            elif body != self.saved:
                if (
                    self.path.is_symlink()
                    or not self.path.is_file()
                    or self.path.read_bytes() != self.saved.encode("utf8")
                ):
                    self.path = write_new(self.path.parent, self.path.stem + " - 副本", body)
                    self.setWindowTitle(self.path.name)
                    QMessageBox.information(
                        self, "已另存副本", "原笔记已在别处更改或移走。新内容已保存到\n" + str(self.path)
                    )
                else:
                    out = QSaveFile(str(self.path))
                    raw = body.encode("utf8")
                    if (
                        not out.open(QIODevice.WriteOnly)
                        or out.write(raw) != len(raw)
                        or not out.commit()
                    ):
                        raise OSError(out.errorString())
            self.saved = body
            self.status.setText("已保存 · " + str(self.path))
            return True
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "保存失败，内容仍在编辑器中", str(exc))
            return False

    def closeEvent(self, event):
        typed = bool(self.editor.toPlainText().strip() or self.title.text().strip())
        should_save = bool(self.path or typed)
        if self.kind == "dialog" and not self.path and typed:
            answer = QMessageBox.question(
                self,
                "保存完整对话？",
                "是否将这条会话的全部已完成问答和你的想法存入 dialog？",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if answer == QMessageBox.Cancel:
                event.ignore()
                return
            should_save = answer == QMessageBox.Save
        if should_save and self.save_button.isEnabled() and not self.save():
            event.ignore()
            return
        if should_save and not self.save_button.isEnabled() and typed:
            QMessageBox.information(self, "暂时无法保存", "请等对话加载完成，或切换笔记类型保留你的想法。")
            event.ignore()
            return
        if self.reader:
            self.reader.requestInterruption()
            self.reader.wait()
        event.accept()


class EditNode(QDialog):
    def __init__(self, parent, record, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(500, 506)
        form = QFormLayout(self)
        form.setContentsMargins(24, 24, 24, 24)
        form.setSpacing(13)
        self.fields = {}
        for name, caption in [
            ("title", "标题"),
            ("status", "状态"),
            ("quote", "原话"),
            ("summary", "进展"),
            ("review", "回顾主题"),
            ("next", "下一步"),
            ("url", "来源网址"),
        ]:
            text = record.get(name, "")
            if name == "status":
                w = Combo()
                w.addItems(STATUS.values())
                w.setCurrentText(STATUS.get(text, "进行中"))
            elif name in ("quote", "summary", "next"):
                w = QPlainTextEdit()
                w.setPlainText(text)
                w.setFixedHeight(76)
            else:
                w = QLineEdit(text)
                if name == "review":
                    w.setPlaceholderText("同名主题的关键轮次按记录顺序排列，可留空")
            form.addRow(caption, w)
            self.fields[name] = w
        self.decision = QCheckBox("关键决策，自动分段时单独显示")
        self.decision.setChecked(record.get("decision", False))
        form.addRow("", self.decision)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def values(self):
        result = {"decision": self.decision.isChecked()}
        for name, w in self.fields.items():
            if name == "status":
                result[name] = list(STATUS)[w.currentIndex()]
            elif isinstance(w, QPlainTextEdit):
                result[name] = w.toPlainText()
            else:
                result[name] = w.text()
        return result


def seed(store):
    if store.projects():
        return
    records = read_records((ROOT / "examples" / "harness.jsonl").read_text(encoding="utf-8"))
    second = "合并视图 · 示例"
    store.ingest(records + [dict(n, project=second) for n in records])
    board, rev = store.load(second)
    source = records[0]["agent"] + ":"
    board.merge(source + "need", source + "overload")
    board.merge(source + "idea", source + "how")
    board.cut((source + "idea", source + "need"))
    board.merge(source + "idea", source + "need")
    store.save(second, board, rev)


class VisitButton(QPushButton):
    """A compact shortcut with a label that fits the remaining window width."""

    def __init__(self, parent, index):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMaximumWidth(224)
        self.setFixedHeight(30)
        self.setObjectName("visit")
        self.clicked.connect(lambda: parent.resume_visit(self.entry))
        self.index = index

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        view = self.window().view
        uid = self.entry.uid
        key = view.orb_for.get(uid, view.anchors.get(uid, uid))
        color = view.tones.get(key) if self.entry.project == self.window().name else None
        p.setBrush(QColor(color or ui.branches[self.index]))
        p.drawEllipse(QRectF(11, 12, 6, 6))
        p.setPen(QColor(ui.ink))
        p.setFont(font(14, True))
        rect = self.rect().adjusted(25, 0, -10, 0)
        text = p.fontMetrics().elidedText(self.accessibleName(), Qt.ElideRight, rect.width())
        p.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)


class MainWindow(QMainWindow):
    def __init__(self, store):
        super().__init__()
        self.standalone = not isinstance(store, WorkService)
        self.service = WorkService(store) if self.standalone else store
        self.store = store = self.service.boards
        self._rendered = self.service.report
        self.poll = self.reader = None
        self.read_requests = {}
        self.panes = {}
        self.links = self.service.links()
        self.fork_job = None
        self.watches = self.service.watches()
        self.work = self.service.snapshot(links=self.links)
        self.live = {}
        self.wait_for_turn = {}
        self.folders = {}
        self.note_dir = ""
        self.setWindowTitle("Attention · 工作脉络")
        self.pref = None
        if str(store.path) != ":memory:":
            self.pref = QSettings(str(store.path.with_name("appearance.ini")), QSettings.IniFormat)
            self.note_dir = self.pref.value("notes/folder", "")
        light = self.pref is not None and self.pref.value("theme", "night") == "day"
        ui.apply(light)
        QApplication.instance().setStyleSheet(ui.css())
        self.setWindowIcon(QApplication.windowIcon())
        self.setMinimumSize(910, 590)
        self.resize(1250, 816)
        self.name = self.selected = None
        self.revision = 0
        self.view = Canvas()
        self.visits = Visits(self.pref)
        self.visit_titles = {}
        self.session_names = {}
        self.named_sources = None
        self.expanded = set()
        self.phase_titles = read_titles(store.path.with_name("phases.json")) if self.pref else {}
        self.compact = self.pref is None or self.pref.value("view/phases", "on") != "off"
        self.view.expandPhase.connect(self.expand_phase)
        self.view.expandLine.connect(self.expand_line)
        self.view.selected.connect(self.select_from_graph)
        self.view.activated.connect(self.jump_to_node)
        self.jump_menu = QMenu(self)
        self.location = None
        self.unread = []
        self.inbox = {}
        self.view.operation.connect(self.operate)
        self.view.hint.connect(self.notice)
        root = QWidget()
        self.setCentralWidget(root)
        main = section(root)
        header, h = strip(70, 22)
        header.setObjectName("header")
        self.mark = symbol("mark", size=37)
        h.addWidget(self.mark)
        self.brand = label("Attention", "brand")
        h.addWidget(self.brand)
        h.addSpacing(13)
        h.addWidget(divider())
        h.addSpacing(6)
        self.projects = Combo()
        self.projects.setObjectName("projects")
        self.projects.setMinimumWidth(144)
        self.projects.setMaximumWidth(248)
        self.projects.setAccessibleName("切换项目")
        self.projects.activated[str].connect(self.open_project)
        h.addWidget(self.projects)
        h.addWidget(button("", self.new_project, "icon", "新建项目", "plus"))
        h.addStretch()
        self.unread_button = button("", self.open_unread, "main", "查看未读回复")
        self.unread_button.hide()
        h.addWidget(self.unread_button)
        self.theme_button = button("", self.toggle_theme, "icon", "切换配色", "sun")
        self.theme_button.setObjectName("icon")
        h.addWidget(self.theme_button)
        h.addSpacing(4)
        h.addWidget(divider())
        h.addSpacing(4)
        h.addWidget(button("文件", self.import_menu, "flat", "导入、导出或管理跟踪"))
        h.addWidget(button("接入对话", self.pick_session, "flat", "跟踪已支持的本机会话"))
        self.dsh_chat_button = button(
            "在 DSH 新建", self.new_dsh_chat, "main",
            "在 DeepSeek Harness 当前工作区打开空白会话。需要启用 Attention 插件 0.3.0 或以上版本。"
        )
        h.addWidget(self.dsh_chat_button)
        self.new_chat_button = button(
            "在 Codex 新建", self.new_chat, "main", "使用默认工作区。点右侧箭头可临时换工作区。", "source"
        )
        self.workspace_button = button("", self.show_workspaces, "main", "选择本次新对话的工作区", "down")
        self.workspace_button.setFixedWidth(32)
        self.new_chat_button.setProperty("segment", "new")
        self.workspace_button.setProperty("segment", "workspace")
        self.workspace_menu = QMenu(self)
        split = QHBoxLayout()
        split.setSpacing(0)
        split.addWidget(self.new_chat_button)
        split.addWidget(self.workspace_button)
        h.addLayout(split)
        main.addWidget(header)
        self.live_button = button("", self.show_live, "flat", "查看正在处理的会话", "down")
        self.live_button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.live_button.hide()
        self.live_menu = QMenu(self)
        main.addWidget(self.live_button)
        mid = QHBoxLayout()
        mid.setSpacing(0)
        main.addLayout(mid, 1)
        self.map_panel = QWidget()
        left = section(self.map_panel)
        mid.addWidget(self.map_panel, 1)
        self.review = Review()
        self.review.hide()
        self.review.chosen.connect(self.select)
        self.review.read_point.connect(self.mark_read)
        self.review.read_point.connect(self.remember)
        self.review.opened.connect(self.jump_to_turn)
        self.review.back.connect(self.leave_review)
        self.review.latest.clicked.connect(self.jump_latest)
        mid.addWidget(self.review, 1)
        tools, t = strip(58, 23)
        tools.setObjectName("canvasBar")
        t.addWidget(label("脉络图", "heading"))
        self.review_button = button("看回顾", self.show_review, "flat", "按对话顺序看关键转折")
        t.addWidget(self.review_button)
        self.phase_button = button("阶段", self.phase_menu, "flat", "定位阶段，或切换自动分段", "down")
        t.addWidget(self.phase_button)
        t.addSpacing(6)
        self.count = label("", "sub")
        self.count.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        t.addWidget(self.count, 1)
        self.undo = button("", lambda: self.step(-1), "icon", "撤销  Ctrl+Z", "undo")
        self.redo = button("", lambda: self.step(1), "icon", "重做  Ctrl+Y", "redo")
        self.recover = button("接回原线", lambda: self.operate("restore", ()))
        self.link = button(
            "连线",
            self.toggle_link,
            tip="添加思路关联，保留原会话顺序",
            glyph="connect",
        )
        self.link.setCheckable(True)
        self.view.linked.connect(self.link.setChecked)
        for b in (self.undo, self.redo, self.recover, self.link):
            t.addWidget(b)
        left.addWidget(tools)
        shelf, row = strip(42, 18)
        shelf.setObjectName("canvasBar")
        self.recents = button("最近常看", self.show_visits, "flat", "近 14 天主动打开的会话", "down")
        row.addWidget(self.recents)
        self.visit_menu = QMenu(self)
        self.shortcuts = [VisitButton(self, i) for i in range(3)]
        for b in self.shortcuts:
            row.addWidget(b, 1)
        self.visit_hint = label("点击星球展开脉络，常看的会话会留在这里", "sub")
        self.visit_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.visit_hint, 1)
        row.addStretch(0)
        self.focus_button = button("全部展开", self.toggle_lines, "flat", "自动展开思考中的脉络，或查看全部主线")
        row.addWidget(self.focus_button)
        left.addWidget(shelf)
        self.connect_bar, row = strip(50, 20)
        self.connect_bar.setObjectName("canvasBar")
        self.connect_hint = label("", "sub")
        self.connect_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(self.connect_hint, 1)
        self.choices = Combo()
        self.choices.setMinimumContentsLength(12)
        self.choices.setPlaceholderText("选择一段会话")
        self.choices.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.choices.setAccessibleName("本次新开的 Codex 会话")
        row.addWidget(self.choices, 2)
        self.confirm = button("接入", self.confirm_launch, "main", "只跟踪选中的会话")
        self.choices.currentIndexChanged.connect(lambda i: self.confirm.setEnabled(i >= 0))
        row.addWidget(self.confirm)
        row.addWidget(button("取消", self.cancel_launch, "flat", "停止查找，保留原应用里的会话"))
        left.addWidget(self.connect_bar)
        self.connect_bar.hide()
        left.addWidget(self.view, 1)
        footer, f = strip(53, 21)
        footer.setObjectName("canvasBar")
        f.setSpacing(3)
        self.tip = Legend()
        self.tip.setObjectName("small")
        self.tip.setTextFormat(Qt.PlainText)
        self.tip_timeout = QTimer(self)
        self.tip_timeout.setSingleShot(True)
        self.tip_timeout.timeout.connect(self.notice)
        self.tip.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        f.addWidget(self.tip, 1)
        self.latest = button("最新一轮", self.jump_latest, "flat", "定位最近同步的完整问答")
        f.addWidget(self.latest)
        self.percent = button("100%", lambda: self.view.zoom_by(0), "flat", "适应窗口  Ctrl+0")
        self.percent.setFixedWidth(62)
        self.view.zoomChanged.connect(lambda v: self.percent.setText(str(v) + "%"))
        f.addWidget(button("", lambda: self.view.zoom_by(0.86), "icon", "缩小", "minus"))
        f.addWidget(self.percent)
        f.addWidget(button("", lambda: self.view.zoom_by(1.16), "icon", "放大", "plus"))
        f.addSpacing(3)
        f.addWidget(divider())
        f.addSpacing(3)
        f.addWidget(button("", lambda: self.view.zoom_by(0), "icon", "适应窗口  Ctrl+0", "fit"))
        left.addWidget(footer)
        self.sidebar = QWidget()
        self.sidebar.setObjectName("inspector")
        self.sidebar.setFixedWidth(320)
        mid.addWidget(self.sidebar)
        right = section(self.sidebar)
        right.setContentsMargins(1, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        right.addWidget(self.scroll, 1)
        self.action_bar = QWidget()
        self.action_layout = QHBoxLayout(self.action_bar)
        self.action_layout.setSpacing(8)
        self.action_layout.setContentsMargins(16, 12, 16, 22)
        right.addWidget(self.action_bar)
        self.update_icons()
        for shortcut, action in [
            ("Ctrl+Z", lambda: self.step(-1)),
            ("Ctrl+Y", lambda: self.step(1)),
            ("Ctrl+0", lambda: self.view.zoom_by(0)),
            ("Esc", self.view.cancel),
        ]:
            QShortcut(QKeySequence(shortcut), self, activated=action)
        self.open_project(
            next(reversed(self.links))[0] if self.links else next(iter(store.projects()))
        )
        self.view.setFocus()
        self.timer = QTimer(self)
        # A hosted window only renders snapshots. The monitor runs without
        # Qt, including while the window is closed or a modal dialog is open.
        self.timer.timeout.connect(lambda: self.refresh(self.standalone))
        self.timer.start(750 if self.service.running else 1500)

    @property
    def launch(self):
        return self.service.search

    @property
    def live_until(self):
        return self.work.next_change

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "brand"):
            self.brand.setVisible(self.width() >= 1050)
        if hasattr(self, "scroll") and self.scroll.widget() is not None:
            self.sidebar.setFixedWidth(min(460, max(312, round(self.width() * 0.31))))
            self.scroll.widget().findChild(Scenery).setFixedHeight(self.art_height())

    def art_height(self):
        return max(86, min(self.sidebar.width() // 2, (self.height() - 340) // 3))

    def update_icons(self):
        self.mark.setPixmap(icon("mark").pixmap(QSize(111, 111)))
        self.theme_button.setProperty("glyph", "moon" if ui.light else "sun")
        self.theme_button.setToolTip("切换到夜间" if ui.light else "切换到日间")
        for b in self.findChildren(QPushButton):
            glyph = b.property("glyph")
            if glyph:
                b.setIcon(icon(glyph, ui.on_action if b.objectName() == "main" else ui.text))

    def toggle_theme(self):
        ui.apply(not ui.light)
        if self.pref is not None:
            self.pref.setValue("theme", "day" if ui.light else "night")
            self.pref.sync()
        QApplication.instance().setStyleSheet(ui.css())
        self.update_icons()
        self.update_count()
        pending = self.view.pending
        if self.review.isHidden():
            self.view.set_board(self.board, self.selected)
            self.view.pending = pending
            self.inspect(self.selected)
        else:
            self.review.load(self.board, self.selected, redraw=True)

    def notice(self, message=""):
        normal = "实线是原会话顺序，虚线是思路关联，带菱形的实线是原生分叉。双击节点回到原对话。"
        self.tip.setText(message)
        self.tip.setToolTip(message or normal)
        self.tip.setAccessibleName(message or normal)
        self.tip_timeout.stop()
        if message and not self.view.linking:
            self.tip_timeout.start(5500)

    def refresh(self, check_files=True):
        if self.live_until is not None and time.time() >= self.live_until:
            self.update_live()
        if self.launch and self.launch.expired():
            no_ack = self.launch.agent == DSH and not self.launch.thread
            self.cancel_launch()
            self.notice("未收到 DSH 确认。请启用 Attention 插件 0.3.0 或以上版本并重启 DSH。"
                        if no_ack else "已停止查找。可用「接入对话」选择已发送的会话。")
        if self.view.drag or QApplication.activeModalWidget() or QApplication.activePopupWidget():
            return
        try:
            current_watches = self.service.watches()
            settings_changed = current_watches != self.watches
            self.watches = current_watches
            if (
                settings_changed
                and self.launch
                and self.launch.agent == CODEX
                and self.name in self.watches
                and self.watches[self.name][0] == self.launch.folder
            ):
                self.cancel_launch()
            if (check_files and self.standalone and not self.service.running
                    and self.poll is None and str(self.service.path) != ":memory:"):
                self.poll = Poll(self.service)
                self.poll.finished.connect(self.polled)
                self.poll.start()
            report = self.service.report
            progress = report.activity != self._rendered.activity
            if report is not self._rendered:
                if report.search and report.search is self.launch and report.candidates is not None:
                    self.offer_launch(report.candidates)
                if report.errors and report.errors != self._rendered.errors:
                    self.notice(report.errors[0])
                self._rendered = report
            links = self.service.links()
            changed = self.links != links
            new_sources = [key for key in links if key[0] == self.name and key not in self.links]
            self.links = links
            current = self.store.projects()
            previous = self.inbox
            if list(current) != self.names:
                self.update_projects()
            if current.get(self.name) != self.revision:
                old = set(self.board.nodes)
                old_threads = {(n["agent"], n.get("thread")) for n in self.board.nodes.values()}
                at = self.selected
                self.open_project(self.name)
                fresh = [k for k in self.board.nodes if k not in old]
                waiting = self.wait_for_turn.get(self.name)
                first = next(
                    (
                        k
                        for k in reversed(fresh)
                        if (
                            self.name,
                            self.board.nodes[k]["agent"],
                            self.board.nodes[k].get("thread"),
                        )
                        == waiting
                    ),
                    None,
                )
                if first:
                    self.wait_for_turn.pop(self.name, None)
                else:
                    for k in reversed(fresh):
                        node = self.board.nodes[k]
                        thread = node.get("thread")
                        if (
                            node["agent"] == CODEX
                            and (CODEX, thread) not in old_threads
                            and (self.name, CODEX, thread) in links
                            and (self.name in self.watches or k in self.view.fork_heads)
                        ):
                            first = k
                            break
                if first:
                    self.show_board(first)
                    self.view.reveal(first)
                elif fresh and (
                    not old or any(a == at and b in fresh for a, b in self.board.edges)
                ):
                    trail = {at}
                    for a, b in self.board.edges:
                        if a in trail and b in fresh:
                            trail.add(b)
                    latest = next((k for k in reversed(fresh) if k in trail or not old), None)
                    if latest in self.view.g.visible:
                        self.show_board(latest)
                        self.view.reveal(latest)
                self.notice(f"收到 {len(fresh)} 条新记录" if fresh else "已载入外部更新")
            else:
                if changed or settings_changed or progress:
                    self.update_count()
                else:
                    self.update_unread()
                if changed:
                    self.inspect(self.selected)
                if new_sources:
                    self.notice("已发现新会话，完成首轮问答后上图。")
            new = [name for name, _ in self.inbox.keys() - previous.keys() if name != self.name]
            if new:
                count = len(set(new))
                where = f"「{new[0]}」" if count == 1 else f"其他 {count} 张图"
                self.notice(f"{where}有 {len(new)} 条新回复，点「未读」查看。")
                QApplication.alert(self.location or self, 5000)
        except sqlite3.Error as exc:
            self.notice(str(exc))

    def polled(self):
        poll, self.poll = self.poll, None
        poll.deleteLater()
        self.refresh(False)

    def fork_dsh(self, uid):
        if self.fork_job:
            self.notice("正在创建 DSH 分叉，请稍候。")
            return
        node = self.board.nodes[uid]
        key = (self.name, DSH, node["thread"])
        turn = node["turn"]
        path = self.links.get(key)
        if not path or node["agent"] != DSH:
            self.notice("请先接入原始 DSH 会话。")
            return
        if (
            QMessageBox.question(
                self,
                "从这一轮分叉 · 实验",
                f"在本机 DSH 新建独立会话，保留原会话到第 {turn} 轮回答为止的历史。\n"
                f"「{node['title'][:64]}」\n\n"
                "原会话保持不变，不发送消息。桌面端可能不会自动列出新分支。确认创建？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        self.fork_job = ForkDSH(key, path, turn)
        self.fork_job.finished.connect(self.fork_finished)
        self.notice("正在创建分叉并核对继承的历史…")
        self.fork_job.start()

    def fork_finished(self):
        job, self.fork_job = self.fork_job, None
        job.deleteLater()
        if not job.result:
            QMessageBox.warning(self, "分叉未确认", job.error)
            return
        child = job.result[0]
        try:
            self.service.attach_fork(job.origin, job.turn, job.result)
            self.links = self.service.links()
        except (ValueError, OSError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "分叉已创建", f"{child}\n未接入看板。{exc}")
            return
        self.notice("已跟踪新分支，等候第一条新回复。")
        box = QMessageBox(self)
        box.setWindowTitle("DSH 分叉已创建")
        box.setText(f"已核对至第 {job.turn} 轮。新问答完成后，分支会自动出现在图上。")
        box.setInformativeText(child)
        copy = box.addButton("复制会话 ID", QMessageBox.ActionRole)
        box.addButton("关闭", QMessageBox.RejectRole)
        box.exec_()
        if box.clickedButton() == copy:
            QApplication.clipboard().setText(child)

    def pick_session(self):
        dlg = Picker(self, Combo)
        if dlg.exec_() != QDialog.Accepted or not dlg.apply.isEnabled():
            return
        path = dlg.list.currentItem().data(Qt.UserRole)
        try:
            self.attach_session(dlg.project.currentText(), path)
        except (OSError, ValueError, sqlite3.Error, TypeError, AttributeError) as exc:
            QMessageBox.warning(self, "接入失败", str(exc))

    def attach_session(self, name, path, *, one_off=False):
        key, count = self.service.attach(name, path, one_off=one_off)
        self.links = self.service.links()
        if self.launch and key[:2] == (self.launch.project, self.launch.agent):
            self.cancel_launch()
        self.open_project(key[0])
        latest = next(
            (
                k
                for k, n in reversed(self.board.nodes.items())
                if (n["agent"], n.get("thread")) == key[1:]
            ),
            None,
        )
        if latest:
            self.wait_for_turn.pop(key[0], None)
            self.show_board(self.board.owner()[latest], True)
            self.notice(f"已接入 {key[1]} · 新增 {count} 轮 · 已开启自动跟踪")
        else:
            self.wait_for_turn[key[0]] = key
            self.notice("已接入，等第一轮回答完成后显示节点。")

    def reconnect_session(self, uid):
        try:
            if self.poll:
                self.poll.wait()
            _, count = self.service.reconnect(self.name, uid)
            self.refresh(False)
            self.notice(f"已恢复这段会话的同步，补回 {count} 轮。")
        except (OSError, ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "未能接续会话", str(exc))

    def disconnect_session(self, key):
        if self.poll:
            self.poll.wait()
        self.service.detach(key)
        if self.location and self.location.origin == key:
            self.return_from_location()
        if self.wait_for_turn.get(key[0]) == key:
            self.wait_for_turn.pop(key[0])
        self.links = self.service.links()
        self.show_board(self.selected)
        self.notice("已停止跟踪，现有脉络保留。")

    def open_native(self, key):
        _, agent, thread = key
        if agent == CODEX and re.fullmatch(UUID, thread or ""):
            url = "codex://threads/" + thread
        elif agent == DSH and re.fullmatch("session-" + UUID, thread or ""):
            url = "dsh://open"
        else:
            self.notice("会话标识不支持跳转。")
            return False
        if not QDesktopServices.openUrl(QUrl(url)):
            self.notice("未找到应用。仍可查看本轮原文。")
            return False
        return True

    def jump_to_node(self, key):
        members = self.view.g.groups.get(key, ())
        if not members:
            return
        if self.selected != key:
            self.select(key)
        if len(members) == 1:
            self.jump_to_turn(members[0])
            return
        self.jump_menu.clear()
        for i, member in enumerate(members, 1):
            n = self.board.nodes[member]
            caption = " ".join((n.get("quote") or n["title"]).split())[:40].replace("&", "&&")
            item = self.jump_menu.addAction(f"{i} · {self.source_label(member)} · {caption}")
            item.triggered.connect(lambda checked, k=member: self.jump_to_turn(k))
        center = self.view.trans.map(self.view.rects[key].center()).toPoint()
        self.jump_menu.popup(self.view.mapToGlobal(center))

    def jump_to_turn(self, key):
        node = self.board.nodes.get(key)
        if not node:
            return
        self.remember(key)
        origin = (self.name, node["agent"], node.get("thread"))
        path = self.links.get(origin)
        opened = False
        navigation = None
        if origin[1] == CODEX and re.fullmatch(UUID, origin[2] or ""):
            opened = self.open_native(origin)
        elif origin[1] == DSH and path:
            try:
                navigation = Navigation(path, origin[2])
            except (ValueError, OSError):
                pass  # External snapshots can still be read in the location card.
            opened = self.open_native(origin)
        elif node.get("url"):
            url = QUrl(node["url"])
            if url.scheme() in ("http", "https") and url.host():
                opened = QDesktopServices.openUrl(url)
        self.present_location(key, opened, navigation)

    def present_location(self, key, opened, navigation=None):
        node = self.board.nodes[key]
        origin = (self.name, node["agent"], node.get("thread"))
        path = self.links.get(origin)
        if self.location is None:
            self.location = TurnLocation(self)
            self.location.returnRequested.connect(self.return_from_location)
            self.location.dismissed.connect(self.dismiss_location)
            self.location.viewed.connect(self.location_viewed)
        self.location_key = key
        self.location.present(origin, path, node, opened, navigation)
        self.update_location()
        if opened:
            self.hide()
        else:
            self.notice("没有可用的外部跳转，已在 Attention 打开这一轮。")

    def update_location(self):
        card = self.location
        if not card or not card.isVisible():
            return
        turns = {
            n["turn"]: (k, n)
            for k, n in self.board.nodes.items()
            if n.get("turn") and (self.name, n["agent"], n.get("thread")) == card.origin
        }
        card.sync_state(turns, set(self.unread), self.work.activity.get(card.origin, (None, False))[1])
        others = self.other_unread()
        card.other_replies.setVisible(bool(others))
        if others:
            names = {name for name, _ in others}
            source = names.pop() if len(names) == 1 and self.name not in names else "其他会话"
            source = card.other_replies.fontMetrics().elidedText(source, Qt.ElideRight, 180)
            card.other_replies.setText(f"{source.replace('&', '&&')} · {len(others)} 条未读")
            card.other_replies.setToolTip("\n".join(list(others.values())[:5]))

    def other_unread(self):
        local = {(self.name, key) for key, _ in self.location.turns.values()}
        return {ref: text for ref, text in self.inbox.items() if ref not in local}

    def location_viewed(self, number):
        card = self.location
        if not card or not card.node:
            return
        entry = card.turns.get(number)
        if entry:
            self.mark_read(entry[0])
            self.update_location()

    def dismiss_location(self):
        self.location = None
        if self.isHidden():
            self.stop_workers()

    def return_from_location(self):
        card = self.location
        if not card or not card.isVisible():
            return
        origin, number = card.origin, card.target or card.current
        key = self.location_key
        self.location = None
        card.shutdown()
        self.show()
        self.raise_()
        self.activateWindow()
        self.refresh(False)
        if self.name != origin[0]:
            return
        if number:
            key = next(
                (
                    k
                    for k, n in self.board.nodes.items()
                    if (self.name, n["agent"], n.get("thread")) == origin
                    and n.get("turn") == number
                ),
                key,
            )
        if key not in self.board.nodes:
            return
        if not self.review.isHidden() and self.board.nodes[key].get("review"):
            self.review.load(self.board, key, redraw=True)
        else:
            self.show_member(key)
        self.mark_read(key)

    def show_member(self, key):
        self.remember(key)
        self.review.hide()
        self.map_panel.show()
        self.goto_node(self.board.owner()[key])
        self.view.setFocus()
        if len(self.board.groups().get(self.selected, [])) > 1 and key in self.note_fields:
            prompt = self.note_fields[key][0]
            self.scroll.ensureWidgetVisible(prompt, 0, 40)

    def select_from_graph(self, key):
        self.select(key)
        if isinstance(key, str) and len(self.view.g.groups.get(key, [])) == 1:
            self.remember(key)
            self.mark_read(key)

    def mark_read(self, key):
        if key in self.unread:
            try:
                self.service.mark_read(self.name, key)
                self.update_unread()
            except sqlite3.Error as exc:
                self.notice(str(exc))

    def update_unread(self):
        inbox = {}
        for ref, text in self.service.inbox().items():
            text = " ".join(text.split())
            inbox[ref] = ref[0] + " · " + (text if len(text) <= 35 else text[:34] + "…")
        self.inbox = inbox
        self.unread = [key for name, key in inbox if name == self.name]
        if self.view.unread != set(self.unread):
            self.view.unread = set(self.unread)
            self.view.update()
        self.unread_button.setVisible(bool(inbox))
        if inbox:
            self.unread_button.setText(f"{len(inbox)} 条未读")
            self.unread_button.setAccessibleName(self.unread_button.text())
            self.unread_button.setToolTip("\n".join(list(inbox.values())[:5]))
        self.update_location()

    def question_label(self, key, board=None):
        node = (board or self.board).nodes[key]
        text = " ".join((node.get("quote") or node["title"]).split())
        return text if len(text) <= 35 else text[:34] + "…"

    def open_unread(self, *, others=False):
        self.update_unread()
        inbox = self.other_unread() if others else self.inbox
        if not inbox:
            return
        ref = next(iter(inbox))
        if len(inbox) > 1:
            anchor = self.location.other_replies if others else self.unread_button
            menu = QMenu(anchor)
            choices = {
                menu.addAction(text.replace("&", "&&")): item for item, text in inbox.items()
            }
            ref = choices.get(menu.exec_(anchor.mapToGlobal(anchor.rect().bottomLeft())))
            menu.deleteLater()
            if not ref:
                return
        name, key = ref
        if self.location:
            self.location.shutdown()
            self.location = None
            self.show()
            self.raise_()
            self.activateWindow()
        if name != self.name or self.store.projects().get(name) != self.revision:
            self.open_project(name)
        if key in self.board.nodes:
            self.show_member(key)
            self.mark_read(key)

    def remember(self, uid):
        node = self.board.nodes.get(uid)
        if node and node.get("turn") and self.visits.record(self.name, uid, node):
            self.update_visits()

    def load_session_names(self):
        """Resolve only tracked sessions. Never read the host indexes during paint."""
        sources = frozenset(self.links)
        if sources == self.named_sources:
            return
        self.named_sources = sources
        names = codex_titles() if any(agent == CODEX for _, agent, _ in sources) else {}
        self.session_names = {
            (project, agent, thread): (names.get(thread, "") if agent == CODEX else deepseek_title(thread))
            for project, agent, thread in sources if agent in (CODEX, DSH)
        }
        self.visit_titles.clear()

    def visit_title(self, entry):
        name, uid = entry.project, entry.uid
        if name == self.name:
            node = self.board.nodes.get(uid)
            if node and (entry.agent, entry.thread) in self.topics:
                return self.topics[entry.agent, entry.thread]
        else:
            if name not in self.names:
                return ""
            if (name, uid) in self.visit_titles:
                return self.visit_titles[name, uid]
            board, _ = self.store.load(name)
            node = board.nodes.get(uid)
            if node:
                node = next((n for n in board.nodes.values() if n["agent"] == entry.agent
                             and n.get("thread") == entry.thread), node)
        title = thread_topic(node, self.session_names.get(entry.identity)) if node else ""
        if title:
            self.visit_titles[name, uid] = title
        return title

    def update_visits(self):
        if self.visits.prune(int(time.time())):
            self.visits.save()
        retained = {(v.project, v.uid) for v in self.visits.items}
        self.visit_titles = {k: v for k, v in self.visit_titles.items() if k in retained}
        featured = self.visits.featured()
        self.visit_hint.setVisible(not featured)
        self.recents.setEnabled(bool(featured))
        for i, b in enumerate(self.shortcuts):
            b.setVisible(i < len(featured))
            if i < len(featured):
                v = b.entry = featured[i]
                title = self.visit_title(v) or "已移除的记录"
                suffix = "" if v.project == self.name else "  /  " + v.project
                b.setAccessibleName(title + suffix)
                kind = "上次打开" if i == 0 else "最近常看"
                b.setToolTip(f"{kind}  ·  {v.project}  ·  {len(v.times)} 次\n{title}")
                b.update()

    def show_visits(self):
        menu = self.visit_menu
        menu.clear()
        menu.addAction("近 14 天  ·  按上次打开时间排列").setEnabled(False)
        for v in self.visits.items:
            title = self.visit_title(v) or "已移除的记录"
            date = datetime.fromtimestamp(v.times[-1]).strftime("%m/%d %H:%M")
            text = f"{date}   {v.project}  /  {title[:30]}   ·   {len(v.times)} 次"
            menu.addAction(text.replace("&", "&&")).triggered.connect(
                lambda checked, entry=v: self.resume_visit(entry)
            )
        menu.addSeparator()
        menu.addAction("清空访问记录").triggered.connect(self.clear_visits)
        menu.popup(self.recents.mapToGlobal(self.recents.rect().bottomLeft()))

    def clear_visits(self):
        self.visits.clear()
        self.visit_titles.clear()
        self.update_visits()

    def resume_visit(self, entry):
        if entry.project in self.store.projects():
            if self.name != entry.project:
                self.open_project(entry.project)
            if entry.uid in self.board.nodes:
                self.show_member(entry.uid)
                self.mark_read(entry.uid)
                return
        if entry in self.visits.items:
            self.visits.items.remove(entry)
            self.visits.save()
            self.update_visits()
        self.notice("这轮对话已不在看板上，已移除快捷入口。")

    def toggle_link(self):
        enabled = self.link.isChecked()
        if enabled and self.view.orbs:
            self.view.show_all = True
            self.show_board(self.selected, True)
        self.view.set_link(enabled)

    def toggle_lines(self):
        self.view.set_link(False)
        self.view.show_all = not (self.view.show_all or self.view.opened)
        self.view.opened.clear()
        self.show_board(self.selected, True)

    def expand_line(self, root):
        line = self.view.orbs[root]
        owner = self.board.owner()
        target = next((v.uid for v in self.visits.items
                       if v.project == self.name and v.uid in line.members
                       and owner[v.uid] in self.view.g.visible), line.latest)
        self.show_member(target)

    def update_projects(self):
        self.names = list(self.store.projects())
        self.projects.clear()
        self.projects.addItems(self.names)
        self.projects.setCurrentText(self.name)
        self.projects.setFixedWidth(
            min(240, max(168, self.projects.fontMetrics().horizontalAdvance(self.name) + 64))
        )
        self.projects.setToolTip(self.name)

    def open_project(self, name):
        switch = self.name != name
        if switch:
            self.named_sources = None
            self.view.opened.clear()
            self.view.show_all = False
            self.expanded.clear()
            self.review.hide()
            self.map_panel.show()
        if switch and self.location:
            self.location.shutdown()
            self.location = None
            self.show()
        if switch and self.launch:
            self.cancel_launch()
        self.name = name
        self.setWindowTitle("Attention · " + name)
        self.update_projects()
        self.board, self.revision = self.store.load(name)
        self.view.set_link(False)
        self.show_board(None if switch else self.selected, switch)

    def show_review(self):
        if not self.board.reviews():
            return
        self.view.set_link(False)
        self.map_panel.hide()
        self.review.show()
        self.review.load(self.board, self.selected, redraw=True)

    def leave_review(self):
        key = self.board.owner().get(self.selected)
        self.review.hide()
        self.map_panel.show()
        self.goto_node(key)
        self.view.frame_branch(key)
        self.view.setFocus()

    def jump_latest(self):
        last = self.latest_turn()
        if last is None:
            return
        self.show_member(last)
        self.mark_read(last)

    def latest_turn(self):
        return next((k for k, n in reversed(self.board.nodes.items()) if n.get("turn")), None)

    def goto_node(self, key):
        if not key:
            return
        self.view.opened.add(key)
        if key not in self.view.g.visible:
            self.board.reveal(key)
            try:
                self.revision = self.store.save(self.name, self.board, self.revision)
            except (ValueError, sqlite3.Error) as exc:
                self.failed(exc)
                return
        self.expanded.add(self.phase_for.get(key, key))
        self.show_board(key)
        self.focus_turn(key)

    def focus_turn(self, key):
        if not self.review.isHidden():
            return
        if key in self.view.orb_for:
            self.view.opened.add(key)
            self.show_board(key, True)
        if key in self.view.rects:
            target = min(1.0, (self.view.width() - 32) / self.view.rects[key].width())
            if self.view.scale < 0.75 or self.view.scale > max(target, 1.2):
                self.view.zoom_by(target / self.view.scale)
        self.view.reveal(key)

    def phase_menu(self):
        menu = QMenu(self)
        toggle = menu.addAction("自动分段")
        toggle.setCheckable(True)
        toggle.setChecked(self.compact)
        if self.expanded and self.compact:
            menu.addAction("收起已展开的阶段")
        menu.addSeparator()
        actions = {
            menu.addAction(f"{i}   {p.title.replace('&','&&')}   ·   {len(p.members)} 轮"): head
            for i, (head, p) in enumerate(self.phases.items(), 1)
        }
        chosen = menu.exec_(self.phase_button.mapToGlobal(self.phase_button.rect().bottomLeft()))
        if not chosen:
            return
        if chosen in actions:
            head = actions[chosen]
            if self.compact:
                self.collapse_phase(head)
            else:
                self.goto_node(head)
            return
        if chosen == toggle:
            self.compact = toggle.isChecked()
            if self.pref is not None:
                self.pref.setValue("view/phases", "on" if self.compact else "off")
                self.pref.sync()
        self.expanded.clear()
        key = self.phase_for.get(self.selected, self.selected) if self.compact else self.selected
        self.view.set_link(False)
        self.show_board(key)
        self.focus_turn(key)

    def expand_phase(self, head):
        if head not in self.view.stages:
            return
        self.goto_node(head)

    def collapse_phase(self, head):
        self.expanded.discard(head)
        self.view.opened.add(head)
        self.view.set_link(False)
        self.show_board(head)
        self.focus_turn(head)

    def show_board(self, selected, reset=False):
        board = self.board
        self.load_session_names()
        self.topics, self.view.topic_titles = {}, {}
        self.thread_numbers = {}
        for uid, n in board.nodes.items():
            if n.get("thread"):
                ref = n["agent"], n["thread"]
                self.thread_numbers.setdefault(ref, len(self.thread_numbers) + 1)
                if ref not in self.topics and n.get("turn"):
                    name = self.session_names.get((self.name, *ref), "")
                    self.topics[ref] = self.view.topic_titles[uid] = thread_topic(n, name)
        has_reviews = bool(board.reviews())
        self.review_button.setVisible(has_reviews)
        if not has_reviews:
            self.review.hide()
            self.map_panel.show()
        prefer_latest = reset and selected is None
        graph = board.graph()
        self.phases = phases(board, graph, self.store.unread(self.name), self.phase_titles)
        self.phase_for = {k: head for head, p in self.phases.items() for k in p.members}
        self.expanded.intersection_update(self.phases)
        if selected in self.phase_for and self.phase_for[selected] != selected:
            self.expanded.add(self.phase_for[selected])
        self.view.stages = {
            head: p for head, p in self.phases.items() if self.compact and head not in self.expanded
        }
        self.phase_button.setVisible(bool(self.phases))
        self.phase_button.setText(f"阶段 · {len(self.phases)}" if self.compact else "全部轮次")
        if isinstance(selected, tuple):
            selected = selected if selected in graph.edges + graph.returns else None
        if not isinstance(selected, tuple) and selected not in graph.visible:
            selected = next(
                (k for k in graph.roots if board.status(k) == "active"),
                next(iter(graph.roots), None),
            )
        if prefer_latest:
            selected = next(
                (
                    k
                    for k in reversed(board.nodes)
                    if k in graph.visible and board.nodes[k].get("turn") and not graph.children[k]
                ),
                selected,
            )
        self.work = self.service.snapshot(self.name, links=self.links)
        thinking = self.thinking_turns()
        reset = reset or thinking != self.view.thinking
        self.view.thinking = thinking
        self.view.set_board(board, selected, reset)
        self.update_visits()
        if reset:
            self.frame_focus(selected)
        self.update_count()
        steps = self.store.steps(self.name)
        self.undo.setEnabled(-1 in steps)
        self.redo.setEnabled(1 in steps)
        self.recover.setVisible(bool(board.cuts))
        if board.cuts:
            self.recover.setText(f"接回 {len(board.cuts[-1])} 条线")
        if self.review.isHidden():
            self.inspect(selected)
        else:
            self.review.load(board, self.selected)

    def thinking_turns(self):
        return {uid for uid, key in self.work.markers(self.name)
                if self.work.live[key] == "thinking"}

    def frame_focus(self, selected):
        if self.view.scale >= .75:
            return
        live = next((k for k in reversed(self.board.nodes) if k in self.view.thinking), None)
        key = self.board.owner().get(live, selected)
        if (key in self.view.rects and key not in self.view.orbs
                and self.board.nodes[key].get("turn")):
            self.focus_turn(key)

    def update_live(self):
        self.work = self.service.snapshot(self.name, links=self.links)
        thinking = self.thinking_turns()
        if thinking != self.view.thinking:
            self.view.thinking = thinking
            if not self.view.show_all:
                self.view.set_board(self.board, self.selected, True)
                self.frame_focus(self.selected)
        self.focus_button.setText("收起空闲" if self.view.show_all or self.view.opened else "全部展开")
        self.focus_button.setVisible(bool(self.view.orbs or self.view.opened or self.view.show_all))
        labels = {"thinking": "思考中", "waiting": "待回复", "empty_fork": "新分叉"}
        live = {}
        for key, kind in self.work.live.items():
            state = self.work.activity[key]
            prefix = "分叉 · " if state.branch and state.waiting else ""
            live[key] = prefix + labels[kind]
        self.view.set_activity((uid, live[key]) for uid, key in self.work.markers(self.name))
        self.live = live
        self.live_button.setVisible(bool(live))
        if not live:
            return
        key = self.work.primary(self.name)
        status = live[key]
        state = self.work.activity[key]
        scope = key[0] if key[0] != self.name else ("DSH" if key[1] == DSH else key[1])
        desc = ""
        if key[0] == self.name:
            desc = state.question or ("等待首次提问" if not state.waiting else key[2][-6:])
        extra = f"    另有 {len(live) - 1} 条" if len(live) > 1 else ""
        caption = "  ·  ".join(filter(None, (status, scope, desc[:36]))) + extra
        self.live_button.setText(caption.replace("&", "&&"))
        self.live_button.setAccessibleName(caption)
        self.live_button.setToolTip("按会话日志判断。选择一条回到原应用，超过 15 分钟没有新记录时显示待回复。")
        self.live_button.setStyleSheet(f"color:{ui.accent};background:{ui.surface};font-weight:bold")

    def show_live(self):
        menu = self.live_menu
        menu.clear()
        for key, status in self.live.items():
            name, agent, thread = key
            question = self.work.activity[key].question[:36]
            text = "  ·  ".join(filter(None, (name, status, question, "打开 " + agent, thread[-6:])))
            action = menu.addAction(text.replace("&", "&&"))
            action.triggered.connect(lambda checked, k=key: self.open_live(k))
        menu.popup(self.live_button.mapToGlobal(self.live_button.rect().bottomLeft()))

    def open_live(self, key):
        if key not in self.live or key not in self.links:
            self.notice("这条会话的状态已更新。")
            return
        uid = self.work.activity[key].anchor
        if key[0] == self.name and self.board.nodes.get(uid, {}).get("thread") == key[2]:
            self.remember(uid)
        if key[1] == DSH:
            try:
                request = Navigation(self.links[key], key[2])
            except (ValueError, OSError) as exc:
                self.notice(str(exc))
                return
            if self.open_native(key):
                QTimer.singleShot(21000, request.close)
            else:
                request.close()
        else:
            self.open_native(key)

    def update_count(self):
        self.update_live()
        self.update_unread()
        graph = self.view.g
        watched = sum(name == self.name for name, _, _ in self.links)
        info = f"{len(graph.roots)} 条主线    {len(graph.groups)} 个节点"
        if self.view.fork_heads:
            info = f"{len(self.view.fork_heads)} 处分叉    " + info
        if self.name in self.watches:
            info += f"    自动发现 · {watched} 个会话"
            tip = f"自动发现 Codex 桌面会话 · {self.watches[self.name][0]}\n可在「文件」中关闭"
        else:
            if watched:
                info += f"    跟踪 {watched} 个会话"
            tip = "在「文件」中开启项目自动发现"
        waiting = self.work.waiting(self.name)
        if waiting:
            info = f"{waiting} 轮待回复    " + info
        self.count.setText(info)
        self.count.setToolTip(info + "\n" + tip)
        last = self.latest_turn()
        self.latest.setVisible(bool(last))
        self.review.latest.setVisible(bool(last))
        status = f"{waiting} 轮待回复    " if waiting else ""
        if last:
            node = self.board.nodes[last]
            question = " ".join((node.get("quote") or node["title"]).split())
            hidden = self.board.owner()[last] not in graph.visible
            self.latest.setText("最新一轮 · 已折叠" if hidden else "最新一轮")
            self.latest.setStyleSheet(f"color:{ui.accent};font-weight:bold" if hidden else "")
            self.latest.setToolTip("在图中定位最近同步的完整问答\n" + question)
            self.review.latest.setToolTip(self.latest.toolTip())
            status += "最近同步 · " + question
        self.review.activity.setText(status or "单击看这一轮问答，双击回到原对话")
        self.review.activity.setToolTip(status)

    def read_selected(self):
        # At most one background read. Rapid clicks replace the pending selection.
        if self.reader:
            return
        if self.read_requests:
            self.reader = ReadTurns(self.read_requests)
            self.reader.finished.connect(self.show_replies)
            self.reader.start()

    def show_replies(self):
        job, self.reader = self.reader, None
        job.deleteLater()
        if job.requests != self.read_requests:
            self.read_selected()
            return
        for k, (prompt, reply, notice, expand) in self.panes.items():
            turn = job.result.get(k)
            if turn is None:
                notice.setText("原文暂时不可用，下面显示已保存的摘录。")
                continue
            notice.hide()
            agent = self.board.nodes[k]["agent"]
            prompt[0].setText("你的要求")
            prompt[1].display(question_text(turn.question))
            reply[0].setText(agent + " 的回答")
            reply[1].display(turn.answer, markdown=True)
            expand.clicked.connect(
                lambda _, a=agent, t=turn, uid=k: show_original(
                    self, a, t, lambda selection: self.new_note(uid, selection)
                )
            )
            expand.show()
        self.read_requests = {}
        self.panes = {}

    def source_label(self, key):
        n = self.board.nodes[key]
        number = self.thread_numbers.get((n["agent"], n.get("thread")))
        return f"{n['agent']} · 会话 {number}" if number else n["agent"]

    def select(self, key):
        if self.review.isHidden() and key in self.view.orb_for:
            self.goto_node(key)
        else:
            self.inspect(key)

    def inspect(self, key):
        self.selected = key
        self.note_fields = {}
        self.read_requests = {}
        self.panes = {}
        while self.action_layout.count():
            old = self.action_layout.takeAt(0).widget()
            old.hide()
            old.setParent(None)
            old.deleteLater()
        panel = QWidget()
        stack = section(panel)
        tone = self.view.tones.get(self.view.orb_for.get(key, key), ui.accent)
        art = Scenery(tone)
        art.setFixedHeight(self.art_height())
        stack.addWidget(art)
        details = QWidget()
        stack.addWidget(details, 1)
        layout = section(details)
        layout.setContentsMargins(24, 12, 24, 2)
        layout.setSpacing(0)

        def title(text, edit=None):
            row = QHBoxLayout()
            row.addWidget(label(text, "title", True), 1)
            if edit:
                row.addWidget(
                    button("", lambda: self.edit(edit), "icon", "编辑节点", "edit"), 0, Qt.AlignTop
                )
            layout.addLayout(row)
            layout.addSpacing(11)

        def field(name, text, shape, full=False):
            layout.addSpacing(18)
            caption = QHBoxLayout()
            caption.setSpacing(8)
            caption.addWidget(symbol(shape, tone, 16))
            heading = label(name, "section")
            caption.addWidget(heading)
            caption.addStretch()
            layout.addLayout(caption)
            layout.addSpacing(8)
            if full or shape in ("quote", "summary"):
                body = TurnText(tone if shape == "quote" else None)
                body.setObjectName("questionText" if shape == "quote" else "answerText")
                body.display(text, markdown=full and shape == "summary")
                fields = self.note_fields.setdefault(k, [])
                fields.append(body)

                def clear_others():
                    if body.textCursor().hasSelection():
                        for other in fields:
                            if other is body:
                                continue
                            cursor = other.textCursor()
                            if cursor.hasSelection():
                                cursor.clearSelection()
                                other.setTextCursor(cursor)

                body.selectionChanged.connect(clear_others)
                layout.addWidget(body)
                return heading, body
            body = label("", "body", True)
            body.setTextFormat(Qt.RichText)
            safe = escape(text).replace("\n", "<br/>")
            body.setText('<p style="line-height:148%;margin:0">' + safe + "</p>")
            if shape == "quote":
                body.setStyleSheet("border-left:2px solid " + tone + ";padding-left:12px;")
            layout.addWidget(body)

        def action(text, fn, glyph):
            self.action_layout.addWidget(button(text, fn, "branch", glyph=glyph))

        def note_button(uid=None):
            hint = "直接点记随手想法，划选文字摘录知识，也可选完整对话"
            if self.note_dir:
                hint += "\n" + self.note_dir
            return button("新增笔记", lambda: self.new_note(uid), "main", hint, "plus")

        reviewing = not self.review.isHidden()
        grouped = (
            not reviewing
            and bool(key)
            and isinstance(key, str)
            and len(self.view.g.groups[key]) > 1
        )
        stage = self.view.stages.get(key) if not reviewing else None
        if key in self.board.nodes and not reviewing and not grouped and key not in self.view.topic_titles:
            n = self.board.nodes[key]
            topic = self.topics.get((n["agent"], n.get("thread")))
            if topic and topic != (stage.title if stage else n["title"]):
                subject = label(topic, "topic", True)
                subject.setToolTip(topic)
                layout.addWidget(subject)
                layout.addSpacing(6)
        if stage:
            art.hide()
            title(stage.title)
            layout.addWidget(label(f"{self.source_label(key)} · {len(stage.members)} 轮", "sub"))
            for i, member in enumerate(stage.members, 1):
                layout.addSpacing(9)
                full = self.phase_titles.get(member, (None, None, ""))[2] or self.question_label(
                    member
                )
                short = full[:16] + ("…" if len(full) > 16 else "")
                layout.addWidget(
                    button(
                        f"{i}   {short.replace('&','&&')}",
                        lambda uid=member: self.goto_node(uid),
                        tip=full,
                    )
                )
            action("展开阶段", lambda: self.expand_phase(key), "branch")
        elif isinstance(key, tuple):
            kinds = self.view.g.relations[key]
            title(self.view.g.describe(key))
            if "idea" in kinds:
                layout.addWidget(label("虚线整理思路，不改变原会话的先后顺序。", "sub", True))
            if "fork" in kinds:
                layout.addWidget(label("从这里分出了一条独立会话。", "sub", True))
            if "next" in kinds:
                layout.addWidget(label("实线连接同一会话中相邻的完整问答。", "sub", True))
            pairs = self.view.g.edge_pairs[key]
            for index, pair in enumerate(pairs, 1):
                note = self.board.edge_labels.get(pair, "")
                caption = "编辑说明" if note else "添加说明"
                if len(pairs) == 1:
                    if note:
                        field("连线说明", note, "edit")
                    for name, item in zip(("起点", "终点"), pair):
                        field(name + " · " + self.source_label(item),
                              self.board.nodes[item]["title"], "connect")
                    action(caption, lambda p=pair: self.edit_edge(p), "edit")
                else:
                    a, b = (self.board.nodes[k]["title"] for k in pair)
                    field(f"原始连线 {index}", f"{a} → {b}", "connect")
                    if note:
                        layout.addWidget(label(note, "body", True))
                    layout.addSpacing(8)
                    layout.addWidget(button(caption, lambda p=pair: self.edit_edge(p),
                                            "branch", glyph="edit"), 0, Qt.AlignLeft)
            action("断开连线", lambda: self.operate("cut", (key,)), "minus")
        elif key:
            members = [key] if reviewing else self.view.g.groups[key]
            head = self.phase_for.get(key)
            if not reviewing and self.compact and head in self.expanded:
                phase = self.phases[head]
                layout.addWidget(
                    button(
                        f"收起这 {len(phase.members)} 轮",
                        lambda: self.collapse_phase(head),
                        "flat",
                        phase.title,
                    )
                )
                layout.addSpacing(6)
            caption = self.board.nodes[key]["title"] if reviewing else self.board.title(key)
            if not reviewing and len(members) == 1:
                caption = self.view.topic_titles.get(key, caption)
            title(caption, key if len(members) == 1 else None)
            if len(members) > 1:
                layout.addWidget(label(f"合并了 {len(members)} 个节点，双击选择要回到的原对话。", "sub", True))
                action("拆开节点", lambda: self.operate("split", (key,)), "branch")
            for k in members:
                n = self.board.nodes[k]
                origin = (self.name, n["agent"], n.get("thread"))
                tracked = origin in self.links and bool(n.get("turn"))
                if len(members) > 1:
                    layout.addSpacing(20)
                    rule(layout)
                    layout.addSpacing(18)
                    entry = QHBoxLayout()
                    entry.addWidget(label(n["title"], "heading", True), 1)
                    entry.addWidget(
                        button("", lambda uid=k: self.edit(uid), "icon", "编辑此项", "edit")
                    )
                    layout.addLayout(entry)
                    layout.addSpacing(7)
                state = QHBoxLayout()
                marker = label(
                    "◆  关键决策" if n.get("decision") else "●  " + STATUS[n["status"]], "small"
                )
                c = ui.status[n["status"]]
                marker.setStyleSheet(
                    "color:"
                    + c
                    + ";background:"
                    + mix(ui.surface, c, 0.11)
                    + ";border-radius:6px;padding:4px 8px;font-weight:bold;"
                )
                state.addWidget(marker)
                state.addSpacing(5)
                state.addWidget(label(self.source_label(k), "sub", True), 1)
                if (
                    not tracked
                    and n["agent"] == CODEX
                    and n.get("turn")
                    and re.fullmatch(UUID, n.get("thread", ""))
                ):
                    state.addWidget(
                        button(
                            "接续同步",
                            lambda uid=k: self.reconnect_session(uid),
                            "flat",
                            "这段会话未跟踪。按原会话编号补回此轮之后的问答，并跟踪新回复。",
                        )
                    )
                if tracked:
                    expand = button("放大阅读", None, "flat", "在大窗口中查看原文")
                    expand.hide()
                    state.addWidget(expand)
                layout.addLayout(state)
                layout.addSpacing(8)
                layout.addWidget(button("交接上下文", lambda uid=k: self.transfer_context(uid),
                                        "branch", "预览这条路径，交给其他 Agent 接着做", "branch"))
                parent = self.board.origins.get(k)
                if parent in self.board.nodes:
                    fork = self.board.relation(parent, k) == "fork"
                    if fork or (parent, k) not in self.board.edges:
                        prefix = "分叉自" if fork else "原会话上一轮"
                        caption = self.board.nodes[parent]["title"]
                        layout.addWidget(
                            button(
                                f"{prefix} · {caption[:9]}{'…' if len(caption) > 9 else ''}".replace(
                                    "&", "&&"
                                ),
                                lambda uid=parent: self.show_member(uid),
                                "flat",
                                f"在图中定位 · {self.source_label(parent)}\n{caption}",
                            )
                        )
                if tracked or n.get("answer"):
                    art.hide()
                if tracked:
                    notice = label("正在读取本轮原文…", "small", True)
                    layout.addSpacing(8)
                    layout.addWidget(notice)
                    prompt = field("提问摘录", n["quote"] or "没有保存提问摘录。", "quote", True)
                    reply = field("回答摘要", n["summary"] or n["title"], "summary", True)
                    self.read_requests[k] = (origin, self.links[origin], n["turn"])
                    self.panes[k] = (prompt, reply, notice, expand)
                elif n.get("answer"):
                    field("你的要求", n["quote"] or "这条记录没有提问内容。", "quote", True)
                    field(n["agent"] + " 的回答", n["answer"], "summary", True)
                else:
                    if n.get("quote"):
                        field("提问摘录" if n.get("turn") else "你的要求", n["quote"], "quote")
                    if n.get("summary"):
                        field("回答摘要" if n.get("turn") else "进展", n["summary"], "summary")
                if n.get("next"):
                    field("下一步", n["next"], "next")
                if (tracked and n["agent"] == DSH) or (
                    n["agent"] == CODEX and re.fullmatch(UUID, n.get("thread", ""))
                ):
                    if n["agent"] == DSH:
                        hint = deepseek_title(n["thread"])
                        layout.addSpacing(10)
                        if tracked and re.fullmatch("session-" + UUID, n["thread"]):
                            layout.addWidget(
                                button(
                                    "从这一轮分叉 · 实验",
                                    lambda uid=k: self.fork_dsh(uid),
                                    tip="按原会话历史分叉，包含本轮回答。不会发送消息。",
                                )
                            )
                            layout.addSpacing(6)
                        layout.addWidget(label("自动定位会话需要在 DSH 启用 Attention 插件 0.2 或以上。", "small", True))
                        if hint:
                            layout.addWidget(
                                button(
                                    "复制会话标题",
                                    lambda s=hint: QApplication.clipboard().setText(s),
                                    tip=hint,
                                )
                            )
                    text = "回到 Codex 会话" if n["agent"] == CODEX else "回到 DSH 会话"
                    fn = lambda uid=k: self.jump_to_turn(uid)
                    if grouped:
                        layout.addWidget(button(text, fn))
                    else:
                        action(text, fn, "source")
                if grouped:
                    layout.addWidget(note_button(k))
                else:
                    self.action_layout.addWidget(note_button(k))
                if n["url"]:
                    layout.addSpacing(16)
                    url = n["url"]
                    layout.addWidget(
                        button(
                            "打开来源",
                            lambda url=url: QDesktopServices.openUrl(QUrl(url)),
                            tip=url,
                            glyph="source",
                        )
                    )
        else:
            title("从一段对话开始")
            layout.addWidget(label("接入已有会话，或在 Codex 新建。完成一轮问答后，点开节点就能看到原文。", "body", True))
            self.action_layout.addWidget(note_button())
        layout.addStretch()
        self.scroll.setWidget(panel)
        self.scroll.verticalScrollBar().setValue(0)
        self.read_selected()

    def choose_notes(self):
        path = QFileDialog.getExistingDirectory(
            self, "选择 Markdown 笔记目录", self.note_dir or str(Path.home())
        )
        if not path:
            return False
        self.note_dir = str(Path(path))
        if self.pref:
            self.pref.setValue("notes/folder", self.note_dir)
            self.pref.sync()
        self.inspect(self.selected)
        return True

    def new_note(self, key, selection=None):
        if selection is None:
            fields = self.note_fields.get(key, [])
            selection = next(
                (
                    field.selected_source()
                    for field in sorted(fields, key=lambda f: not f.hasFocus())
                    if field.textCursor().hasSelection()
                ),
                "",
            )
        if not self.note_dir and not self.choose_notes():
            return
        try:
            root = Path(self.note_dir).resolve(strict=True)
            if not root.is_dir():
                raise NotADirectoryError(str(root))
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(self, "无法创建笔记", f"{exc}\n请在「文件 → 设置笔记目录」检查保存位置。")
            return
        node = self.board.nodes.get(key, {}).copy()
        thread, agent = node.get("thread"), node.get("agent")
        path = self.links.get((self.name, agent, thread))
        imported = []
        if not path and thread and node.get("answer"):
            imported = [
                Turn(n.get("turn") or n["id"], n["quote"], n["answer"])
                for n in self.board.nodes.values()
                if (n.get("agent"), n.get("thread")) == (agent, thread)
                and n.get("answer", "").strip()
                and n.get("quote", "").strip()
            ]
        editor = NoteWindow(self, root, node, selection, path, imported)
        editor.show()
        return editor

    def workspace(self):
        if self.name in self.watches:
            return self.watches[self.name][0]
        folder = self.folders.get(self.name)
        if not folder and self.pref:
            folder = self.pref.value("workspace/" + self.name.encode().hex(), "")
        return directory(folder) or self.service.workspace(self.name)

    def show_workspaces(self):
        if self.launch:
            return
        menu = self.workspace_menu
        menu.clear()
        folder = self.workspace()
        path = str(folder) if folder else "选择默认工作区…"
        caption = menu.fontMetrics().elidedText(path, Qt.ElideMiddle, 380)
        default = menu.addAction("默认  ·  " + caption.replace("&", "&&"))
        default.setToolTip(path)
        menu.setToolTipsVisible(True)
        default.triggered.connect(lambda: self.new_chat())
        menu.addSeparator()
        other = menu.addAction("仅本次换工作区…")
        other.setToolTip("选择其他文件夹，新对话仍可接入当前看板。默认目录和自动发现保持不变。")
        other.triggered.connect(lambda: self.new_chat(choose_once=True))
        anchor = self.workspace_button.mapToGlobal(self.workspace_button.rect().bottomRight())
        menu.popup(anchor + QPoint(1 - menu.sizeHint().width(), 6))

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(
            self,
            "选择「" + self.name + "」对应的 Codex 项目目录",
            str(self.workspace() or Path.home()),
        )
        folder = directory(path)
        if folder:
            if self.launch:
                self.cancel_launch()
            self.folders[self.name] = folder
            if self.pref:
                self.pref.setValue("workspace/" + self.name.encode().hex(), str(folder))
                self.pref.sync()
            self.notice("Codex 项目目录 · " + str(folder))
        return folder

    def toggle_discovery(self):
        try:
            if self.name in self.service.watches():
                self.service.unwatch(self.name)
                self.refresh(False)
                self.notice("已关闭自动发现，已接入的会话继续同步。")
                return
            folder = self.workspace() or self.choose_folder()
            if not folder:
                return
            box = QMessageBox(self)
            box.setWindowTitle("自动发现 Codex 会话")
            box.setTextFormat(Qt.PlainText)
            box.setText(f"在「{self.name}」中自动接入以下目录的 Codex 桌面会话？\n\n{folder}")
            box.setInformativeText("仅匹配这个目录。每段对话独立起线，问答摘录只保存在本机。")
            now = box.addButton("从现在开始", QMessageBox.AcceptRole)
            today = box.addButton("包括今天新建的", QMessageBox.ActionRole)
            box.addButton("取消", QMessageBox.RejectRole)
            box.setDefaultButton(now)
            box.exec_()
            if box.clickedButton() not in (today, now):
                return
            self.service.watch(self.name, folder, today=box.clickedButton() == today)
            self.refresh()
            self.notice("已开启自动发现 · " + str(folder))
        except (ValueError, OSError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "无法更改自动发现", str(exc))

    def transfer_context(self, uid):
        dialog = ContextDialog(self, uid)
        try:
            dialog.exec_()
        finally:
            dialog.deleteLater()

    def new_dsh_chat(self):
        if self.launch:
            return
        try:
            launch = self.service.prepare_chat(DSH, self.name)
        except OSError:
            self.notice("无法联系本机 DSH。请先启动 DeepSeek Harness 并启用 Attention 插件。")
            return
        if not QDesktopServices.openUrl(QUrl("dsh://open")):
            launch.close()
            self.notice("无法打开 DeepSeek Harness。请检查桌面应用是否已安装。")
            return
        self.wait_for_chat(launch)
        self.notice("在 DSH 当前工作区新建，发送问题后回到这里确认接入。")
        return True

    def new_chat(self, prompt="", *, choose_once=False):
        if self.launch:
            return
        default = self.workspace()
        if choose_once:
            folder = directory(
                QFileDialog.getExistingDirectory(
                    self, "本次新对话的工作区 · 保留默认目录", str(default or Path.home())
                )
            )
        else:
            folder = default or self.choose_folder()
        if not folder:
            return
        return self.open_codex_chat(folder, prompt, one_off=choose_once and folder != default)

    def open_codex_chat(self, folder, prompt, *, one_off=False):
        if self.launch:
            return
        try:
            launch = self.service.prepare_chat(
                CODEX, self.name, folder, one_off=one_off
            )
            url = QUrl.fromEncoded(new_chat_url(folder, prompt).encode("ascii"))
            if not QDesktopServices.openUrl(url):
                self.notice("无法打开 Codex。请检查桌面应用是否已安装。")
                return
        except (OSError, ValueError) as exc:
            self.notice(str(exc))
            return
        if launch is None:
            self.notice("本项目已开启自动发现，在 Codex 发出问题后即可自动接入。")
            return True
        self.wait_for_chat(launch)
        self.notice("仅查找所选工作区的新对话。确认接入后才在本看板跟踪。")
        return True

    def wait_for_chat(self, launch):
        if not self.review.isHidden():
            self.leave_review()
        self.service.search = launch
        self.dsh_chat_button.setEnabled(False)
        self.new_chat_button.setEnabled(False)
        self.workspace_button.setEnabled(False)
        self.choices.setAccessibleName("本次新开的 " + launch.agent + " 会话")
        self.connect_bar.show()
        self.offer_launch({})

    def cancel_launch(self):
        self.service.cancel_search()
        self.connect_bar.hide()
        self.choices.clear()
        self.dsh_chat_button.setEnabled(True)
        self.new_chat_button.setEnabled(True)
        self.workspace_button.setEnabled(True)
        self.notice()

    def offer_launch(self, found):
        if self.choices.view().isVisible():
            return
        previous = self.choices.currentData() if self.choices.count() > 1 else None
        selected = -1
        self.choices.clear()
        for tid, (path, caption) in found.items():
            if (self.name, self.launch.agent, tid) in self.links:
                continue
            self.choices.addItem(caption, (tid, path))
            if previous and previous[0] == tid:
                selected = self.choices.count() - 1
        count = self.choices.count()
        self.choices.setCurrentIndex(0 if count == 1 else selected)
        self.confirm.setEnabled(self.choices.currentIndex() >= 0)
        self.choices.setVisible(bool(count))
        self.confirm.setVisible(bool(count))
        if self.launch.agent == DSH:
            hint = "等待 DSH 打开新会话…"
            if self.launch.thread:
                if (self.name, DSH, self.launch.thread) in self.links:
                    self.cancel_launch()
                    self.notice("这条 DSH 会话已在当前看板跟踪。")
                    return
                hint = "已打开 DSH 新会话" if count else "请在 DSH 发送问题，随后在此确认接入"
            self.connect_hint.setText(hint)
            self.connect_hint.setToolTip("只接入 DSH 本次打开的会话。若换了工作区，请用「接入对话」选择。")
            return
        hint = "确认接入哪一条" if count > 1 else "发现新会话"
        hint = hint if count else "请在 Codex 发送问题，随后在此确认接入"
        folder = self.launch.folder
        if self.launch.one_off:
            short = self.connect_hint.fontMetrics().elidedText(
                folder.name or str(folder), Qt.ElideMiddle, 100
            )
            hint = f"本次 · {short}" if count else f"本次 · {short}　{hint}"
        self.connect_hint.setText(hint)
        self.connect_hint.setToolTip(f"{folder}\n只将选中的会话接入「{self.launch.project}」。")

    def confirm_launch(self):
        if not self.launch or not self.choices.currentData():
            return
        tid, path = self.choices.currentData()
        try:
            one_off = self.service.validate_candidate(self.name, path, tid)
            self.attach_session(self.name, path, one_off=one_off)
        except (OSError, ValueError, sqlite3.Error, TypeError, AttributeError) as exc:
            self.notice("接入失败 · " + str(exc))

    def closeEvent(self, event):
        if self.fork_job is not None:
            self.notice("正在核对 DSH 分叉，完成后即可关闭。")
            event.ignore()
            return
        for editor in self.findChildren(NoteWindow):
            if editor.isVisible() and not editor.close():
                event.ignore()
                return
        if self.location:
            self.location.shutdown()
            self.location = None
        if self.launch and not self.service.running:
            self.cancel_launch()
        self.stop_workers()
        super().closeEvent(event)

    def stop_workers(self):
        self.timer.stop()
        self.read_requests = {}
        if self.reader:
            self.reader.requestInterruption()
            self.reader.wait()
        if self.poll:
            self.poll.wait()

    def save(self, key, message=""):
        self.revision = self.store.save(self.name, self.board, self.revision)
        self.show_board(key)
        self.notice(message)

    def failed(self, error):
        self.open_project(self.name)
        self.notice(str(error))

    def operate(self, op, args):
        try:
            getattr(self.board, op)(*args)
            key = None
            if op in ("merge", "split", "fold"):
                key = args[0]
            elif op == "connect":
                key = args[1]
            elif op == "redirect":
                key = args[1]
            self.save(
                key,
                {
                    "merge": "已在图中合并。双击选择原对话，拖到空白处拆开。",
                    "connect": "已关联思路，原会话顺序不变。",
                    "redirect": "已改接图中连线，原会话顺序不变。",
                    "split": "已拆开，原有分支已各自恢复。",
                    "cut": "已断开。选择「接回」可以恢复原线。",
                }.get(op, ""),
            )
        except (ValueError, sqlite3.Error) as exc:
            self.failed(exc)

    def step(self, delta):
        try:
            self.store.step(self.name, self.revision, delta)
            self.open_project(self.name)
        except (ValueError, sqlite3.Error) as exc:
            self.failed(exc)

    def edit_edge(self, pair):
        project = self.name
        old = self.board.edge_labels.get(pair, "")
        text, ok = QInputDialog.getText(
            self, "连线说明", "为什么从这里走到下一步？清空后确认可移除说明。", text=old
        )
        if not ok or text.strip() == old or self.name != project:
            return
        try:
            # A sync may have added turns while the dialog was open.
            board, rev = self.store.load(project)
            if board.edge_labels.get(pair, "") != old:
                raise ValueError("这条说明已在其他窗口更新，请核对后再编辑。")
            board.set_edge_label(pair, text)
            self.revision = self.store.save(project, board, rev)
            self.board = board
            owner = board.owner()
            a, b = (owner[k] for k in pair)
            self.show_board((a, b) if a != b else a)
            self.notice("已保存连线说明。" if text.strip() else "已移除连线说明。")
        except (ValueError, sqlite3.Error) as exc:
            self.failed(exc)

    def edit(self, key):
        old = self.board.nodes[key]
        shown = self.view.topic_titles.get(key, old["title"])
        dlg = EditNode(self, dict(old, title=shown), "编辑节点")
        while dlg.exec_() == QDialog.Accepted:
            try:
                values = dlg.values()
                if values["title"] == shown:
                    values["title"] = old["title"]
                _, uid, data, _ = normalize(dict(old, project=self.name, **values))
            except ValueError as exc:
                QMessageBox.warning(self, "请检查输入", str(exc))
                continue
            self.board.nodes[uid] = data
            try:
                self.save(self.board.owner()[uid])
            except (ValueError, sqlite3.Error) as exc:
                self.failed(exc)
            break

    def new_project(self):
        text, ok = QInputDialog.getText(self, "新建项目", "项目名称")
        if ok:
            try:
                self.open_project(self.store.create(text))
            except (ValueError, sqlite3.Error) as exc:
                QMessageBox.warning(self, "无法新建项目", str(exc))

    def import_menu(self):
        menu = QMenu(self)
        auto = self.name in self.watches
        watch = menu.addAction("关闭自动发现 · 保留已接入会话" if auto else "自动发现 Codex 会话…")
        folder = menu.addAction("设置 Codex 项目目录…")
        folder.setEnabled(not auto)
        draft = menu.addAction("在 Codex 中预填问题…")
        draft.setEnabled(not self.launch)
        notes = menu.addAction("设置笔记目录…")
        shortcuts = menu.addAction("创建桌面和开始菜单快捷方式") if sys.platform == "win32" else None
        menu.addSeparator()
        manage = {}
        for key in self.links:
            if key[0] == self.name:
                title = next(
                    (
                        n["title"]
                        for n in self.board.nodes.values()
                        if (n["agent"], n.get("thread")) == key[1:]
                    ),
                    key[2][-8:],
                )
                manage[menu.addAction(f"停止跟踪  {key[1]} · {title[:14]}")] = key
        if manage:
            menu.addSeparator()
        menu.addAction("导入节点   JSON / JSONL")
        turns = menu.addAction("导入轮次摘要   turns")
        chat = menu.addAction("导入对话消息   messages")
        export = menu.addAction("导出当前脉络")
        chosen = menu.exec_(self.cursor().pos())
        if not chosen:
            return
        if chosen == watch:
            return self.toggle_discovery()
        if chosen == folder:
            return self.choose_folder()
        if chosen == notes:
            return self.choose_notes()
        if chosen == shortcuts:
            from .shortcuts import install

            try:
                install()
                self.notice("已更新桌面和开始菜单中的 Attention 图标。")
            except OSError as exc:
                QMessageBox.warning(self, "快捷方式创建失败", str(exc))
            return
        if chosen == draft:
            prompt, ok = QInputDialog.getText(
                self, "在 Codex 中预填问题", "确认后在 Codex 中编辑和发送。请勿填入密钥等敏感内容。"
            )
            if ok and prompt.strip():
                self.new_chat(prompt)
            return
        if chosen == export:
            return self.export_data()
        if chosen in manage:
            return self.disconnect_session(manage[chosen])
        path, _ = QFileDialog.getOpenFileName(
            self, "导入记录", str(ROOT / "examples"), "数据文件 (*.json *.jsonl)"
        )
        if path:
            try:
                data = read_records(
                    Path(path).read_text(encoding="utf-8-sig"),
                    {chat: "messages", turns: "turns"}.get(chosen, "nodes"),
                )
                names = self.store.ingest(data)
                self.open_project(names[0])
                self.notice(f"已读取 {len(data)} 条记录，涉及 {len(names)} 个项目")
            except (OSError, ValueError, sqlite3.Error) as exc:
                QMessageBox.warning(self, "导入失败", str(exc))

    def export_data(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "导出原始节点和当前连线", "attention.json", "节点记录 (*.json)"
        )
        if path:
            try:
                Path(path).write_text(
                    json.dumps(self.store.export(self.name), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                self.notice("已导出原始节点和当前关系，合并视图保存在本地数据库中。")
            except OSError as exc:
                QMessageBox.warning(self, "导出失败", str(exc))


def application():
    if sys.platform == "win32":
        from ctypes import windll

        windll.shell32.SetCurrentProcessExplicitAppUserModelID("Attention.Desktop")
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
    app = QApplication([sys.argv[0]])
    app.setApplicationName("Attention")
    app_icon = QIcon(str(ROOT / "Attention.ico"))
    app.setWindowIcon(icon("mark") if app_icon.isNull() else app_icon)
    app.setStyle("Fusion")
    if not QFontDatabase().families():
        for file in (
            "msyh.ttc",
            "msyhbd.ttc",
            "segoeui.ttf",
            "segoeuib.ttf",
            "seguisym.ttf",
            "seguiemj.ttf",
        ):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + file)
    app.setFont(font())
    app.setStyleSheet(ui.css())
    return app


def run(store, *, review=False, latest=False):
    from .desktop_host import DesktopHost, DesktopInstance

    app = application()
    instance = DesktopInstance(store.path)
    mode = "review" if review else "latest" if latest else "open"
    try:
        if not instance.acquire(mode):
            return 0
    except OSError as exc:
        QMessageBox.warning(None, "Attention", str(exc))
        return 1
    service = WorkService(store)
    host = None
    try:
        seed(store)
        service.start()
        window = MainWindow(service)
        available = app.primaryScreen().availableGeometry()
        window.resize(min(1250, available.width() - 44), min(816, available.height() - 72))
        host = DesktopHost(app, window)
        instance.restore = host.restore
        host.restore(mode)
        if not host.tray:
            window.notice("系统托盘不可用，关闭最后一个窗口将退出 Attention。")
        return app.exec_()
    finally:
        if host:
            host.shutdown()
        else:
            service.shutdown()
        instance.close()
