"""All file writes stay in a temporary directory. No external agents or local chat history."""
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import zstandard

from attention import Store
from attention.follow import follow, reconnect, sync, sync_all, stop, sources, pending
from attention.native import CODEX, DSH, read_turns

THREAD = "12345678-1234-1234-1234-123456789abc"
META = dict(type="session_meta", payload=dict(id=THREAD, cwd="/sample"))
HEAD = dict(type="session", version=4, id="session-" + THREAD)


def encode(records):
    return b"".join(json.dumps(row, ensure_ascii=False).encode() + b"\n" for row in records)


def ev(tag, turn="1", **kw):
    return dict(type="event_msg", payload=dict(type=tag, turn_id=turn, **kw))


def codex(i):
    return [
        ev("task_started", i),
        dict(
            type="response_item",
            payload=dict(
                type="message", role="user", content=[dict(type="input_text", text="附加背景")]
            ),
        ),
        ev(
            "item_completed",
            i,
            item=dict(type="UserMessage", content=[dict(type="text", text="问题" + i)]),
        ),
        ev(
            "item_completed",
            i,
            item=dict(
                type="AgentMessage", phase="commentary", content=[dict(type="Text", text="过程说明")]
            ),
        ),
        dict(type="response_item", payload=dict(type="function_call_output", output="工具输出")),
        ev("task_complete", i, last_agent_message="**第一句**。未保存的第二句。"),
    ]


def dsh(i, status="completed"):
    return [
        dict(type="turn/start", data=dict(turn=i)),
        dict(type="user/message", data=dict(source=dict(kind="time-context"), content="系统环境")),
        dict(
            type="user/message",
            data=dict(source=dict(kind="user"), content=[dict(type="text", text="提问")]),
        ),
        dict(
            type="assistant/message",
            data=dict(
                turn=i,
                message=dict(
                    content=[
                        dict(type="reasoning", text="中间内容"),
                        dict(type="tool-call", name="test"),
                    ]
                ),
            ),
        ),
        dict(
            type="tool/result",
            data=dict(turn=i, message=dict(content=[dict(type="text", text="工具结果")])),
        ),
        dict(
            type="assistant/message",
            data=dict(turn=i, message=dict(content=[dict(type="text", text="结果。具体说明。")])),
        ),
        dict(type="turn/end", data=dict(turn=i, reason=dict(kind=status))),
    ]


