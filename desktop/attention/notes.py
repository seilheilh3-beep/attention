"""Local Markdown notes. Only an explicit click creates a file."""
from datetime import datetime
import json
from pathlib import Path
import re

from .native import CODEX, UUID
from .math_text import math_spans


def _escaped(text):
    # Imported text is a quotation, never an image, HTML tag or live link.
    return re.sub(r"([\\`*_[\]<>|~])", r"\\\1", text)


def line(text):
    return _escaped(" ".join(text.split()))


KINDS = {"memory": "随手记", "sample": "知识片段", "dialog": "完整对话"}


def note_folder(root, kind, *, create=False):
    if kind not in KINDS:
        raise ValueError("未知的笔记类型。")
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    folder = root / kind
    if create:
        folder.mkdir(exist_ok=True)
    if folder.is_symlink() or folder.resolve() != folder:
        raise ValueError("笔记子目录不能指向其他位置。")
    return folder


def source_link(node):
    thread = node.get("thread") or ""
    if node.get("agent") == CODEX and re.fullmatch(UUID, thread):
        return f"[回到 Codex 会话](codex://threads/{thread})"
    return line(node.get("agent", "")) + (" · " + line(thread) if thread else "")


def _quoted_selection(text):
    # Keep LaTeX delimiters, backslashes and subscripts. Escape ordinary
    # Markdown and never exempt embedded links, images or HTML from quoting.
    parts = []
    pos = 0
    for start, end, tex, _ in math_spans(text):
        if not tex or re.search(r"!\[|\]\s*[\[(]|\[\[|<[!/?a-zA-Z][^>]*>|\\(?:href|url|includegraphics)\b", tex):
            continue
        parts.append(_escaped(text[pos:start]))
        parts.append(text[start:end])
        pos = end
    parts.append(_escaped(text[pos:]))
    return "\n".join("> " + s for s in "".join(parts).splitlines())


def excerpt_source(node, selection=""):
    if not node:
        return ""
    if selection.strip():
        parts = ["## 摘录", _quoted_selection(selection.strip())]
    else:
        parts = []
        if node.get("quote"):
            parts.append("> 提问摘录　" + line(node["quote"]))
        if node.get("summary"):
            parts.append("> 回答摘要　" + line(node["summary"]))
    link = source_link(node)
    if node.get("turn"):
        link += " · 轮次 " + line(node["turn"])
    return "\n\n".join(parts + [link])


def literal(text):
    # Preserve code fences, tables and links as text inside a longer fence.
    mark = chr(96)
    size = max((len(run) for run in re.findall(mark + "+", text)), default=0)
    fence = mark * max(3, size + 1)
    return f"{fence}text\n{text}\n{fence}"


def question_text(question):
    """Render the chooser's visible question and answer without transport IDs."""

    def choices(match):
        try:
            replies = json.loads(match[1])
            if not isinstance(replies, list) or not replies:
                return match[0]
            return "\n".join(f"确认问题　{r['question']}\n我的选择　{r['answer']}" for r in replies)
        except (ValueError, TypeError, KeyError):
            return match[0]

    return re.sub(
        r"<send_user_message_question_reply>(.*?)</send_user_message_question_reply>",
        choices,
        question,
        flags=re.S,
    )


def transcript(node, turns, highlights=None):
    items = []
    topics = {}
    for turn in turns:
        if turn.question.strip() and turn.answer.strip():
            number = len(items) + 1
            mark = (highlights or {}).get(turn.number)
            if mark:
                topic, title, summary = mark
                topics.setdefault(topic, []).append(
                    f"- 第 {number} 轮 · **{line(title)}**　{line(summary)}"
                )
            question = question_text(turn.question)
            heading = " ".join(question.split())
            if len(heading) > 36:
                heading = heading[:35] + "…"
            items.append(
                f"### 第 {number} 轮 · {line(heading)}\n\n"
                f"**提问**\n\n{literal(question)}\n\n"
                f"**回答**\n\n{literal(turn.answer)}"
            )
    if not items:
        raise ValueError("没有可读取的完整问答。")
    sections = [f"{source_link(node)} · 共 {len(items)} 轮"]
    for title, points in topics.items():
        sections.extend(["## " + line(title), "\n".join(points)])
    return "\n\n".join(sections + ["## 完整问答"] + items)


def note_text(kind, title, thoughts, source="", *, project="", now=None):
    now = now or datetime.now()
    date = f"{now:%Y-%m-%d %H:%M}"
    if kind == "memory":
        return f"# {line(title or '随手记')}\n\n{date}\n\n{thoughts.strip()}\n"
    if kind not in KINDS or (kind == "dialog" and not source):
        raise ValueError("没有可保存的对话。")
    parts = [f"# {line(title or KINDS[kind])}", date + " · " + line(project)]
    if thoughts.strip():
        parts.append(thoughts.strip())
    if source:
        parts.append(source)
    return "\n\n".join(parts) + "\n"


def create_note(root, kind, title, body, *, now=None):
    now = now or datetime.now()
    folder = note_folder(root, kind, create=True)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title)
    name = " ".join(name.split())[:48].rstrip(" .") or KINDS[kind]
    return write_new(folder, f"{now:%Y-%m-%d %H%M} {name}", body)


def write_new(folder, stem, body):
    for i in range(1, 1001):
        path = folder / (stem + (f" ({i})" if i > 1 else "") + ".md")
        try:
            with path.open("x", encoding="utf-8", newline="\n") as output:
                output.write(body)
            return path
        except FileExistsError:
            continue
    raise FileExistsError("同名笔记过多，请稍后重试。")
