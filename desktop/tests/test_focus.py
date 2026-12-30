"""Exercise the actual view, using private temporary logs and settings."""
import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtGui import QFontMetrics
from PyQt5.QtWidgets import QApplication, QLabel

import test_discovery as logs
from attention.canvas import title_lines
from attention.focus import Visits, thread_topic
from attention.follow import follow
from attention.service import WorkService
from attention.theme import font
from attention.window import MainWindow, application


class Focus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or application()

    def setUp(self):
        self.files = logs.ProjectDiscovery()
        self.files.setUp()
        self.addCleanup(self.files.doCleanups)
        self.store = self.files.store
        self.service = WorkService(self.store)

    def add_line(self, project="A", turns=("a", "b"), **metadata):
        origin, path = self.files.log(content=logs.history(*turns), **metadata)
        follow(self.store, project, path)
        return origin[2], path

    def window(self, project="A"):
        self.service.sync()
        w = MainWindow(self.service)
        self.addCleanup(w.close)
        w.timer.stop()
        w.open_project(project)
        w.show()
        self.app.processEvents()
        return w

    def append(self, w, path, payload):
        with path.open("ab") as output:
            output.write(payload)
        self.service.sync()
        w.refresh(False)
        self.app.processEvents()

    def click(self, w, key):
        v = w.view
        QTest.mouseClick(v, Qt.LeftButton, pos=v.trans.map(v.rects[key].center()).toPoint())
        self.app.processEvents()

    def test_live_transition_and_unread_are_independent_of_visits(self):
        _, path = self.add_line()
        self.add_line()
        w = self.window()
        v = w.view
        a, b, c, d = w.board.nodes
        self.assertEqual(set(v.orbs), {a, c})
        before = w.board.dump()
        self.append(w, path, logs.question("e"))
        self.assertEqual(set(v.rects), {a, b, c})
        self.assertEqual(set(v.orbs), {c})
        self.assertIn("思考中", v.activity_labels[b])
        self.assertEqual(w.board.dump(), before)
        self.assertFalse(w.visits.items)
        self.append(w, path, logs.answer("e"))
        latest = next(reversed(w.board.nodes))
        self.assertEqual(set(v.orbs), {a, c})
        self.assertIn(latest, v.orbs[a].members)
        self.assertIn(latest, v.unread)
        self.assertFalse(w.visits.items)
        self.click(w, a)
        self.assertIn(latest, v.rects)
        self.assertIn(latest, v.unread)
        self.assertEqual(w.visits.items[0].uid, latest)
        self.click(w, latest)
        self.assertNotIn(latest, v.unread)
        self.assertEqual(len(w.visits.items[0].times), 1)
        w.focus_button.click()
        self.assertEqual(set(v.orbs), {a, c})
        w.focus_button.click()
        self.assertFalse(v.orbs)
        w.focus_button.click()
        self.assertEqual(set(v.orbs), {a, c})

    def test_active_fork_opens_ancestors_and_timeout_restores_sphere(self):
        parent, _ = self.add_line()
        _, path = self.add_line(turns=("c",), forked_from_id=parent,
                                forked_from_ordinal_exclusive=4)
        w = self.window()
        a, b, c = w.board.nodes
        self.assertEqual(w.view.orbs[a].forks, 1)
        before = w.board.dump()
        self.append(w, path, logs.question("d"))
        self.assertIn((a, c), w.view.paths)
        self.assertIn("思考中", w.view.activity_labels[c])
        with patch("attention.window.time.time", return_value=w.live_until + 1):
            w.refresh(False)
            self.assertEqual(set(w.view.orbs), {a})
            self.assertEqual(w.view.activity_labels[c], "待回复")
        self.assertEqual(w.board.dump(), before)
        self.assertFalse(w.visits.items)

    def test_shortcut_restores_exact_turn_across_projects_and_restarts(self):
        self.add_line()
        self.add_line(project="B")
        w = self.window()
        a, b = w.board.nodes
        before = w.board.dump()
        rev = w.revision
        self.click(w, a)
        self.click(w, a)
        self.assertEqual(w.visits.items[0].uid, a)
        self.assertEqual(len(w.visits.items[0].times), 1)
        self.assertEqual(w.board.dump(), before)
        self.assertEqual(w.revision, rev)
        w.close()
        w = self.window("B")
        self.assertTrue(w.shortcuts[0].isVisible())
        self.assertIn("A", w.shortcuts[0].accessibleName())
        w.shortcuts[0].click()
        self.assertEqual((w.name, w.selected), ("A", a))
        self.assertIn(b, w.view.rects)
        self.assertFalse(w.view.orbs)
        self.assertEqual(w.board.dump(), before)
        self.assertEqual(w.revision, rev)
        w.clear_visits()
        self.assertFalse(Visits(w.pref).items)
        self.assertTrue(w.shortcuts[0].isHidden())

    def test_recent_first_then_frequent_and_expiry(self):
        w = self.window()
        history = Visits(w.pref)
        now = int(time.time())
        with patch("attention.focus.time.time", return_value=now):
            for thread in "abacbdaxe":
                history.record("A", thread, dict(agent="DSH", thread=thread, title="private"))
        restored = Visits(w.pref)
        self.assertEqual([v.uid for v in restored.featured()], ["e", "a", "b"])
        self.assertNotIn("private", w.pref.value("view/visits"))
        with patch("attention.focus.time.time", return_value=now + 14 * 86400 + 1):
            self.assertFalse(Visits(w.pref).items)

    def test_topic_uses_source_label_or_question_only_for_automatic_titles(self):
        node = dict(turn="1", quote="我想知道，如何同步工作树里的会话？",
                    summary="已经查到原因。", title="已经查到原因。")
        self.assertEqual(thread_topic(node, "工作树会话同步"), "工作树会话同步")
        self.assertEqual(thread_topic(node, "New Chat"), "如何同步工作树里的会话")
        self.assertEqual(thread_topic(node, None), "如何同步工作树里的会话")
        node["title"] = "我给这条线起的名字"
        self.assertEqual(thread_topic(node, "其他会话名"), node["title"])

    def test_topic_on_orb_recent_expanded_root_and_inspector(self):
        thread, _ = self.add_line()
        topic = "从对话提炼知识笔记与 RAG 资料"
        before, revision = self.store.load("A")
        with patch("attention.window.codex_titles", return_value={thread: topic}) as read:
            w = self.window()
            a, b = w.board.nodes
            self.assertEqual(w.view.titles[a], topic)
            self.assertEqual(len(w.view.orb_lines[a]), 2)
            self.assertIn(topic, w.view.overview(a))
            self.click(w, a)
            self.assertEqual(w.selected, b)
            self.assertEqual(w.view.titles[a], topic)
            self.assertEqual(w.shortcuts[0].accessibleName(), topic)
            self.assertEqual(w.scroll.widget().findChild(QLabel, "topic").text(), topic)
            self.assertEqual(w.visits.items[0].uid, b)
            self.assertEqual(w.board.dump(), before.dump())
            self.assertEqual(w.revision, revision)
            read.assert_called_once()

    def test_dense_topics_wrap_without_losing_width_or_splitting_identifiers(self):
        title = "从对话提炼知识笔记与 RAG 资料"
        first, last = title_lines(title, 220, 20)
        self.assertIn("RAG", last)
        self.assertNotIn("…", first + last)
        for width in (140, 210, 310):
            for size in (17, 20, 30):
                metrics = QFontMetrics(font(size, True))
                lines = title_lines(title * 4, width, size)
                self.assertLessEqual(len(lines), 2)
                self.assertTrue(all(metrics.horizontalAdvance(line) <= width for line in lines))
        for _ in range(10):
            self.add_line(turns=("a",))
        w = self.window()
        w.resize(910, 590)
        self.app.processEvents()
        self.assertEqual(len(w.view.orbs), 10)
        self.assertGreaterEqual(w.view.scale * w.view.orb_size, 15)
        self.assertFalse(w.grab().isNull())

    def test_manual_open_survives_refresh_until_response(self):
        _, path = self.add_line()
        self.add_line()
        w = self.window()
        a, b, c, d = w.board.nodes
        self.click(w, a)
        w.open_project("A")
        self.assertEqual(set(w.view.orbs), {c})
        self.append(w, path, logs.question("e"))
        self.assertEqual(set(w.view.orbs), {c})
        self.append(w, path, logs.answer("e"))
        self.assertEqual(set(w.view.orbs), {a, c})
        self.assertEqual(w.visits.items[0].uid, b)
        self.click(w, a)
        self.assertEqual(w.selected, b)
        self.assertEqual(w.visits.items[0].uid, b)

    def test_thinking_can_show_a_folded_branch_without_saving_the_expansion(self):
        _, path = self.add_line(turns=("a", "b", "c"))
        board, rev = self.store.load("A")
        a, b, c = board.nodes
        board.fold(a)
        rev = self.store.save("A", board, rev)
        w = self.window()
        self.assertEqual(len(w.view.orbs[a].members), 3)
        self.append(w, path, logs.question("d"))
        self.assertIn(c, w.view.rects)
        self.assertIn("思考中", w.view.activity_labels[c])
        self.assertEqual(w.board.folded, [a])
        self.append(w, path, logs.lines(logs.event("turn_aborted", "d")))
        self.assertEqual(set(w.view.orbs), {a})
        self.click(w, a)
        self.assertNotIn(b, w.view.rects)
        self.assertEqual(w.board.dump(), board.dump())
        self.assertEqual(self.store.projects()["A"], rev)

    def test_multiple_active_lines_and_manual_merge_round_trip(self):
        _, path1 = self.add_line()
        _, path2 = self.add_line()
        self.add_line()
        w = self.window()
        a, b, c, d, e, f = w.board.nodes
        self.append(w, path1, logs.question("m"))
        self.append(w, path2, logs.question("n"))
        self.assertEqual(set(w.view.orbs), {e})
        self.assertEqual(set(w.view.activity_labels), {b, d})
        self.assertEqual(set(w.view.paths), {(a, b), (c, d)})
        w.link.click()
        self.assertFalse(w.view.orbs)
        w.view.cancel()
        w.operate("merge", (a, c))
        self.append(w, path1, logs.answer("m"))
        self.append(w, path2, logs.answer("n"))
        w.focus_button.click()
        self.assertEqual(set(w.view.orbs), {a, e})
        self.assertEqual(len(w.view.orbs[a].members), 6)
        before = w.board.dump()
        self.click(w, a)
        self.assertEqual(w.view.g.groups[a], [a, c])
        self.assertEqual(w.board.dump(), before)
