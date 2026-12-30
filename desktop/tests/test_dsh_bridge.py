"""Use generated messages only, including when the installed DSH is explicitly tested."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from attention import Store, dsh
from attention.follow import attach_dsh_fork, follow, sources, stop, sync
from attention.native import DSH, read_turns


PARENT = "session-11111111-1234-1234-1234-123456789abc"
CHILD = "session-22222222-1234-1234-1234-123456789abc"


def write_log(path, letters, *, inherited=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [dict(type="session", version=4, id=path.parent.name, isSeeded=inherited)]

    def add(tag, **data):
        rows.append(dict(type=tag, seq=len(rows) - 1, data=data))

    for turn, letter in enumerate(letters, 1):
        add("turn/start", turn=turn)
        add("user/message", source=dict(kind="user"), content="Q" + letter)
        add("assistant/message", message=dict(content="A" + letter), turn=turn)
        add("turn/end", turn=turn, reason=dict(kind="completed"))
        if turn == 2 and inherited:
            add("session/end-seed", inherited=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


class BridgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = patch.dict(os.environ, DSH_HOME=temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.sessions = self.home / "sessions"
        self.store = Store(self.home / "test.sqlite3")
        self.addCleanup(self.store.close)
        self.parent = self.sessions / "workspace" / PARENT / "session.v4.jsonl"
        self.child = self.sessions / "workspace" / CHILD / "session.v4.jsonl"

    def test_navigation_requires_the_matching_local_log_and_expires(self):
        write_log(self.parent, "A")
        outside = self.home / PARENT / self.parent.name
        write_log(outside, "A")
        with self.assertRaises(ValueError):
            dsh.Navigation(outside, PARENT)
        with self.assertRaises(ValueError):
            dsh.Navigation(self.parent, CHILD)
        request = dsh.Navigation(self.parent, PARENT)
        self.assertIsNone(request.status())
        with patch.object(dsh.time, "time", return_value=request.expires / 1000 + 1):
            self.assertIs(request.status(), False)
        request.close()
        self.assertFalse(request.path.exists())

    def test_jump_by_id_not_title_and_wait_for_matching_ack(self):
        from attention.window import application, QApplication, MainWindow

        app = QApplication.instance() or application()
        for path in (self.parent, self.child):
            write_log(path, "AB")
            follow(self.store, "P", path)
        window = MainWindow(self.store)
        self.addCleanup(window.close)
        window.timer.stop()
        window.show()
        with patch("attention.window.QDesktopServices.openUrl", return_value=True):
            window.jump_to_node(f"{DSH}:{PARENT}#1")
            card = window.location
            old = card.navigation
            window.jump_to_node(f"{DSH}:{CHILD}#2")
            current = card.navigation
            old.close()
            message = json.loads(current.path.read_text("ascii"))
            self.assertEqual(set(message), {"sessionId", "token", "expires"})
            self.assertEqual(message["sessionId"], CHILD)
            self.assertNotEqual(old.token, message["token"])
            current.ack.write_text(old.token, "ascii")
            card.check_navigation()
            self.assertIs(card.navigation, current)
            current.ack.write_text(current.token, "ascii")
            card.check_navigation()
            self.assertIsNone(card.navigation)
            self.assertIn("已定位", card.hint.text())
            self.assertFalse(current.path.exists())
            self.assertFalse(current.ack.exists())
            window.return_from_location()
            app.processEvents()

    def test_reject_missing_turn_and_nonlocal_source(self):
        write_log(self.parent, "ABC")
        copy = self.home / PARENT / self.parent.name
        write_log(copy, "ABC")
        with patch.object(dsh, "_invoke") as call:
            for path, turn in [(self.parent, "4"), (copy, "2"), (self.parent, "0")]:
                with self.assertRaises(ValueError):
                    dsh.fork_turn(path, PARENT, turn)
            call.assert_not_called()

    def test_refuse_unverified_child(self):
        write_log(self.parent, "ABC")
        for letters, inherited in [("AB", False), ("XB", True), ("A", True)]:
            write_log(self.child, letters, inherited=inherited)
            with patch.object(dsh, "_invoke", return_value=CHILD) as call:
                with self.assertRaisesRegex(ValueError, "未核对"):
                    dsh.fork_turn(self.parent, PARENT, "2")
                call.assert_called_once_with(
                    self.sessions.resolve(), dict(sessionId=PARENT, turn=2, atSeq=7)
                )

    def check_graph(self, parent, child):
        board, _ = self.store.load("P")
        a, b, c = [f"{DSH}:{parent}#{i}" for i in (1, 2, 3)]
        d = f"{DSH}:{child}#3"
        self.assertEqual(set(board.nodes), {a, b, c, d})
        self.assertEqual(set(board.edges), {(a, b), (b, c), (b, d)})
        self.assertEqual(board.relation(b, d), "fork")
        self.assertEqual(board.relation(b, c), "next")

    def test_explicit_command_receipts(self):
        write_log(self.parent, "ABC")
        write_log(self.child, "ABD", inherited=True)
        key, _ = follow(self.store, "P", self.parent)
        branch = ("P", DSH, CHILD)

        def receipt(name="attention", turn=2, seq=7, cid="command"):
            start = dict(commandId=cid, name=name, args=f" fork {turn}", source=dict(kind="user"))
            done = dict(commandId=cid, kind="success", text="OK\n" + CHILD, sourceEventSeq=seq)
            with self.parent.open("a", encoding="utf8") as fp:
                for tag, data in [("command/run", start), ("command/done", done)]:
                    fp.write(json.dumps(dict(type=tag, data=data)) + "\n")
            sync(self.store, key)

        receipt(name="other")
        receipt(turn=1)
        receipt(seq=6)
        self.assertNotIn(branch, sources(self.store))
        receipt()
        self.assertIn(branch, sources(self.store))
        self.assertEqual(sync(self.store, branch), 1)
        self.check_graph(PARENT, CHILD)
        stop(self.store, branch)
        receipt()
        self.assertNotIn(branch, sources(self.store))

    def test_inherited_commands_are_not_new_forks(self):
        observed = dsh.CommandForks()
        observed.observe(
            dict(
                type="command/run",
                data=dict(
                    name="attention", args=" fork 2", commandId="c", source=dict(kind="user")
                ),
            )
        )
        observed.observe(
            dict(
                type="command/done",
                data=dict(commandId="c", kind="success", sourceEventSeq=7, text="OK\n" + CHILD),
            )
        )
        self.assertIn(CHILD, observed.receipts)
        observed.observe(dict(type="session/end-seed"))
        self.assertFalse(observed.receipts)

    def test_confirm_once_and_wait_for_new_answer(self):
        from attention.window import QApplication, MainWindow, QMessageBox, QPushButton, application

        app = QApplication.instance() or application()
        write_log(self.parent, "ABC")
        write_log(self.child, "AB", inherited=True)
        follow(self.store, "P", self.parent)
        window = MainWindow(self.store)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.close)
        window.show()
        window.select(f"{DSH}:{PARENT}#2")
        app.processEvents()
        btn = next(b for b in window.findChildren(QPushButton) if b.text().startswith("从这一轮分叉"))
        with patch.object(dsh, "_invoke", return_value=CHILD) as call, patch.object(
            QMessageBox, "question", side_effect=[QMessageBox.No, QMessageBox.Yes]
        ), patch.object(QMessageBox, "exec_", return_value=0), patch.object(
            QMessageBox, "warning"
        ) as failed:
            btn.click()
            call.assert_not_called()
            btn.click()
            self.assertTrue(window.fork_job.wait(5000))
            app.processEvents()
            failed.assert_not_called()
            call.assert_called_once()
        window.close()
        key = ("P", DSH, CHILD)
        self.assertIn(key, sources(self.store))
        self.assertEqual(sync(self.store, key), 0)
        write_log(self.child, "ABD", inherited=True)
        self.assertEqual(sync(self.store, key), 1)
        self.check_graph(PARENT, CHILD)
        stop(self.store, key)
        follow(self.store, "P", self.child)
        self.check_graph(PARENT, CHILD)

    def fixture(self, mode):
        # Use the same Host composition as the adapter, replacing only the entry point.
        with tempfile.TemporaryDirectory(dir=self.home) as tmp:
            shutil.copyfile(
                Path(dsh.__file__).with_name("fork.patch.yml"), Path(tmp, "fork.patch.yml")
            )
            shutil.copyfile(Path(__file__).with_name("dsh_fixture.mjs"), Path(tmp, "bridge.mjs"))
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.upper().startswith(("DSH_", "DEEPSEEK_", "ATTENTION_"))
            }
            env.update(
                DSH_HOME=tmp,
                HOME=tmp,
                USERPROFILE=tmp,
                DSH_TELEMETRY_MODE="DISABLED",
                ATTENTION_DSH_SESSIONS=str(self.sessions),
                ATTENTION_FIXTURE=mode,
            )
            exe = shutil.which("dsh.cmd" if os.name == "nt" else "dsh")
            self.assertIsNotNone(exe)
            proc = subprocess.run(
                [exe, "sdk-preset", "--patch", "fork.patch.yml"],
                cwd=tmp,
                env=env,
                capture_output=True,
                timeout=35,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
            return json.loads(proc.stdout)

    @unittest.skipUnless(os.getenv("ATTENTION_TEST_DSH") == "1", "opt-in DSH integration")
    def test_three_separate_real_hosts(self):
        self.sessions.mkdir()
        seed = self.fixture("seed")
        self.assertEqual(seed["messages"], ["QA", "AA", "QB", "AB", "QC", "AC"])
        parent = seed["sessionId"]
        (original,) = self.sessions.glob(f"*/{parent}/*.zstd")
        before = original.read_bytes()
        key, count = follow(self.store, "P", original)
        self.assertEqual(count, 3)
        result = dsh.fork_turn(original, parent, "2")
        child, target, seq = result
        self.assertNotEqual(parent, child)
        self.assertGreater(seq, 2)
        self.assertEqual([t.question for t, _ in read_turns(target, DSH, child)], ["QA", "QB"])
        attach_dsh_fork(self.store, key, "2", result)
        self.assertEqual(sync(self.store, ("P", DSH, child)), 0)
        resumed = self.fixture(child)
        self.assertEqual(resumed["messages"], ["QA", "AA", "QB", "AB", "QD", "AD"])
        self.assertEqual(sync(self.store, ("P", DSH, child)), 1)
        self.check_graph(parent, child)
        self.assertEqual(before, original.read_bytes())
        # Neither a different turn nor a non-ending event is an acceptable cut.
        with self.assertRaisesRegex(ValueError, "fork-failed"):
            dsh._invoke(self.sessions, dict(sessionId=parent, turn=3, atSeq=seq))
        self.assertEqual(len(list(self.sessions.rglob("*.zstd"))), 2)
