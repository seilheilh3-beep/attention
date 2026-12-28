"""A review references the original nodes, including hidden and merged ones."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from attention import Store
from attention.window import MainWindow, application, QApplication


def row(key, **fields):
    return dict(project="研究", agent="本地", id=key, **fields)


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.store = s = Store(":memory:")
        self.addCleanup(s.close)
        s.ingest(
            [
                row("a", title="起点", quote="第一问"),
                row("b", title="旁支", parents=["a"]),
                row("c", title="转折", quote="第三问", parents=["b"]),
                row("d", title="其他主线"),
            ]
        )
        self.board, rev = s.load("研究")
        self.board.fold("本地:a")
        s.save("研究", self.board, rev)
        self.changes = [
            row("d", review="另一个主题"),
            row("c", review="试验", summary="原本想限字。后来保留风险。"),
            row("a", review="试验", title="从哪开始？"),
        ]

    def window(self):
        w = MainWindow(self.store)
        self.addCleanup(w.close)
        w.timer.stop()
        w.show()
        self.app.processEvents()
        return w

    def test_order_undo_export_preserves_graph(self):
        s = self.store
        s.ingest(self.changes)
        board, rev = s.load("研究")
        self.assertEqual(board.reviews(), {"试验": ["本地:a", "本地:c"], "另一个主题": ["本地:d"]})
        self.assertEqual(board.edges, self.board.edges)
        self.assertEqual(board.folded, self.board.folded)
        self.assertEqual(board.nodes["本地:a"]["quote"], "第一问")
        other = Store(":memory:")
        self.addCleanup(other.close)
        other.ingest(s.export("研究"))
        self.assertEqual(other.load("研究")[0].reviews(), board.reviews())
        s.step("研究", rev, -1)
        self.assertEqual(s.load("研究")[0].dump(), self.board.dump())

    def test_read_hidden_original_then_locate_and_undo(self):
        w = self.window()
        self.assertFalse(w.review_button.isVisible())
        self.store.ingest(self.changes)
        w.refresh()
        w.show_board("本地:a")
        w.review_button.click()
        self.assertTrue(w.review.isVisible())
        self.assertTrue(w.review.picker.isVisible())
        w.review.points["本地:c"].click()
        self.assertEqual(w.selected, "本地:c")
        self.assertNotIn(w.selected, w.view.rects)
        self.assertEqual(self.store.load("研究")[0].folded, ["本地:a"])
        with patch.object(w, "open_native") as launch, patch(
            "attention.window.TurnLocation"
        ) as loc:
            QTest.mouseDClick(w.review.points["本地:c"], Qt.LeftButton)
            self.assertEqual(loc.return_value.present.call_args.args[2]["id"], "c")
            launch.assert_not_called()
        w.location = None
        w.leave_review()
        self.assertIn(w.selected, w.view.rects)
        self.assertEqual(w.view.overview(w.selected), "原本想限字。后来保留风险。")
        w.step(-1)
        self.assertNotIn("本地:c", w.view.rects)

    def test_merged_node_preserves_reference_on_new_turn(self):
        s = self.store
        s.ingest(self.changes)
        board, rev = s.load("研究")
        board.merge("本地:d", "本地:c")
        s.save("研究", board, rev)
        w = self.window()
        w.show_board("本地:a")
        w.show_review()
        w.review.points["本地:c"].click()
        s.ingest([row("e", title="新回复")])
        w.refresh()
        self.assertEqual(w.selected, "本地:c")
        w.toggle_theme()
        self.assertTrue(w.review.points["本地:c"].isChecked())
        w.leave_review()
        self.assertEqual(w.selected, "本地:d")
        self.assertEqual(w.board.merges, board.merges)
        w.show_review()
        self.assertEqual(w.review.heading.text(), "另一个主题")
        w.open_project(s.create("空白"))
        self.assertFalse(w.review.isVisible())
        self.assertFalse(w.review_button.isVisible())
