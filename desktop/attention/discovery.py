"""Local Codex desktop forks and optional discovery in an exact workspace."""
from collections import defaultdict, deque
from datetime import datetime
import os
from pathlib import Path
import re

from .handoff import desktop_metadata, directory, log_ids
from .native import CODEX, UUID, root


def fork_parent(info, thread):
    """Only a native user fork, never an agent task or a directory coincidence."""
    parent = info.get("forked_from_id")
    base = info.get("history_base")
    if (
        isinstance(parent, str)
        and re.fullmatch(UUID, parent)
        and parent != thread and info.get("id") == thread
        and not info.get("parent_thread_id") and not info.get("agent_role")
        and info.get("subagent_history_start_ordinal") is None
        and not isinstance(info.get("source"), dict)
        and info.get("thread_source") in (None, "user")
        and (not isinstance(base, dict) or base.get("thread_id", parent) == parent)
    ):
        return parent


def _short_path(folder):
    """Query only a user-selected directory, never a path taken from a log."""
    if os.name != "nt" or folder.drive.startswith("\\\\"):
        return None
    import ctypes

    buffer = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetShortPathNameW(str(folder), buffer, len(buffer))
    return Path(buffer.value) if 0 < size < len(buffer) else None


def _workspace_match(folders, path, aliases):
    if path in folders:
        return folders[path]
    if "~" not in str(path):
        return None
    # Windows TEMP can mix 8.3 and long components, e.g. RUNNER~1\...\My Project.
    for folder, owner in folders.items():
        if folder.anchor != path.anchor or len(folder.parts) != len(path.parts):
            continue
        if folder not in aliases:
            aliases[folder] = _short_path(folder)
        short = aliases[folder]
        if short and len(short.parts) == len(path.parts) and all(
            os.path.normcase(part) in (os.path.normcase(long), os.path.normcase(alias))
            for part, long, alias in zip(path.parts, folder.parts, short.parts)
        ):
            return owner
    return None


def watches(store):
    return {
        project: (Path(folder), since)
        for project, folder, since in store.conn.execute(
            "SELECT project,folder,since FROM codex_watches"
        )
    }


def enable(store, project, folder, *, today=False):
    folder = directory(folder)
    if not folder or project not in store.projects():
        raise ValueError("请选择已有项目和有效的本机目录。")
    now = datetime.now()
    since = (now.replace(hour=0, minute=0, second=0, microsecond=0) if today else now).timestamp()
    with store.conn:
        store.conn.execute("BEGIN IMMEDIATE")
        for name, (old, cutoff) in watches(store).items():
            if name == project:
                if old != folder:
                    raise ValueError("请先停止原目录的自动发现，再切换目录。")
                since = min(since, cutoff)
            elif old == folder:
                raise ValueError(f"该目录已由「{name}」自动发现，请勿重复绑定。")
        store.conn.execute(
            "INSERT OR REPLACE INTO codex_watches(project,folder,since) VALUES(?,?,?)",
            (project, str(folder), since),
        )
    return folder


def disable(store, project):
    with store.conn:
        store.conn.execute("DELETE FROM codex_watches WHERE project=?", (project,))


def created(info, path):
    """Do not use last-modified time: replying today does not create a new chat."""
    if info.get("timestamp"):
        return datetime.fromisoformat(info["timestamp"].replace("Z", "+00:00")).timestamp()
    # Older logs without a timestamp may still include local time in the filename.
    try:
        return datetime.strptime(path.name[8:27], "%Y-%m-%dT%H-%M-%S").timestamp()
    except ValueError:
        stat = path.stat()
        return getattr(stat, "st_birthtime", stat.st_ctime)


def _parent_first(found, parents):
    """Keep chronological order except where a fork needs its parent first."""
    rows = sorted(found)
    pending = {(row[1], row[2]): row for row in reversed(rows)}
    for _, project, thread, _ in rows:
        chain = []
        key = (project, thread)
        while key in pending:
            # Pop before following the link so malformed cycles terminate.
            chain.append(pending.pop(key))
            key = (project, parents.get(key))
        yield from reversed(chain)


