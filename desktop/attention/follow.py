"""Remember chosen local sources separately from the graph and its undo history."""
from pathlib import Path
from typing import NamedTuple
import json
import re
import sqlite3

from .native import CODEX, DSH, UUID, identify, read_turns, root, stream, header, events
from .handoff import log_ids
from attention_core import node, node_key
from .discovery import Discovery, fork_parent
from .dsh import CommandForks


class Activity(NamedTuple):
    """In memory only. A pending prompt must never become a completed graph node."""
    stamp: str
    waiting: bool
    anchor: str | None
    branch: bool
    question: str
    modified: float


_CHECKPOINTS = (
    "SELECT s.path,s.stamp,s.offset,s.previous,t.node FROM sources s "
    "LEFT JOIN source_turns t ON t.project=s.project AND t.agent=s.agent "
    "AND t.thread=s.thread AND t.turn=s.previous"
)


def pending(store):
    for path, stamp, _, previous, indexed in store.conn.execute(_CHECKPOINTS):
        if previous and not indexed:
            return True
        path = locate(Path(path))
        try:
            stat = path.stat()
        except OSError:
            return True
        if stamp != f"{stat.st_size}:{stat.st_mtime_ns}":
            return True
    return False


def sources(store, project=None):
    rows = store.conn.execute("SELECT project,agent,thread,path FROM sources ORDER BY rowid")
    return {
        (name, agent, thread): Path(path)
        for name, agent, thread, path in rows
        if project is None or name == project
    }


def stop(store, key):
    with store.conn:
        store.conn.execute("DELETE FROM sources WHERE project=? AND agent=? AND thread=?", key)
        if key[1] == CODEX:
            store.conn.execute(
                "DELETE FROM codex_one_off WHERE project=? AND thread=?", (key[0], key[2])
            )
            store.conn.execute(
                "INSERT OR IGNORE INTO codex_excluded(project,thread) VALUES(?,?)",
                (key[0], key[2]),
            )


def locate(path):
    if not path.exists() and path.suffix == ".jsonl":
        for ext in (".zst", ".zstd"):
            if Path(str(path) + ext).is_file():
                return Path(str(path) + ext)
    return path


def reconnect(store, project, uid):
    """Resume exactly one existing node, even for a legacy exec thread outside the watch."""
    board, _ = store.load(project)
    record = board.nodes.get(uid, {})
    thread = record.get("thread")
    if (
        record.get("agent") != CODEX
        or not re.fullmatch(UUID, thread or "")
        or not record.get("turn")
    ):
        raise ValueError("节点缺少可核对的 Codex 会话或轮次编号。")
    reference = node(
        dict(
            project=project,
            agent=CODEX,
            thread=thread,
            turn=record["turn"],
            summary=record["title"],
        )
    )
    if uid != node_key(CODEX, reference["id"]):
        raise ValueError("节点和原始轮次的编号不一致，未更改跟踪。")
    sessions = root(CODEX).resolve(strict=True)
    files = [
        p
        for tid, p in log_ids()
        if tid == thread and not p.is_symlink() and p.resolve(strict=True).is_relative_to(sessions)
    ]
    if len(files) != 1:
        raise ValueError("无法唯一定位本机会话。请用「接入对话」手动选择日志。")
    return follow(store, project, files[0], resume=reference)


def follow(store, project, path, *, resume=None, one_off=False):
    path = Path(path).resolve(strict=True)
    project = project.strip()
    if not project or "\0" in project:
        raise ValueError("请填写项目名称。")
    agent, thread, _ = identify(path)
    key = (project, agent, thread)
    if resume and key != (resume["project"], resume["agent"], resume["thread"]):
        raise ValueError("日志与原会话不匹配，未接入。")
    old = sources(store).get(key)
    if old and locate(old) != path:
        raise ValueError("这条会话已接入另一份日志，切换前请先停止跟踪。")
    if not old:
        with store.conn:
            store.conn.execute(
                "INSERT INTO sources(project,agent,thread,path,previous) VALUES (?,?,?,?,?)",
                (*key, str(path), resume["turn"] if resume else None),
            )
    try:
        added = sync(store, key, notify=bool(resume))
        if project not in store.projects():
            store.create(project)
    except Exception:
        if not old:
            with store.conn:
                store.conn.execute(
                    "DELETE FROM sources WHERE project=? AND agent=? AND thread=?", key
                )
        raise
    if agent == CODEX:
        with store.conn:
            if one_off and not old:
                store.conn.execute(
                    "INSERT OR IGNORE INTO codex_one_off(project,thread) VALUES(?,?)",
                    (project, thread),
                )
            store.conn.execute(
                "DELETE FROM codex_excluded WHERE project=? AND thread=?", (project, thread)
            )
    return key, added


