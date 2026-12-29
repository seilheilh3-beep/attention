"""Opt-in, local discovery of Codex desktop chats for an exact workspace."""
from datetime import datetime, timedelta
import os
from pathlib import Path

from .handoff import desktop_metadata, directory, log_ids
from .native import CODEX, root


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

    def scan(self, store, project=None):
        scope = watches(store)
        if project is not None:
            scope = {project: scope[project]} if project in scope else {}
        if scope != self.scope:
            self.scope = scope
            self.checked.clear()
        if not scope:
            return []
        folders = {p: (name, since) for name, (p, since) in scope.items()}
        aliases = {}
        # A UTC filename may be dated a day before the local cutoff.
        first = datetime.fromtimestamp(min(s for _, s in scope.values()))
        first_day = (first.date() - timedelta(days=1)).isoformat()
        sessions = root(CODEX).resolve()
        found = []
        parents = {}
        for tid, path in log_ids():
            if path in self.checked:
                continue
            # The session header, not the filename, decides the precise cutoff.
            if path.name[18:19] == "T" and path.name[8:18] < first_day:
                continue
            try:
                if path.is_symlink() or not path.resolve(strict=True).is_relative_to(sessions):
                    continue
                info = desktop_metadata(path, tid)
                if info and info.get("originator") == "Codex Desktop":
                    cwd = info.get("cwd")
                    if not cwd or not os.path.isabs(cwd):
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
                            parent = info.get("forked_from_id")
                            if isinstance(parent, str) and parent:
                                parents[name, tid] = parent
                            continue
                self.checked.add(path)
            except (OSError, ValueError, AttributeError, TypeError, OverflowError, RuntimeError):
                # A header can still be half-written. Retry on the next pass.
                continue
        added = []
        if found:
            with store.conn:
                store.conn.execute("BEGIN IMMEDIATE")
                # A stop, a manual attachment, or another window can win the race.
                current = watches(store)
                if any(current.get(name) != binding for name, binding in scope.items()):
                    return []
                for _, name, tid, path in _parent_first(found, parents):
                    result = store.conn.execute(
                        "INSERT OR IGNORE INTO sources(project,agent,thread,path) "
                        "SELECT ?,?,?,? WHERE NOT EXISTS "
                        "(SELECT 1 FROM codex_excluded WHERE project=? AND thread=?)",
                        (name, CODEX, tid, str(path), name, tid),
                    )
                    if result.rowcount:
                        added.append((name, CODEX, tid))
            self.checked.update(item[3] for item in found)
        return added
