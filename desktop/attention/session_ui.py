"""Local session selection and background polling for the optional Qt host."""
import re
import sys
from datetime import datetime

from PyQt5.QtCore import Qt, QThread, QSize, QEvent, QTimer, QMimeData, pyqtSignal
from PyQt5.QtGui import (
    QTextDocument,
    QTextOption,
    QTextBlockFormat,
    QTextCursor,
    QTextCharFormat,
    QTextTable,
    QColor,
)
from .theme import ui
from . import formulas
from PyQt5.QtWidgets import (
    QApplication,
    QScrollArea,
    QWidget,
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QLineEdit,
    QPushButton,
    QTextBrowser,
    QSizePolicy,
    QFrame,
)

from .native import CODEX, DSH, UUID, discover, log_agents, read_turns
from .follow import locate
from .handoff import codex_titles, deepseek_title
from .notes import question_text, transcript


class ReadDialog(QThread):
    """Read only the explicitly chosen native thread, outside the UI thread."""

    def __init__(self, node, path, highlights):
        super().__init__()
        self.highlights = highlights
        self.node, self.path = node, path
        self.body = self.error = ""

    def run(self):
        try:

            def completed():
                for turn, _ in read_turns(
                    locate(self.path), self.node["agent"], self.node["thread"]
                ):
                    if self.isInterruptionRequested():
                        return
                    yield turn

            self.body = transcript(self.node, completed(), self.highlights)
        except Exception as exc:
            self.error = str(exc) or "无法读取会话。"


class ForkDSH(QThread):
    """A separate CLI Host performs the operation without blocking the board."""

    def __init__(self, origin, path, turn):
        super().__init__()
        self.origin, self.path, self.turn = origin, path, turn
        self.result, self.error = None, ""

    def run(self):
        from .dsh import fork_turn

        try:
            self.result = fork_turn(locate(self.path), self.origin[2], self.turn)
        except Exception as exc:
            self.error = str(exc) or "未完成分叉，请先核对 DSH 会话列表。"


class Poll(QThread):
    """Optional one-shot adapter for callers without a running monitor."""

    def __init__(self, service):
        super().__init__()
        self.service = service

    def run(self):
        self.service.sync()


class Picker(QDialog):
    def __init__(self, window, combo):
        super().__init__(window)
        self.setWindowTitle("接入本机会话")
        self.resize(620, 510)
        col = QVBoxLayout(self)
        col.setContentsMargins(22, 20, 22, 20)
        col.setSpacing(12)
        top = QHBoxLayout()
        self.agent = combo()
        self.agent.addItems(log_agents())
        top.addWidget(self.agent)
        self.search = QLineEdit()
        self.search.setPlaceholderText("查找标题、日期或会话 ID")
        top.addWidget(self.search, 1)
        col.addLayout(top)
        self.list = QListWidget()
        self.list.setStyleSheet(
            "QListWidget {border:0;} QListWidget::item {padding-left:6px;} QListWidget::item:selected {background:#244F67;color:#FFFFFF;border-radius:6px;}"
        )
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        col.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("接入项目"))
        self.project = combo()
        self.project.setEditable(True)
        self.project.addItems(window.names)
        self.project.setCurrentText(window.name if "示例" not in window.name else "我的对话")
        self.project.setToolTip("可输入新项目名。接入同一项目的会话会分成多条主线。")
        row.addWidget(self.project, 1)
        col.addLayout(row)
        note = QLabel("仅跟踪所选会话。窗口打开时自动更新，原文按需从本机读取。")
        note.setObjectName("sub")
        note.setWordWrap(True)
        col.addWidget(note)
        foot = QHBoxLayout()
        foot.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        foot.addWidget(cancel)
        self.apply = QPushButton("接入会话")
        self.apply.setObjectName("main")
        self.apply.clicked.connect(self.accept)
        foot.addWidget(self.apply)
        col.addLayout(foot)
        self.search.textChanged.connect(self.filter_list)
        self.agent.currentTextChanged.connect(self.populate)
        self.list.currentItemChanged.connect(self.ready)
        self.project.currentTextChanged.connect(self.ready)
        self.list.itemDoubleClicked.connect(
            lambda _: self.accept() if self.apply.isEnabled() else None
        )
        self.populate()

    def populate(self):
        self.list.clear()
        self.search.clear()
        agent = self.agent.currentText()
        index = codex_titles() if agent == CODEX else {}
        try:
            for path in discover(agent):
                match = re.search(UUID, path.name)
                thread = path.parent.name if agent == DSH else match[0] if match else path.stem
                title = deepseek_title(thread) if agent == DSH else index.get(thread)
                when = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d  %H:%M")
                item = QListWidgetItem(when + "     " + str(title or thread).replace("\n", " "))
                item.setSizeHint(QSize(0, 35))
                item.setData(Qt.UserRole, str(path))
                item.setData(Qt.UserRole + 1, thread)
                self.list.addItem(item)
        except OSError:
            self.search.setPlaceholderText("无法读取本机会话目录")
        if not self.list.count():
            self.search.setPlaceholderText("尚未找到支持的本地会话")
        else:
            self.search.setPlaceholderText("查找标题、日期或会话 ID")
        self.ready()

    def filter_list(self):
        query = self.search.text().lower().strip()
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(query not in (item.text() + " " + item.data(Qt.UserRole + 1)).lower())
        self.ready()

    def ready(self):
        item = self.list.currentItem()
        self.apply.setEnabled(
            bool(item and not item.isHidden() and self.project.currentText().strip())
        )


