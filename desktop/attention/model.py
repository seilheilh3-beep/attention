"""Source nodes and their relations stay independent of the visible grouping."""
from dataclasses import dataclass, field, asdict
from collections import defaultdict
import json

STATUS = {
    "active": "进行中",
    "todo": "待办",
    "done": "已完成",
    "paused": "已暂停",
    "blocked": "受阻",
    "review": "待核实",
    "answered": "已回答",
}


def unique(items):
    return list(dict.fromkeys(items))


def clean_edge_label(text):
    if not isinstance(text, str) or "\x00" in text:
        raise ValueError("连线说明应为文本")
    return " ".join(text.strip().splitlines())


RELATIONS = {
    "next": "会话延续",
    "fork": "原生分叉",
    "idea": "思路关联",
}


@dataclass
class Board:
    nodes: dict = field(default_factory=dict)
    edges: list = field(default_factory=list)
    merges: list = field(default_factory=list)
    cuts: list = field(default_factory=list)
    folded: list = field(default_factory=list)
    # Raw directed pairs stay stable across grouping and temporary cuts.
    edge_labels: dict = field(default_factory=dict)

    def __post_init__(self):
        # Log provenance is independent of edits, snapshots and undo.
        self.origins = {}

    def relation(self, start, end):
        if self.origins.get(end) != start:
            return "idea"
        if self.nodes[start]["agent"] != self.nodes[end]["agent"]:
            return "idea"
        return (
            "next" if self.nodes[start].get("thread") == self.nodes[end].get("thread") else "fork"
        )

    def dump(self):
        fields = asdict(self)
        labels = fields.pop("edge_labels")
        if labels:
            fields["edge_labels"] = [[a, b, text] for (a, b), text in labels.items()]
        return json.dumps(fields, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def load(cls, raw):
        fields = json.loads(raw)
        fields["edges"] = [tuple(e) for e in fields["edges"]]
        fields["cuts"] = [[tuple(e) for e in batch] for batch in fields["cuts"]]
        fields["edge_labels"] = {(a, b): text for a, b, text in fields.get("edge_labels", [])}
        return cls(**fields)

    def set_edge_label(self, pair, text):
        if pair not in self.edges:
            raise ValueError("连线不存在")
        text = clean_edge_label(text)
        if text:
            self.edge_labels[pair] = text
        else:
            self.edge_labels.pop(pair, None)

    def groups(self):
        groups = {k: [k] for k in self.nodes}
        for a, b in self.merges:
            groups[a].extend(groups.pop(b))
        return groups

    def owner(self):
        return {k: head for head, members in self.groups().items() for k in members}

    def bundles(self):
        owner = self.owner()
        result = defaultdict(list)
        for a, b in self.edges:
            pair = (owner[a], owner[b])
            if pair[0] != pair[1]:
                result[pair].append((a, b))
        return dict(result)

    def title(self, key):
        labels = [self.nodes[n]["title"] for n in self.groups()[key]]
        if len(labels) > 2:
            return labels[0] + " 等 " + str(len(labels)) + " 项"
        return " + ".join(labels)

    def status(self, key):
        values = {self.nodes[k]["status"] for k in self.groups()[key]}
        return next(
            x
            for x in ("blocked", "active", "todo", "review", "paused", "answered", "done")
            if x in values
        )

    def merge(self, target, source):
        groups = self.groups()
        if target == source or not {target, source} <= groups.keys():
            raise ValueError("请选择两个不同的节点")
        self.merges.append([target, source])
        self.folded = [k for k in self.folded if k not in (target, source)]

    def split(self, key):
        for i in reversed(range(len(self.merges))):
            if self.merges[i][0] == key:
                pair = self.merges.pop(i)
                self.folded = [k for k in self.folded if k not in pair]
                return pair
        raise ValueError("这个节点没有合并过")

    def cut(self, pair):
        removed = self.bundles().get(pair)
        if not removed:
            raise ValueError("连线不存在")
        self.edges = [e for e in self.edges if e not in removed]
        self.cuts.append(removed)

    def _restore(self, links):
        self.edges = unique(self.edges + links)
        self.cuts = [[e for e in batch if e not in links] for batch in self.cuts]
        self.cuts = [batch for batch in self.cuts if batch]
        owner = self.owner()
        opened = {owner[a] for a, b in links}
        self.folded = [n for n in self.folded if n not in opened]

    def restore(self):
        if self.cuts:
            self._restore(self.cuts[-1])

    def connect(self, a, b):
        if a == b or not {a, b} <= self.groups().keys():
            raise ValueError("起点和终点需要不同")
        if (a, b) in self.bundles():
            raise ValueError("这两个节点已经连接")
        owner = self.owner()
        links = [e for batch in self.cuts for e in batch if (owner[e[0]], owner[e[1]]) == (a, b)]
        self._restore(links or [(a, b)])

    def redirect(self, pair, new):
        if new == pair:
            return
        if new[0] == new[1] or not set(new) <= self.groups().keys():
            raise ValueError("不能连向自身")
        bundles = self.bundles()
        old = bundles.get(pair)
        if not old:
            raise ValueError("连线不存在")
        links = [
            (a if new[0] == pair[0] else new[0], b if new[1] == pair[1] else new[1])
            for a, b in old
        ]
        # Validate every move before changing the graph, including cut destinations.
        labels = self.edge_labels.copy()
        for source, target in zip(old, links):
            text = labels.pop(source, None)
            if not text:
                continue
            if new in bundles and target not in bundles[new]:
                if len(bundles[new]) != 1:
                    raise ValueError("目标包含多条连线，请先拆开节点再改接。")
                target = bundles[new][0]
            if target in labels and labels[target] != text:
                raise ValueError("两条连线的说明不同，请先编辑说明再改接。")
            labels[target] = text
        self.edge_labels = labels
        self.edges = [e for e in self.edges if e not in old]
        if new not in bundles:
            self._restore(links)

    def fold(self, key):
        if key in self.folded:
            self.folded.remove(key)
        else:
            self.folded.append(key)

    def reveal(self, key):
        """Follow one path back to the visible graph, leaving other branches folded."""
        graph = self.graph()
        queue, child = [key], {key: None}
        for item in queue:
            if item in graph.visible:
                while child[item] is not None:
                    if item in self.folded:
                        self.folded.remove(item)
                    item = child[item]
                return
            for parent in graph.parents[item]:
                if parent not in child:
                    queue.append(parent)
                    child[parent] = item

    def graph(self):
        return Graph(self)

    def reviews(self):
        """Ordered source turns, independent of the user's graph layout."""
        topics = {}
        for key, node in self.nodes.items():
            if node.get("review"):
                topics.setdefault(node["review"], []).append(key)
        return topics


class Graph:
    """Place cyclic edges in a separate return lane without losing their meaning."""

    def __init__(self, board):
        self.groups = board.groups()
        self.children = defaultdict(list)
        self.parents = defaultdict(list)
        self.returns = []
        self.relations = {}
        self.edge_pairs = board.bundles()
        for (a, b), pairs in self.edge_pairs.items():
            self.relations[a, b] = unique(board.relation(*pair) for pair in pairs)
            if a in self.reach([b], set()):
                self.returns.append((a, b))
            else:
                self.children[a].append(b)
                self.parents[b].append(a)
        self.roots = [k for k in self.groups if not self.parents[k]]
        self.visible = self.reach(self.roots, set(board.folded))
        self.edges = [
            (a, b)
            for a in self.groups
            if a in self.visible and a not in board.folded
            for b in self.children[a]
        ]
        self.returns = [
            (a, b)
            for a, b in self.returns
            if a in self.visible and b in self.visible and a not in board.folded
        ]
        self.rank = {}
        self.sections = self.layout()

    def describe(self, pair):
        return " + ".join(RELATIONS[kind] for kind in self.relations[pair])

    def reach(self, starts, closed):
        stack, seen = list(starts), set()
        while stack:
            k = stack.pop()
            if k not in seen:
                seen.add(k)
                if k not in closed:
                    stack.extend(self.children[k])
        return seen

    def layout(self):
        adjacent, outgoing = defaultdict(list), defaultdict(list)
        degree = defaultdict(int)
        for a, b in self.edges:
            adjacent[a].append(b)
            adjacent[b].append(a)
            outgoing[a].append(b)
            degree[b] += 1
        queue = self.roots.copy()
        self.rank = dict.fromkeys(queue, 0)
        for a in queue:
            for b in outgoing[a]:
                self.rank[b] = max(self.rank.get(b, 0), self.rank[a] + 1)
                degree[b] -= 1
                if not degree[b]:
                    queue.append(b)
        sections, assigned = [], set()
        for start in self.roots:
            if start in assigned:
                continue
            component = {start}
            stack = [start]
            while stack:
                for k in adjacent[stack.pop()]:
                    if k not in component:
                        component.add(k)
                        stack.append(k)
            assigned.update(component)
            rows = [[] for _ in range(1 + max(self.rank[k] for k in component))]
            for k in queue:
                if k in component:
                    rows[self.rank[k]].append(k)
            sections.append(rows)
        return sections
