"""Stdio MCP facade. The config is a per-chat Frontstage capability, not a provider credential."""

import ctypes
import json
import os
import sys
from pathlib import Path
from urllib import request
from urllib.parse import urlsplit

STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}


def tool(name, description, properties, required=()):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": list(required),
        },
    }


TOOLS = [
    tool("codex_threads", "查找桌面会话标题。", {"query": STR}),
    tool(
        "codex_link",
        "申请关联或新建桌面会话；等用户在侧栏确认。",
        {
            "thread": STR,
            "title": STR,
            "create": {
                "type": "object",
                "properties": {
                    k: STR for k in ("title", "prompt", "project", "model", "thinking")
                },
            },
            "requestId": STR,
        },
    ),
    tool(
        "codex_send",
        "给已关联的桌面会话发送原文；同一意图复用 requestId；queued/unknown 不等于已送达，不要自动重发。",
        {
            "thread": STR,
            "message": STR,
            "requestId": STR,
            "model": STR,
            "thinking": STR,
        },
        ["thread", "message"],
    ),
    tool(
        "codex_read",
        "按 seq 游标增量取摘要，full 可读取面板事件；命令输出默认省略。",
        {
            "thread": STR,
            "since": INT,
            "level": {"enum": ["digest", "full"]},
            "includeOutputs": BOOL,
        },
        ["thread"],
    ),
    tool(
        "codex_watch",
        "设置 final / manual / checkpoint:20m / watch:关键词。",
        {"thread": STR, "policy": STR},
        ["thread", "policy"],
    ),
    tool("codex_open", "在 Codex 桌面端打开已关联会话。", {"thread": STR}),
    tool("codex_status", "查看当前会话关联、待办和回执状态；不阻塞。", {}),
]
PEER = [
    tool(
        "desktop_next",
        "领取一条经用户授权的桌面操作。无待办立即返回；对不确定操作不要重发。",
        {},
    ),
    tool(
        "desktop_receipt",
        "只在原生工具返回后提交回执。新建须提交真实桌面会话 ID；不确定请传 ok=false。",
        {"id": STR, "ok": BOOL, "thread": STR},
        ["id", "ok"],
    ),
]


def streams():
    if sys.stdin and sys.stdout:
        return sys.stdin.buffer, sys.stdout.buffer
    import msvcrt
    from ctypes import wintypes as w

    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    dll.GetStdHandle.argtypes = [w.DWORD]
    dll.GetStdHandle.restype = w.HANDLE
    return tuple(
        os.fdopen(
            msvcrt.open_osfhandle(dll.GetStdHandle(num), os.O_BINARY | mode),
            way,
            buffering=0,
        )
        for num, mode, way in ((-10, os.O_RDONLY, "rb"), (-11, os.O_WRONLY, "wb"))
    )


def serve(path):
    cfg = json.loads(Path(path).read_bytes())
    url = cfg["url"]
    u = urlsplit(url)
    if (
        u.scheme != "http"
        or u.hostname != "127.0.0.1"
        or not u.port
        or not u.path.startswith("/frontstage/codex/")
    ):
        return 2

    def call(name, args):
        req = request.Request(
            url,
            data=json.dumps(
                {"name": name, "arguments": args}, ensure_ascii=False
            ).encode(),
            headers={
                "Authorization": "Bearer " + cfg["cap"],
                "Content-Type": "application/json",
            },
        )
        # No redirects or system proxy for this process-local capability.
        import http.client

        c = http.client.HTTPConnection("127.0.0.1", u.port, timeout=18)
        try:
            c.request("POST", u.path, req.data, dict(req.header_items()))
            r = c.getresponse()
            result = json.load(r)
            if r.status != 200:
                raise ValueError(result.get("error", "工作台未连接。"))
            return result
        finally:
            c.close()

    return run(*streams(), call, PEER if cfg.get("peer") else TOOLS)


def run(stdin, stdout, call, tools):
    names = {t["name"]: t for t in tools}
    for line in stdin:
        try:
            item = json.loads(line)
            rid = item.get("id")
            method = item.get("method")
            params = item.get("params") or {}
        except (ValueError, AttributeError):
            continue
        if rid is None:
            continue
        reply = {"jsonrpc": "2.0", "id": rid}
        if method == "initialize":
            available = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
            version = params.get("protocolVersion")
            reply["result"] = {
                "protocolVersion": version if version in available else available[-1],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "frontstage-codex", "version": "1.12.0"},
            }
        elif method == "ping":
            reply["result"] = {}
        elif method == "tools/list":
            reply["result"] = {"tools": tools}
        elif method == "tools/call" and params.get("name") in names:
            try:
                result = call(params["name"], params.get("arguments") or {})
                reply["result"] = {
                    "content": [
                        {"type": "text", "text": json.dumps(result, ensure_ascii=False)}
                    ]
                }
            except (ValueError, OSError) as exc:
                reply["result"] = {
                    "isError": True,
                    "content": [
                        {
                            "type": "text",
                            "text": str(exc)
                            if isinstance(exc, ValueError)
                            else "工作台未连接。",
                        }
                    ],
                }
        else:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        stdout.write((json.dumps(reply, ensure_ascii=False) + "\n").encode())
        stdout.flush()
    return 0