class Discovery:
    """The background poller keeps a filename cache. No index of other chats on disk."""

    def __init__(self):
        self.scope = {}
        self.checked = set()
        self.forks = {}

    def scan(self, store, project=None):
        scope = watches(store)
        if project is not None:
            scope = {project: scope[project]} if project in scope else {}
        if scope != self.scope:
            self.scope = scope
            self.checked.clear()
            self.forks.clear()
        tracked = {
            (name, thread) for name, thread in store.conn.execute(
                "SELECT project,thread FROM sources WHERE agent=?", (CODEX,)
            ) if project is None or name == project
        }
        if not scope and not tracked:
            return []
        folders = {p: (name, since) for name, (p, since) in scope.items()}
        aliases = {}
        sessions = root(CODEX).resolve()
        found = []
        parents = {}
        children = defaultdict(list)
        for tid, path in log_ids():
            if path in self.forks:
                parent, start = self.forks[path]
                children[parent].append((tid, path, start))
            if path in self.checked:
                continue
            try:
                if path.is_symlink() or not path.resolve(strict=True).is_relative_to(sessions):
                    continue
                info = desktop_metadata(path, tid)
                if info and info.get("originator") == "Codex Desktop":
                    parent = fork_parent(info, tid)
                    if parent and path not in self.forks:
                        start = created(info, path)
                        self.forks[path] = parent, start
                        children[parent].append((tid, path, start))
                    cwd = info.get("cwd")
                    if not folders or not cwd or not os.path.isabs(cwd):
                        self.checked.add(path)
                        continue
                    # Compare locally before accessing the filesystem. Don't probe
                    # arbitrary network shares or paths found in unrelated headers.
                    raw = os.path.normpath(cwd)
                    if os.name == "nt" and raw.startswith("\\\\?\\"):
                        raw = "\\\\" + raw[8:] if raw.startswith("\\\\?\\UNC\\") else raw[4:]
                    match = _workspace_match(folders, Path(raw), aliases)
                    if match:
                        name, since = match
                        start = created(info, path)
                        if start >= since:
                            found.append((start, name, tid, path))
                            if parent:
                                parents[name, tid] = parent
                            continue
                self.checked.add(path)
            except (OSError, ValueError, AttributeError, TypeError, OverflowError, RuntimeError):
                # A header can still be half-written. Retry on the next pass.
                continue
        # Inherit the tracked parent's board, even across worktrees. A child
        # can itself be a parent, and the same thread can be on multiple boards.
        excluded = {tuple(row) for row in store.conn.execute("SELECT project,thread FROM codex_excluded")}
        ordinary = {(name, tid) for _, name, tid, _ in found}
        seen = tracked | (ordinary - excluded)
        queue = deque(seen)
        while queue:
            name, parent = queue.popleft()
            for tid, path, start in children.get(parent, ()):
                key = name, tid
                if key in seen or key in excluded:
                    continue
                seen.add(key)
                queue.append(key)
                parents[key] = parent
                found.append((start, name, tid, path))
        added = []
        if found:
            with store.conn:
                store.conn.execute("BEGIN IMMEDIATE")
                # A stop, a manual attachment, or another window can win the race.
                current = watches(store)
                if any(current.get(name) != binding for name, binding in scope.items()):
                    return []
                for _, name, tid, path in _parent_first(found, parents):
                    if (name, tid) not in ordinary:
                        if not store.conn.execute(
                            "SELECT 1 FROM sources WHERE project=? AND agent=? AND thread=?",
                            (name, CODEX, parents[name, tid]),
                        ).fetchone():
                            continue
                        # Revalidate cached headers before following a new link.
                        try:
                            if path.is_symlink() or not path.resolve(strict=True).is_relative_to(sessions):
                                continue
                            info = desktop_metadata(path, tid)
                            if not info or info.get("originator") != "Codex Desktop" or fork_parent(info, tid) != parents[name, tid]:
                                continue
                        except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
                            continue
                    result = store.conn.execute(
                        "INSERT OR IGNORE INTO sources(project,agent,thread,path) "
                        "SELECT ?,?,?,? WHERE NOT EXISTS "
                        "(SELECT 1 FROM codex_excluded WHERE project=? AND thread=?)",
                        (name, CODEX, tid, str(path), name, tid),
                    )
                    if result.rowcount:
                        added.append((name, CODEX, tid))
                        if (name, tid) not in ordinary:
                            # Another worktree must not change the default workspace.
                            store.conn.execute(
                                "INSERT OR IGNORE INTO codex_one_off(project,thread) VALUES(?,?)",
                                (name, tid),
                            )
            self.checked.update(item[3] for item in found)
        return added
