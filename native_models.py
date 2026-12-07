"""Small native control queries. Project only model identifiers and context counts, never account data."""
import json
import os
import subprocess
from pathlib import Path

from engine import HIDDEN, Problem, cli_env
from metrics import context_record, model_id
from skills_catalog import setting_file


def check_project_route(folder):
    # Native permissions, project tools, hooks and instructions stay intact. Do
    # not silently send a bound transcript through a project-specific login.
    user = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").resolve()
    # Claude scopes project settings to the working directory / repository,
    # not arbitrary settings in every ancestor of a non-repository folder.
    repo = next((p for p in (folder, *folder.parents) if (p / ".git").exists()), folder)
    for parent in (folder, *folder.parents):
        root = parent / ".claude"
        if root.resolve() != user:
            for name in ("settings.json", "settings.local.json"):
                try:
                    conf = setting_file(root / name)
                    env = conf.get("env", {})
                    if not isinstance(env, dict) or any(k in conf for k in ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport")) or any(
                        k.upper().startswith(("ANTHROPIC_", "AWS_", "CLAUDE_CODE_USE_", "GOOGLE_", "AZURE_"))
                        and not (k.startswith("ANTHROPIC_DEFAULT_") and "_MODEL" in k or k in ("ANTHROPIC_MODEL", "ANTHROPIC_SMALL_FAST_MODEL"))
                        for k in env
                    ):
                        raise Problem("项目设置覆盖了供应商或认证，无法确认会话连接。请用原生终端检查，墨港没有发送消息。", 409)
                except (OSError, ValueError, UnicodeError):
                    raise Problem("无法核实项目的 CLI 配置；未向模型发送消息。", 409) from None
        if parent == repo:
            break


def query(cmd, folder, requests, extra):
    if not cmd:
        raise Problem("未找到原版 Claude Code。", 412)
    ids = {kind: "inkharbor-" + kind for kind in requests}
    wire = b"".join((json.dumps({"type": "control_request", "request_id": rid, "request": {"subtype": kind}}) + "\n").encode() for kind, rid in ids.items())
    args = [*cmd, "--print", "--verbose", "--input-format", "stream-json", "--output-format", "stream-json", "--no-session-persistence", *extra]
    try:
        proc = subprocess.run(args, input=wire, cwd=folder, env=cli_env(), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, creationflags=HIDDEN, timeout=14, check=True)
        replies = {}
        for line in proc.stdout.splitlines():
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
