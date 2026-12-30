"""Build disposable summaries of straight runs. Never edit the source graph."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import sqrt
import json
import re


@dataclass(frozen=True)
class Phase:
    title: str
    members: tuple


def read_titles(path):
    """Optional, local labels for reviewed spans. Only exact turn IDs match."""
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            return {}
        labels = {}
        for i, row in enumerate(rows):
            if not isinstance(row, dict) or not isinstance(row.get("title"), str):
                continue
            members = row.get("members")
            if not row["title"].strip() or not isinstance(members, (list, dict)):
                continue
            for key in members:
                caption = members[key] if isinstance(members, dict) else ""
                if isinstance(key, str) and isinstance(caption, str):
                    labels[key] = (i, row["title"].strip()[:80], caption[:80])
        return labels
    except (OSError, ValueError):
        return {}


def terms(text):
    """English identifiers and overlapping Chinese bigrams, without a tokenizer."""
    tokens = set()
    for word in re.findall(r"[a-z][a-z0-9_+.-]+|[一-鿿]+", text.lower()):
        if word.isascii():
            tokens.add(word)
        else:
            tokens.update(word[i : i + 2] for i in range(len(word) - 1))
    return tokens


def summarize(nodes, words):
    # Prefer the question representing the most repeated topic words.
    freq = Counter(t for group in words for t in group)
    scores = [sum(freq[t] - 1 for t in group) / sqrt(len(group) or 1) for group in words]
    n = nodes[max(range(len(nodes)), key=scores.__getitem__)]
    title = n.get("title", "")
    if not title or title.endswith(("…", "。")) or len(title) > 20:
        title = n.get("quote") or title
    text = " ".join(title.split())
    text = re.sub(r"^(?:我想知道|我希望|请问|请帮我|帮我|我认为|现在)[，, ]*", "", text) or text
    text = re.split(r"[。！？!?]", text, 1)[0] or text
    return text[:21] + "…" if len(text) > 22 else text


def chunks(nodes, keys):
    # Prefer a change of vocabulary between adjacent three-turn windows.
    # A size limit keeps even a single repeated topic easy to expand.
    words = [terms((nodes[k].get("quote") or "") + " " + nodes[k]["title"]) for k in keys]

    def similarity(left, right):
        return len(left & right) / (len(left | right) or 1)

    def boundary(i):
        left = set().union(*words[max(start, i - 3) : i])
        right = set().union(*words[i : i + 3])
        return similarity(left, right) + abs(i - start - 6) * 0.025

    start = 0
    while start < len(keys):
        end = len(keys)
        if end - start >= 6:
            candidates = range(start + 3, min(start + 8, end - 3) + 1)
            # Two cohesive, distinct topics may warrant even a short split.
            jumps = [
                i
                for i in candidates
                if similarity(words[i - 1], words[i]) < 0.08
                and similarity(words[i - 2], words[i - 1]) > 0.22
                and similarity(words[i], words[i + 1]) > 0.22
            ]
            if jumps or end - start > 8:
                end = min(jumps or candidates, key=boundary)
        members = tuple(keys[start:end])
        if len(members) >= 2:
            yield Phase(summarize([nodes[k] for k in members], words[start:end]), members)
        start = end


def phases(board, graph, unread=(), labels=None):
    """Keep branch points, explicit decisions, unread and current work visible."""
    labels = labels or {}
    protect = set(unread) | set(board.folded)
    threads = defaultdict(list)
    for k, n in board.nodes.items():
        if n.get("thread") and n.get("turn"):
            threads[n["agent"], n["thread"]].append(k)
        if (
            not n.get("turn")
            or n.get("review")
            or n.get("next")
            or n.get("decision")
            or n.get("status") not in ("answered", "done")
        ):
            protect.add(k)
    for keys in threads.values():
        protect.update(keys[-3:])
    for pair, kinds in graph.relations.items():
        if kinds != ["next"] or pair in graph.returns or pair in board.edge_labels:
            protect.update(pair)
    for k in graph.visible:
        if len(graph.groups[k]) > 1 or len(graph.parents[k]) != 1 or len(graph.children[k]) != 1:
            protect.add(k)
        if not graph.children[k]:
            tail = k
            for _ in range(3):
                protect.add(tail)
                if len(graph.parents[tail]) != 1:
                    break
                tail = graph.parents[tail][0]
    result = {}
    # Count the whole continuous path for the threshold, including its two
    # endpoints and recent turns. Protected turns always break a summary.
    for first in graph.groups:
        if first not in graph.visible:
            continue
        parents = graph.parents[first]
        if (
            len(parents) == 1
            and len(graph.children[parents[0]]) == 1
            and graph.relations[parents[0], first] == ["next"]
        ):
            continue
        line = [first]
        while len(graph.children[line[-1]]) == 1:
            k = graph.children[line[-1]][0]
            if (
                k not in graph.visible
                or len(graph.parents[k]) != 1
                or graph.relations[line[-1], k] != ["next"]
            ):
                break
            line.append(k)
        if len(line) <= 8:
            continue
        start = 0
        while start < len(line):
            if line[start] in protect:
                start += 1
                continue
            tag = labels.get(line[start], ())[:2]
            end = start + 1
            while (
                end < len(line)
                and line[end] not in protect
                and labels.get(line[end], ())[:2] == tag
            ):
                end += 1
            run = line[start:end]
            if tag and len(run) >= 2:
                result[run[0]] = Phase(tag[1], tuple(run))
            elif len(run) >= 3:
                for phase in chunks(board.nodes, run):
                    result[phase.members[0]] = phase
            start = end
    return result
