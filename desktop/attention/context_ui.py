"""Editable handoff preview. Reading originals is opt-in and never sends a message."""
import sqlite3
from html import escape

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout,
)

from attention_context import build_context, select_path
from .handoff import new_chat_url
from .native import CODEX, DSH
from .notes import question_text
from .session_ui import ReadTurns


def caption(text, style="sub"):
    item = QLabel()
    item.setObjectName(style)
    item.setTextFormat(Qt.PlainText)
    item.setText(text)
    item.setWordWrap(True)
    item.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return item


class ContextDialog(QDialog):
    def __init__(self, window, uid):
        super().__init__(window)
        self.host = window
        self.uid, self.project = uid, window.name
        self.board, self.links = window.board, window.links.copy()
        self.folder = window.workspace()
        self.choices, self.drafts, self.originals = {}, {}, {}
        self.job = self.active = None
        self.setWindowTitle("交接上下文")
        self.resize(700, 590)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 20, 24, 20)
        box.setSpacing(12)
        box.addWidget(caption("交接上下文", "title"))
        row = QHBoxLayout()
        self.modes = {}
        for key, text in (("current", "仅这一轮"), ("summary", "路径摘要"), ("full", "路径原文")):
            btn = QPushButton(text)
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda _, mode=key: self.refresh(mode))
            self.modes[key] = btn
            row.addWidget(btn)
        row.addStretch()
        self.choose = QPushButton("选择上游")
        self.choose.setAutoDefault(False)
        self.choose.clicked.connect(self.choose_path)
        row.addWidget(self.choose)
        box.addLayout(row)
        self.route = caption("")
        box.addWidget(self.route)
        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName("可编辑的交接背景")
        self.editor.textChanged.connect(self.update_actions)
        box.addWidget(self.editor, 1)
        self.task = QLineEdit()
        self.task.setPlaceholderText("希望接下来做什么？可选，将附在背景之后")
        self.task.textChanged.connect(self.update_actions)
        box.addWidget(self.task)
        self.link = QCheckBox("接入后自动连回此节点（24 小时内，首条消息须一致）")
        self.link.setChecked(True)
        box.addWidget(self.link)
        self.info = caption("")
        box.addWidget(self.info)
        row = QHBoxLayout()
        cancel = QPushButton("取消")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.actions = {}
        for agent, text in ((None, "仅复制"), (DSH, "复制并打开 DSH"), (CODEX, "预填到 Codex")):
            btn = QPushButton(text)
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda _, dest=agent: self.deliver(dest))
            self.actions[agent] = btn
            row.addWidget(btn)
            if agent is None:
                row.addStretch()
        box.addLayout(row)
        self.refresh("summary")

    def choose_path(self):
        path = self.path
        if path.options:
            options = list(path.options)
            names = [f"{i} · {self.host.source_label(k)} · {self.board.nodes[k]['title'][:60]}"
                     for i, k in enumerate(options, 1)]
            names.append("不再往前，当前路径已足够")
            selected, ok = QInputDialog.getItem(
                self, "选择上游", "只纳入其中一条路径", names, 0, False
            )
            if not ok:
                return
            self.choices[path.keys[0]] = (options + [None])[names.index(selected)]
        elif path.cycle:
            options = list(reversed(path.keys))
            names = [f"{i} · {self.board.nodes[k]['title'][:60]}" for i, k in enumerate(options, 1)]
            selected, ok = QInputDialog.getItem(
                self, "截断回环", "从哪一轮开始交接？", names, 0, False
            )
            if not ok:
                return
            self.choices[options[names.index(selected)]] = None
        else:
            self.choices.clear()
        self.refresh(self.mode)

    def refresh(self, mode):
        if self.active:
            self.drafts[self.active] = self.editor.toPlainText()
        self.active = None
        self.mode = mode
        for key, btn in self.modes.items():
            btn.setObjectName("main" if mode == key else "")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.editor.setReadOnly(True)
        self.editor.clear()
        nodes = self.board.nodes
        edges = () if mode == "current" else self.board.edges
        path = self.path = select_path(nodes, edges, self.uid, self.choices if mode != 'current' else None)
        self.choose.setVisible(mode != "current" and bool(path.options or path.cycle or self.choices))
        self.choose.setText("选择上游" if path.options else "选择起点" if path.cycle else "重选路径")
        names = [nodes[k]["title"] for k in path.keys]
        route = names[0][:22] + " → " + names[-1][:22] if len(names) > 1 else names[0][:50]
        self.route.setText(f"{len(names)} 轮  ·  {route}")
        self.route.setToolTip("<p>" + "<br>".join(escape(n) for n in names) + "</p>")
        if path.options or path.cycle:
            self.editor.setPlaceholderText("此处有多个上游，请选择其中一条。" if path.options else
                                           "路径存在回环。请核对路径并截断，或只交接当前轮。")
            self.update_actions()
            return
        key = (mode, path.keys)
        if key in self.drafts:
            return self.show_text(key, self.drafts[key])
        if mode != "summary":
            requests = {}
            for k in path.keys:
                n = nodes[k]
                origin = self.project, n["agent"], n.get("thread")
                if k not in self.originals and n.get("turn") and origin in self.links:
                    requests[k] = (origin, self.links[origin], n["turn"])
            if requests:
                self.editor.setPlaceholderText("正在读取所选问答…")
                self.update_actions()
                if not self.job:
                    self.job = ReadTurns(requests)
                    self.job.finished.connect(self.loaded)
                    self.job.start()
                return
        try:
            text = build_context(nodes, edges, self.uid, mode, self.choices,
                                 self.originals, self.project)
        except ValueError as exc:
            self.editor.setPlaceholderText(str(exc))
            self.update_actions()
            return
        self.show_text(key, text)

    def loaded(self):
        if not self.job:
            return
        job, self.job = self.job, None
        job.deleteLater()
        for k in job.requests:
            t = job.result.get(k)
            self.originals[k] = (question_text(t.question), t.answer) if t else ("", "")
        if not self.active:
            self.refresh(self.mode)

    def show_text(self, key, text):
        self.active = key
        self.editor.setReadOnly(False)
        self.editor.setPlaceholderText("请填写要交接的背景")
        self.editor.setPlainText(text)
        self.update_actions()

    def payload(self):
        task = self.task.text().strip()
        return self.editor.toPlainText().strip() + ("\n\n本次任务\n" + task if task else "")

    def update_actions(self):
        ready = bool(self.active and self.editor.toPlainText().strip())
        for agent, btn in self.actions.items():
            btn.setEnabled(ready and (not agent or not self.host.launch))
        text = self.payload()
        # Keep long prompts out of OS deep links. Re-evaluate after choosing a folder.
        try:
            self.prefill = bool(self.folder and len(text) <= 1800 and
                                len(new_chat_url(self.folder, text)) <= 1800)
        except (OSError, ValueError):
            self.prefill = False
        self.actions[CODEX].setText("预填到 Codex" if self.prefill else "复制并打开 Codex")
        self.link.setEnabled(ready and not self.host.launch)
        hint = "已有新会话等待接入，当前可仅复制。" if self.host.launch else (
            "预填经过系统链接，复制会写入剪贴板。请先移除敏感信息。"
            if self.prefill else "复制会写入剪贴板，请先移除敏感信息，再到目标应用粘贴。"
        )
        self.info.setText(f"{len(text)} 字  ·  {hint}不会自动发送。")

    def deliver(self, agent):
        if not self.active or not self.editor.toPlainText().strip():
            return
        text = self.payload()
        if not agent:
            QApplication.clipboard().setText(text)
            self.host.notice("交接内容已复制，可粘贴到任意应用。")
            self.accept()
            return
        if self.host.launch or self.project != self.host.name:
            self.info.setText("项目已切换或有会话等待接入，请先完成上次操作。")
            return
        copy = agent != CODEX or not self.prefill
        if agent == CODEX:
            folder = self.folder or self.host.choose_folder()
            if not folder:
                return
            opened = self.host.open_codex_chat(folder, "" if copy else text)
        else:
            opened = self.host.new_dsh_chat()
        if not opened:
            self.info.setText(self.host.tip.text() + " 可选择「仅复制」。")
            return
        if copy:
            QApplication.clipboard().setText(text)
        hint = "已复制，请在目标应用粘贴并发送。" if copy else "请在 Codex 核对预填内容并发送。"
        source = self.uid if self.link.isChecked() else None
        try:
            pending = self.host.store.expect_context(self.project, agent, source, text)
            if source and not pending:
                hint += " 多个起点的草稿相同，请手动连线。"
        except sqlite3.Error:
            hint += " 无法更新自动关联设置，请核对连线。"
        if self.host.launch:
            hint += " 发出后回到看板确认接入。"
        self.host.notice(hint)
        self.accept()

    def done(self, result):
        if self.job:
            self.job.finished.disconnect(self.loaded)
            self.job.requestInterruption()
            self.job.wait()
            self.job = None
        super().done(result)
