"""Read registered local JSONL sessions. No model, GUI or database."""
import io
import json
import os
import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from attention_core import agent_name, node, summarize

CODEX = "Codex"
DSH = "DeepSeek Harness"
UUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"


@dataclass(frozen=True)
class LogReader:
    """An identifier returns (thread, cwd) or None. A decoder yields at turn boundaries."""

    directory: Callable[[], Path]
    pattern: str
    identify: Callable[[dict], tuple[str, str] | None]
    decode: Callable[[Iterable[dict]], Iterator["Turn"]]


_readers = {}


def register_log(agent, reader):
    """Register a trusted JSONL reader at startup. Never load code from logs."""
    agent = agent_name(agent)
    if agent in _readers or not isinstance(reader, LogReader):
        raise ValueError("日志来源重复或读取器无效")
    if not isinstance(reader.pattern, str) or not reader.pattern.strip():
        raise ValueError("日志读取器缺少文件匹配规则")
    if not all(callable(fn) for fn in (reader.directory, reader.identify, reader.decode)):
        raise ValueError("日志读取器缺少回调")
    _readers[agent] = reader


def log_agents():
    return tuple(_readers)


def _reader(agent):
    try:
        return _readers[agent]
    except KeyError:
        raise ValueError(f"未注册日志来源：{agent}") from None


def root(agent):
    return _reader(agent).directory()


def discover(agent):
    """Enumerate paths, not message bodies. The newest files come first."""
    pattern = _reader(agent).pattern
    return sorted(
        (
            p
            for p in root(agent).rglob(pattern)
            if p.suffix in (".jsonl", ".zst", ".zstd") and p.is_file()
        ),
        key=lambda p: p.stat().st_mtime_ns,
        reverse=True,
    )


@contextmanager
def stream(path):
    with path.open("rb") as raw:
        if raw.peek(4)[:4] != b"\x28\xb5\x2f\xfd":
            yield raw
            return
        try:
            import zstandard
        except ImportError:
            raise ValueError("此日志已压缩，请在桌面虚拟环境中安装 zstandard。") from None
        try:
            reader = zstandard.ZstdDecompressor().stream_reader(raw, read_across_frames=True)
            with io.BufferedReader(reader) as decoded:
                yield decoded
        except zstandard.ZstdError:
            raise ValueError("压缩日志尚未写完或格式无效。") from None


def header(raw):
    try:
        obj = json.loads(raw)
    except (ValueError, UnicodeError):
        raise ValueError("没有可读的会话头。") from None
    if not isinstance(obj, dict):
        raise ValueError("无法识别会话头。")
    matches = []
    for agent, reader in _readers.items():
        info = reader.identify(obj)
        if info is not None:
            matches.append((agent, *info))
    if len(matches) != 1:
        raise ValueError("无法唯一识别会话的日志来源。")
    agent, thread, cwd = matches[0]
    if not isinstance(thread, str) or not thread.strip():
        raise ValueError("会话缺少标识。")
    return agent, thread, str(cwd or "")


def identify(path):
    with stream(Path(path)) as source:
        return header(source.readline())


def text(content):
    if isinstance(content, str):
        return content.strip()
    return "\n".join(
        p["text"].strip()
        for p in (content or [])
        if isinstance(p, dict)
        and p.get("type") in ("text", "Text", "input_text", "output_text")
        and isinstance(p.get("text"), str)
    ).strip()


def excerpt(body, limit=100):
    body = re.sub(r"\[([^\]\n]+)\]\([^)]+\)", r"\1", body)
    body = re.sub(r"[*\x60]+", "", body)
    for line in body.splitlines():
        line = line.strip().lstrip("#> -\t")
        if line and not line.startswith(("![", "http://", "https://")):
            first = re.split(r"(?<=[。！？!?])|(?<=\.)\s", line, maxsplit=1)[0]
            return first if len(first) <= limit else first[: limit - 1] + "…"
    return ""


@dataclass
class Turn:
    number: str
    question: str
    answer: str
    ordinal: int | None = None

    def record(self, project, agent, thread, previous):
        summary = summarize(self.answer, self.question)
        rec = node(
            dict(
                project=project,
                agent=agent,
                thread=thread,
                turn=self.number,
                summary=summary,
                parents=[previous] if previous else [],
            )
        )
        rec.update(
            title=excerpt(summary, 26) or summary[:26],
            quote=excerpt(self.question, 120),
            status="answered",
        )
        return rec


def _codex_header(obj):
    if obj.get("type") == "session_meta":
        info = obj.get("payload")
        if not isinstance(info, dict):
            raise ValueError("无法读取 Codex 会话头。")
        return info.get("id") or info.get("session_id"), info.get("cwd", "")


