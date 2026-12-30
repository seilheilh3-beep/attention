"""Hand off a draft to the native app. A deep link never proves a chat was sent."""
import json
import os
from pathlib import Path
import re
from time import monotonic
from urllib.parse import quote, urlencode

from .native import CODEX, DSH, UUID, header, identify, root, stream


def directory(value):
    if not value:
        return None
    try:
        raw = os.fspath(value)
        if os.name == "nt" and raw.startswith("\\\\?\\"):
            if raw.startswith("\\\\?\\UNC\\"):
                raw = "\\\\" + raw[8:]
            elif len(raw) > 5 and raw[5] == ":":
                raw = raw[4:]
        path = Path(raw)
        if path.is_absolute() and path.is_dir():
            return path.resolve()
    except (ValueError, OSError, RuntimeError, TypeError):
        pass
    return None


def project_folder(links, project, *, skip=()):
    """Use a unique, existing project root from explicitly attached Codex logs."""
    from .follow import locate

    folders = set()
    for (name, agent, thread), path in links.items():
        if name != project or agent != CODEX or thread in skip:
            continue
        try:
            origin, tid, cwd = identify(locate(path))
            folder = directory(cwd)
            if folder and (origin, tid) == (agent, thread):
                folders.add(folder)
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return next(iter(folders)) if len(folders) == 1 else None


def new_chat_url(folder, prompt=""):
    path = directory(folder)
    if not path:
        raise ValueError("请选择现有的项目目录。")
    query = {"path": str(path)}
    if prompt.strip():
        query["prompt"] = prompt
    return "codex://threads/new?" + urlencode(query, quote_via=quote)


def log_ids():
    # Directory entries only. Do not open the user's existing conversations.
    for path in root(CODEX).rglob("rollout-*.jsonl*"):
        if path.suffix in (".jsonl", ".zst", ".zstd"):
            match = re.search(UUID, path.name)
            if match:
                yield match[0], path


def desktop_metadata(path, thread):
    """Inspect only the first record. Background runs must never become user chats."""
    with stream(path) as source:
        line = source.readline()
    agent, actual, _ = header(line)
    info = json.loads(line)["payload"]
    if (
        agent == CODEX
        and actual == thread
        and info.get("source") == "vscode"
        and info.get("originator") in (None, "Codex Desktop")
        and info.get("thread_source") in (None, "user")
        and not info.get("parent_thread_id")
        and not info.get("agent_role")
    ):
        return info
    return None


def matches(path, folder, thread):
    info = desktop_metadata(path, thread)
    return info is not None and directory(info.get("cwd")) == folder


class Launch:
    """One short-lived search. Never pick a thread by time or folder alone."""

    agent = CODEX

    def __init__(self, project, folder, *, one_off=False):
        self.project = project
        self.folder = folder
        self.one_off = one_off
        self.known = {tid for tid, _ in log_ids()}
        self.deadline = monotonic() + 600

    def expired(self):
        return monotonic() >= self.deadline

    def matches(self, path, thread):
        return thread not in self.known and matches(path, self.folder, thread)

    def candidates(self):
        found = {}
        for tid, path in log_ids():
            if tid in self.known:
                continue
            try:
                if matches(path, self.folder, tid):
                    found[tid] = path
            except (OSError, ValueError, AttributeError, TypeError):
                continue  # A new file can still be missing part of its header.
        return found


def codex_titles():
    titles = {}
    try:
        with (root(CODEX).parent / "session_index.jsonl").open("rb") as lines:
            for line in lines:
                try:
                    entry = json.loads(line)
                    titles[entry["id"]] = entry["thread_name"]
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass
    return titles


def deepseek_title(thread):
    if not re.fullmatch("session-" + UUID, thread):
        return ""
    cache = root(DSH).parent / "storages/session_projcache/sessions" / (thread + ".json")
    try:
        title = json.loads(cache.read_bytes())["record"]["rows"]["title"]["val"]
        return title if isinstance(title, str) else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""