def attach_dsh_fork(store, key, turn, result):
    """Record the plugin receipt before polling. DSH's inherited marker alone has no parent ID."""
    project, agent, source = key
    child, path, at_seq = result
    if agent != DSH or child == source or identify(path)[:2] != (DSH, child):
        raise ValueError("子会话编号不匹配。")
    with store.conn as db:
        db.execute("BEGIN IMMEDIATE")
        if (
            key not in sources(store, project)
            or not db.execute(
                "SELECT 1 FROM source_turns WHERE project=? AND agent=? AND thread=? AND turn=?",
                (*key, turn),
            ).fetchone()
        ):
            raise ValueError("原会话已断开或轮次未接入。")
        db.execute(
            "INSERT INTO dsh_forks VALUES(?,?,?,?,?)", (project, child, source, turn, at_seq)
        )
        db.execute(
            "INSERT INTO sources(project,agent,thread,path) VALUES(?,?,?,?)",
            (project, agent, child, str(path)),
        )


def fork_history(store, key, path):
    """Resolve a user fork only against its tracked parent in the same project."""
    project, agent, thread = key
    if agent != CODEX:
        return {}, None
    with stream(path) as log:
        first = log.readline()
    if header(first)[:2] != (agent, thread):
        raise ValueError("原文件的会话标识已改变。")
    info = json.loads(first)["payload"]
    parent = fork_parent(info, thread)
    if not parent:
        return {}, None
    parent_path = sources(store, project).get((project, agent, parent))
    if not parent_path:
        return {}, None
    # Legacy rollouts can copy the prefix. Paginated ones may only store the
    # exclusive ordinal of the parent's history. This is not a turn count.
    rows = store.conn.execute(
        "SELECT turn,node,ordinal FROM source_turns WHERE project=? AND agent=? AND thread=? ORDER BY rowid",
        (project, agent, parent),
    ).fetchall()
    boundary = info.get("forked_from_ordinal_exclusive")
    base = info.get("history_base")
    if boundary is None and isinstance(base, dict) and base.get("thread_id") == parent:
        boundary = base.get("end_ordinal_exclusive")
    prefix = {number: uid for number, uid, _ in rows}
    if type(boundary) is int and boundary > 0 and rows and all(r[2] is not None for r in rows):
        if boundary > max(r[2] for r in rows) + 1:
            # Confirm a boundary in trailing events instead of silently clamping
            # a missing or invalid position to the last indexed answer.
            try:
                with stream(locate(parent_path)) as log:
                    if header(log.readline())[:2] != (agent, parent):
                        return {}, None
                    for item in events(log):
                        if item.get("ordinal") == boundary - 1:
                            break
                    else:
                        return {}, None
            except (ValueError, OSError):
                return {}, None
        prior = [r for r in rows if r[2] < boundary]
        if prior:
            return {number: uid for number, uid, _ in prior}, max(prior, key=lambda r: r[2])[1]
        return {}, None
    if boundary is not None and (type(boundary) is not int or boundary <= 0):
        return {}, None
    return prefix, None


