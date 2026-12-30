"""The single-file core must work when copied without the desktop package."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

from attention_core import ask, node, outline, summarize

ROOT = Path(__file__).resolve().parents[1]


class CoreTests(unittest.TestCase):
    def test_same_ids_in_three_agents_do_not_share_history(self):
        common = dict(project="P", thread="shared#room", turn="1#%", summary="起点")
        first = dict(common, agent="A")
        second = dict(common, agent="B")
        sent = []

        def worker(prompt, source):
            sent.append((prompt, source))
            return dict(thread=common["thread"], turn=common["turn"], answer="已整理。")

        third, _ = ask(worker, "P", "C", "整理", parents=[first, second])
        graph = outline([third, first, second])
        self.assertEqual(sent, [("整理", None)])
        self.assertEqual(len(graph["nodes"]), 3)
        self.assertEqual(len(graph["roots"]), 2)
        self.assertEqual(graph["edges"], [[root, "C:shared#room#1%23%25"] for root in graph["roots"]])

    def test_core_dependency_boundary(self):
        # Also catch imports of storage, network or host-specific modules in functions.
        import ast

        tree = ast.parse((ROOT / "attention_core.py").read_text(encoding="utf-8"))
        modules = set()
        for stmt in ast.walk(tree):
            if isinstance(stmt, ast.Import):
                modules.update(name.name for name in stmt.names)
            elif isinstance(stmt, ast.ImportFrom):
                modules.add("." * stmt.level + (stmt.module or ""))
        roots = {name.partition(".")[0] for name in modules}
        self.assertFalse(roots - sys.stdlib_module_names, modules)
        self.assertFalse(roots & {"sqlite3", "socket", "http", "tkinter"}, modules)

    def test_caller_supplies_transport(self):
        def answer(prompt, source):
            self.assertEqual(prompt, "还有什么？")
            self.assertEqual(source, origin)
            return dict(thread="test", turn="2", answer="一句话。\n完整正文", summary="结论")

        origin = dict(agent="Local", thread="test", turn="1")
        a = dict(origin, project="P", summary="开始")
        b, full = ask(answer, "P", "Local", "还有什么？", source=origin)
        self.assertEqual(b["summary"], "结论")
        self.assertIn("完整正文", full)
        graph = outline([a, b])
        self.assertNotIn("完整正文", str(graph))
        self.assertEqual(graph["edges"], [["Local:test#1", "Local:test#2"]])
        with self.assertRaises(ValueError):
            ask(answer, "P", "Other", "还有什么？", source=origin)

    def test_skip_empty_introductions(self):
        for intro in ("有。", "好的！", "已修复。", "明白了。", "## 结论\n"):
            self.assertEqual(summarize(intro + "**新增会话追踪。** 还要测试。"), "新增会话追踪。")
        self.assertEqual(summarize("有。", "能恢复吗？"), "提问 · 能恢复吗？")
        self.assertEqual(summarize("[处理摘要](https://example.com/) 已更新。"), "处理摘要 已更新。")
        self.assertLessEqual(len(summarize("例" * 200)), 100)

    def test_local_caveat_and_host_review(self):
        summary = summarize("已经做好，新版 Attention 已打开。\n支持离线同步。但只记录完整问答。第三句。")
        self.assertEqual(summary, "支持离线同步。但只记录完整问答。")
        turn, full = ask(
            lambda *_: dict(
                thread="sample",
                turn="1",
                answer="原文",
                title="需要联网吗？",
                review="从线上到离线",
                summary=summary,
            ),
            "P",
            "Local",
            "能离线吗？",
        )
        item = next(iter(outline([turn])["nodes"].values()))
        self.assertEqual(
            (item["title"], item["summary"], item["review"]), ("需要联网吗？", summary, "从线上到离线")
        )
        self.assertNotIn(full, str(item))

    def setUp(self):
        self.raw = (ROOT / "examples/turns.jsonl").read_bytes()
        self.events = [json.loads(line) for line in self.raw.splitlines()]

    def test_resume_from_an_older_turn(self):
        first, second, third = self.events
        before = outline([first, second])
        origin = before["nodes"][before["roots"][0]]["source"]
        self.assertEqual(origin, third["parents"][0])
        graph = outline([first, second, third, dict(third, summary="补充两条标准")])
        self.assertEqual(len(graph["roots"]), 1)
        self.assertEqual(len(graph["nodes"]), 3)
        self.assertEqual([a for a, _ in graph["edges"]], graph["roots"] * 2)
        self.assertEqual(graph["nodes"][graph["edges"][1][1]]["summary"], "补充两条标准")

    def test_host_independence(self):
        raw = dict(
            self.events[0], messages=["private"], tools=["private"], url="https://example.com/"
        )
        expected = outline([raw])
        self.assertNotIn("private", json.dumps(expected))
        self.assertNotIn("private", json.dumps(node(raw)))
        self.assertEqual(next(iter(expected["nodes"].values()))["source"]["url"], raw["url"])
        other = dict(raw, thread="other")
        self.assertEqual(len(outline([raw, other])["roots"]), 2)
        left = dict(raw, thread="abc#", turn="z")
        right = dict(raw, thread="abc", turn="#z")
        self.assertEqual(len(outline([left, right])["nodes"]), 2)

    def test_missing_or_invalid_reference(self):
        first, second, _ = self.events
        for records in (
            [second],
            [first, dict(second, project="another")],
            [dict(first, parents=["1"])],
            [dict(first, summary="")],
        ):
            with self.assertRaises(ValueError):
                outline(records)

    def test_jsonl_without_site_packages(self):
        p = subprocess.run(
            [sys.executable, "-I", "-S", str(ROOT / "attention_core.py")],
            input=self.raw,
            stdout=subprocess.PIPE,
            check=True,
        )
        self.assertEqual(json.loads(p.stdout), outline(self.events))
