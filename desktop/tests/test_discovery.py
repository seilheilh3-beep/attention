"""Local workspace discovery using temporary logs. No real clients or home directories."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import zstandard

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from attention import Store
from attention.discovery import Discovery, disable, enable, watches
from attention.follow import follow, sources, stop, sync_all, pending
from attention.native import CODEX


def lines(*items):
    return b"".join(json.dumps(x, ensure_ascii=False).encode() + b"\n" for x in items)


def event(name, turn="1", **extra):
    return dict(type="event_msg", payload=dict(type=name, turn_id=turn, **extra))


def question(turn="1"):
    return lines(event("task_started", turn), event("user_message", turn, message="问题" + turn))


def answer(turn="1"):
    return lines(event("task_complete", turn, last_agent_message="答复" + turn + "。还有细节。"))


def history(*turns):
    records = []
    for turn in turns:
        records.extend(json.loads(line) for line in (question(turn) + answer(turn)).splitlines())
    return lines(*(dict(r, ordinal=i) for i, r in enumerate(records, 1)))


class ProjectDiscovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(self.home)}))
        self.folder = self.home / "工作 目录"
        self.other = self.folder / "child"
        self.other.mkdir(parents=True)
        self.logs = self.home / "sessions"
        self.logs.mkdir()
        self.db = self.home / "test.db"
        self.store = Store(self.db)
        self.addCleanup(self.store.close)
        self.store.create("A")
        self.store.create("B")
        self.scanner = Discovery()

    def log(self, folder=None, when=None, content=None, **metadata):
        tid = str(uuid4())
        now = when or datetime.now(timezone.utc)
        info = dict(
            id=tid,
            timestamp=now.isoformat(),
            source="vscode",
            originator="Codex Desktop",
            thread_source="user",
            cwd=str(folder or self.folder),
        )
        info.update(metadata)
        path = self.logs / f"rollout-{now.astimezone():%Y-%m-%dT%H-%M-%S}-{tid}.jsonl"
        raw = lines(dict(type="session_meta", payload=info))
        path.write_bytes(raw + (question() + answer() if content is None else content))
        return ("A", CODEX, tid), path

    def test_scope_time_background_and_idempotency(self):
        today = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        self.log(when=today - timedelta(seconds=1))
        key, _ = self.log(when=today)
        self.log(self.other)
        self.log(source="exec", originator="codex_exec")
        self.log(source={"subagent": {"other": "review"}})
        self.log(originator="Code Extension")
        self.log(originator=None)
        self.log(thread_source="automation")
        self.log(parent_thread_id=str(uuid4()))
        self.log(id="mismatched")
        self.assertEqual(sync_all(self.store), ({}, []))
        self.assertEqual(sources(self.store), {})
        enable(self.store, "A", self.folder, today=True)
        self.assertEqual(sync_all(self.store, self.scanner), ({key: 1}, []))
        self.assertEqual(list(sources(self.store)), [key])
        revision = self.store.projects()
        self.assertEqual(sync_all(self.store, self.scanner), ({}, []))
        self.assertEqual(sync_all(self.store), ({}, []))
        self.assertEqual(revision, self.store.projects())

    def test_mixed_windows_short_and_long_directory_names(self):
        long_path = self.home / "long username" / "Test project"
        long_path.mkdir(parents=True)
        folder = long_path.resolve()
        short_path = folder.parent.parent / "LONGUS~1" / "TESTPR~1"
        mixed = short_path.parent / folder.name
        key, _ = self.log(mixed)
        self.log(mixed / "extra")
        self.log(short_path.parent / "Other project")
        enable(self.store, "A", folder, today=True)
        with patch("attention.discovery._short_path", return_value=short_path) as lookup:
            self.assertEqual(sync_all(self.store), ({key: 1}, []))
            lookup.assert_called_once_with(folder)
        self.assertEqual(list(sources(self.store)), [key])

    def test_project_only_sync_and_midnight_cutoff(self):
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        key, path = self.log(when=today)
        # Filename in a different time zone. The header carries the exact timestamp.
        path.rename(
            path.with_name(f"rollout-{today-timedelta(hours=8):%Y-%m-%dT%H-%M-%S}-{key[2]}.jsonl")
        )
        self.log(self.other)
        enable(self.store, "A", self.folder, today=True)
        enable(self.store, "B", self.other, today=True)
        self.assertEqual(sync_all(self.store, project="A"), ({key: 1}, []))
        self.assertFalse(sources(self.store, "B"))
        self.assertEqual(len(sync_all(self.store)[0]), 1)

    def test_header_only_partial_write_two_turns_and_unrelated_root(self):
        enable(self.store, "A", self.folder, today=True)
        key, path = self.log(content=b"")
        header = path.read_bytes()
        path.write_bytes(header[:24])
        self.assertEqual(sync_all(self.store, self.scanner), ({}, []))
        self.assertFalse(sources(self.store))
        path.write_bytes(header)
        self.assertEqual(sync_all(self.store, self.scanner), ({}, []))
        self.assertEqual(list(sources(self.store)), [key])
        self.assertEqual(self.store.export("A"), [])
        path.write_bytes(header + question() + answer()[:-6])
        self.assertEqual(sync_all(self.store, self.scanner), ({}, []))
        with path.open("ab") as out:
            out.write(answer()[-6:])
        self.assertEqual(sync_all(self.store, self.scanner), ({key: 1}, []))
        board, rev = self.store.load("A")
        first = next(iter(board.nodes))
        board.nodes[first]["title"] = "保留我的标题"
        self.store.save("A", board, rev)
        other, _ = self.log()
        with path.open("ab") as out:
            out.write(question("2") + answer("2"))
        self.assertEqual(sync_all(self.store, self.scanner), ({key: 1, other: 1}, []))
        board, _ = self.store.load("A")
        self.assertEqual(len(board.graph().roots), 2)
        self.assertEqual(board.edges, [(first, "Codex:" + key[2] + "#2")])
        self.assertEqual(board.nodes[first]["title"], "保留我的标题")
        self.assertNotIn("还有细节", board.dump())

    def test_unfollow_survives_restart_disable_and_explicit_reattach(self):
        enable(self.store, "A", self.folder, today=True)
        key, path = self.log()
        sync_all(self.store)
        stop(self.store, key)
        with path.open("ab") as f:
            f.write(question("2") + answer("2"))
        reopened = Store(self.db)
        self.addCleanup(reopened.close)
        self.assertEqual(sync_all(reopened), ({}, []))
        self.assertFalse(sources(reopened))
        self.assertEqual(follow(reopened, "A", path), (key, 1))
        disable(reopened, "A")
        self.log()
        with path.open("ab") as f:
            f.write(question("3") + answer("3"))
        self.assertEqual(sync_all(reopened), ({key: 1}, []))
        self.assertEqual(len(reopened.export("A")), 3)
        self.assertEqual(list(sources(reopened)), [key])

    def test_two_roots_resume_after_downtime_and_compacted_log(self):
        yesterday = datetime.now(timezone.utc) - timedelta(days=1)
        self.log(when=yesterday)
        enable(self.store, "A", self.folder)
        with self.assertRaises(ValueError):
            enable(self.store, "B", self.folder)
        with self.assertRaises(ValueError):
            enable(self.store, "A", self.other)
        enable(self.store, "B", self.other)
        key, path = self.log(when=datetime.now(timezone.utc) + timedelta(seconds=1))
        path.with_suffix(".jsonl.zst").write_bytes(
            zstandard.ZstdCompressor().compress(path.read_bytes())
        )
        path.unlink()
        key2, _ = self.log(self.other, when=datetime.now(timezone.utc) + timedelta(seconds=1))
        other = Store(self.db)
        self.addCleanup(other.close)
        self.assertEqual(len(watches(other)), 2)
        self.assertEqual(sync_all(other), ({key: 1, ("B", CODEX, key2[2]): 1}, []))
        self.assertEqual(sync_all(self.store), ({}, []))

    def test_paginated_fork_and_independent_replies_even_when_merged(self):
        enable(self.store, "A", self.folder, today=True)
        # Force the fork to sort first, as can also happen on a clock tie.
        now = datetime.now(timezone.utc)
        parent, p = self.log(when=now + timedelta(microseconds=1), content=history("a", "b", "c"))
        child, q = self.log(
            when=now,
            content=history("d"),
            forked_from_id=parent[2],
            forked_from_ordinal_exclusive=7,
            history_mode="paginated",
        )
        self.assertEqual(sync_all(self.store), ({parent: 3, child: 1}, []))
        b, rev = self.store.load("A")
        a, middle, c, d = b.nodes
        self.assertEqual(b.edges, [(a, middle), (middle, c), (middle, d)])
        self.assertEqual(b.relation(middle, d), "fork")
        self.assertEqual(b.relation(middle, c), "next")
        b.merge(c, d)
        self.assertCountEqual(b.graph().relations[middle, c], ["fork", "next"])
        self.store.save("A", b, rev)
        with p.open("ab") as stream:
            stream.write(question("e") + answer("e"))
        with q.open("ab") as stream:
            stream.write(question("f") + answer("f"))
        self.assertEqual(sync_all(self.store), ({parent: 1, child: 1}, []))
        b, rev = self.store.load("A")
        e, f = list(b.nodes)[-2:]
        self.assertEqual(b.edges[-2:], [(c, e), (d, f)])
        self.assertEqual(b.graph().relations[c, f], ["next"])
        b.split(c)
        b.cut((middle, d))
        self.store.save("A", b, rev)
        self.assertEqual(sync_all(self.store), ({}, []))
        b, _ = self.store.load("A")
        self.assertNotIn((middle, d), b.edges)
        b.restore()
        self.assertEqual(b.graph().relations[middle, d], ["fork"])

    def test_native_forks_follow_their_parent_across_worktrees_and_projects(self):
        parent, path = self.log(content=history("a", "b"))
        follow(self.store, "A", path)
        follow(self.store, "B", path)
        self.assertEqual(self.scanner.scan(self.store), [])
        child, _ = self.log(
            self.other, content=history("c"), forked_from_id=parent[2],
            forked_from_ordinal_exclusive=4,
        )
        grandchild, _ = self.log(
            self.other, content=history("d"), forked_from_id=child[2],
            forked_from_ordinal_exclusive=4,
        )
        self.log(self.other)
        self.log(self.other, forked_from_id=parent[2], thread_source="automation")
        self.log(self.other, forked_from_id=parent[2], subagent_history_start_ordinal=1)
        self.log(self.other, forked_from_id=parent[2], originator="Code Extension")
        self.log(self.other, forked_from_id=str(uuid4()))
        self.assertEqual(sync_all(self.store, self.scanner, project="A"), ({child: 1, grandchild: 1}, []))
        self.assertEqual(len(sources(self.store, "B")), 1)
        self.assertEqual(set(self.store.one_off_threads("A")), {child[2], grandchild[2]})
        self.assertFalse(watches(self.store))
        counts, errors = sync_all(self.store, self.scanner)
        self.assertFalse(errors)
        self.assertEqual(counts, {("B", CODEX, child[2]): 1, ("B", CODEX, grandchild[2]): 1})
        for name in ("A", "B"):
            board, _ = self.store.load(name)
            a, b, c, d = board.nodes
            self.assertEqual(board.edges, [(a, b), (a, c), (c, d)])
            self.assertEqual(board.relation(a, c), "fork")
        stop(self.store, child)
        self.assertEqual(sync_all(self.store), ({}, []))
        self.assertNotIn(child, sources(self.store))
        self.assertIn(("B", CODEX, child[2]), sources(self.store))

    def test_live_fork_before_first_reply_and_after_cancellation(self):
        from attention.window import application, QApplication, MainWindow

        self.app = app = QApplication.instance() or application()
        parent, path = self.log(content=history("a", "b"))
        follow(self.store, "A", path)
        w = MainWindow(self.store)
        self.addCleanup(w.close)
        w.timer.stop()
        w.show()
        app.processEvents()

        def poll():
            w.refresh()
            self.assertIsNotNone(w.poll)
            self.assertTrue(w.poll.wait(10000))
            for _ in range(3):
                app.processEvents()

        poll()
        self.assertTrue(w.live_button.isHidden())
        anchor = next(iter(w.board.nodes))
        branch, q = self.log(
            self.other, content=b"", forked_from_id=parent[2],
            history_base=dict(thread_id=parent[2], end_ordinal_exclusive=4),
        )
        poll()
        self.assertEqual(w.view.activity_labels, {anchor: "新分叉"})
        self.assertIn(branch, w.links)
        self.assertFalse(w.store.unread("A"))
        with q.open("ab") as f:
            f.write(lines(event("task_started", "c"), dict(type="response_item",
                    payload=dict(type="message", role="user", content="查看这个分支"))))
        poll()
        self.assertEqual(w.view.activity_labels, {anchor: "分叉 · 思考中"})
        self.assertIn("查看这个分支", w.live_button.text())
        self.assertEqual(len(w.board.nodes), 2)
        with patch("attention.window.QDesktopServices.openUrl", return_value=True) as opened:
            w.open_live(branch)
            self.assertEqual(opened.call_args.args[0].toString(), "codex://threads/" + branch[2])
        with q.open("ab") as f:
            f.write(lines(event("turn_aborted", "c")))
        poll()
        self.assertNotIn("思考中", w.live_button.text())
        self.assertEqual(len(w.board.nodes), 2)
        with q.open("ab") as f:
            f.write(history("d"))
        poll()
        child = next(reversed(w.board.nodes))
        self.assertEqual(w.view.fork_heads, {child})
        self.assertIn((anchor, child), w.board.edges)
        self.assertTrue(w.live_button.isHidden())
        self.assertFalse(w.view.activity_labels)
        with q.open("ab") as f:
            f.write(question("e"))
        poll()
        self.assertEqual(w.view.activity_labels, {child: "思考中"})
        with patch("attention.window.time.time", return_value=w.live_until + 1):
            w.refresh(False)
            self.assertEqual(w.view.activity_labels, {child: "待回复"})
        with q.open("ab") as f:
            f.write(answer("e"))
        poll()
        self.assertEqual(len(w.board.nodes), 4)
        self.assertTrue(w.live_button.isHidden())

    def test_inherited_prefix_is_not_repeated_or_counted_as_unread(self):
        key, p = self.log(content=history("a", "b", "c"))
        follow(self.store, "A", p)
        fork, q = self.log(content=history("a", "b"), forked_from_id=key[2])
        self.assertEqual(follow(self.store, "A", q), (fork, 0))
        with q.open("ab") as stream:
            stream.write(question("fork-1") + answer("fork-1"))
        self.assertEqual(sync_all(self.store), ({fork: 1}, []))
        b, rev = self.store.load("A")
        a, middle, c, d = b.nodes
        self.assertEqual(b.edges[-1], (middle, d))
        self.assertEqual(self.store.unread("A"), {d})
        self.assertEqual(b.graph().describe((middle, d)), "原生分叉")
        self.assertEqual(sync_all(self.store), ({}, []))
        self.assertEqual(self.store.load("A")[1], rev)

    def test_fork_needs_tracked_parent_and_evidence_of_a_matching_turn(self):
        key, p = self.log(content=history("a", "b"))
        follow(self.store, "A", p)
        for project, extra in [
            ("B", dict(forked_from_ordinal_exclusive=4)),
            ("A", dict()),
            ("A", dict(forked_from_ordinal_exclusive=0)),
            ("A", dict(forked_from_ordinal_exclusive=99999)),
            ("A", dict(parent_thread_id=key[2], forked_from_ordinal_exclusive=4)),
            ("A", dict(history_base={"thread_id": str(uuid4()), "end_ordinal_exclusive": 4})),
        ]:
            child, q = self.log(content=history("other"), forked_from_id=key[2], **extra)
            follow(self.store, project, q)
            b, _ = self.store.load(project)
            self.assertIn(CODEX + ":" + child[2] + "#other", b.graph().roots)
        _, q = self.log(
            content=history("child"),
            forked_from_id=key[2],
            history_base=dict(thread_id=key[2], end_ordinal_exclusive=4),
        )
        follow(self.store, "A", q)
        b, _ = self.store.load("A")
        self.assertEqual(b.edges[-1], (next(iter(b.nodes)), next(reversed(b.nodes))))
        stop(self.store, key)
        _, q = self.log(
            content=history("independent"), forked_from_id=key[2], forked_from_ordinal_exclusive=4
        )
        follow(self.store, "A", q)
        b, _ = self.store.load("A")
        self.assertIn(next(reversed(b.nodes)), b.graph().roots)

    def test_upgrade_indexes_old_turns_without_rewriting_the_graph_or_undo(self):
        _, p = self.log(content=history("a", "b", "c", "d"))
        follow(self.store, "A", p)
        b, rev = self.store.load("A")
        a, middle, c, d = b.nodes
        b.redirect((middle, c), (a, c))
        b.connect(d, a)
        b.fold(c)
        b.merge(middle, c)
        self.store.save("A", b, rev)
        self.assertCountEqual(b.graph().relations[a, middle], ["next", "idea"])
        with self.store.conn:
            self.store.conn.execute("DELETE FROM source_turns")
        snapshots = lambda: self.store.conn.execute("SELECT * FROM history").fetchall()
        saved = snapshots()
        self.assertTrue(pending(self.store))
        self.assertEqual(sync_all(self.store), ({}, []))
        self.assertFalse(pending(self.store))
        after, rev = self.store.load("A")
        self.assertEqual(after.dump(), b.dump())
        self.assertEqual(snapshots(), saved)
        self.assertEqual(after.origins[c], middle)
        after.split(middle)
        self.assertEqual(after.relation(a, c), "idea")
        self.assertEqual(after.relation(d, a), "idea")
        self.store.step("A", rev, -1)
        before, _ = self.store.load("A")
        self.assertEqual(before.graph().describe((middle, c)), "会话延续")

    def test_merged_menu_selects_the_original_thread_and_highlights_fork(self):
        from attention.window import application, QApplication, MainWindow
        from PyQt5.QtWidgets import QPushButton

        self.app = app = QApplication.instance() or application()
        parent, p = self.log(content=history("a", "b"))
        follow(self.store, "A", p)
        child, q = self.log(
            content=history("c"), forked_from_id=parent[2], forked_from_ordinal_exclusive=4
        )
        follow(self.store, "A", q)
        w = MainWindow(self.store)
        self.addCleanup(w.close)
        w.timer.stop()
        w.show()
        app.processEvents()
        a, b, c = w.board.nodes
        self.assertEqual(w.view.overview((a, c)), "原生分叉")
        w.select(c)
        next(
            btn
            for btn in w.scroll.widget().findChildren(QPushButton)
            if btn.text().startswith("分叉自")
        ).click()
        self.assertEqual(w.selected, a)
        w.operate("merge", (b, c))
        self.assertIn("原生分叉", w.view.overview((a, b)))
        w.grab()
        with patch("attention.window.QDesktopServices.openUrl", return_value=True) as opened:
            w.jump_to_node(b)
            opened.assert_not_called()
            first, second = w.jump_menu.actions()
            self.assertIn("会话 1", first.text())
            self.assertIn("会话 2", second.text())
            second.trigger()
            w.jump_menu.close()
            self.assertEqual(opened.call_args.args[0].toString(), "codex://threads/" + child[2])
            self.assertEqual(w.location.node["turn"], "c")

    def test_gui_catches_external_chat_and_skips_manual_picker(self):
        from attention.window import application, QApplication, MainWindow

        self.app = app = QApplication.instance() or application()
        enable(self.store, "A", self.folder, today=True)
        w = MainWindow(self.store)
        self.addCleanup(w.close)
        w.timer.stop()
        w.show()
        app.processEvents()

        def poll():
            w.refresh()
            self.assertTrue(w.poll.wait(5000))
            for _ in range(3):
                app.processEvents()

        with patch("attention.window.QDesktopServices.openUrl", return_value=True) as send:
            key, path = self.log(content=question())
            poll()
            send.assert_not_called()
            self.assertIn(key, w.links)
            self.assertIn("自动发现", w.count.text())
            self.assertIn("1 轮待回复", w.count.text())
            self.assertFalse(w.board.nodes)
            with path.open("ab") as out:
                out.write(answer())
            poll()
            self.assertEqual(w.selected, "Codex:" + key[2] + "#1")
            self.assertNotIn("待回复", w.count.text())
            self.assertIn(w.selected, w.view.g.roots)
            w.new_chat_button.click()
            send.assert_called_once()
            self.assertIsNone(w.launch)
            self.assertFalse(w.connect_bar.isVisible())
            w.toggle_discovery()
            self.assertNotIn("自动发现", w.count.text())
            self.assertIn(key, w.links)
            self.assertEqual(len(w.board.nodes), 1)
