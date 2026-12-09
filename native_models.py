"""Small native control queries. Project only model identifiers and context counts, never account data."""
import json
import os
import subprocess
import threading

from engine import HIDDEN, Problem, cli_env, kill_owned
from metrics import context_record, model_id


# The CLI registers even --no-session-persistence readers in its sessions
# directory. Exclude only our own live control-query PIDs, never another CLI.
_readers = set()
_readers_lock = threading.Lock()


def is_reader(pid):
    with _readers_lock:
        return pid in _readers


def query(cmd, folder, requests, extra):
    if not cmd:
        raise Problem("未找到原版 Claude Code。", 412)
    ids = {kind: "inkharbor-" + kind for kind in requests}
    wire = b"".join((json.dumps({"type": "control_request", "request_id": rid, "request": {"subtype": kind}}) + "\n").encode() for kind, rid in ids.items())
    args = [*cmd, "--print", "--verbose", "--input-format", "stream-json", "--output-format", "stream-json", "--no-session-persistence", *extra]
    try:
        with _readers_lock:
            proc = subprocess.Popen(args, cwd=folder, env=cli_env(), stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    creationflags=HIDDEN, start_new_session=os.name != "nt")
            _readers.add(proc.pid)
        try:
            stdout, _ = proc.communicate(wire, timeout=14)
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, args)
        finally:
            try:
                if proc.poll() is None:
                    kill_owned(proc)
                    proc.wait(timeout=4)
            finally:
                with _readers_lock:
                    _readers.discard(proc.pid)
                for stream in (proc.stdin, proc.stdout):
                    stream.close()
        replies = {}
        for line in stdout.splitlines():
            event = json.loads(line)
            if event.get("type") != "control_response":
                continue
            r = event["response"]
            if r.get("subtype") == "success" and isinstance(r.get("response"), dict):
                replies[r.get("request_id")] = r["response"]
        return {kind: replies.get(rid, {}) for kind, rid in ids.items()}
    except (OSError, ValueError, AttributeError, KeyError, subprocess.SubprocessError):
        raise Problem("未能读取 Claude Code 报告；没有发送聊天消息。", 502) from None


def model_catalogue(cmd, folder):
    # Metadata-only startup must not run project hooks or launch MCP services.
    replies = query(cmd, folder, ["initialize", "get_settings"], ["--safe-mode", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}'])
    rows = replies["initialize"].get("models")
    applied = (replies["get_settings"].get("applied") or {}).get("model")
    result = {}
    for x in (rows if isinstance(rows, list) else [])[:128]:
        if not isinstance(x, dict) or not model_id(x.get("value")):
            continue
        key = x["value"]
        resolved = applied if key == "default" and model_id(applied) else x.get("resolvedModel")
        result[key] = resolved if model_id(resolved) else None
    if not result:
        raise Problem("这个 CLI 未报告模型目录。", 502)
    return result


def session_context(cmd, folder, sid, selection):
    extra = ["--resume", sid, *([] if selection == "default" else ["--model", selection])]
    reply = query(cmd, folder, ["initialize", "get_context_usage"], extra)
    ctx = context_record(reply.get("get_context_usage"))
    if not ctx:
        raise Problem("此 CLI 未报告该会话模型的具体上下文上限。", 422)
    return ctx
