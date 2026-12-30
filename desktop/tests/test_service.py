"""Isolated sessions. The engine must keep working without processing GUI events."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from attention import Store
from attention.native import CODEX
from attention.service import WorkService, STALE_AFTER


def event(kind, number, **data):
    return {"type": "event_msg", "payload": {"type": kind, "turn_id": number, **data}}


class ServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, CODEX_HOME=tmp.name, DSH_HOME=tmp.name))
        self.db = Store(self.home / "test.db")
        self.addCleanup(self.db.close)
        self.db.create("A")
        self.service = WorkService(self.db)
        self.addCleanup(self.service.shutdown)
        self.tid = str(uuid4())
        self.log = self.home / "sessions" / f"rollout-{self.tid}.jsonl"
        self.log.parent.mkdir()
        self.append(dict(type="session_meta", payload=dict(id=self.tid, source="vscode",
                    cwd=tmp.name, originator="Codex Desktop")))
        self.key, _ = self.service.attach("A", self.log)

    def append(self, *records):
        with self.log.open("ab") as stream:
            for record in records:
                stream.write((json.dumps(record) + "\n").encode())

    def question(self):
        self.append(event("task_started", "1"), event("user_message", "1", message="示例问题"))

    def answer(self):
        self.append(event("task_complete", "1", last_agent_message="示例答复"))

    def until(self, predicate):
        deadline = time.monotonic() + 6
        while not predicate():
            if time.monotonic() > deadline:
                self.fail(f"monitor did not update: {self.service.report.errors}")
            time.sleep(.02)

    def test_no_qt_dependency(self):
        subprocess.run([sys.executable, "-B", "-S", "-c",
                        "from attention.service import WorkService; import sys; "
                        "assert not any(m.startswith('PyQt') for m in sys.modules)"],
                       cwd=Path(__file__).resolve().parents[1], check=True)

    def test_snapshot_lifetime_unread_and_restart(self):
        self.question()
        self.assertFalse(self.service.sync().errors)
        before = self.service.snapshot()
        self.assertEqual(before.live[self.key], "thinking")
        with self.assertRaises(TypeError):
            before.activity[self.key] = None
        late = self.service.snapshot(now=before.activity[self.key].modified + STALE_AFTER)
        self.assertEqual(late.live[self.key], "waiting")
        self.assertFalse(self.service.inbox())
        self.assertFalse(self.db.load("A")[0].nodes)
        self.answer()
        self.service.start(.05)
        self.until(lambda: self.service.inbox() and not self.service.snapshot().live)
        self.service.shutdown()
        self.assertFalse(self.service.running)
        self.assertEqual(before.live[self.key], "thinking")
        self.service.start(.05)
        self.until(lambda: self.service.report.counts == {})
        self.assertEqual(len(self.db.load("A")[0].nodes), 1)
        ref, = self.service.inbox()
        self.service.mark_read(*ref)
        self.assertFalse(self.service.inbox())
        self.service.detach(self.key)
        self.assertFalse(self.service.snapshot().activity)

    def test_window_close_does_not_own_sync_or_acknowledge_replies(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from attention.window import QApplication, MainWindow, application
        from attention.desktop_host import DesktopHost, QSystemTrayIcon

        self.app = QApplication.instance() or application()
        self.service.start(.05)
        w = MainWindow(self.service)
        self.addCleanup(w.close)
        with patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True):
            host = DesktopHost(self.app, w)
        self.addCleanup(host.shutdown)
        host.restore()
        self.assertFalse(self.app.quitOnLastWindowClosed())
        self.assertTrue(w.close())
        self.assertFalse(w.timer.isActive())
        self.assertTrue(self.service.running)
        # No app.processEvents() or Qt timer is allowed to drive work here.
        self.question()
        self.until(lambda: self.key in self.service.snapshot().live)
        host.update_tray()
        self.assertIn("思考中", host.status.text())
        self.answer()
        self.until(lambda: self.service.inbox() and not self.service.snapshot().live)
        host.update_tray()
        self.assertIn("1 条未读", host.status.text())
        host.activated(QSystemTrayIcon.DoubleClick)
        self.assertTrue(w.isVisible())
        self.assertTrue(w.timer.isActive())
        self.assertEqual(len(w.board.nodes), 1)
        self.assertEqual(len(w.inbox), 1)
        with patch.object(QApplication, "quit") as quit_app:
            host.quit()
            quit_app.assert_called_once()
        host.shutdown()
        self.assertFalse(self.service.running)
        self.assertFalse(host.tray.isVisible())

    def test_second_shortcut_activates_existing_database_only(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from attention.window import QApplication, application
        from attention.desktop_host import DesktopInstance

        self.app = QApplication.instance() or application()
        first, second = DesktopInstance(self.db.path), DesktopInstance(self.db.path)
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        self.assertTrue(first.acquire("open"))
        calls = []
        first.restore = calls.append
        self.assertFalse(second.acquire("latest"))
        first.receive()
        first.receive()
        self.assertEqual(calls, ["latest"])
        self.assertFalse(first.request.exists())
        first.close()
        self.assertTrue(second.acquire("open"))