def sync(store, key, *, activity=None, notify=True):
    """Checkpoint after a successful write. Replays after interruption are idempotent."""
    project, agent, thread = key
    row = store.conn.execute(
        _CHECKPOINTS + " WHERE s.project=? AND s.agent=? AND s.thread=?",
        key,
    ).fetchone()
    if not row:
        return 0
    original, stamp, offset, previous, indexed = row
    backfill = bool(previous and not indexed)
    path = locate(Path(original))
    stat = path.stat()
    now = f"{stat.st_size}:{stat.st_mtime_ns}"
    if (
        now == stamp
        and not backfill
        and str(path) == original
        and (activity is None or activity.get(key, (None,))[0] == now)
    ):
        return 0
    if backfill or not stamp or stat.st_size <= int(stamp.split(":")[0]) or str(path) != original:
        offset = 0
    # Compressed streams may contain many independent frames. Replay up to the last commit.
    waiting = bool(previous and not offset)
    batch = []
    source_rows = []
    first_question = None
    prefix, parent = ({}, indexed) if indexed else fork_history(store, key, path)
    copied = None
    # DSH restarts turn numbering from the cut. The child's D and parent's C
    # can both be turn 3, so only skip through the confirmed end of B.
    inherited = None
    if agent == DSH and not previous:
        receipt = store.conn.execute(
            "SELECT f.turn,t.node FROM dsh_forks f JOIN source_turns t ON "
            "t.project=f.project AND t.thread=f.source AND t.turn=f.turn "
            "WHERE f.project=? AND t.agent=? AND f.child=?",
            key,
        ).fetchone()
        if receipt:
            inherited, parent = receipt

    def track_activity(unanswered):
        if activity is not None:
            anchor = (copied or parent) if not previous else parent
            activity[key] = Activity(
                now, bool(unanswered), anchor, bool(anchor and not previous),
                unanswered if isinstance(unanswered, str) else "", stat.st_mtime,
            )

    commands = CommandForks() if agent == DSH else None
    for turn, checkpoint in read_turns(
        path,
        agent,
        thread,
        offset,
        on_pending=track_activity,
        on_event=commands.observe if commands else None,
    ):
        if inherited is not None:
            if turn.number == inherited:
                inherited = None
            continue
        if waiting and not backfill:
            if turn.number == previous:
                waiting = False
            continue
        if turn.number in prefix:
            # Do not commit the checkpoint until the fork has its own turn.
            copied = prefix[turn.number]
            continue
        if prefix:
            parent = copied or parent
            prefix = {}
        offset = checkpoint
        record = turn.record(project, agent, thread, None)
        uid = node_key(agent, record["id"])
        if not previous and not parent and not source_rows:
            first_question = (uid, turn.question, stat.st_mtime)
        if parent:
            record["parents"] = [dict(agent=agent, id=parent.split(":", 1)[1])]
        source_rows.append((*key, turn.number, uid, parent, turn.ordinal))
        parent = uid
        if waiting:
            if turn.number == previous:
                waiting = False
            continue
        batch.append(record)
        previous = turn.number
    if waiting or inherited is not None:
        raise ValueError("源日志不再包含已记录的轮次，已保留原图。")
    if batch and project in store.projects():
        # Reattaching a stopped stream replays the file. Count only new turns.
        board, _ = store.load(project)
        batch = [r for r in batch if node_key(agent, r["id"]) not in board.nodes]
        if (
            batch
            and batch[0]["parents"]
            and node_key(agent, batch[0]["parents"][0]["id"]) not in board.nodes
        ):
            # An explicit graph undo can remove the most recent imported node.
            tail = next(
                (
                    n
                    for n in reversed(board.nodes.values())
                    if n["agent"] == agent and n.get("thread") == thread
                ),
                None,
            )
            batch[0]["parents"] = [dict(agent=agent, id=tail["id"])] if tail else []
    if batch or source_rows:
        store.ingest(batch, insert_only=True, notify=notify, source_rows=source_rows,
                     first_question=first_question)
    if commands and commands.receipts:
        # A stopped child keeps its receipt. Never resume it on a replay.
        known = {
            row[0]
            for row in store.conn.execute(
                "SELECT child FROM dsh_forks WHERE project=? UNION "
                "SELECT thread FROM sources WHERE project=? AND agent=?",
                (project, project, DSH),
            )
        }
        for number, result in commands.verified(path, thread, known):
            attach_dsh_fork(store, key, number, result)
    with store.conn:
        store.conn.execute(
            "UPDATE sources SET path=?,stamp=?,offset=?,previous=? "
            "WHERE project=? AND agent=? AND thread=? AND stamp=?",
            (str(path), now, offset, previous, *key, stamp),
        )
    return len(batch)


def sync_all(store, discovery=None, *, activity=None, project=None):
    result, errors = {}, []
    try:
        (discovery or Discovery()).scan(store, project)
    except (OSError, sqlite3.Error, ValueError) as exc:
        errors.append(f"Codex 自动发现失败：{exc}")
    for key in sources(store, project):
        try:
            count = sync(store, key, activity=activity)
            if count:
                result[key] = count
        except (ValueError, OSError, sqlite3.Error, AttributeError, TypeError) as exc:
            if activity is not None:
                activity.pop(key, None)
            errors.append(f"{key[1]} · {key[0]} 同步失败：{exc}")
    return result, errors