def _codex_turns(events):
    turn, questions = None, []
    for event in events:
        tag = event.get("type")
        p = event.get("payload") or {}
        kind = p.get("type")
        if tag == "event_msg" and kind == "task_started":
            turn = p.get("turn_id")
            questions, fallback, answer = [], "", ""
        elif not turn:
            continue
        elif tag == "response_item" and kind == "message":
            if p.get("role") == "user":
                body = text(p.get("content"))
                if not body.startswith(
                    (
                        "<environment_context>",
                        "<permissions instructions>",
                        "# AGENTS.md instructions",
                        "<turn_aborted>",
                    )
                ):
                    fallback = body
            if p.get("role") == "assistant" and p.get("phase") in (None, "final_answer"):
                answer = text(p.get("content"))
        elif tag == "event_msg" and p.get("turn_id", turn) == turn:
            item = p.get("item") or {}
            if kind == "item_completed" and item.get("type") == "UserMessage":
                questions.append(text(item.get("content")))
            elif kind == "user_message":
                questions.append(text(p.get("message")))
            elif (
                kind == "item_completed"
                and item.get("type") == "AgentMessage"
                and item.get("phase") == "final_answer"
            ):
                answer = text(item.get("content"))
            elif kind == "agent_message" and p.get("phase") in (None, "final_answer"):
                answer = text(p.get("message"))
            elif kind == "turn_aborted":
                turn = None
            elif kind == "task_complete":
                question = "\n".join(dict.fromkeys(filter(None, questions))) or fallback
                answer = text(p.get("last_agent_message")) or answer
                if question and answer:
                    ordinal = event.get("ordinal")
                    yield Turn(
                        str(turn),
                        question,
                        answer,
                        ordinal if type(ordinal) is int and 0 <= ordinal < 2**63 else None,
                    )
                turn = None
    if turn is not None:
        question = next((q for q in reversed(questions) if q), fallback)
        return (excerpt(question, 70) or True) if question else False
    return False


def _dsh_header(obj):
    if obj.get("type") == "session" and obj.get("version") == 4:
        return obj.get("id") or obj.get("session_id"), obj.get("cwd", "")


def _dsh_turns(events):
    turn, questions = None, []
    for event in events:
        tag = event.get("type")
        data = event.get("data") or {}
        if tag == "turn/start":
            turn = data.get("turn")
            questions, answer = [], ""
        elif turn is None or data.get("turn", turn) != turn:
            continue
        elif tag == "user/message" and (data.get("source") or {}).get("kind") == "user":
            questions.append(text(data.get("content")))
        elif tag == "assistant/message":
            answer = text((data.get("message") or {}).get("content"))
        elif tag == "turn/end":
            question = "\n".join(filter(None, questions))
            if (data.get("reason") or {}).get("kind") == "completed" and question and answer:
                yield Turn(str(turn), question, answer)
            turn = None
    if turn is not None and any(questions):
        return excerpt(next(q for q in reversed(questions) if q), 70) or True
    return False


register_log(
    CODEX,
    LogReader(
        lambda: Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "sessions",
        "rollout-*.jsonl*", _codex_header, _codex_turns,
    ),
)
register_log(
    DSH,
    LogReader(
        lambda: Path(os.getenv("DSH_HOME") or Path.home() / ".dsh") / "sessions",
        "session.*jsonl*", _dsh_header, _dsh_turns,
    ),
)


def completed(events, agent, *, on_tail=None, on_event=None, on_pending=None):
    """Yield at each completion boundary so the stream position stays resumable."""

    def observed():
        for event in events:
            on_event(event)
            yield event

    pending = yield from _reader(agent).decode(observed() if on_event is not None else events)
    if on_tail is not None:
        on_tail(bool(pending))
    if on_pending is not None:
        on_pending(pending)


def events(source):
    for raw in source:
        if not raw.strip():
            continue
        try:
            event = json.loads(raw)
        except ValueError:
            if not raw.endswith(b"\n"):
                return  # A writer can still be appending the last line.
            raise ValueError("会话中有损坏的 JSON 记录。") from None
        if not isinstance(event, dict):
            raise ValueError("无法识别会话事件。")
        yield event


def read_turns(path, agent, thread, offset=0, *, on_tail=None, on_event=None, on_pending=None):
    """Return a byte checkpoint only for plain append-only logs."""
    with stream(Path(path)) as source:
        if header(source.readline())[:2] != (agent, thread):
            raise ValueError("原文件的会话标识已改变。")
        plain = source.seekable()
        if plain and offset:
            source.seek(offset)
        for turn in completed(events(source), agent, on_tail=on_tail, on_event=on_event, on_pending=on_pending):
            yield turn, source.tell() if plain else 0