class ReadTurns(QThread):
    """Scan each selected file once, even if a merged node spans several turns."""

    def __init__(self, requests, *, neighbours=False):
        super().__init__()
        self.requests = requests.copy()
        self.result = {}
        self.neighbours = neighbours
        self.previous = self.following = self.index = None

    def run(self):
        files = {}
        for key, (origin, path, number) in self.requests.items():
            files.setdefault((origin, path), {})[number] = key
        for ((_, agent, thread), path), wanted in files.items():
            try:
                turns = read_turns(locate(path), agent, thread)
                for index, (turn, _) in enumerate(turns, 1):
                    if self.isInterruptionRequested():
                        return
                    if turn.number in wanted:
                        self.result[wanted.pop(turn.number)] = turn
                        if self.neighbours:
                            self.index = index
                            after = next(turns, (None, 0))[0]
                            self.following = after.number if after else None
                            return
                    if not wanted:
                        break
                    if self.neighbours:
                        self.previous = turn.number
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                # The inspector keeps the saved excerpt when a source is unavailable.
                continue


class TurnText(QTextBrowser):
    """A selectable, wrapping document that scrolls with the inspector."""

    def __init__(self, tone=None, *, expanded=False):
        super().__init__()
        self.expanded = expanded
        self.widest_math = 0
        self.math_width = 0
        self.setFrameShape(QFrame.NoFrame)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if expanded else Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding if expanded else QSizePolicy.Fixed)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setStyleSheet(
            "QTextBrowser {border:0; color:"
            + ui.text
            + "; font-size:14px;"
            + ("border-left:2px solid " + tone + ";padding-left:10px;" if tone else "")
            + "}"
        )
        self.document().setDocumentMargin(1)
        self.document().documentLayout().documentSizeChanged.connect(self.fit)
        self.horizontalScrollBar().rangeChanged.connect(self.fit)

    def loadResource(self, kind, url):
        # Markdown in a log is untrusted. Never fetch linked images or local files.
        return None

    def fit(self, *_):
        if self.expanded:
            return
        bar = self.horizontalScrollBar()
        extra = bar.sizeHint().height() if bar.maximum() > 0 else 0
        self.setFixedHeight(max(26, round(self.document().size().height()) + extra + 6))

    def selected_source(self):
        return formulas.selected_source(self.textCursor())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_math()

    def fit_math(self):
        width = self.viewport().width()
        if self.widest_math and self.math_width != width:
            former = self.math_width
            self.math_width = width
            if min(width, former or width) < self.widest_math + 6:
                formulas.fit_width(self.document(), width)

    def createMimeDataFromSelection(self):
        if "\ufffc" not in self.textCursor().selectedText():
            return super().createMimeDataFromSelection()
        data = QMimeData()
        data.setText(self.selected_source())
        return data

    def display(self, text, markdown=False):
        doc = self.document()
        self.widest_math = self.math_width = 0
        text, pending = formulas.protect(text)
        if markdown:
            flags = QTextDocument.MarkdownFeatures(
                QTextDocument.MarkdownDialectGitHub | QTextDocument.MarkdownNoHTML
            )
            # Keep the alt text, without embedding local screenshots at their original width.
            shown = re.sub(
                r"!\[([^\]\n]*)\]\((?:[^()\n]|\([^()\n]*\))*\)",
                lambda m: "〔插图 · " + (m[1] or "图片") + "〕",
                text,
            )
            shown = shown.replace("![", "插图 · [")
            doc.setMarkdown(re.sub(r"\ue200visualize\ue202[^\ue201]*\ue201", "〔交互图〕", shown), flags)
            if not self.toPlainText().strip():
                self.setPlainText(text)
        else:
            self.setPlainText(text)
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        self.widest_math = formulas.restore(doc, pending, ui.text)
        spacing = QTextBlockFormat()
        spacing.setLineHeight(133, QTextBlockFormat.ProportionalHeight)
        spacing.setBottomMargin(5)
        cursor.select(QTextCursor.Document)
        cursor.mergeBlockFormat(spacing)
        cursor.clearSelection()
        if markdown:
            for frame in doc.rootFrame().childFrames():
                if isinstance(frame, QTextTable):
                    fmt = frame.format()
                    fmt.setBorderCollapse(True)
                    fmt.setBorderBrush(QColor(ui.stroke))
                    fmt.setCellPadding(4)
                    frame.setFormat(fmt)
            # The default Qt link blue is difficult to read on the dark surface.
            block = doc.begin()
            links = []
            while block.isValid():
                frag = block.begin()
                while not frag.atEnd():
                    part = frag.fragment()
                    if part.charFormat().isAnchor():
                        links.append((part.position(), part.length()))
                    frag += 1
                block = block.next()
            style = QTextCharFormat()
            style.setForeground(QColor(ui.accent))
            for start, length in links:
                cursor.setPosition(start)
                cursor.setPosition(start + length, QTextCursor.KeepAnchor)
                cursor.mergeCharFormat(style)
        cursor.endEditBlock()
        self.fit_math()
        self.fit()

    def wheelEvent(self, event):
        if event.angleDelta().y():
            event.ignore()
        else:
            super().wheelEvent(event)


