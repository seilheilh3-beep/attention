"""Test native chat handoff without opening Codex, sending messages or reading real logs."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from attention import Store
from attention.discovery import enable, watches
from attention.follow import follow, sources
from attention.handoff import project_folder
from attention.native import CODEX, DSH
from attention.window import MainWindow, QApplication, application


def lines(*records):
    return "".join(json.dumps(r) + "\n" for r in records).encode()


def event(tag, tid="turn1", **data):
    return {"type": "event_msg", "payload": dict(type=tag, turn_id=tid, **data)}


class Handoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.folder = self.home / "测试 & demo #1 + 100%"
        self.folder.mkdir()
        self.logs = self.home / "sessions"
        self.logs.mkdir()
        self.dsh_home = self.home / "dsh"
        self.dsh_home.mkdir()
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(self.home), "DSH_HOME": str(self.dsh_home)}))
        self.open = self.enterContext(
            patch("attention.window.QDesktopServices.openUrl", return_value=True)
        )
        self.store = Store(self.home / "board.db")
        self.addCleanup(self.store.close)
        self.store.create("P")
        self.store.create("Q")
        self.old, self.old_path = self.log()
        self.finish_turn(self.old_path)
        follow(self.store, "P", self.old_path)
        self.w = MainWindow(self.store)
        self.addCleanup(self.w.close)
        self.w.timer.stop()
        self.w.show()
        self.app.processEvents()

    def log(self, folder=None, source="vscode", origin="Codex Desktop"):
        tid = str(uuid4())
        when = datetime.now(timezone.utc)
        path = self.logs / f"rollout-{when:%Y-%m-%dT%H-%M-%S}-{tid}.jsonl"
        path.write_bytes(
            lines(
                dict(
                    type="session_meta",
                    payload=dict(
                        id=tid,
                        source=source,
                        originator=origin,
                        cwd=str(folder or self.folder),
                        timestamp=when.isoformat(),
                    ),
                ),
                event("task_started"),
                event("user_message", message="问题一"),
            )
        )
        return tid, path

    def finish_turn(self, path):
        with path.open("ab") as f:
            f.write(lines(event("task_complete", last_agent_message="得到结论。更多内容。")))

    def tick(self):
        self.w.refresh()
        job = self.w.poll
        if job:
            self.assertTrue(job.wait(5000))
        for _ in range(3):
            self.app.processEvents()

    def pick_once(self, path):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest

        w = self.w
        QTest.mouseClick(w.workspace_button, Qt.LeftButton)
        self.app.processEvents()
        menu = w.workspace_menu
        self.assertTrue(menu.isVisible())
        action = menu.actions()[-1]
        self.assertIn("仅本次", action.text())
        with patch(
            "attention.window.QFileDialog.getExistingDirectory", return_value=str(path)
        ) as choose:
            QTest.mouseClick(menu, Qt.LeftButton, pos=menu.actionGeometry(action).center())
            choose.assert_called_once()
        self.app.processEvents()

    def opened_path(self):
        return parse_qs(urlsplit(bytes(self.open.call_args.args[0].toEncoded()).decode()).query)[
            "path"
        ][0]

    def test_one_off_while_watching_keeps_both_streams_separate(self):
        w = self.w
        enable(self.store, "P", self.folder)
        w.refresh(False)
        before = watches(self.store)
        other = self.home / "临时 # 文件夹 & 100%"
        other.mkdir()
        self.log(other)  # Existing conversations in the new directory are not candidates.
        self.pick_once(other)
        self.assertEqual(self.opened_path(), str(other.resolve()))
        self.assertTrue(w.launch.one_off)
        self.assertTrue(w.connect_bar.isVisible())
        self.assertFalse(w.workspace_button.isEnabled())
        self.assertEqual(w.workspace(), self.folder.resolve())
        self.assertIn(str(other.resolve()), w.connect_hint.toolTip())
        self.assertEqual(watches(self.store), before)
        self.assertFalse(w.pref.contains("workspace/" + w.name.encode().hex()))
        self.log(self.home)
        tid, path = self.log(other)
        self.log(other, source="exec", origin="codex_exec")
        regular, same_path = self.log(self.folder)
        self.finish_turn(same_path)
        self.tick()
        self.assertIn(("P", CODEX, regular), sources(self.store))
        self.assertEqual(w.choices.count(), 1)
        self.assertEqual(w.choices.currentData(), (tid, path))
        self.assertNotIn(("P", CODEX, tid), sources(self.store))
        w.confirm.click()
        self.assertTrue(w.workspace_button.isEnabled())
        self.assertEqual(self.store.one_off_threads("P"), {tid})
        self.assertIn(("P", CODEX, tid), sources(self.store))
        self.finish_turn(path)
        self.tick()
        self.assertEqual(w.selected, "Codex:" + tid + "#turn1")
        _, other_path = self.log(other)
        self.finish_turn(other_path)
        self.tick()
        self.assertEqual(len(sources(self.store, "P")), 3)
        self.assertEqual(watches(self.store), before)
        w.new_chat_button.click()
        self.assertEqual(self.opened_path(), str(self.folder.resolve()))
        self.assertIsNone(w.launch)
        self.assertEqual(self.open.call_count, 2)

    def test_one_off_preserves_inferred_or_unset_default_after_restart(self):
        w = self.w
        for project, default in (("Q", None), ("P", self.folder.resolve())):
            w.open_project(project)
            self.assertEqual(w.workspace(), default)
            self.pick_once(self.home)
            tid, path = self.log(self.home)
            self.finish_turn(path)
            self.tick()
            w.confirm.click()
            self.assertEqual(w.workspace(), default)
            self.assertEqual(self.store.one_off_threads(project), {tid})
        reopened = Store(self.store.path)
        self.addCleanup(reopened.close)
        win = MainWindow(reopened)
        self.addCleanup(win.close)
        win.timer.stop()
        win.open_project("P")
        self.assertEqual(win.workspace(), self.folder.resolve())
        win.open_project("Q")
        self.assertIsNone(win.workspace())

    def test_cancel_failed_link_or_same_directory_never_changes_watch(self):
        w = self.w
        enable(self.store, "P", self.folder)
        w.refresh(False)
        before = watches(self.store)
        self.pick_once("")
        self.open.assert_not_called()
        self.pick_once(self.folder)
        self.assertIsNone(w.launch)
        self.assertEqual(self.opened_path(), str(self.folder.resolve()))
        self.open.return_value = False
        self.pick_once(self.home)
        self.assertIsNone(w.launch)
        self.assertTrue(w.workspace_button.isEnabled())
        self.open.return_value = True
        self.pick_once(self.home)
        self.log(self.home)
        self.tick()
        w.cancel_launch()
        self.assertEqual(w.workspace(), self.folder.resolve())
        self.assertEqual(watches(self.store), before)
        self.assertFalse(self.store.one_off_threads("P"))
        self.assertEqual(len(sources(self.store)), 1)

    def test_other_project_watch_does_not_replace_one_off_confirmation(self):
        w = self.w
        enable(self.store, "P", self.folder)
        w.refresh(False)
        self.pick_once(self.home)
        enable(self.store, "Q", self.home)
        w.refresh(False)
        self.assertIsNotNone(w.launch)
        tid, path = self.log(self.home)
        self.finish_turn(path)
        self.tick()
        self.assertIn(("Q", CODEX, tid), sources(self.store))
        self.assertNotIn(("P", CODEX, tid), sources(self.store))
        self.assertEqual(w.choices.currentData(), (tid, path))
        w.confirm.click()
        self.assertIn(("P", CODEX, tid), sources(self.store))
        self.assertEqual(w.workspace(), self.folder.resolve())
        self.pick_once(self.home)
        w.open_project("Q")
        self.assertIsNone(w.launch)
        self.assertTrue(w.workspace_button.isEnabled())
        self.assertEqual(w.workspace(), self.home.resolve())
        self.assertEqual(self.store.one_off_threads("P"), {tid})

    def test_launch_exact_project_and_wait_for_confirmation(self):
        w = self.w
        self.assertFalse(hasattr(w, "composer"))
        w.new_chat_button.click()
        self.assertTrue(w.connect_bar.isVisible())
        self.assertEqual(1, self.open.call_count)
        url = urlsplit(bytes(self.open.call_args.args[0].toEncoded()).decode())
        self.assertEqual((url.scheme, url.netloc, url.path), ("codex", "threads", "/new"))
        self.assertEqual(parse_qs(url.query), {"path": [str(self.folder.resolve())]})
        self.log(self.home)
        self.log(source="exec", origin="codex_exec")
        self.log(source={"subagent": "other"})
        self.log(origin="Code Extension")
        tid, path = self.log()
        self.tick()
        self.assertEqual(1, w.choices.count())
        self.assertEqual((tid, path), w.choices.currentData())
        self.assertEqual(len(sources(self.store)), 1)
        w.confirm.click()
        self.assertFalse(w.connect_bar.isVisible())
        self.assertIn(("P", CODEX, tid), sources(self.store))
        self.assertEqual(len(w.board.nodes), 1)
        self.finish_turn(path)
        self.tick()
        self.assertEqual(w.selected, "Codex:" + tid + "#turn1")
        self.assertEqual(len(w.view.g.roots), 2)
        self.assertEqual(w.board.nodes[w.selected]["quote"], "问题一")
        with path.open("ab") as f:
            f.write(
                lines(
                    event("task_started", "turn2"),
                    event("user_message", "turn2", message="追问"),
                    event("task_complete", "turn2", last_agent_message="第二轮回答。"),
                )
            )
        self.tick()
        self.assertEqual(len(w.board.nodes), 3)
        self.assertEqual(w.board.edges, [("Codex:" + tid + "#turn1", "Codex:" + tid + "#turn2")])
        self.assertEqual(1, self.open.call_count)

    def test_dsh_opens_an_empty_chat_and_only_follows_its_receipt(self):
        from test_dsh_bridge import write_log, PARENT, CHILD

        w = self.w
        w.resize(910, 590)
        w.unread_button.setText("99 条未读")
        w.unread_button.show()
        self.app.processEvents()
        self.assertTrue(w.dsh_chat_button.isVisible())
        self.assertTrue(w.new_chat_button.isVisible())
        for button in (w.dsh_chat_button, w.new_chat_button):
            self.assertGreaterEqual(button.width(), button.sizeHint().width())
        self.assertFalse(w.dsh_chat_button.geometry().intersects(w.new_chat_button.geometry()))
        sessions = self.dsh_home / "sessions" / "test"
        path = sessions / PARENT / "session.v4.jsonl"
        write_log(path, "")  # DSH may resume its existing blank draft.
        w.dsh_chat_button.click()
        self.assertEqual(self.open.call_args.args[0].toString(), "dsh://open")
        req = w.launch
        payload = json.loads(req.path.read_text("ascii"))
        self.assertEqual(set(payload), {"token", "expires", "action"})
        self.assertEqual(payload["action"], "new")
        self.assertFalse(w.new_chat_button.isEnabled())
        self.assertFalse(w.dsh_chat_button.isEnabled())
        write_log(sessions / CHILD / "session.v4.jsonl", "B")
        req.ack.write_text("wrong:" + CHILD, encoding="ascii")
        enable(self.store, "P", self.folder)
        self.tick()
        self.assertEqual(w.choices.count(), 0)
        self.assertIs(w.launch, req)
        req.ack.write_text(req.token + ":" + PARENT, encoding="ascii")
        self.tick()
        self.assertEqual(w.choices.count(), 1)
        self.assertEqual(w.choices.currentData(), (PARENT, path.resolve()))
        self.assertNotIn(("P", DSH, PARENT), sources(self.store))
        self.assertFalse(req.path.exists() or req.ack.exists())
        w.confirm.click()
        self.assertIn(("P", DSH, PARENT), sources(self.store))
        self.assertNotIn(("P", DSH, CHILD), sources(self.store))
        self.assertTrue(w.dsh_chat_button.isEnabled())
        self.assertTrue(w.new_chat_button.isEnabled())
        write_log(path, "A")
        self.tick()
        self.assertEqual(w.selected, f"{DSH}:{PARENT}#1")
        self.assertEqual(self.open.call_count, 1)

    def test_dsh_failure_cancel_timeout_and_stale_header(self):
        from test_dsh_bridge import write_log, PARENT

        w = self.w
        self.open.return_value = False
        w.dsh_chat_button.click()
        self.assertIsNone(w.launch)
        self.assertFalse((self.dsh_home / "attention-open.json").exists())
        self.open.return_value = True
        w.dsh_chat_button.click()
        first = w.launch
        w.cancel_launch()
        self.assertFalse(first.path.exists())
        w.dsh_chat_button.click()
        w.launch.expires = 0
        self.tick()
        self.assertIsNone(w.launch)
        self.assertIn("插件", w.tip.text())
        w.dsh_chat_button.click()
        req = w.launch
        req.ack.write_text(req.token + ":" + PARENT, encoding="ascii")
        self.tick()
        self.assertEqual(w.choices.count(), 0)
        path = self.dsh_home / "sessions" / "w" / PARENT / "session.v4.jsonl"
        write_log(path, "A")
        self.tick()
        self.assertEqual(w.choices.count(), 1)
        write_log(path, "A", inherited=True)
        w.confirm.click()
        self.assertNotIn(("P", DSH, PARENT), sources(self.store))
        w.open_project("Q")
        self.assertIsNone(w.launch)

    def test_prefill_is_optional_and_no_auto_send(self):
        question = "a+b & 中文 / #100% ?\n再问"
        self.w.new_chat(question)
        url = urlsplit(bytes(self.open.call_args.args[0].toEncoded()).decode())
        self.assertEqual(parse_qs(url.query)["prompt"], [question])
        self.assertNotIn(question, self.w.board.dump())
        self.w.cancel_launch()
        self.open.return_value = False
        self.w.new_chat()
        self.assertIsNone(self.w.launch)
        self.assertTrue(self.w.new_chat_button.isEnabled())
        self.assertIn("无法打开", self.w.tip.text())

    def test_multiple_sessions_recheck_then_attach_only_chosen_one(self):
        w = self.w
        w.new_chat()
        a, first = self.log()
        b, second = self.log()
        self.finish_turn(first)
        self.finish_turn(second)
        self.tick()
        self.assertEqual(w.choices.count(), 2)
        self.assertEqual(w.choices.currentIndex(), -1)
        self.assertFalse(w.confirm.isEnabled())
        for i in range(2):
            if w.choices.itemData(i)[0] == b:
                w.choices.setCurrentIndex(i)
        self.tick()
        self.assertEqual(w.choices.currentData()[0], b)
        self.assertTrue(w.confirm.isEnabled())
        second.write_bytes(first.read_bytes())
        w.confirm.click()
        self.assertEqual(len(sources(self.store)), 1)
        self.tick()
        self.assertEqual(w.choices.currentData()[0], a)
        w.confirm.click()
        self.assertEqual(len(sources(self.store)), 2)
        self.assertEqual(w.selected, "Codex:" + a + "#turn1")

    def test_no_inferred_project_on_switch_or_cancellation(self):
        w = self.w
        w.new_chat()
        self.log()
        w.refresh()
        w.open_project("Q")
        self.tick()
        self.assertIsNone(w.launch)
        self.assertFalse(w.connect_bar.isVisible())
        self.assertFalse(sources(self.store, "Q"))
        with patch("attention.window.QFileDialog.getExistingDirectory", return_value=""):
            w.new_chat()
        self.assertEqual(self.open.call_count, 1)
        with patch(
            "attention.window.QFileDialog.getExistingDirectory", return_value=str(self.home)
        ):
            w.new_chat()
        self.assertEqual(w.launch.folder, self.home.resolve())
        w.launch.deadline = 0
        w.refresh()
        self.assertIsNone(w.launch)
        self.assertFalse(sources(self.store, "Q"))

    def test_legacy_answer_and_native_link_survive(self):
        tid = str(uuid4())
        self.store.ingest(
            [
                dict(
                    project="P",
                    agent=CODEX,
                    thread=tid,
                    turn="old",
                    id=tid + "#old",
                    title="旧提问",
                    quote="旧提问",
                    answer="旧回答",
                )
            ]
        )
        self.w.open_project("P")
        self.w.jump_latest()
        self.assertEqual(self.w.board.nodes[self.w.selected]["answer"], "旧回答")
        current = self.w.action_layout.itemAt(0).widget()
        self.assertEqual(current.text().strip(), "回到 Codex 会话")
        current.click()
        self.assertEqual(self.open.call_args.args[0].toString(), "codex://threads/" + tid)
        _, other = self.log(self.home)
        follow(self.store, "P", other)
        self.assertIsNone(project_folder(sources(self.store), "P"))

    def test_partial_log_is_retried_and_cancel_does_not_follow(self):
        self.w.new_chat()
        tid, path = self.log()
        contents = path.read_bytes()
        path.write_bytes(contents[:36])
        self.tick()
        self.assertEqual(self.w.choices.count(), 0)
        path.write_bytes(contents)
        self.tick()
        self.assertEqual(self.w.choices.currentData()[0], tid)
        self.w.cancel_launch()
        self.finish_turn(path)
        self.tick()
        self.assertEqual(len(sources(self.store)), 1)
        self.assertEqual(len(self.w.board.nodes), 1)
