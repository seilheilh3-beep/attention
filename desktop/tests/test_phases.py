"""View-only compaction of native histories. All logs here are synthetic."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QPushButton

from attention import Store
from attention.follow import follow, sync
from attention.phases import phases, read_titles
from attention.window import MainWindow, application


def turns(a, b):
    for i in range(a, b):
        text = ("整理会话笔记" if i <= 4 else "计算火箭轨道") + str(i)
        for event in ("task_started", "user_message", "task_complete"):
            yield dict(
                type="event_msg",
                payload=dict(type=event, turn_id=str(i), message=text, last_agent_message=text),
            )


class Phases(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "source.jsonl"
        self.db = Store(Path(tmp.name) / "attention.sqlite3")
        self.addCleanup(self.db.close)

    def log(self, n=25):
        head = dict(type="session_meta", payload=dict(id="12345678-1234-1234-1234-123456789abc"))
        self.path.write_text(
            "".join(json.dumps(r) + "\n" for r in [head, *turns(0, n)]), encoding="utf8"
        )
        self.key, _ = follow(self.db, "p", self.path)
        self.b, self.rev = self.db.load("p")
        self.ids = list(self.b.nodes)

    def window(self):
        w = MainWindow(self.db)
        self.addCleanup(w.close)
        w.timer.stop()
        w.show()
        self.app.processEvents()
        return w

    def test_threshold_and_topic_boundary(self):
        self.log(8)
        self.assertFalse(phases(self.b, self.b.graph()))
        self.log(9)
        self.assertEqual(
            [list(p.members) for p in phases(self.b, self.b.graph()).values()], [self.ids[1:-3]]
        )
        self.log(12)
        stages = list(phases(self.b, self.b.graph()).values())
        self.assertEqual([list(p.members) for p in stages], [self.ids[1:5], self.ids[5:9]])
        self.assertIn("笔记", stages[0].title)
        self.assertIn("轨道", stages[1].title)

    def test_label_keeps_original_edge_visible(self):
        self.log(12)
        pair = tuple(self.ids[2:4])
        self.b.set_edge_label(pair, "转向新问题")
        stages = phases(self.b, self.b.graph())
        self.assertFalse(set(pair).intersection(k for p in stages.values() for k in p.members))
        self.assertEqual(self.b.relation(*pair), "next")

    def test_protect_marks_branches_and_manual_connections(self):
        self.log(60)
        b, k = self.b, self.ids
        b.nodes[k[4]]["decision"] = True
        b.nodes[k[9]]["review"] = "进展"
        b.nodes[k[15]]["next"] = "复查"
        b.nodes[k[22]]["status"] = "blocked"
        b.merge(k[29], k[30])
        b.connect(k[33], k[38])
        b.connect(k[45], k[36])
        snapshot = b.dump()
        stages = phases(b, b.graph(), {k[50]})
        compressed = [member for p in stages.values() for member in p.members]
        self.assertTrue(stages)
        self.assertEqual(len(compressed), len(set(compressed)))
        self.assertTrue(all(3 <= len(p.members) <= 8 for p in stages.values()))
        for i in [0, 4, 9, 15, 22, 29, 30, 33, 38, 45, 36, 50, 57, 58, 59]:
            self.assertNotIn(k[i], compressed)
        self.assertEqual(b.dump(), snapshot)
        b.fold(k[5])
        self.assertNotIn(k[5], phases(b, b.graph()))

    def test_curated_labels_do_not_cross_unread_turns(self):
        self.log()
        cfg = self.path.with_name("phases.json")
        cfg.write_text(json.dumps([dict(title="保留本地标题", members=self.ids[1:9])]), encoding="utf8")
        p = phases(self.b, self.b.graph(), {self.ids[4]}, read_titles(cfg))
        self.assertEqual(p[self.ids[1]].title, "保留本地标题")
        self.assertEqual(p[self.ids[1]].members, tuple(self.ids[1:4]))
        self.assertEqual(p[self.ids[5]].members, tuple(self.ids[5:9]))
        cfg.write_text("invalid", encoding="utf8")
        self.assertEqual(read_titles(cfg), {})

    def test_expand_collapse_jump_and_sync_are_lossless(self):
        self.log()
        w = self.window()
        v = w.view
        before = w.board.dump()
        head = next(iter(v.stages))
        members = v.stages[head].members
        self.assertNotIn(members[1], v.rects)
        self.assertEqual(len(v.paths), len(v.rects) - 1)
        w.focus_turn(head)
        w.grab()
        QTest.mouseClick(v, Qt.LeftButton, pos=v.trans.map(v.rects[head].center()).toPoint())
        self.assertTrue(all(k in v.rects for k in members))
        btn = next(
            b for b in w.scroll.widget().findChildren(QPushButton) if b.text().startswith("收起这")
        )
        btn.click()
        self.assertIn(head, v.stages)
        self.assertNotIn(members[1], v.rects)
        self.assertEqual(w.board.dump(), before)
        self.assertEqual(self.db.projects()["p"], self.rev)
        w.show_member(members[1])
        self.assertEqual(w.selected, members[1])
        self.assertIn(members[1], v.rects)
        with patch("attention.window.QDesktopServices.openUrl", return_value=True):
            w.jump_to_node(members[1])
            self.assertEqual(w.location.node["turn"], self.b.nodes[members[1]]["turn"])
            w.return_from_location()
        with self.path.open("a", encoding="utf8") as stream:
            for row in turns(25, 26):
                stream.write(json.dumps(row) + "\n")
        self.assertEqual(sync(self.db, self.key), 1)
        w.refresh(False)
        last = w.latest_turn()
        self.assertIn(last, v.rects)
        self.assertIn(last, w.unread)
        self.assertEqual(w.board.edges[-1], (self.ids[-1], last))
        self.assertEqual(w.board.edges[:-1], self.b.edges)
        w.jump_latest()
        self.assertEqual(w.selected, last)
        self.assertFalse(w.unread)

    def test_toggle_and_mark_decision(self):
        self.log()
        w = self.window()

        def toggle():
            menu = QApplication.activePopupWidget()
            QTest.mouseClick(
                menu, Qt.LeftButton, pos=menu.actionGeometry(menu.actions()[0]).center()
            )

        QTimer.singleShot(25, toggle)
        w.phase_button.click()
        self.assertFalse(w.compact)
        self.assertEqual(set(w.view.rects), set(self.ids))
        k = self.ids[5]

        def mark():
            d = QApplication.activeModalWidget()
            d.decision.setChecked(True)
            d.accept()

        QTimer.singleShot(25, mark)
        w.edit(k)
        self.assertTrue(w.board.nodes[k]["decision"])
        w.close()
        w = self.window()
        self.assertFalse(w.compact)
        QTimer.singleShot(25, toggle)
        w.phase_button.click()
        self.assertTrue(w.view.stages)
        self.assertIn(k, w.view.rects)
        self.assertNotIn(k, w.phase_for)