class TurnLocation(QDialog):
    """Keep the exact logged turn beside a client that can only open the thread."""

    returnRequested = pyqtSignal()
    dismissed = pyqtSignal()
    viewed = pyqtSignal(str)

    def __init__(self, parent):
        # A native owned tool window can disappear when the main window hides.
        super().__init__(
            None,
            Qt.Window
            | Qt.WindowStaysOnTopHint
            | Qt.CustomizeWindowHint
            | Qt.WindowTitleHint
            | Qt.WindowCloseButtonHint,
        )
        self.host = parent
        self.navigation = None
        self.navigation_timer = QTimer(self)
        self.navigation_timer.timeout.connect(self.check_navigation)
        self.setAttribute(Qt.WA_QuitOnClose, True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowIcon(parent.windowIcon())
        self.setWindowTitle("Attention · 对话位置")
        self.resize(426, 384)
        self.setMinimumSize(366, 272)
        self.reader = self.request = None
        self.current = self.target = None
        self.turns = {}
        self.unread = []
        self.phrase = ""
        column = QVBoxLayout(self)
        column.setContentsMargins(15, 12, 15, 14)
        column.setSpacing(10)
        header = QHBoxLayout()
        self.heading = QLabel()
        self.heading.setTextFormat(Qt.PlainText)
        self.heading.setObjectName("heading")
        self.heading.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        header.addWidget(self.heading, 1)
        home = QPushButton("返回大窗")
        home.setObjectName("flat")
        home.clicked.connect(self.returnRequested)
        header.addWidget(home)
        column.addLayout(header)
        self.other_replies = QPushButton()
        self.other_replies.setObjectName("main")
        self.other_replies.clicked.connect(lambda: self.host.open_unread(others=True))
        self.other_replies.hide()
        column.addWidget(self.other_replies)
        top = QHBoxLayout()
        self.info = QLabel()
        self.info.setTextFormat(Qt.PlainText)
        self.info.setObjectName("section")
        self.info.setMinimumWidth(68)
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        top.addWidget(self.info, 1)
        for title in (self.heading, self.info):
            title.installEventFilter(self)
            title.setToolTip("双击标题返回大窗")
            title.setCursor(Qt.PointingHandCursor)
        self.new_reply = QPushButton()
        self.new_reply.setObjectName("main")
        self.new_reply.clicked.connect(self.open_unread)
        self.new_reply.hide()
        top.addWidget(self.new_reply)
        self.back = QPushButton("上一轮")
        self.forward = QPushButton("下一轮")
        for b in (self.back, self.forward):
            b.setObjectName("flat")
            b.clicked.connect(lambda _, nav=b: self.seek(nav.property("turn")))
            top.addWidget(b)
        column.addLayout(top)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        column.addWidget(self.scroll, 1)
        foot = QHBoxLayout()
        self.hint = QLabel()
        self.hint.setObjectName("small")
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(Qt.PlainText)
        foot.addWidget(self.hint, 1)
        self.copy = QPushButton("复制定位词")
        self.copy.clicked.connect(self.copy_phrase)
        foot.addWidget(self.copy)
        column.addLayout(foot)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
            self.returnRequested.emit()
            return True
        return super().eventFilter(obj, event)

    def event(self, event):
        if (
            event.type() == QEvent.NonClientAreaMouseButtonDblClick
            and event.button() == Qt.LeftButton
        ):
            self.returnRequested.emit()
            return True
        return super().event(event)

    def nativeEvent(self, event_type, message):
        # Windows may handle a caption double click before Qt delivers a mouse event.
        if sys.platform == "win32" and event_type == b"windows_generic_MSG":
            from ctypes.wintypes import MSG

            msg = MSG.from_address(int(message))
            if msg.message == 0x00A3 and msg.wParam == 2:  # WM_NCLBUTTONDBLCLK, HTCAPTION
                self.returnRequested.emit()
                return True, 0
        return super().nativeEvent(event_type, message)

    def closeEvent(self, event):
        self.stop_reading()
        self.dismissed.emit()
        event.accept()

    def reject(self):
        self.close()

    def open_unread(self):
        if self.unread:
            self.seek(self.unread[0])

    def sync_state(self, turns, unread, waiting):
        self.turns = turns
        self.unread = [number for number, (key, _) in turns.items() if key in unread]
        self.new_reply.setVisible(bool(self.unread) or waiting)
        self.new_reply.setEnabled(bool(self.unread))
        self.new_reply.setText(f"{len(self.unread)} 条未读" if self.unread else "待回复")
        if self.unread:
            node = turns[self.unread[0]][1]
            self.new_reply.setToolTip(node.get("quote") or node["title"])
        else:
            self.new_reply.setToolTip("正在等待本轮回答")
        if self.current and self.current in turns and not self.reader and self.path:
            # New replies arrive while the user can still be reading the former last turn.
            numbers = list(turns)
            idx = numbers.index(self.current)
            if idx + 1 < len(numbers) and not self.forward.isEnabled():
                self.forward.setProperty("turn", numbers[idx + 1])
                self.forward.setEnabled(True)
        self.update_heading()

    def update_heading(self):
        number = self.target or self.current
        node = self.turns.get(number, (None, self.node))[1]
        if not node:
            return
        title = node["title"]
        if node.get("quote") and node.get("summary", "").startswith(title.rstrip("…")):
            title = node["quote"]
        text = " ".join(title.split())
        self.heading.setText(
            self.heading.fontMetrics().elidedText(text, Qt.ElideRight, max(150, self.width() - 134))
        )
        self.heading.setToolTip(text + "\n双击标题返回大窗")
        self.setWindowTitle("Attention · " + self.origin[1] + " · " + text)

    def end_navigation(self):
        self.navigation_timer.stop()
        if self.navigation:
            self.navigation.close()
            self.navigation = None

    def check_navigation(self):
        status = self.navigation.status()
        if status is None:
            return
        self.end_navigation()
        self.dsh_hint = "已定位 DSH 会话，本轮原文见上方。" if status else "未确认跳转。请启用新版 Attention 插件并重启 DSH。"
        self.hint.setText(self.dsh_hint)

    def present(self, origin, path, node, opened, navigation=None):
        self.end_navigation()
        self.navigation = navigation
        self.dsh_hint = "无法自动定位，请在 DSH 查找会话。"
        if navigation and opened:
            self.dsh_hint = "正在定位 DSH 会话…"
            self.navigation_timer.start(300)
        elif navigation:
            self.end_navigation()
        self.origin, self.path = origin, path
        self.node, self.opened = node, opened
        self.turns = {}
        self.current = None
        self.seek(node.get("turn"))
        if not self.isVisible():
            area = self.host.screen().availableGeometry()
            self.move(area.right() - self.width() - 22, area.top() + 90)
            self.show()

    def seek(self, number):
        self.target = number
        self.update_heading()
        for btn in (self.back, self.forward):
            btn.setEnabled(False)
        self.request = None
        if self.path and number:
            self.request = {"focus": (self.origin, self.path, number)}
            self.info.setText("正在定位原文…")
            self.scroll.setVisible(False)
            self.copy.setEnabled(False)
            self.hint.clear()
            self.read()
        else:
            self.display()

    def read(self):
        if self.reader:
            self.reader.requestInterruption()
            return
        self.reader = ReadTurns(self.request, neighbours=True)
        self.reader.target = self.request
        self.reader.finished.connect(self.loaded)
        self.reader.start()

    def loaded(self):
        job, self.reader = self.reader, None
        job.deleteLater()
        if not self.request:
            return
        if job.target is not self.request:
            self.read()
            return
        turn = job.result.get("focus")
        if not turn and self.request["focus"][2] != self.node.get("turn"):
            self.target = self.current
            self.update_heading()
            self.scroll.show()
            self.info.setText("原文暂不可用")
            self.hint.setText("无法切换，已保留上次显示的内容。")
            self.copy.setEnabled(bool(self.phrase))
            return
        if turn:
            for btn, number in ((self.back, job.previous), (self.forward, job.following)):
                btn.setProperty("turn", number)
                btn.setEnabled(number is not None)
        self.display(turn, job.index)

    def display(self, turn=None, index=None):
        self.current = self.target = turn.number if turn else self.node.get("turn")
        self.update_heading()
        agent = self.origin[1]
        prompt = question_text(turn.question) if turn else self.node.get("quote", "")
        answer = turn.answer if turn else self.node.get("answer", "")
        caption = f"第 {index} 轮" if turn else ("已保存的问答" if answer else "已保存的摘录")
        self.info.setText(caption)
        panel = QWidget()
        content = QVBoxLayout(panel)
        content.setContentsMargins(0, 0, 8, 4)
        question = TurnText(ui.accent)
        question.setObjectName("positionQuestion")
        question.display(prompt or self.node["title"])
        content.addWidget(question)
        body = TurnText()
        body.setObjectName("positionAnswer")
        body.display(answer or self.node.get("summary", ""), markdown=bool(answer))
        content.addWidget(body)
        content.addStretch()
        self.scroll.setWidget(panel)
        self.scroll.show()
        self.scroll.verticalScrollBar().setValue(0)
        self.phrase = max((s.strip() for s in prompt.splitlines()), key=len, default="")[:44]
        self.copy.setEnabled(bool(self.phrase))
        self.copy.setToolTip(self.phrase)
        if not self.opened:
            self.hint.setText("未打开外部会话，正在查看本地记录。")
        elif agent == CODEX:
            self.hint.setText("在 Codex 按 Ctrl+F，粘贴定位词。")
        elif agent == DSH:
            self.hint.setText(self.dsh_hint)
        else:
            self.hint.setText("已请求打开来源。")
        if self.current:
            self.viewed.emit(self.current)

    def copy_phrase(self):
        if self.phrase:
            QApplication.clipboard().setText(self.phrase)
            self.hint.setText("已复制。在原会话按 Ctrl+F，再按 Ctrl+V。")

    def stop_reading(self):
        self.end_navigation()
        self.request = None
        if self.reader:
            self.reader.requestInterruption()
            self.reader.wait()

    def shutdown(self):
        self.hide()
        self.stop_reading()
        self.deleteLater()


def show_original(window, agent, turn, note=None):
    dlg = QDialog(window)
    dlg.setWindowTitle(agent + " · 本轮原文")
    dlg.resize(680, 530)
    col = QVBoxLayout(dlg)
    body = TurnText(expanded=True)
    prompt = question_text(turn.question)
    answer = agent + " 的回答\n\n" + turn.answer

    def render(raw):
        if raw:
            body.setPlainText("你的要求\n\n" + prompt + "\n\n" + answer)
        else:
            body.display("### 你的要求\n\n" + prompt + "\n\n### " + answer, markdown=True)
        body.moveCursor(QTextCursor.Start)

    render(False)
    col.addWidget(body)
    actions = QHBoxLayout()
    source = QPushButton("查看源码")
    source.setCheckable(True)
    source.toggled.connect(render)
    source.toggled.connect(lambda raw: source.setText("返回排版" if raw else "查看源码"))
    actions.addWidget(source)
    actions.addStretch()
    if note:
        add = QPushButton("新增笔记")

        def take_note():
            selected = body.selected_source()
            dlg.accept()
            note(selected)

        add.clicked.connect(take_note)
        actions.addWidget(add)
    close = QPushButton("关闭")
    close.clicked.connect(dlg.accept)
    actions.addWidget(close)
    col.addLayout(actions)
    dlg.exec_()
