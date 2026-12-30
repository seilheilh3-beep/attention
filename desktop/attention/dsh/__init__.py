"""DSH Host adapter and optional command receipts. No GUI or persistent listener."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import uuid

from ..native import DSH, UUID, events, header, root, stream


class _Handoff:
    """One expiring, latest-click-wins handoff to the local desktop plugin."""

    def __init__(self, home, **payload):
        self.path = home / "attention-open.json"
        self.ack = self.path.with_suffix(".ack")
        self.token = uuid.uuid4().hex
        self.expires = int(time.time() * 1000) + 20000
        self.data = json.dumps(dict(**payload, token=self.token, expires=self.expires))
        temp = self.path.with_suffix("." + self.token)
        try:
            with temp.open("x", encoding="ascii") as f:
                f.write(self.data)
            temp.replace(self.path)
        finally:
            temp.unlink(missing_ok=True)

    def receipt(self):
        try:
            return self.ack.read_text("ascii")
        except (OSError, UnicodeError):
            return ""

    def close(self):
        try:
            if self.path.read_text("ascii") == self.data:
                self.path.unlink()
        except (OSError, UnicodeError):
            pass
        try:
            if self.receipt().partition(":")[0] == self.token:
                self.ack.unlink(missing_ok=True)
        except OSError:
            pass


class Navigation(_Handoff):
    def __init__(self, path, thread):
        sessions = root(DSH).resolve(strict=True)
        path = Path(path).resolve(strict=True)
        if not (re.fullmatch("session-" + UUID, thread or "") and path.is_relative_to(sessions)
                and path.parent.name == thread):
            raise ValueError("非本机 DSH 会话")
        with stream(path) as log:
            first = log.readline()
            if header(first)[:2] != (DSH, thread) or json.loads(first).get("origin") == "subagent":
                raise ValueError("无法核对 DSH 主会话")
        super().__init__(sessions.parent, sessionId=thread)

    def status(self):
        if self.receipt() == self.token:
            return True
        if time.time() * 1000 >= self.expires:
            return False
        return None


class NewChat(_Handoff):
    """DSH may reuse a blank draft. Only offer the ID its workspace actually opened."""

    agent = DSH
    one_off = False

    def __init__(self, project):
        self.project = project
        self.thread = None
        self.deadline = time.monotonic() + 600
        super().__init__(root(DSH).parent.resolve(strict=True), action="new")

    def expired(self):
        if self.thread is None:
            token, _, thread = self.receipt().partition(":")
            if token == self.token and re.fullmatch("session-" + UUID, thread):
                self.thread = thread
                self.close()
            elif time.time() * 1000 >= self.expires:
                return True
        return time.monotonic() >= self.deadline

    def candidates(self):
        if not self.thread:
            return {}
        sessions = root(DSH).resolve()
        files = list(sessions.glob(f"*/{self.thread}/session.v4.jsonl*"))
        if len(files) != 1 or files[0].suffix not in (".jsonl", ".zst", ".zstd"):
            return {}
        try:
            path = files[0].resolve(strict=True)
            if path.parent.name != self.thread or not path.is_relative_to(sessions):
                return {}
            with stream(path) as log:
                first = log.readline()
                info = json.loads(first)
                if (header(first)[:2] == (DSH, self.thread) and info.get("origin") != "subagent"
                        and not info.get("isSeeded")):
                    return {self.thread: path}
        except (OSError, ValueError, AttributeError, RuntimeError):
            pass  # DSH can still be creating its log.
        return {}

    def matches(self, path, thread):
        return self.candidates().get(thread) == path


def _boundary(path, thread, turn):
    with stream(path) as log:
        first = log.readline()
        if header(first)[:2] != (DSH, thread) or json.loads(first).get("origin") == "subagent":
            raise ValueError("请选择原始 DSH 用户会话。")
        for index, event in enumerate(events(log)):
            data = event.get("data") or {}
            if event.get("type") == "turn/end" and data.get("turn") == turn:
                if event.get("seq") == index and data.get("reason", {}).get("kind") == "completed":
                    return index
                break
    raise ValueError("无法核对所选轮次的结束位置，未创建分叉。")


def _invoke(sessions, request):
    exe = shutil.which("dsh.cmd" if os.name == "nt" else "dsh")
    if not exe:
        raise ValueError("找不到本机 DSH 命令行。")
    with tempfile.TemporaryDirectory(prefix="attention-dsh-") as home:
        for name in ("fork.patch.yml", "bridge.mjs"):
            shutil.copyfile(Path(__file__).with_name(name), Path(home, name))
        inherit = "PATH PATHEXT SYSTEMROOT COMSPEC WINDIR TEMP TMP LOCALAPPDATA APPDATA PROGRAMFILES PROGRAMDATA LANG"
        env = {k: os.environ[k] for k in inherit.split() if k in os.environ}
        env.update(
            DSH_HOME=home,
            HOME=home,
            USERPROFILE=home,
            DSH_TELEMETRY_MODE="DISABLED",
            ATTENTION_DSH_SESSIONS=str(sessions),
            ATTENTION_DSH_FORK=json.dumps(request),
        )
        # No user-supplied values in the command line, including for Windows .cmd launchers.
        with tempfile.TemporaryFile() as output:
            try:
                result = subprocess.run(
                    [exe, "sdk-preset", "--patch", "fork.patch.yml"],
                    env=env,
                    cwd=home,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.DEVNULL,
                    timeout=40,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired:
                raise ValueError("DSH 响应超时，请先核对会话列表，避免重复分叉。") from None
            output.seek(0)
            prefix = b"attention-fork "
            replies = [
                json.loads(line[len(prefix) :]) for line in output if line.startswith(prefix)
            ]
    if len(replies) != 1:
        raise ValueError("未收到插件回执，请检查 DSH 版本及会话列表，避免重复分叉。")
    reply = replies[0]
    child = reply.get("child") or ""
    if (
        result.returncode
        or reply.get("error")
        or any(reply.get(k) != v for k, v in request.items())
    ):
        reason = reply.get("error", "invalid-response")
        raise ValueError(f"DSH 未确认分叉（{reason}）。请先核对会话列表。{child}")
    if not re.fullmatch("session-" + UUID, child) or child == request["sessionId"]:
        raise ValueError("DSH 返回的子会话编号无效，请核对会话列表。")
    return child


def _verify(path, child_path, request, child):
    """Require the exact event prefix and DSH's own inheritance marker."""
    with stream(path) as original, stream(child_path) as branch:
        if header(original.readline())[:2] != (DSH, request["sessionId"]):
            return False
        if header(branch.readline())[:2] != (DSH, child):
            return False
        left, right = events(original), events(branch)
        for seq in range(request["atSeq"] + 1):
            event = next(left, None)
            if not event or event.get("seq") != seq or event != next(right, None):
                return False
        data = event.get("data") or {}
        if (
            event["type"] != "turn/end"
            or data.get("turn") != request["turn"]
            or data.get("reason", {}).get("kind") != "completed"
        ):
            return False
        marker = next(right, {})
        return (
            marker.get("type") == "session/end-seed"
            and marker.get("seq") == request["atSeq"] + 1
            and marker.get("data", {}).get("inherited") is True
        )


