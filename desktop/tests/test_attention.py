import json
import os
import sys
import tempfile
import unittest
import itertools
import subprocess
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from attention import Store, read_records, register
from attention.store import ROOT
from attention.model import Board


def sample(filename):
    return (ROOT / "examples" / filename).read_text(encoding="utf-8")


class Storage(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "local.sqlite3"
        self.store = Store(self.path)
        self.addCleanup(self.store.close)
        self.demo = read_records(sample("incoming.jsonl"))
        self.name = self.store.ingest(self.demo)[0]

    def test_idempotent_and_namespaced(self):
        board, rev = self.store.load(self.name)
        self.store.ingest(self.demo)
        self.assertEqual(rev, self.store.load(self.name)[1])
        self.assertEqual(board.edges, [("Researcher:find", "Writer:draft")])
        self.store.ingest([dict(self.demo[0], agent="Writer")])
        self.assertEqual(len(self.store.export(self.name)), 3)

    def test_edge_label_history_and_export(self):
        board, rev = self.store.load(self.name)
        original = board.dump()
        pair = board.edges[0]
        self.assertNotIn("edge_labels", json.loads(original))
        board.set_edge_label(pair, "  资料已齐，开始写作  ")
        rev = self.store.save(self.name, board, rev)
        self.store.step(self.name, rev, -1)
        self.assertEqual(self.store.load(self.name)[0].dump(), original)
        self.store.step(self.name, rev + 1, 1)
        self.store.ingest(self.demo)
        exported = self.store.export(self.name)
        self.assertEqual(exported[1]["parents"][0]["label"], "资料已齐，开始写作")
        other = Store(":memory:")
        self.addCleanup(other.close)
        other.ingest(reversed(exported))
        self.assertEqual(other.load(self.name)[0].edge_labels, board.edge_labels)
        board.set_edge_label(pair, "  ")
        self.assertEqual(board.dump(), original)
        exported[1]["parents"][0]["label"] = [1]
        with self.assertRaises(ValueError):
            other.ingest(exported)

    def test_transaction_rollback(self):
        with self.assertRaises(ValueError):
            self.store.ingest(
                [
                    dict(self.demo[0], project="other"),
                    dict(self.demo[0], id="new", parents=["missing"]),
                ]
            )
        self.assertNotIn("other", self.store.projects())
        self.assertEqual(len(self.store.export(self.name)), 2)

    def test_cli_incremental_and_stale_save(self):
        b, rev = self.store.load(self.name)
        b.cut(b.edges[0])
        rev = self.store.save(self.name, b, rev)
        r = dict(project=self.name, agent="Writer", id="draft", status="done")
        subprocess.run(
            [sys.executable, "-B", "-m", "attention", "--db", str(self.path), "ingest"],
            cwd=ROOT,
            input=json.dumps(r, ensure_ascii=False).encode("utf-8"),
            stdout=subprocess.PIPE,
            check=True,
        )
        board, v = self.store.load(self.name)
        self.assertEqual(board.nodes["Writer:draft"]["status"], "done")
        self.assertFalse(board.edges)
        self.assertTrue(board.cuts)
        with self.assertRaises(ValueError):
            self.store.save(self.name, b, rev)
        self.store.step(self.name, v, -1)
        self.assertEqual(self.store.load(self.name)[0].dump(), b.dump())
        self.store.step(self.name, v + 1, 1)
        self.assertEqual(self.store.load(self.name)[0].dump(), board.dump())

    def test_invalid(self):
        for arg in (
            dict(status="ok"),
            dict(url="file:///x.bat"),
            dict(version=7),
            dict(title=" "),
            dict(id=""),
            dict(parents="foo"),
        ):
            with self.assertRaises(ValueError):
                self.store.ingest([dict(self.demo[0], **arg)])
        with self.assertRaises(ValueError):
            read_records("not-json")

    def test_adapter_and_export(self):
        chat = read_records(sample("chat.json"), "messages")
        name = self.store.ingest(chat)[0]
        self.assertEqual(len(chat), 2)
        self.assertEqual(chat[1]["status"], "review")
        self.assertEqual(chat[1]["parents"], [chat[0]["id"]])
        self.assertEqual(len(self.store.load(name)[0].edges), 1)
        register("adapter_test", lambda doc: [dict(self.demo[0], title=doc["task"])])
        self.store.ingest(read_records('{"task":"导入成功"}', "adapter_test"))
        records = self.store.export(self.name)
        self.assertEqual(records[0]["title"], "导入成功")
        other = Store(":memory:")
        self.addCleanup(other.close)
        other.ingest(reversed(records))
        self.assertEqual(other.load(self.name)[0].edges, self.store.load(self.name)[0].edges)


class Graph(unittest.TestCase):
    def setUp(self):
        s = Store(":memory:")
        name = s.ingest(read_records(sample("harness.jsonl")))[0]
        self.b = s.load(name)[0]
        s.close()
        self.a, self.c, self.d, self.e = ["示例记录:" + k for k in ("idea", "how", "need", "overload")]

    def test_all_pairs(self):
        original = self.b.dump()
        for a, b in itertools.combinations(self.b.nodes, 2):
            self.b.merge(a, b)
            graph = self.b.graph()
            self.assertEqual(len(graph.visible), 15)
            self.assertEqual(len(graph.rank), 15)
            self.b.split(a)
            self.assertEqual(original, self.b.dump())

    def test_bundle_disconnection_both_orders(self):
        a, c, d, e = self.a, self.c, self.d, self.e
        base = set(self.b.edges)
        for first in [True, False]:
            self.b.merge(a, c)
            self.b.merge(d, e)
            self.b.cut((a, d))
            self.assertEqual(len(self.b.cuts[-1]), 2)
            self.b.merge(a, d)
            self.b = Board.load(self.b.dump())
            self.b.split(a)
            if first:
                self.b.connect(a, d)
            self.b.split(d)
            self.b.split(a)
            if not first:
                self.b.restore()
            self.assertEqual(set(self.b.edges), base)
            self.assertEqual(len(self.b.graph().roots), 2)

    def test_edge_labels_follow_raw_pairs(self):
        b = Board(nodes={k: {"agent": "Test"} for k in "abcd"}, edges=[("a", "b"), ("a", "c")])
        first, second = b.edges
        b.set_edge_label(first, "原型")
        b.set_edge_label(second, "验证")
        b.merge("b", "c")
        self.assertEqual(b.graph().edge_pairs[first], [first, second])
        b.cut(first)
        b = Board.load(b.dump())
        b.restore()
        before = b.dump()
        with self.assertRaises(ValueError):
            b.redirect(first, ("a", "d"))
        self.assertEqual(b.dump(), before)
        b.split("b")
        self.assertEqual(b.edge_labels, {first: "原型", second: "验证"})
        with self.assertRaises(ValueError):
            b.redirect(first, second)
        b.cut(second)
        with self.assertRaises(ValueError):
            b.redirect(first, second)
        b.redirect(first, ("a", "d"))
        b.restore()
        self.assertEqual(b.edge_labels, {("a", "d"): "原型", second: "验证"})
        with self.assertRaises(ValueError):
            b.set_edge_label(first, "失效")

    def test_cross_links_and_cycles(self):
        b = self.b
        b.connect(self.c, self.d)
        b.fold(self.a)
        self.assertIn(self.d, b.graph().visible)
        self.assertNotIn(self.e, b.graph().visible)
        b.fold(self.a)
        b.redirect((self.c, self.d), (self.c, self.e))
        b.connect(self.e, self.a)
        self.assertIn((self.e, self.a), b.graph().returns)
        self.assertEqual(len(b.graph().rank), 16)


class Desktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from attention.window import application

        cls.app = application()

    def setUp(self):
        from attention.window import MainWindow, seed

        s = self.s = Store(":memory:")
        self.addCleanup(s.close)
        seed(s)
        self.w = MainWindow(s)
        self.addCleanup(self.w.close)
        self.w.show()
        self.app.processEvents()
        self.v = self.w.view
        self.a, self.c, self.d, self.e = ["示例记录:" + k for k in ("idea", "how", "need", "overload")]

    def drag(self, origin, target):
        from PyQt5.QtCore import QEvent, Qt, QPointF
        from PyQt5.QtGui import QMouseEvent

        for event, xy in [
            (QEvent.MouseButtonPress, origin),
            (QEvent.MouseMove, target),
            (QEvent.MouseButtonRelease, target),
        ]:
            pos = self.v.trans.map(xy)
            button = Qt.NoButton if event == QEvent.MouseMove else Qt.LeftButton
            ev = QMouseEvent(event, pos, button, Qt.LeftButton, Qt.NoModifier)
            self.app.sendEvent(self.v, ev)
            self.app.processEvents()

    def test_edit_edge_during_sync(self):
        w = self.w
        pair = next(iter(self.v.paths))
        point = self.v.paths[pair].pointAtPercent(0.5)
        self.drag(point, point)
        self.assertEqual(w.selected, pair)
        add = w.action_layout.itemAt(0).widget()
        self.assertEqual(add.accessibleName(), "添加说明")

        def sync(*args, **kwargs):
            self.s.ingest([dict(project=w.name, agent="Test", id="one", title="新增节点")])
            return "验证 <方案> & 结果", True

        with patch("attention.window.QInputDialog.getText", side_effect=sync):
            add.click()
        self.assertIn("Test:one", w.board.nodes)
        self.assertIn("验证 <方案> & 结果", self.v.overview(pair))
        self.assertEqual(w.selected, pair)
        edit = w.action_layout.itemAt(0).widget()
        self.assertEqual(edit.accessibleName(), "编辑说明")
        rev = w.revision
        with patch("attention.window.QInputDialog.getText", return_value=("", False)):
            edit.click()
        self.assertEqual(w.revision, rev)
        with patch("attention.window.QInputDialog.getText", return_value=("", True)):
            edit.click()
        self.assertFalse(self.s.load(w.name)[0].edge_labels)
        w.undo.click()
        self.assertEqual(w.board.edge_labels[pair], "验证 <方案> & 结果")

    def test_edit_one_of_two_bundled_edges(self):
        from PyQt5.QtWidgets import QPushButton

        w = self.w
        w.operate("merge", (self.a, self.c))
        w.operate("merge", (self.d, self.e))
        key = (self.a, self.d)
        first, second = self.v.g.edge_pairs[key]
        w.select(key)
        buttons = [
            b for b in w.scroll.widget().findChildren(QPushButton)
            if b.accessibleName() == "添加说明"
        ]
        self.assertEqual(len(buttons), 2)
        with patch("attention.window.QInputDialog.getText", return_value=("只改第二条", True)):
            buttons[1].click()
        self.assertEqual(w.board.edge_labels, {second: "只改第二条"})
        self.assertIn("只改第二条", self.v.overview(key))
        w.operate("split", (self.d,))
        w.operate("split", (self.a,))
        self.assertNotIn("只改第二条", self.v.overview(first))
        self.assertIn("只改第二条", self.v.overview(second))

    def test_conflicting_edge_edit_keeps_newer_value(self):
        w = self.w
        pair = next(iter(self.v.paths))

        def concurrent_edit(*args, **kwargs):
            b, rev = self.s.load(w.name)
            b.set_edge_label(pair, "其他窗口已保存")
            self.s.save(w.name, b, rev)
            return "旧窗口", True

        with patch("attention.window.QInputDialog.getText", side_effect=concurrent_edit):
            w.edit_edge(pair)
        self.assertEqual(self.s.load(w.name)[0].edge_labels[pair], "其他窗口已保存")
        self.assertEqual(w.board.edge_labels[pair], "其他窗口已保存")

    def test_drag_and_undo(self):
        from PyQt5.QtCore import QPointF

        self.drag(self.v.rects[self.e].center(), self.v.rects[self.d].center())
        self.assertEqual(len(self.w.board.groups()[self.d]), 2)
        self.drag(self.v.rects[self.d].center(), QPointF(428, 210))
        self.assertEqual(len(self.w.board.groups()), 16)
        self.w.undo.click()
        self.assertEqual(len(self.w.board.groups()), 15)
        self.w.redo.click()
        self.assertEqual(len(self.w.board.groups()), 16)
        self.w.open_project(self.w.names[1])
        self.assertEqual(len(self.w.board.groups()[self.a]), 4)
        self.w.operate("split", (self.a,))
        self.assertEqual(len(self.w.board.groups()[self.a]), 2)
        self.w.recover.click()
        self.assertEqual(len(self.w.board.edges), 17)

    def test_links_and_live_update(self):
        from PyQt5.QtCore import QPointF

        self.w.link.click()
        self.drag(self.v.rects[self.c].center(), self.v.rects[self.d].center())
        pair = (self.c, self.d)
        self.assertIn(pair, self.w.board.edges)
        self.drag(self.v.paths[pair].pointAtPercent(0.8), self.v.rects[self.e].center())
        self.assertIn((self.c, self.e), self.w.board.edges)
        self.drag(self.v.paths[(self.c, self.e)].pointAtPercent(0.65), QPointF(426, 320))
        self.assertNotIn((self.c, self.e), self.w.board.edges)
        self.s.ingest([dict(project=self.w.name, agent="Test", id="one", title="新增节点")])
        self.w.refresh()
        self.assertIn("Test:one", self.w.board.nodes)
        self.w.open_project(self.s.create("空白"))
        self.assertEqual(self.w.selected, None)
        self.w.resize(940, 610)
        self.app.processEvents()
        self.assertFalse(self.w.grab().isNull())

    def test_latest_opens_only_the_required_folds(self):
        w = self.w
        records = [
            dict(project=w.name, agent="Local", id=str(i), title=str(i), turn=str(i),
                 parents=[str(i - 1)] if i else []) for i in range(4)
        ]
        self.s.ingest(records)
        w.open_project(w.name)
        w.operate("fold", ("Local:2",))
        w.operate("fold", ("Local:0",))
        w.operate("fold", (self.a,))
        self.assertNotIn("Local:3", w.view.rects)
        w.latest.click()
        self.assertEqual(w.selected, "Local:3")
        self.assertIn(w.selected, w.view.rects)
        self.assertEqual(w.board.folded, [self.a])
        w.step(-1)
        self.assertNotIn("Local:3", w.view.rects)

    def test_dialog(self):
        from PyQt5.QtWidgets import QApplication
        from PyQt5.QtCore import QTimer

        def fill():
            dialog = QApplication.activeModalWidget()
            dialog.fields["title"].setText("录入测试")
            dialog.accept()

        QTimer.singleShot(20, fill)
        self.w.edit(self.a)
        self.assertEqual(self.w.board.nodes[self.a]["title"], "录入测试")
        self.assertEqual(len(self.w.board.nodes), 16)

    def test_theme_retains_selection_and_graph(self):
        from attention.theme import ui
        import tempfile
        from PyQt5.QtCore import QSettings

        with tempfile.TemporaryDirectory() as tmp:
            prefs = str(Path(tmp) / "appearance.ini")
            self.w.pref = QSettings(prefs, QSettings.IniFormat)
            self.w.resize(910, 590)
            self.app.processEvents()
            self.w.view.zoom_by(1.15)
            self.w.view.set_link(True)
            self.w.view.pending = self.a
            initial = self.w.board.dump()
            selected = self.w.selected
            for name in ("day", "night"):
                self.w.theme_button.click()
                self.app.processEvents()
                self.assertEqual(QSettings(prefs, QSettings.IniFormat).value("theme"), name)
                self.assertEqual(ui.light, name == "day")
                self.assertEqual(self.w.board.dump(), initial)
                self.assertEqual(self.w.selected, selected)
                self.assertEqual(self.w.view.pending, self.a)
                self.assertEqual(self.w.view.zoom, 1.15)
                self.assertFalse(self.w.grab().isNull())
            self.w.pref = None


if __name__ == "__main__":
    unittest.main()
