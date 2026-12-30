"""Portable component, Qt preview and synthetic cross-agent logs. Never open a real chat."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from attention_context import build_context, select_path
from attention import Store
from attention.context_ui import ContextDialog
from attention.follow import follow
from attention.native import CODEX, DSH
from attention.window import MainWindow, application, QApplication
from test_dsh_bridge import PARENT, CHILD, write_log
from test_handoff import event, lines


class Component(unittest.TestCase):
    def setUp(self):
        self.nodes = {k: dict(quote="问" + k, summary="摘要" + k, answer="答" + k)
                      for k in "ABCD"}
        self.edges = [("A", "B"), ("B", "C"), ("A", "D")]

    def test_path_stops_at_selected_turn(self):
        for mode in ("current", "summary", "full"):
            text = build_context(self.nodes, self.edges, "B", mode)
            self.assertNotIn("C", text)
            self.assertNotIn("D", text)
            self.assertIn("B", text)
            self.assertEqual("A" in text, mode != "current")
        del self.nodes["A"]["answer"]
        with self.assertRaisesRegex(ValueError, "原文"):
            build_context(self.nodes, self.edges, "B", "full")

    def test_no_implicit_join_or_cycle(self):
        self.edges.append(("D", "B"))
        self.assertEqual(select_path(self.nodes, self.edges, "B").options, ("A", "D"))
        with self.assertRaisesRegex(ValueError, "多条"):
            build_context(self.nodes, self.edges, "B")
        self.assertNotIn("D", build_context(self.nodes, self.edges, "B", choices={"B": "A"}))
        with self.assertRaisesRegex(ValueError, "不在"):
            build_context(self.nodes, self.edges, "B", choices={"B": "C"})
        self.edges.append(("B", "A"))
        with self.assertRaisesRegex(ValueError, "回环"):
            build_context(self.nodes, self.edges, "A", choices={"B": "A"})
        self.assertNotIn("B", build_context(self.nodes, self.edges, "A", choices={"A": None}))

    def test_summary_keeps_decision_and_next(self):
        nodes = {str(i): dict(summary=f"进展{i}", decision=i == 2) for i in range(12)}
        nodes["11"]["next"] = "实测交接"
        text = build_context(nodes, [(str(i), str(i+1)) for i in range(11)], "11")
        for value in ("进展0", "关键决策 · 进展2", "进展11", "实测交接", "摘录其中"):
            self.assertIn(value, text)
        self.assertNotIn("进展5", text)

    def test_standalone(self):
        result = subprocess.check_output(
            [sys.executable, "-I", "-S", str(Path(__file__).resolve().parents[1] / "attention_context.py")],
            input=json.dumps(dict(nodes=self.nodes, edges=self.edges, target="B")).encode(),
        )
        self.assertIn("摘要B", result.decode())


class Transfer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.enterContext(patch.dict(os.environ, CODEX_HOME=temp.name, DSH_HOME=temp.name))
        self.open = self.enterContext(patch("attention.window.QDesktopServices.openUrl", return_value=True))
        self.clip = self.enterContext(patch("attention.context_ui.QApplication.clipboard")).return_value
        self.s = Store(self.home / "board.db")
        self.addCleanup(self.s.close)
        self.old = self.home / "sessions" / "test" / PARENT / "session.v4.jsonl"
        write_log(self.old, "ABC")
        follow(self.s, "P", self.old)
        self.w = MainWindow(self.s)
        self.addCleanup(self.w.close)
        self.w.timer.stop()
        self.w.folders["P"] = self.home
        self.keys = list(self.w.board.nodes)

    def dialog(self, key):
        d = ContextDialog(self.w, key)
        self.addCleanup(d.reject)
        return d

    def codex_log(self, message, project="P"):
        thread = str(uuid4())
        path = self.home / "sessions" / ("rollout-test-" + thread + ".jsonl")
        path.write_bytes(lines(
            dict(type="session_meta", payload=dict(id=thread, cwd=str(self.home))),
            event("task_started"), event("user_message", message=message),
            event("task_complete", last_agent_message="已完成"),
        ))
        follow(self.s, project, path)
        return f"Codex:{thread}#turn1"

    def test_dsh_to_codex_edit_and_link_once(self):
        d = self.dialog(self.keys[1])
        d.editor.appendPlainText("补充约束")
        d.task.setText("验证两个结果")
        d.modes["full"].click()
        self.assertTrue(d.job.wait(5000))
        self.app.processEvents()
        for line in ("QA", "AA", "QB", "AB"):
            self.assertIn(line, d.payload())
        self.assertNotIn("QC", d.payload())
        d.modes["summary"].click()
        self.assertIn("补充约束", d.payload())
        d.actions[CODEX].click()
        self.clip.setText.assert_not_called()
        query = urlsplit(bytes(self.open.call_args.args[0].toEncoded()).decode()).query
        text = parse_qs(query)["prompt"][0]
        self.assertEqual(text, d.payload())
        self.assertIn("验证两个结果", text)
        wrong = self.codex_log(text + "改动")
        other = self.codex_log(text, "other")
        child = self.codex_log(text.replace("\n", "\r\n"))
        repeat = self.codex_log(text)
        b, _ = self.s.load("P")
        pair = self.keys[1], child
        self.assertIn(pair, b.edges)
        self.assertEqual(b.edge_labels[pair], "上下文交接")
        self.assertEqual(b.relation(*pair), "idea")
        self.assertNotIn(child, b.origins)
        self.assertNotIn((pair[0], wrong), b.edges)
        self.assertNotIn((pair[0], repeat), b.edges)
        self.assertNotIn(other, b.nodes)
        self.assertFalse(self.s.load("other")[0].edges)

    def test_codex_to_dsh_clipboard_and_match(self):
        source = self.codex_log("如何交接")
        self.w.open_project("P")
        d = self.dialog(source)
        d.actions[DSH].click()
        self.assertEqual(self.open.call_args.args[0].toString(), "dsh://open")
        text = self.clip.setText.call_args.args[0]
        self.assertEqual(text, d.payload())
        request = (self.home / "attention-open.json").read_text()
        self.assertNotIn("prompt", request)
        p = self.old.parents[1] / CHILD / "session.v4.jsonl"
        write_log(p, "X")
        p.write_text(p.read_text().replace('"QX"', json.dumps(text)), encoding="utf-8")
        follow(self.s, "P", p)
        b, _ = self.s.load("P")
        self.assertIn((source, f"{DSH}:{CHILD}#1"), b.edges)

    def test_copy_only_or_failed_open(self):
        d = self.dialog(self.keys[1])
        self.open.return_value = False
        d.actions[DSH].click()
        self.clip.setText.assert_not_called()
        self.assertIn("仅复制", d.info.text())
        self.open.reset_mock()
        d.actions[None].click()
        self.open.assert_not_called()
        self.clip.setText.assert_called_once_with(d.payload())
        self.assertFalse(self.s.conn.execute("SELECT * FROM context_links").fetchall())

    def test_too_long_for_url_and_opt_out(self):
        d = self.dialog(self.keys[0])
        d.editor.setPlainText("测试" * 4000)
        d.link.setChecked(False)
        d.actions[CODEX].click()
        self.assertNotIn("prompt", self.open.call_args.args[0].toString())
        self.clip.setText.assert_called_once_with(d.payload())
        self.assertFalse(self.s.conn.execute("SELECT * FROM context_links").fetchall())

    def test_same_draft_from_different_nodes_is_ambiguous(self):
        self.assertTrue(self.s.expect_context("P", CODEX, self.keys[0], "同一条"))
        self.assertFalse(self.s.expect_context("P", CODEX, self.keys[1], "同一条"))
        child = self.codex_log("同一条")
        self.assertFalse(any(b == child for a, b in self.s.load("P")[0].edges))

    def test_choose_one_branch_then_switch_modes(self):
        w = self.w
        a, b, c = self.keys
        w.board.connect(a, c)
        d = self.dialog(c)
        self.assertFalse(d.actions[None].isEnabled())
        def select_a(*args):
            names = args[3]
            return names[d.path.options.index(a)], True
        with patch("attention.context_ui.QInputDialog.getItem", side_effect=select_a):
            d.choose.click()
        self.assertEqual(d.path.keys, (a, c))
        d.modes["current"].click()
        self.assertEqual(d.path.keys, (c,))
        d.modes["summary"].click()
        self.assertEqual(d.path.keys, (a, c))

    def test_expired_receipt_or_missing_original(self):
        self.s.expect_context("P", CODEX, self.keys[0], "测试")
        with self.s.conn:
            self.s.conn.execute("UPDATE context_links SET created=?", (time.time() - 86500,))
        child = self.codex_log("测试")
        self.assertNotIn((self.keys[0], child), self.s.load("P")[0].edges)
        self.old.unlink()
        d = self.dialog(self.keys[1])
        d.modes["current"].click()
        self.assertTrue(d.job.wait(5000))
        self.app.processEvents()
        self.assertFalse(d.actions[CODEX].isEnabled())
        self.assertIn("缺少问答原文", d.editor.placeholderText())