class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from attention.window import QApplication, application

        cls.app = QApplication.instance() or application()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.src = self.home / ("rollout-" + THREAD + ".jsonl")
        self.src.write_bytes(encode([META] + codex("1")))
        self.db = self.home / "test.db"
        self.store = Store(self.db)
        self.addCleanup(self.store.close)

    def test_unregistered_log_does_not_default_to_dsh(self):
        from attention import native

        with self.assertRaises(ValueError):
            native.discover("Unknown")
        with self.assertRaises(ValueError):
            list(native.completed(dsh(1), "Unknown"))
        with patch.dict(native._readers):
            native.register_log("Ambiguous", native._readers[DSH])
            with self.assertRaises(ValueError):
                native.header(json.dumps(HEAD))

    def test_third_agent_reuses_follow_without_inheriting_native_actions(self):
        from attention import native
        from attention.session_ui import Picker
        from attention.window import Combo, MainWindow, QPushButton

        def identify(obj):
            if obj.get("format") == "sample":
                return obj["chat"], ""

        def decode(events):
            for event in events:
                yield native.Turn(event["id"], event["question"], event["reply"])

        path = self.home / "sample.jsonl"
        row = dict(id="1", question="开始吗？", reply="第一步。")
        path.write_bytes(encode([dict(format="sample", chat=THREAD), row]))
        with patch.dict(native._readers):
            reader = native.LogReader(lambda: self.home, "sample.jsonl", identify, decode)
            native.register_log("Sample", reader)
            with self.assertRaises(ValueError):
                native.register_log("Sample", reader)
            follow(self.store, "P", self.src)
            key, added = follow(self.store, "P", path)
            self.assertEqual((key, added), (("P", "Sample", THREAD), 1))
            with path.open("ab") as log:
                log.write(encode([dict(row, id="2", reply="第二步。")]))
            self.assertEqual(sync(self.store, key), 1)
            self.assertEqual(sync(self.store, key), 0)
            w = MainWindow(self.store)
            self.addCleanup(w.close)
            w.timer.stop()
            picker = Picker(w, Combo)
            picker.agent.setCurrentText("Sample")
            self.assertEqual(picker.list.count(), 1)
            picker.close()
            first, second = ["Sample:" + THREAD + "#" + n for n in ("1", "2")]
            self.assertEqual(len(w.board.nodes), 3)
            self.assertEqual(w.board.edges, [(first, second)])
            self.assertEqual(w.board.relation(first, second), "next")
            self.assertEqual(w.unread, [second])
            w.select(second)
            self.assertFalse(any("回到 DSH" in b.text() for b in w.findChildren(QPushButton)))
            with patch("attention.window.QDesktopServices.openUrl") as launch:
                w.jump_to_turn(second)
                launch.assert_not_called()
                self.assertEqual(w.location.origin, key)
            w.close()

    def test_reconnect_single_existing_exec_stream_preserves_old_board(self):
        logdir = self.home / "sessions"
        logdir.mkdir()
        path = logdir / self.src.name
        meta = dict(
            type="session_meta",
            payload=dict(id=THREAD, cwd="/unwatched", source="exec", originator="codex_exec"),
        )
        path.write_bytes(encode([meta] + codex("1") + codex("2") + codex("3")))
        other = "99999999-1234-1234-1234-123456789abc"
        (logdir / ("rollout-" + other + ".jsonl")).write_bytes(
            encode([dict(type="session_meta", payload=dict(id=other))] + codex("4"))
        )
        first = next(read_turns(path, CODEX, THREAD))[0].record("P", CODEX, THREAD, None)
        first.update(title="旧标题", answer="旧记录")
        self.store.ingest([first])
        board, rev = self.store.load("P")
        uid = next(iter(board.nodes))
        board.fold(uid)
        self.store.save("P", board, rev)
        key = ("P", CODEX, THREAD)
        with patch.dict(os.environ, {"CODEX_HOME": str(self.home)}):
            self.assertEqual(reconnect(self.store, "P", uid), (key, 2))
            self.assertEqual(reconnect(self.store, "P", uid), (key, 0))
            self.assertEqual(sources(self.store), {key: path.resolve()})
            after, _ = self.store.load("P")
            self.assertEqual(after.nodes[uid], board.nodes[uid])
            a, b, c = after.nodes
            self.assertEqual(after.edges, [(a, b), (b, c)])
            self.assertEqual(after.folded, board.folded)
            self.assertEqual(self.store.unread("P"), {b, c})
            with path.open("ab") as f:
                f.write(encode(codex("4")))
            self.assertEqual(sync_all(self.store), ({key: 1}, []))
            self.assertEqual(len(self.store.load("P")[0].nodes), 4)
            stop(self.store, key)
            self.assertEqual(sync_all(self.store), ({}, []))
            self.assertFalse(sources(self.store))
            path.write_bytes(encode([meta] + codex("9")))
            with self.assertRaises(ValueError):
                reconnect(self.store, "P", uid)
            self.assertFalse(sources(self.store))
            self.assertEqual(len(self.store.load("P")[0].nodes), 4)

    def test_append_and_restart(self):
        key, n = follow(self.store, "P", self.src)
        self.assertEqual(n, 1)
        board, rev = self.store.load("P")
        one = next(iter(board.nodes))
        record = board.nodes[one]
        self.assertEqual((record["quote"], record["summary"]), ("问题1", "第一句。"))
        self.assertNotIn("未保存", board.dump())
        record["title"] = "人工标题"
        self.store.save("P", board, rev)
        with self.src.open("ab") as f:
            f.write(encode([ev("task_started", "x"), ev("turn_aborted", "x")] + codex("2"))[:-8])
        self.assertEqual(sync(self.store, key), 0)
        with self.src.open("ab") as f:
            f.write(encode(codex("2"))[-8:])
        other = Store(self.db)
        self.addCleanup(other.close)
        self.assertTrue(pending(other))
        self.assertEqual(sync_all(other), ({key: 1}, []))
        self.assertFalse(pending(other))
        self.assertEqual(sync(self.store, key), 0)
        board, rev = other.load("P")
        self.assertEqual(len(board.nodes), 2)
        self.assertEqual(board.nodes[one]["title"], "人工标题")
        self.assertEqual(board.edges, [(one, "Codex:" + THREAD + "#2")])
        board.cut(board.edges[0])
        other.save("P", board, rev)
        stop(other, key)
        self.assertFalse(sources(self.store))
        follow(other, "P", self.src)
        self.assertEqual(other.load("P")[0].edges, [])
        self.assertEqual(other.load("P")[0].nodes[one]["title"], "人工标题")

    def test_deepseek_multiframe_and_status(self):
        other = self.home / "session.v4.jsonl.zstd"
        compress = zstandard.ZstdCompressor().compress
        other.write_bytes(
            compress(encode([HEAD]))
            + compress(encode(dsh(0) + dsh(1, "aborted") + dsh(2, "error")))
        )
        key, count = follow(self.store, "P", other)
        self.assertEqual(count, 1)
        with other.open("ab") as f:
            f.write(compress(encode(dsh(3))))
        self.assertEqual(sync(self.store, key), 1)
        turn, offset = next(read_turns(other, DSH, HEAD["id"]))
        self.assertEqual((turn.question, turn.answer, offset), ("提问", "结果。具体说明。", 0))
        follow(self.store, "P", self.src)
        b, _ = self.store.load("P")
        self.assertEqual((len(b.nodes), len(b.graph().roots), len(b.edges)), (3, 2, 1))
        self.assertNotIn("工具结果", b.dump())
        self.assertNotIn("系统环境", b.dump())

    def test_manual_undo_does_not_break_future_rounds(self):
        key, _ = follow(self.store, "P", self.src)
        with self.src.open("ab") as f:
            f.write(encode(codex("2")))
        sync(self.store, key)
        self.store.step("P", self.store.projects()["P"], -1)
        with self.src.open("ab") as f:
            f.write(encode(codex("3")))
        self.assertEqual(sync(self.store, key), 1)
        b, _ = self.store.load("P")
        self.assertEqual([n["turn"] for n in b.nodes.values()], ["1", "3"])
        self.assertEqual(len(b.edges), 1)

    def test_compression_rotation_and_identity(self):
        key, n = follow(self.store, "P", self.src)
        compressed = self.src.with_suffix(".jsonl.zst")
        compressed.write_bytes(
            zstandard.ZstdCompressor().compress(self.src.read_bytes() + encode(codex("2")))
        )
        self.src.unlink()
        self.assertEqual(sync(self.store, key), 1)
        self.assertEqual(sources(self.store)[key], compressed.resolve())
        compressed.write_bytes(
            encode([dict(type="session_meta", payload=dict(id="other"))] + codex("3"))
        )
        with self.assertRaises(ValueError):
            sync(self.store, key)
        self.assertEqual(len(self.store.export("P")), 2)

    def test_no_finished_turn_and_bad_log(self):
        self.src.write_bytes(encode([META] + codex("1")[:-1]))
        key, n = follow(self.store, "P", self.src)
        self.assertEqual((n, self.store.export("P")), (0, []))
        with self.src.open("ab") as f:
            f.write(b"{oops}\n")
        self.assertTrue(sync_all(self.store)[1])
        self.assertEqual(self.store.export("P"), [])
        self.assertEqual(list(sources(self.store)), [key])

    def test_inspector_selection_and_missing_log(self):
        from attention.window import application, QApplication, MainWindow, QLabel, TurnText
        from PyQt5.QtCore import Qt, QEvent
        from PyQt5.QtGui import QMouseEvent
        from PyQt5.QtTest import QTest

        app = QApplication.instance() or application()
        second = codex("2")
        second[-1]["payload"]["last_agent_message"] = "已经完成。\n" + "很长的回答。\n\n" * 90 + "结束标记"
        self.src.write_bytes(encode([META] + codex("1") + second))
        follow(self.store, "P", self.src)
        w = MainWindow(self.store)
        w.timer.stop()
        self.addCleanup(w.close)
        w.show()
        view = w.view
        one, two = list(w.board.nodes)

        def finish():
            for _ in range(4):
                if w.reader:
                    self.assertTrue(w.reader.wait(3000))
                app.processEvents()
            self.assertIsNone(w.reader)
            QTest.qWait(20)

        def answer():
            return w.scroll.widget().findChild(TurnText, "answerText").toPlainText()

        # Switch while a queued response is outstanding.
        w.select(one)
        finish()
        self.assertEqual(answer(), "第一句。未保存的第二句。")
        self.assertEqual(w.scroll.widget().findChild(TurnText, "questionText").toPlainText(), "问题1")
        inline = TurnText()
        inline.display("![界面截图](file:///fake.png)", markdown=True)
        self.assertIn("界面截图", inline.toPlainText())
        self.assertNotIn("\ufffc", inline.toPlainText())
        inline.close()
        self.assertNotIn("未保存", w.board.dump())
        pos = view.trans.map(view.rects[one].center()).toPoint()
        event = QMouseEvent(QEvent.MouseMove, pos, Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        app.sendEvent(view, event)
        QTest.qWait(215)
        self.assertEqual(view.preview, one)
        box, text = view.preview_geometry(one)
        self.assertEqual(text, "第一句。")
        self.assertTrue(view.rect().contains(box.toRect()))
        app.sendEvent(view, QEvent(QEvent.Leave))
        self.assertIsNone(view.preview)
        QTest.mouseClick(
            view, Qt.LeftButton, pos=view.trans.map(view.rects[two].center()).toPoint()
        )
        finish()
        self.assertTrue(answer().endswith("结束标记"))
        self.assertGreater(w.scroll.verticalScrollBar().maximum(), 0)
        self.src.unlink()
        w.select(one)
        finish()
        self.assertEqual(answer(), "第一句。")
        self.assertTrue(any("原文暂时不可用" in label.text() for label in w.scroll.findChildren(QLabel)))
        self.assertEqual(w.scroll.verticalScrollBar().value(), 0)
        w.close()

    def test_merged_sources_read_independently(self):
        from attention.window import application, QApplication, MainWindow, TurnText

        app = QApplication.instance() or application()
        other = self.home / "session.v4.jsonl.zstd"
        other.write_bytes(zstandard.ZstdCompressor().compress(encode([HEAD] + dsh(1))))
        follow(self.store, "P", self.src)
        follow(self.store, "P", other)
        b, rev = self.store.load("P")
        a, c = list(b.nodes)
        b.merge(a, c)
        self.store.save("P", b, rev)
        w = MainWindow(self.store)
        self.addCleanup(w.close)
        w.show()
        self.assertTrue(w.reader.wait(3000))
        app.processEvents()
        self.assertIn("合并了 2 项", w.view.overview(a))
        answers = [body.toPlainText() for body in w.scroll.findChildren(TurnText, "answerText")]
        self.assertEqual(answers, ["第一句。未保存的第二句。", "结果。具体说明。"])
        w.close()

    def test_double_click_opens_exact_turn_and_handles_repeated_questions(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from attention.window import MainWindow, application, QApplication, TurnText

        app = QApplication.instance() or application()
        second = codex("2")
        second[2]["payload"]["item"]["content"][0]["text"] = "问题1"
        second[-1]["payload"]["last_agent_message"] = "另一轮回答。第二部分。"
        self.src.write_bytes(encode([META] + codex("1") + second + codex("3")))
        follow(self.store, "P", self.src)
        w = MainWindow(self.store)
        self.addCleanup(w.close)
        w.timer.stop()
        w.show()
        app.processEvents()
        one, two, three = w.board.nodes
        view = w.view
        before = w.board.dump()

        def pos(key):
            return view.trans.map(view.rects[key].center()).toPoint()

        def finish():
            for _ in range(4):
                if w.location.reader:
                    self.assertTrue(w.location.reader.wait(3000))
                app.processEvents()
            self.assertIsNone(w.location.reader)
            return w.location.scroll.widget().findChild(TurnText, "positionAnswer").toPlainText()

        with patch("attention.window.QDesktopServices.openUrl", return_value=True) as opened:
            QTest.mouseClick(view, Qt.LeftButton, pos=pos(one))
            opened.assert_not_called()
            QTest.mouseDClick(view, Qt.LeftButton, pos=pos(one))
            opened.assert_called_once()
            self.assertEqual(opened.call_args.args[0].toString(), "codex://threads/" + THREAD)
            card = w.location
            self.assertTrue(card.isVisible())
            self.assertIn("第一句", finish())
            self.assertFalse(card.back.isEnabled())
            self.assertEqual(card.info.text(), "第 1 轮")
            QTest.mouseDClick(view, Qt.LeftButton, pos=pos(two))
            self.assertIs(w.location, card)
            self.assertIn("另一轮回答", finish())
            self.assertEqual(card.info.text(), "第 2 轮")
            card.forward.click()
            finish()
            self.assertEqual(card.info.text(), "第 3 轮")
            self.assertFalse(card.forward.isEnabled())
            card.back.click()
            self.assertIn("另一轮回答", finish())
            self.assertEqual(opened.call_count, 2)
            w.jump_to_turn(one)
            w.jump_to_turn(three)
            w.jump_to_turn(two)
            self.assertIn("另一轮回答", finish())
            self.assertEqual(w.board.dump(), before)
            card.close()
            self.assertFalse(w.isVisible())
            self.assertIsNone(w.location)
            w.show()
            opened.reset_mock()
            r = view.rects[one]
            arrow = view.trans.map(r.topRight()).toPoint()
            arrow.setX(arrow.x() - 12)
            arrow.setY(pos(one).y())
            QTest.mouseDClick(view, Qt.LeftButton, pos=arrow)
            view.set_link(True)
            QTest.mouseDClick(view, Qt.LeftButton, pos=pos(two))
            view.set_link(False)
            opened.assert_not_called()
            self.src.unlink()
            opened.return_value = False
            w.jump_to_turn(two)
            self.assertEqual(finish(), "另一轮回答。")
            self.assertIn("摘录", w.location.info.text())

    def test_live_small_window_returns_to_the_displayed_turn(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from attention.window import MainWindow

        follow(self.store, "P", self.src)
        w = MainWindow(self.store)
        self.addCleanup(w.close)
        w.timer.stop()
        w.show()
        self.app.processEvents()
        one = next(iter(w.board.nodes))
        self.assertFalse(w.unread)

        def poll():
            w.refresh()
            self.assertTrue(w.poll.wait(4000))
            self.app.processEvents()

        def finish(card):
            for _ in range(4):
                if card.reader:
                    self.assertTrue(card.reader.wait(4000))
                self.app.processEvents()
            self.assertIsNone(card.reader)

        with patch("attention.window.QDesktopServices.openUrl", return_value=True) as opened:
            pos = w.view.trans.map(w.view.rects[one].center()).toPoint()
            QTest.mouseDClick(w.view, Qt.LeftButton, pos=pos)
            card = w.location
            finish(card)
            self.assertFalse(w.isVisible())
            self.assertTrue(card.isVisible())
            self.assertEqual(card.current, "1")
            self.assertFalse(card.forward.isEnabled())
            with self.src.open("ab") as log:
                log.write(encode(codex("2")[:-1]))
            poll()
            self.assertEqual(card.new_reply.text(), "待回复")
            self.assertFalse(card.new_reply.isEnabled())
            with self.src.open("ab") as log:
                log.write(encode(codex("2")[-1:] + codex("3")))
            poll()
            self.assertEqual(card.current, "1")
            self.assertTrue(card.forward.isEnabled())
            self.assertFalse(w.isVisible())
            self.assertEqual(card.new_reply.text(), "2 条未读")
            card.new_reply.click()
            finish(card)
            self.assertEqual(card.current, "2")
            self.assertEqual(card.new_reply.text(), "1 条未读")
            QTest.mouseDClick(card.heading, Qt.LeftButton)
            self.app.processEvents()
            self.assertIsNone(w.location)
            self.assertTrue(w.isVisible())
            self.assertEqual(w.selected, "Codex:" + THREAD + "#2")
            self.assertTrue(w.unread_button.isVisible())
            self.assertEqual(w.unread, ["Codex:" + THREAD + "#3"])
            w.unread_button.click()
            self.assertEqual(w.selected, "Codex:" + THREAD + "#3")
            self.assertFalse(w.unread_button.isVisible())
            w.jump_to_turn(w.selected)
            card = w.location
            finish(card)
            card.back.click()
            finish(card)
            QTest.mouseDClick(card.info, Qt.LeftButton)
            self.assertTrue(w.isVisible())
            self.assertIsNone(w.location)
            self.assertEqual(w.selected, "Codex:" + THREAD + "#2")
            before_close = w.selected
            w.jump_to_turn(one)
            QTest.keyClick(w.location, Qt.Key_Escape)
            self.app.processEvents()
            self.assertFalse(w.isVisible())
            self.assertIsNone(w.location)
            self.assertEqual(w.selected, before_close)
            self.assertEqual(opened.call_count, 3)

    def test_background_reply_alerts_without_switching_until_clicked(self):
        from attention.window import MainWindow

        follow(self.store, "后台图", self.src)
        self.store.create("当前图")
        w = MainWindow(self.store)
        self.addCleanup(w.close)
        w.timer.stop()
        w.open_project("当前图")
        w.show()
        self.app.processEvents()
        before = (w.name, w.selected, w.revision)

        def append_and_poll(rows):
            with self.src.open("ab") as log:
                log.write(encode(rows))
            w.refresh()
            self.assertTrue(w.poll.wait(4000))
            self.app.processEvents()

        with patch("attention.window.QApplication.alert") as alert:
            append_and_poll(codex("2")[:-1])
            self.assertFalse(w.unread_button.isVisible())
            alert.assert_not_called()
            append_and_poll(codex("2")[-1:])
            self.assertEqual((w.name, w.selected, w.revision), before)
            self.assertFalse(w.unread)
            self.assertTrue(w.unread_button.isVisible())
            self.assertIn("后台图", w.unread_button.toolTip())
            self.assertIn("问题2", w.unread_button.toolTip())
            self.assertIn("后台图", w.tip.text())
            with patch.object(self.store, "load", wraps=self.store.load) as load:
                w.refresh(False)
                load.assert_not_called()
            alert.assert_called_once()
        w.unread_button.click()
        self.assertEqual(w.name, "后台图")
        self.assertEqual(w.selected, "Codex:" + THREAD + "#2")
        self.assertFalse(w.unread_button.isVisible())
        self.assertFalse(self.store.unread("后台图"))

    def test_unread_menu_scopes_shared_ids_and_tracks_external_reads_and_undo(self):
        from attention.window import MainWindow

        for project in ("A", "B"):
            follow(self.store, project, self.src)
        w = MainWindow(self.store)
        self.addCleanup(w.close)
        w.timer.stop()
        w.show()
        self.app.processEvents()
        other = Store(self.db)
        self.addCleanup(other.close)
        with self.src.open("ab") as log:
            log.write(encode(codex("2")))
        sync_all(other)
        w.refresh(False)
        two = "Codex:" + THREAD + "#2"
        self.assertEqual(w.unread_button.text(), "2 条未读")
        with patch("attention.window.QMenu.exec_", return_value=None):
            w.open_unread()
        self.assertEqual(len(w.inbox), 2)
        for delta, count in [(-1, 1), (1, 2)]:
            other.step("A", other.projects()["A"], delta)
            w.refresh(False)
            self.assertEqual(len(w.inbox), count)

        def choose_a(menu, pos):
            return next(a for a in menu.actions() if a.text().startswith("A · "))

        with patch("attention.window.QMenu.exec_", choose_a):
            w.open_unread()
        self.assertEqual((w.name, w.selected), ("A", two))
        self.assertEqual(set(w.inbox), {("B", two)})
        other.mark_read("B", two)
        w.refresh(False)
        self.assertFalse(w.unread_button.isVisible())

    def test_small_window_opens_other_map_without_reading_current_reply(self):
        from attention.window import MainWindow

        for project in ("A", "B"):
            follow(self.store, project, self.src)
        w = MainWindow(self.store)
        self.addCleanup(w.close)
        w.timer.stop()
        w.show()
        w.present_location(next(iter(w.board.nodes)), True)
        card = w.location
        if card.reader:
            self.assertTrue(card.reader.wait(4000))
        self.app.processEvents()
        self.assertFalse(card.other_replies.isVisible())
        with self.src.open("ab") as log:
            log.write(encode(codex("2")))
        sync_all(self.store)
        w.refresh(False)
        self.assertFalse(w.isVisible())
        self.assertEqual(card.new_reply.text(), "1 条未读")
        self.assertTrue(card.other_replies.isVisible())
        self.assertEqual(card.other_replies.text(), "A · 1 条未读")
        self.assertIn("A · ", card.other_replies.toolTip())
        card.other_replies.click()
        self.assertIsNone(w.location)
        self.assertTrue(w.isVisible())
        two = "Codex:" + THREAD + "#2"
        self.assertEqual((w.name, w.selected), ("A", two))
        self.assertEqual(set(w.inbox), {("B", two)})

    def test_unread_persists_in_folded_branch_until_explicitly_opened(self):
        from attention.window import MainWindow

        key, _ = follow(self.store, "P", self.src)
        board, rev = self.store.load("P")
        board.fold(next(iter(board.nodes)))
        self.store.save("P", board, rev)
        with self.src.open("ab") as log:
            log.write(encode(codex("2")))
        sync(self.store, key)
        two = "Codex:" + THREAD + "#2"
        reopened = Store(self.db)
        self.addCleanup(reopened.close)
        w = MainWindow(reopened)
        self.addCleanup(w.close)
        w.timer.stop()
        w.show()
        self.app.processEvents()
        self.assertEqual(w.unread, [two])
        self.assertNotIn(two, w.view.rects)
        w.unread_button.click()
        self.assertIn(two, w.view.rects)
        self.assertFalse(self.store.unread("P"))
        self.assertFalse(w.unread_button.isVisible())
        w.step(-1)
        self.assertFalse(self.store.unread("P"))

    def test_merged_double_click_requires_an_explicit_turn(self):
        from PyQt5.QtCore import Qt
        from PyQt5.QtTest import QTest
        from attention.window import MainWindow, application, QApplication

        app = QApplication.instance() or application()
        self.src.write_bytes(encode([META] + codex("1") + codex("2")))
        follow(self.store, "P", self.src)
        board, rev = self.store.load("P")
        a, b = board.nodes
        board.merge(a, b)
        self.store.save("P", board, rev)
        w = MainWindow(self.store)
        self.addCleanup(w.close)
        w.show()
        app.processEvents()
        with patch("attention.window.QDesktopServices.openUrl", return_value=True) as opened:
            pos = w.view.trans.map(w.view.rects[a].center()).toPoint()
            QTest.mouseDClick(w.view, Qt.LeftButton, pos=pos)
            opened.assert_not_called()
            self.assertEqual(len(w.jump_menu.actions()), 2)
            w.jump_menu.actions()[1].trigger()
            w.jump_menu.close()
            opened.assert_called_once()
            self.assertEqual(w.location.node["turn"], "2")
            self.assertEqual(w.board.dump(), board.dump())

    def test_gui_poll_and_return(self):
        from attention.window import MainWindow, application, QApplication, Combo
        from attention.session_ui import Picker

        app = QApplication.instance() or application()
        self.store.create("P")
        window = MainWindow(self.store)
        self.addCleanup(window.close)
        self.addCleanup(app.processEvents)
        window.show()
        app.processEvents()
        with patch("attention.session_ui.discover", return_value=[self.src]), patch(
            "attention.session_ui.codex_titles", return_value={THREAD: "测试"}
        ):
            picker = Picker(window, Combo)
            picker.list.setCurrentRow(0)
            self.assertTrue(picker.apply.isEnabled())
            picker.search.setText("no match")
            self.assertFalse(picker.apply.isEnabled())
            picker.close()
        window.attach_session("P", self.src)
        app.processEvents()
        self.assertFalse(hasattr(window, "composer"))
        self.assertTrue(window.action_bar.isVisible())
        with self.src.open("ab") as f:
            f.write(encode(codex("2")))
        window.refresh()
        self.assertTrue(window.poll.wait(5000))
        app.processEvents()
        self.assertEqual(window.selected, "Codex:" + THREAD + "#2")
        key = ("P", CODEX, THREAD)
        with patch("attention.window.QDesktopServices.openUrl", return_value=True) as send:
            window.open_native(key)
            self.assertEqual(send.call_args.args[0].toString(), "codex://threads/" + THREAD)
            window.open_native(("P", DSH, HEAD["id"]))
            self.assertEqual(send.call_args.args[0].toString(), "dsh://open")
        window.disconnect_session(key)
        self.assertFalse(sources(self.store))
        window.close()
