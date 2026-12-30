"""One SQLite transaction per batch. GUI and CLI share revision-checked writes."""
import os
import sqlite3
import time
from hashlib import sha256
from collections import defaultdict
from pathlib import Path
from .model import Board, clean_edge_label, unique
from .adapters import normalize, value

ROOT = Path(__file__).resolve().parents[1]


def default_path():
    return Path(os.environ.get("ATTENTION_DB") or ROOT / "data" / "attention.sqlite3")


class Store:
    def __init__(self, path=None):
        self.path = Path(path) if path else default_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=4)
        with self.conn as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS sources(project TEXT, agent TEXT, thread TEXT, "
                "path TEXT, stamp TEXT DEFAULT '', offset INTEGER DEFAULT 0, previous TEXT, "
                "PRIMARY KEY(project,agent,thread))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS projects(name TEXT PRIMARY KEY, pos INTEGER, rev INTEGER)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS history(name TEXT, pos INTEGER, body TEXT, PRIMARY KEY(name,pos))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS codex_watches("
                "project TEXT PRIMARY KEY, folder TEXT NOT NULL UNIQUE, since REAL NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS codex_excluded("
                "project TEXT, thread TEXT, PRIMARY KEY(project,thread))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS codex_one_off("
                "project TEXT, thread TEXT, PRIMARY KEY(project,thread))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS unread_turns("
                "project TEXT, node TEXT, PRIMARY KEY(project,node))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS source_turns("
                "project TEXT, agent TEXT, thread TEXT, turn TEXT, node TEXT, parent TEXT, "
                "ordinal INTEGER, PRIMARY KEY(project,agent,thread,turn))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS dsh_forks("
                "project TEXT, child TEXT, source TEXT, turn TEXT, at_seq INTEGER, "
                "PRIMARY KEY(project,child))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS context_links("
                "project TEXT, agent TEXT, fingerprint BLOB, source TEXT, created REAL, "
                "PRIMARY KEY(project,agent,fingerprint))"
            )

    @staticmethod
    def _fingerprint(text):
        return sha256(text.strip().replace("\r\n", "\n").encode("utf-8")).digest()

    def expect_context(self, project, agent, source, text):
        """One-use match for a new thread. Never keep a second copy of the draft."""
        now = time.time()
        with self.conn:
            self.conn.execute("DELETE FROM context_links WHERE created < ?", (now - 86400,))
            key = project, agent, self._fingerprint(text)
            if source is None:
                self.conn.execute(
                    "DELETE FROM context_links WHERE project=? AND agent=? AND fingerprint=?", key
                )
                return False
            # Never guess between identical drafts issued from different nodes.
            self.conn.execute(
                "INSERT INTO context_links VALUES(?,?,?,?,?) "
                "ON CONFLICT(project,agent,fingerprint) DO UPDATE SET "
                "source=CASE WHEN source=excluded.source THEN source END, created=excluded.created",
                (*key, source, now),
            )
            return self.conn.execute(
                "SELECT source FROM context_links WHERE project=? AND agent=? AND fingerprint=?", key
            ).fetchone()[0] == source

    def _context_parent(self, project, agent, question, modified):
        key = project, agent, self._fingerprint(question)
        row = self.conn.execute(
            "SELECT source FROM context_links WHERE project=? AND agent=? AND fingerprint=? "
            "AND created BETWEEN ? AND ?", (*key, time.time() - 86400, modified)
        ).fetchone()
        if row:
            self.conn.execute(
                "DELETE FROM context_links WHERE project=? AND agent=? AND fingerprint=?", key
            )
            return row[0]

    def one_off_threads(self, project):
        """An individually chosen conversation must not change the default workspace."""
        return {
            row[0]
            for row in self.conn.execute(
                "SELECT thread FROM codex_one_off WHERE project=?", (project,)
            )
        }

    def unread(self, project):
        return {
            row[0]
            for row in self.conn.execute(
                "SELECT node FROM unread_turns WHERE project=?", (project,)
            )
        }

    def unread_projects(self):
        """Reading a turn changes this snapshot without bumping the board revision."""
        result = {}
        for name, rev, key in self.conn.execute(
            "SELECT p.name,p.rev,u.node FROM unread_turns u JOIN projects p ON p.name=u.project"
        ):
            result.setdefault(name, (rev, set()))[1].add(key)
        return result

    def mark_read(self, project, key):
        with self.conn:
            self.conn.execute("DELETE FROM unread_turns WHERE project=? AND node=?", (project, key))

    def close(self):
        self.conn.close()

    def projects(self):
        return dict(self.conn.execute("SELECT name,rev FROM projects ORDER BY rowid"))

    def load(self, project):
        row = self.conn.execute(
            "SELECT body,rev FROM projects JOIN history USING(name,pos) WHERE name=?", (project,)
        ).fetchone()
        if row is None:
            raise ValueError("找不到项目")
        board = Board.load(row[0])
        board.origins = dict(
            self.conn.execute(
                "SELECT node,parent FROM source_turns WHERE project=? AND parent IS NOT NULL",
                (project,),
            )
        )
        return board, row[1]

    def create(self, name):
        name = value(name, "项目名")
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if name in self.projects():
                raise ValueError("项目名重复")
            self._save(name, Board(), 0)
        return name

    def _check(self, name, expected):
        pos, rev = self.conn.execute(
            "SELECT pos,rev FROM projects WHERE name=?", (name,)
        ).fetchone() or (-1, 0)
        if rev != expected:
            raise ValueError("项目已由其他程序更新，已重新载入。请重试刚才的操作。")
        return pos

    def _save(self, project, board, expected):
        pos = self._check(project, expected) + 1
        body = board.dump()
        if (
            pos
            and self.conn.execute(
                "SELECT body FROM history WHERE name=? AND pos=?", (project, pos - 1)
            ).fetchone()[0]
            == body
        ):
            return expected
        self.conn.execute(
            "DELETE FROM history WHERE name=? AND (pos>=? OR pos<?)", (project, pos, pos - 40)
        )
        self.conn.execute("INSERT INTO history VALUES(?,?,?)", (project, pos, body))
        self.conn.execute(
            "INSERT INTO projects(name,pos,rev) VALUES(?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET pos=excluded.pos, rev=excluded.rev",
            (project, pos, expected + 1),
        )
        return expected + 1

    def save(self, name, board, expected):
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            return self._save(name, board, expected)

    def steps(self, project):
        return {
            row[0]
            for row in self.conn.execute(
                "SELECT h.pos-p.pos FROM history h JOIN projects p ON p.name=h.name WHERE p.name=? AND abs(h.pos-p.pos)=1",
                (project,),
            )
        }

    def step(self, project, expected, delta):
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            pos = self._check(project, expected)
            if delta in self.steps(project):
                self.conn.execute(
                    "UPDATE projects SET pos=?, rev=rev+1 WHERE name=?", (pos + delta, project)
                )

    def ingest(self, records, *, reveal=False, insert_only=False, notify=False, source_rows=(),
               first_question=None):
        """New nodes set parents once. Later agent updates never erase manual links."""
        batches = defaultdict(list)
        for record in records:
            name, uid, fields, parents = normalize(record)
            labels = {}
            for parent, ref in zip(parents, record.get("parents", [])):
                if isinstance(ref, dict) and "label" in ref:
                    text = clean_edge_label(ref["label"])
                    pair = (parent, uid)
                    if text and labels.setdefault(pair, text) != text:
                        raise ValueError("同一条连线有多条不同的说明")
            batches[name].append((uid, fields, parents, labels))
        if not batches and not source_rows:
            raise ValueError("没有可以导入的节点")
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            existing = self.projects()
            for name, batch in batches.items():
                board, rev = self.load(name) if name in existing else (Board(), 0)
                links = []
                for uid, data, parents, labels in batch:
                    if insert_only and uid in board.nodes:
                        continue
                    if uid not in board.nodes:
                        if not data.get("title"):
                            raise ValueError(f"新节点 {uid} 缺少 title")
                        if first_question and uid == first_question[0] and not parents:
                            source = self._context_parent(name, data["agent"], *first_question[1:])
                            if source in board.nodes:
                                parents = [source]
                                labels[source, uid] = "上下文交接"
                        board.nodes[uid] = dict(
                            status="review", quote="", summary="", next="", url=""
                        )
                        links.extend((p, uid) for p in parents)
                        board.edge_labels.update(labels)
                        if notify and data.get("turn"):
                            self.conn.execute(
                                "INSERT OR IGNORE INTO unread_turns(project,node) VALUES(?,?)",
                                (name, uid),
                            )
                    board.nodes[uid].update(data)
                for p, child in links:
                    if p not in board.nodes:
                        raise ValueError(f"{child} 的父节点 {p} 不在项目中")
                board.edges = unique(board.edges + links)
                if reveal and board.folded:
                    owner = board.owner()
                    opened = {owner[a] for a, b in links}
                    board.folded = [k for k in board.folded if k not in opened]
                self._save(name, board, rev)
            if source_rows:
                changes = self.conn.total_changes
                self.conn.executemany(
                    "INSERT OR IGNORE INTO source_turns(project,agent,thread,turn,node,parent,ordinal) "
                    "VALUES(?,?,?,?,?,?,?)",
                    source_rows,
                )
                if self.conn.total_changes != changes and not batches:
                    # Upgrade an old board without consuming an undo step or dropping redo.
                    self.conn.execute(
                        "UPDATE projects SET rev=rev+1 WHERE name=?", (source_rows[0][0],)
                    )
        return list(batches)

    def export(self, name):
        board, _ = self.load(name)
        parents = defaultdict(list)
        for a, b in board.edges:
            n = board.nodes[a]
            ref = {"agent": n["agent"], "id": n["id"]}
            if (a, b) in board.edge_labels:
                ref["label"] = board.edge_labels[a, b]
            parents[b].append(ref)
        return [
            dict(version=1, project=name, **n, parents=parents[k]) for k, n in board.nodes.items()
        ]
