import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from attention.notes import create_note, excerpt_source, note_text, transcript
from attention.native import Turn
from PyQt5.QtGui import QTextCursor
from PyQt5.QtTest import QTest
from PyQt5.QtCore import Qt
from attention.store import Store
from attention.window import MainWindow, NoteWindow, QApplication, QPushButton, application


def turn(i, **extra):
    return dict(
        project="研究",
        agent="Codex",
        id=str(i),
        title=f"步骤{i}",
        quote=f"问题{i}",
        summary=f"结论{i}",
        thread="01234567-89ab-cdef-0123-456789abcdef",
        turn=f"turn{i}",
        **extra,
    )


class NoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.folder = self.home / "中文 Knowledge"
        self.folder.mkdir()

    def window(self):
        s = self.store = Store(self.home / "test.sqlite3")
        self.addCleanup(s.close)
        s.ingest([turn(1, review="起因"), turn(2, parents=["1"]), turn(3, parents=["2"])])
        w = MainWindow(s)
        self.addCleanup(w.close)
        w.timer.stop()
        w.show()
        self.app.processEvents()
        return w

    def test_selected_formula_stays_latex_in_note(self):
        quote = excerpt_source(turn(1), "![img](file:///no)\n$$\na_i + b_i\n$$\n$![img](x)$")
        self.assertNotIn("![", quote)
        self.assertIn("> $$\n> a_i + b_i\n> $$", quote)
        w = self.window()
        w.note_dir = str(self.folder)
        w.select("Codex:1")
        answer = w.note_fields["Codex:1"][1]
        source = r"$\frac{a_i}{b_i}$"
        answer.display("结果 " + source, markdown=True)
        answer.setTextCursor(answer.document().find("\ufffc"))
        editor = w.new_note("Codex:1")
        self.assertEqual(editor.kind, "sample")
        self.assertIn(source, editor.source)
        self.assertTrue(editor.save())
        text = editor.path.read_text(encoding="utf8")
        self.assertIn(source, text)
        self.assertNotIn("\ufffc", text)

    def test_non_destructive_local_markdown(self):
        rec = turn(1, answer="不能把完整回答一起保存")
        rec.update(title='../CON?:\\*"< bad | >', quote="![图](file:///not-embedded)\n#标题")
        now = datetime(2026, 1, 2, 3, 4)
        body = note_text("sample", rec["title"], "我的思考", excerpt_source(rec), project="A", now=now)
        path = create_note(self.folder, "sample", rec["title"], body, now=now)
        path.write_text("已有内容", encoding="utf8")
        new = create_note(self.folder, "sample", rec["title"], body, now=now)
        self.assertEqual(new.parent, self.folder.resolve() / "sample")
        with self.assertRaises(ValueError):
            create_note(self.folder, "../other", "escape", "content")
        self.assertNotEqual(path, new)
        self.assertEqual(path.read_text(encoding="utf8"), "已有内容")
        self.assertEqual(new.read_text(encoding="utf8"), body)
        self.assertIn("codex://threads/" + rec["thread"], body)
        self.assertIn("turn1", body)
        self.assertNotIn("![图]", body)
        self.assertNotIn(rec["answer"], body)
        self.assertNotRegex(new.name, r'[<>:"/\\|?*]')

    def test_new_note_from_review_and_latest_in_fold(self):
        w = self.window()
        w.operate("fold", ("Codex:1",))
        w.show_review()
        self.assertIn("已折叠", w.latest.text())
        self.assertIn("问题3", w.review.activity.text())
        with patch(
            "attention.window.QFileDialog.getExistingDirectory", return_value=str(self.folder)
        ):
            w.action_layout.itemAt(1).widget().click()
        editor = w.findChild(NoteWindow)
        self.assertIsNotNone(editor)
        self.assertIsNone(editor.path)
        self.assertEqual(editor.kind, "memory")
        self.assertFalse(list(self.folder.iterdir()))
        editor.editor.insertPlainText("我的判断")
        self.store.ingest([turn(4, parents=["3"])])
        w.refresh()
        self.assertIn("问题4", w.review.activity.text())
        self.assertEqual(w.selected, "Codex:1")
        w.review.latest.click()
        self.assertTrue(w.review.isHidden())
        self.assertIn("Codex:4", w.view.rects)
        self.assertEqual(w.selected, "Codex:4")
        self.assertNotIn("已折叠", w.latest.text())
        w.close()
        note = next((self.folder / "memory").glob("*.md")).read_text(encoding="utf8")
        self.assertIn("我的判断", note)
        self.assertNotIn("问题1", note)
        self.assertNotIn("codex://", note)
        self.assertNotIn("问题4", note)
        again = MainWindow(self.store)
        self.addCleanup(again.close)
        self.assertEqual(again.note_dir, str(self.folder))
        nxt = again.new_note("Codex:4")
        self.assertEqual(nxt.root, self.folder.resolve())
        nxt.close()
        self.assertEqual(len(list(self.folder.rglob("*.md"))), 1)

    def test_obsolete_paths_and_external_edits(self):
        w = self.window()
        w.note_dir = str(self.folder / "missing")
        with patch("attention.window.QMessageBox.warning") as warn:
            self.assertIsNone(w.new_note("Codex:1"))
            warn.assert_called_once()
        self.assertFalse(list(self.folder.iterdir()))
        w.note_dir = str(self.folder)
        editor = w.new_note("Codex:1")
        editor.editor.insertPlainText("第一版")
        self.assertTrue(editor.save())
        original = editor.path
        original.write_text("外部改动", encoding="utf8")
        editor.editor.insertPlainText("正在写")
        with patch("attention.window.QMessageBox.information") as info:
            self.assertTrue(editor.save())
            info.assert_called_once()
        self.assertEqual(original.read_text(encoding="utf8"), "外部改动")
        self.assertIn("正在写", editor.path.read_text(encoding="utf8"))
        editor.editor.insertPlainText("追加")
        with patch("attention.window.QSaveFile") as out, patch(
            "attention.window.QMessageBox.warning"
        ):
            out.return_value.open.return_value = False
            self.assertFalse(w.close())
            self.assertTrue(editor.isVisible())
            self.assertIn("追加", editor.editor.toPlainText())
        self.assertTrue(editor.save())
        self.assertIn("追加", editor.path.read_text(encoding="utf8"))

    def test_can_choose_individual_member_and_cancel_folder(self):
        w = self.window()
        w.operate("merge", ("Codex:1", "Codex:2"))
        buttons = [
            b for b in w.scroll.widget().findChildren(QPushButton) if b.accessibleName() == "新增笔记"
        ]
        self.assertEqual(len(buttons), 2)
        with patch("attention.window.QFileDialog.getExistingDirectory", return_value=""):
            buttons[0].click()
        self.assertIsNone(w.findChild(NoteWindow))
        w.note_dir = str(self.folder)
        buttons[1].click()
        editor = w.findChild(NoteWindow)
        editor.tabs["sample"].click()
        self.assertTrue(editor.save())
        self.assertIn("问题2", editor.saved)
        self.assertNotIn("问题1", editor.saved)

    def test_real_selection_default_and_manual_switch(self):
        w = self.window()
        w.note_dir = str(self.folder)
        w.show_board("Codex:1")
        fields = w.note_fields["Codex:1"]
        self.assertEqual(len(fields), 2)
        fields[0].selectAll()
        cursor = fields[1].textCursor()
        cursor.setPosition(0)
        cursor.setPosition(2, QTextCursor.KeepAnchor)
        fields[1].setTextCursor(cursor)
        self.assertFalse(fields[0].textCursor().hasSelection())
        QTest.mouseClick(w.action_layout.itemAt(1).widget(), Qt.LeftButton)
        e = w.findChild(NoteWindow)
        self.assertEqual(e.kind, "sample")
        self.assertIn("结论", e.source)
        self.assertNotIn("结论1", e.source)
        self.assertNotIn("问题1", e.source)
        e.editor.insertPlainText("为什么")
        e.tabs["memory"].click()
        self.assertEqual(e.source, "")
        self.assertTrue(e.preview.isHidden())
        e.tabs["sample"].click()
        e.title.setText("专题笔记")
        self.assertFalse(list(self.folder.iterdir()))
        self.assertTrue(e.save())
        self.assertIn("为什么", e.saved)
        self.assertIn("专题笔记", e.path.name)
        self.assertEqual(e.path.parent.name, "sample")
        self.assertFalse((self.folder / "memory").exists())
        self.assertFalse(e.tabs["dialog"].isEnabled())

    def test_dialog_scoped_to_ready_answers_and_original_review(self):
        w = self.window()
        w.note_dir = str(self.folder)
        self.assertFalse(w.new_note("Codex:1").tabs["dialog"].isEnabled())
        other = turn(5, answer="其他会话")
        other["thread"] = "other"
        self.store.ingest([turn(1, answer="第一轮原文"), turn(2, answer="第二轮原文"), other])
        w.refresh()
        w.operate("fold", ("Codex:1",))
        note = w.new_note("Codex:1")
        note.tabs["dialog"].click()
        self.assertIn("## 起因", note.source)
        self.assertIn("共 2 轮", note.source)
        self.assertNotIn("其他会话", note.source)
        self.assertNotIn("问题3", note.source)
        self.assertLess(note.source.index("第一轮原文"), note.source.index("第二轮原文"))
        self.assertFalse(list(self.folder.iterdir()))
        self.assertTrue(note.save())
        self.assertEqual(note.path.parent.name, "dialog")
        self.assertEqual(len(list(self.folder.rglob("*.md"))), 1)

    def test_native_dialog_is_opt_in_and_preview_only_until_save(self):
        import json

        w = self.window()
        w.note_dir = str(self.folder)
        file = self.home / "log.jsonl"
        thread = turn(1)["thread"]
        rows = [dict(type="session_meta", payload={"id": thread})]
        for number in ("1", "2", "3"):
            for name, fields in [
                ("task_started", {}),
                ("user_message", dict(message="问题" + number)),
                ("agent_message", dict(message="不记录的过程", phase="commentary")),
                ("task_complete", dict(last_agent_message="回答" + number)),
            ]:
                if number == "3" and name == "task_complete":
                    break
                rows.append(
                    dict(type="event_msg", payload=dict(type=name, turn_id=number, **fields))
                )
        file.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")
        w.links[("研究", "Codex", thread)] = file
        note = w.new_note("Codex:1")
        self.assertIsNone(note.reader)
        note.tabs["dialog"].click()
        self.assertTrue(note.reader.wait(4000))
        self.app.processEvents()
        self.assertIn("共 2 轮", note.source)
        self.assertIn("回答2", note.source)
        self.assertNotIn("问题3", note.source)
        self.assertNotIn("不记录的过程", note.source)
        note.close()
        self.assertFalse(list(self.folder.iterdir()))

    def test_dialog_formats_visible_choice_and_fenced_code(self):
        q = '<send_user_message_question_reply>[{"questionItemId":"internal","question":"选哪个？","answer":"第二个"}]</send_user_message_question_reply>'
        body = transcript(turn(1), [Turn("1", q, "` ```![图](file:///x)")])
        self.assertNotIn("internal", body)
        self.assertIn("我的选择　第二个", body)
        self.assertIn("````text", body)
        with self.assertRaises(ValueError):
            transcript(turn(1), [])
