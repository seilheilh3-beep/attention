"""Adapters translate external data to the same v1 node record. No Qt imports."""
import json
from urllib.parse import urlparse
from attention_core import node, summarize
from .model import STATUS


def native(data):
    if isinstance(data, dict):
        yield data
    elif isinstance(data, list):
        yield from data
    else:
        raise ValueError("请提供节点对象或节点数组")


def turns(data):
    for event in native(data):
        yield node(event)


def messages(data):
    """Explicit opt-in chronological import. Never infer task completion."""
    for chat in native(data):
        if not isinstance(chat, dict) or not isinstance(chat.get("messages"), list):
            raise ValueError("会话需要 messages 数组")
        prefix = value(chat.get("thread"), "thread")
        pending, prev = None, None
        index = 0
        for m in chat["messages"]:
            if not isinstance(m, dict):
                raise ValueError("消息应为对象")
            role = m.get("role")
            if role not in ("user", "assistant"):
                continue
            body = value(m.get("content"), "content")
            if role == "user":
                if pending:
                    yield pending
                    prev = pending["id"]
                index += 1
                pending = dict(
                    project=chat.get("project"),
                    agent=chat.get("agent"),
                    id=f"{prefix}#{index}",
                    thread=prefix,
                    turn=str(index),
                    parents=[prev] if prev else [],
                    title=body.splitlines()[0][:32],
                    quote=body,
                    summary="",
                    status="review",
                    url=chat.get("url", ""),
                )
            elif pending:
                pending["answer"] = (pending.get("answer", "") + "\n" + body).strip()
                pending["summary"] = summarize(pending["answer"], pending["quote"])
        if pending:
            yield pending


ADAPTERS = {"nodes": native, "messages": messages, "turns": turns}


def register(name, adapter):
    """Adapter takes one JSON value and yields dictionaries in v1 format."""
    if not name or name in ADAPTERS or not callable(adapter):
        raise ValueError("适配器名称重复或函数无效")
    ADAPTERS[name] = adapter


def read_records(text, fmt="nodes"):
    text = text.lstrip("\ufeff")
    try:
        documents = [json.loads(text)]
    except json.JSONDecodeError:
        documents = []
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                documents.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"第 {number} 行 JSON 格式有误") from exc
    if fmt not in ADAPTERS:
        raise ValueError("未知适配器")
    return [r for doc in documents for r in ADAPTERS[fmt](doc)]


def value(s, name, required=True):
    if not isinstance(s, str) or (required and not s.strip()) or "\x00" in s:
        raise ValueError(f"{name} 应为{'非空' if required else ''}文本")
    return s.strip()


def key(agent, node_id):
    agent = value(agent, "agent")
    if ":" in agent:
        raise ValueError("agent 名不能包含半角冒号")
    return agent + ":" + value(node_id, "id")


def normalize(record):
    if not isinstance(record, dict) or record.get("version", 1) != 1:
        raise ValueError("需要版本为 1 的节点对象")
    project = value(record.get("project"), "project")
    agent = value(record.get("agent"), "agent")
    uid = key(agent, record.get("id"))
    fields = {"agent": agent, "id": record["id"].strip()}
    for k in (
        "title",
        "status",
        "quote",
        "summary",
        "answer",
        "next",
        "url",
        "thread",
        "turn",
        "review",
    ):
        if k in record:
            fields[k] = value(record[k], k, k in ("title", "status"))
    if fields.get("status", "review") not in STATUS:
        raise ValueError(f"{uid} 的状态无效")
    if "decision" in record:
        if not isinstance(record["decision"], bool):
            raise ValueError("decision 应为布尔值")
        fields["decision"] = record["decision"]
    if fields.get("url"):
        u = urlparse(fields["url"])
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("来源只支持 HTTP 或 HTTPS 网页")
    refs = record.get("parents", [])
    if not isinstance(refs, list):
        raise ValueError("parents 应为数组")
    parents = [
        key(ref.get("agent", agent), ref.get("id")) if isinstance(ref, dict) else key(agent, ref)
        for ref in refs
    ]
    if uid in parents:
        raise ValueError("父节点不能是节点自身")
    return project, uid, fields, parents
