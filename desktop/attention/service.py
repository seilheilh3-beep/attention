"""Attention's session engine. No Qt, windows, timers or desktop application required."""
from dataclasses import dataclass
from datetime import datetime
from threading import Event, Lock, Thread
import time
from types import MappingProxyType
from typing import Mapping

from .discovery import Discovery, disable, enable, watches
from .dsh import NewChat
from .follow import Activity, attach_dsh_fork, follow, reconnect, sources, stop, sync_all
from .handoff import Launch, codex_titles, deepseek_title, project_folder
from .native import CODEX, DSH
from .store import Store


Key = tuple[str, str, str]
STALE_AFTER = 15 * 60


@dataclass(frozen=True)
class Report:
    """A completed scan. Never expose the worker's mutable activity cache."""
    activity: Mapping[Key, Activity]
    counts: Mapping[Key, int]
    errors: tuple[str, ...]
    search: object = None
    candidates: Mapping | None = None


@dataclass(frozen=True)
class WorkState:
    """Read-only state for one consumer. No widget IDs or display strings."""
    activity: Mapping[Key, Activity]
    live: Mapping[Key, str]
    next_change: float | None

    def markers(self, project):
        return tuple(
            (self.activity[key].anchor, key) for key in self.live
            if key[0] == project and self.activity[key].anchor
        )

    def primary(self, project):
        return max(self.live, key=lambda k: (
            k[0] == project, self.activity[k].waiting, self.activity[k].modified,
        ), default=None)

    def waiting(self, project):
        return sum(k[0] == project and v.waiting for k, v in self.activity.items())


class WorkService:
    """One service per open board database. The host owns its lifetime.

    Session commands and inbox reads use the caller's Store on its owning thread.
    The independent monitor uses its own connection to the same file. Reading
    state never starts a scan or marks a reply as read.
    """

    def __init__(self, store):
        self.boards = store
        self.path = store.path
        self._scan_lock = Lock()
        self._discovery = Discovery()
        self._inbox_cache = {}
        self._stop = Event()
        self._worker = None
        self.report = Report(MappingProxyType({}), MappingProxyType({}), ())
        self.search = None

    @property
    def running(self):
        return self._worker is not None and self._worker.is_alive()

    def start(self, interval=1.5):
        if self.running:
            return
        if str(self.path) == ":memory:":
            raise ValueError("后台同步需要文件数据库，内存数据库请在当前线程使用 sync()。")
        if interval <= 0:
            raise ValueError("同步间隔必须为正数。")
        self._stop.clear()
        self._worker = Thread(target=self._monitor, args=(interval,), name="Attention-sync", daemon=True)
        self._worker.start()

    def _monitor(self, interval):
        while not self._stop.is_set():
            self.sync()
            if self._stop.wait(interval):
                break

    def shutdown(self):
        self._stop.set()
        if self._worker is not None:
            self._worker.join()
            self._worker = None
        self.cancel_search()

    def sync(self):
        """Synchronize once, with or without a running desktop. Serialize writers."""
        with self._scan_lock:
            activity = dict(self.report.activity)
            counts, errors, candidates = {}, [], None
            search = self.search
            try:
                store = self.boards if str(self.path) == ":memory:" else Store(self.path)
                try:
                    counts, errors = sync_all(store, self._discovery, activity=activity)
                    active = sources(store)
                    activity = {k: v for k, v in activity.items() if k in active}
                finally:
                    if store is not self.boards:
                        store.close()
                if search and not search.expired():
                    candidates = MappingProxyType(_candidates(search))
            except Exception as exc:
                errors.append(str(exc))
            self.report = Report(
                MappingProxyType(activity), MappingProxyType(counts), tuple(errors), search, candidates
            )
            return self.report

    def snapshot(self, project=None, *, now=None, links=None):
        now = time.time() if now is None else now
        activity = self.report.activity
        if links is not None:
            activity = MappingProxyType({k: v for k, v in activity.items() if k in links})
        live, deadline = {}, None
        for key, state in activity.items():
            if state.waiting:
                until = state.modified + STALE_AFTER
                live[key] = "thinking" if now < until else "waiting"
                if now < until:
                    deadline = until if deadline is None else min(deadline, until)
            elif state.branch and (project is None or key[0] == project):
                live[key] = "empty_fork"
        return WorkState(activity, MappingProxyType(live), deadline)

    def inbox(self):
        """Exclude turns hidden by undo. Cache summaries, never entire boards."""
        cache, inbox = {}, {}
        for name, snapshot in self.boards.unread_projects().items():
            old = self._inbox_cache.get(name)
            if old and old[0] == snapshot:
                entries = old[1]
            else:
                board, _ = self.boards.load(name)
                entries = {
                    (name, uid): node.get("quote") or node["title"]
                    for uid, node in board.nodes.items() if uid in snapshot[1]
                }
            cache[name] = (snapshot, entries)
            inbox.update(entries)
        self._inbox_cache = cache
        return inbox

    def mark_read(self, project, uid):
        self.boards.mark_read(project, uid)

    def links(self):
        return sources(self.boards)

    def watches(self):
        return watches(self.boards)

    def watch(self, project, folder, *, today=False):
        return enable(self.boards, project, folder, today=today)

    def unwatch(self, project):
        disable(self.boards, project)

    def workspace(self, project):
        return project_folder(self.links(), project, skip=self.boards.one_off_threads(project))

    def attach(self, project, path, *, one_off=False):
        with self._scan_lock:
            return follow(self.boards, project, path, one_off=one_off)

    def attach_fork(self, origin, turn, result):
        with self._scan_lock:
            return attach_dsh_fork(self.boards, origin, turn, result)

    def reconnect(self, project, uid):
        with self._scan_lock:
            return reconnect(self.boards, project, uid)

    def detach(self, key):
        with self._scan_lock:
            stop(self.boards, key)
            self._forget(key)

    def _forget(self, key):
        activity = dict(self.report.activity)
        activity.pop(key, None)
        self.report = Report(MappingProxyType(activity), MappingProxyType({}), ())

    def prepare_chat(self, agent, project, folder=None, *, one_off=False):
        if agent == DSH:
            return NewChat(project)
        if agent != CODEX:
            raise ValueError("此来源暂不支持新建对话。")
        watched = self.watches().get(project)
        if not watched or folder != watched[0]:
            return Launch(project, folder, one_off=one_off)

    def cancel_search(self):
        search, self.search = self.search, None
        if search and search.agent == DSH:
            search.close()

    def validate_candidate(self, project, path, thread):
        search = self.search
        if not search or search.project != project or search.expired() or not search.matches(path, thread):
            raise ValueError("会话已变化，请通过「接入对话」重新选择。")
        return search.one_off


def _candidates(search):
    found = search.candidates()
    titles = codex_titles() if found and search.agent == CODEX else {}
    result = {}
    for tid, path in found.items():
        title = deepseek_title(tid) if search.agent == DSH else titles.get(tid)
        name = " ".join(str(title or "新对话").split())
        suffix = datetime.fromtimestamp(path.stat().st_mtime).strftime("%H:%M")
        result[tid] = (path, f"{suffix}  ·  {name[:24]}  ·  {tid[-6:]}")
    return result
