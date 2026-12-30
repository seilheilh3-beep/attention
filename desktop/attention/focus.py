"""Local reading history and temporary grouping for the map. No board writes."""
from dataclasses import dataclass
import json
import re
import time

from .native import excerpt


def thread_topic(node, name=""):
    """Use explicit labels first. Only replace machine-generated answer excerpts."""
    title = " ".join(node["title"].split())
    summary = node.get("summary") or ""
    if not node.get("turn") or node.get("review") or title != (excerpt(summary, 26) or summary[:26]):
        return title
    # Both clients sometimes put the entire first prompt in the title field.
    for raw in (name, node.get("quote"), title):
        if not isinstance(raw, str):
            continue
        text = " ".join(raw.split())
        if (not text or text.startswith(("<", "{", "![", "http:", "https:", "# AGENTS.md"))
                or text.casefold() in {"新对话", "新会话", "new chat", "untitled", "继续", "好的"}):
            continue
        if raw == name and len(text) <= 22 and not text.endswith(("…", "？", "。", "?")):
            return text
        text = re.sub(
            r"^(?:(?:我想知道|我想了解|我希望|我认为|我想要?|能不能|可以帮我|请你帮我|"
            r"你可以|请帮我|帮我|请问|首先|现在的问题是|现在|麻烦你|呃|嗯)[，,\s]*)+", "", text
        )
        for clause in re.split(r"[。！？!?；;，,]", text):
            clause = clause.strip(" ：:。…")
            if (len(clause) >= 4 and clause not in {"继续做下去", "可以试试", "没问题的", "好的谢谢"}
                    and not clause.startswith(("session-", "下面是", "以下是", "我已经"))):
                return clause + ("…" if text.endswith("…") and clause == text[:-1] else "")
    return title


@dataclass
class Visit:
    project: str
    agent: str
    thread: str
    uid: str
    times: list

    @property
    def identity(self):
        return self.project, self.agent, self.thread


class Visits:
    """Only remember positions and timestamps, never questions or answers."""

    def __init__(self, settings):
        self.settings = settings
        self.items = []
        if settings is not None and settings.contains("view/visits"):
            try:
                for row in json.loads(settings.value("view/visits", "[]")):
                    v = Visit(*row)
                    if (all(isinstance(x, str) for x in (*v.identity, v.uid))
                            and isinstance(v.times, list) and all(type(t) is int for t in v.times)):
                        self.items.append(v)
            except (TypeError, ValueError):
                self.items.clear()
            if self.prune(int(time.time())):
                self.save()

    def prune(self, now):
        previous = sum(len(v.times) for v in self.items)
        for v in self.items:
            v.times = [t for t in v.times if now - 14 * 86400 < t <= now + 60][-100:]
        self.items = [v for v in self.items if v.times][:30]
        return previous != sum(len(v.times) for v in self.items)

    def save(self):
        if self.settings is not None:
            rows = [[*v.identity, v.uid, v.times] for v in self.items]
            self.settings.setValue("view/visits", json.dumps(rows, ensure_ascii=False))
            self.settings.sync()

    def record(self, project, uid, node):
        now = int(time.time())
        self.prune(now)
        identity = project, node["agent"], node.get("thread") or uid
        entry = next((v for v in self.items if v.identity == identity), None)
        if entry is None:
            entry = Visit(*identity, uid, [])
        else:
            if entry is self.items[0] and now - entry.times[-1] < 60:
                if entry.uid == uid:
                    return False
                entry.times.pop()  # Reading adjacent turns is one visit.
            self.items.remove(entry)
        entry.uid = uid
        entry.times.append(now)
        self.items = [entry] + self.items[:29]
        self.save()
        return True

    def featured(self):
        return self.items[:1] + sorted(self.items[1:], key=lambda v: -len(v.times))[:2]

    def clear(self):
        self.items.clear()
        self.save()


@dataclass(frozen=True)
class Orb:
    members: tuple
    latest: str
    forks: int


def focus_sections(board, graph, diagram, thinking, opened):
    """Keep connected lines intact, including shared ancestors and user merges.

    Use the real graph for membership, including hidden turns behind a manual
    fold. Only the returned layout knows about the temporary spheres.
    """
    sections, orbs, hidden = [], {}, {}
    order = {uid: index for index, uid in enumerate(board.nodes)}
    # Count folded descendants once, even when two paths reach the same turn.
    assigned = set(graph.visible)
    for rows in diagram.sections:
        keys = [k for row in rows for k in row]
        visible = [uid for k in keys for uid in diagram.groups[k]]
        members = visible.copy()
        if board.folded:
            for key in members:
                for child in graph.children[key]:
                    if child not in assigned:
                        assigned.add(child)
                        members.extend(graph.groups[child])
        if thinking.intersection(members):
            opened.difference_update(members)
            sections.append(rows)
            continue
        if opened.intersection(members) or not any(board.nodes[u].get("turn") for u in members):
            sections.append(rows)
            continue
        root = keys[0]
        latest = max(visible, key=order.get)
        forks = sum(1 for u in members if board.origins.get(u) in order
                    and board.relation(board.origins[u], u) == "fork")
        orbs[root] = Orb(tuple(members), latest, forks)
        hidden.update(dict.fromkeys(members, root))
    return sections, orbs, hidden
