import argparse
import json
import os
from pathlib import Path
import sys
from . import Store, read_records
from .adapters import ADAPTERS
from .follow import follow, sync_all, stop, sources
from .discovery import enable, disable
from .native import CODEX, discover
from .service import WorkService


def main():
    parser = argparse.ArgumentParser(description="Attention · 本地脉络图")
    parser.add_argument("--db", type=Path, help="使用独立的 SQLite 文件")
    view = parser.add_mutually_exclusive_group()
    view.add_argument("--review", action="store_true", help="打开项目的脉络回顾")
    view.add_argument("--latest", action="store_true", help="展开并定位最近同步的问答")
    commands = parser.add_subparsers(dest="cmd")
    add = commands.add_parser("ingest", help="从文件或 UTF-8 标准输入接收节点")
    add.add_argument("path", nargs="?", default="-")
    add.add_argument("--format", choices=list(ADAPTERS), default="nodes")
    commands.add_parser("list")
    commands.add_parser("export").add_argument("project")
    link = commands.add_parser("follow", help="接入一份本机日志，桌面运行时自动更新")
    link.add_argument("project")
    source = link.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path)
    source.add_argument("--current", action="store_true", help="当前 Codex 对话")
    commands.add_parser("sync", help="同步一次所有已接入的会话")
    watch = commands.add_parser("watch", help="自动发现指定目录的新 Codex 桌面会话")
    watch.add_argument("project")
    watch.add_argument("folder", type=Path)
    watch.add_argument("--today", action="store_true", help="包括本地时间今天新建的会话")
    commands.add_parser("unwatch", help="关闭项目自动发现，保留已接入的会话").add_argument("project")
    unlink = commands.add_parser("unfollow", help="停止同步，保留已有脉络")
    for field in ("project", "agent", "thread"):
        unlink.add_argument(field)
    args = parser.parse_args()
    store = Store(args.db)
    try:
        if not args.cmd:
            from .window import run

            return run(store, review=args.review, latest=args.latest)
        if args.cmd == "follow":
            path = args.file
            if args.current:
                thread = os.getenv("CODEX_THREAD_ID")
                matches = [p for p in discover(CODEX) if thread and thread in p.name]
                if len(matches) != 1:
                    raise ValueError("无法唯一定位当前 Codex 对话，请用 --file 指定。")
                path = matches[0]
            key, added = follow(store, args.project, path)
            result = dict(project=key[0], agent=key[1], added=added)
        elif args.cmd == "watch":
            folder = enable(store, args.project, args.folder, today=args.today)
            before = sources(store, args.project)
            counts, errors = sync_all(store, project=args.project)
            new_sessions = sources(store, args.project).keys() - before.keys()
            result = dict(
                project=args.project,
                folder=str(folder),
                new_sessions=len(new_sessions),
                added=sum(counts.values()),
                errors=errors,
            )
        elif args.cmd == "unwatch":
            disable(store, args.project)
            result = dict(project=args.project, stopped=True)
        elif args.cmd == "unfollow":
            stop(store, (args.project, args.agent, args.thread))
            result = dict(project=args.project, stopped=True)
        elif args.cmd == "sync":
            report = WorkService(store).sync()
            counts, errors = report.counts, report.errors
            result = dict(added=sum(counts.values()), errors=errors)
        elif args.cmd == "ingest":
            data = sys.stdin.buffer.read() if args.path == "-" else Path(args.path).read_bytes()
            result = store.ingest(read_records(data.decode("utf-8-sig"), args.format))
        elif args.cmd == "list":
            result = list(store.projects())
        else:
            result = store.export(args.project)
        if not sys.stdout.isatty():
            sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.cmd in ("sync", "watch") and errors:
            return 1
    finally:
        store.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1)