def _verified_child(sessions, path, request, child):
    matches = list(sessions.glob(f"*/{child}/session.v4.jsonl*"))
    if len(matches) == 1:
        target = matches[0].resolve(strict=True)
        if target.is_relative_to(sessions) and _verify(path, target, request, child):
            return child, target, request["atSeq"]


class CommandForks:
    """Only an explicit, successful /attention fork command identifies a new branch."""

    def __init__(self):
        self.pending = {}
        self.receipts = {}

    def observe(self, event):
        tag = event.get("type")
        if tag == "session/end-seed":
            # A child can inherit older command receipts. Those belong to its parent.
            self.pending.clear()
            self.receipts.clear()
        if tag not in ("command/run", "command/done"):
            return
        data = event.get("data") or {}
        cid = data.get("commandId")
        if not isinstance(cid, str) or not cid:
            return
        if tag == "command/run":
            if data.get("name") == "attention" and (data.get("source") or {}).get("kind") == "user":
                match = re.fullmatch(r"\s*fork\s+([1-9]\d{0,14})\s*", data.get("args") or "")
                if match:
                    self.pending[cid] = match[1]
            return
        turn = self.pending.pop(cid, None)
        seq = data.get("sourceEventSeq")
        if turn and data.get("kind") == "success" and type(seq) is int and seq >= 0:
            child = (data.get("text") or "").strip().split("\n")[-1]
            if re.fullmatch("session-" + UUID, child):
                self.receipts[child] = (turn, seq)

    def verified(self, path, thread, known):
        sessions = root(DSH).resolve()
        path = path.resolve()
        if path.parent.name != thread or not path.is_relative_to(sessions):
            return
        for child, (turn, seq) in self.receipts.items():
            if child == thread or child in known:
                continue
            request = dict(sessionId=thread, turn=int(turn), atSeq=seq)
            result = _verified_child(sessions, path, request, child)
            if result is not None:
                yield turn, result


def fork_turn(path, thread, turn):
    sessions = root(DSH).resolve(strict=True)
    path = Path(path).resolve(strict=True)
    if (
        not re.fullmatch("session-" + UUID, thread)
        or not re.fullmatch("[1-9][0-9]*", turn)
        or path.parent.name != thread
        or not path.is_relative_to(sessions)
    ):
        raise ValueError("只能从本机已接入的 DSH 原始会话分叉。")
    request = dict(sessionId=thread, turn=int(turn), atSeq=_boundary(path, thread, int(turn)))
    child = _invoke(sessions, request)
    try:
        result = _verified_child(sessions, path, request, child)
        if result:
            return result
    except (OSError, ValueError):
        pass
    raise ValueError(f"DSH 已创建 {child}，但继承记录未核对通过。未接入看板，请勿重复创建。")
