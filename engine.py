"""Local CLI adapter. No model HTTP client, credentials store, or shell execution."""

import json, os, re, shutil, signal, sqlite3, subprocess, sys, threading, uuid
from collections import OrderedDict
from pathlib import Path
from routes import RouteGuard, route_status
from attachments import AttachmentError, decode_attachments
from cli_control import EXTRA_PROMPTS, MANUAL_DETACHED, TOOL_NAME, discover_permissions, confirmed_mode
from skills_catalog import SKILL_NAME, RESERVED

WIN = os.name == "nt"
HIDDEN = subprocess.CREATE_NO_WINDOW if WIN else 0
MODELS = {"default", "sonnet", "opus", "haiku"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MAX_PROMPT = 24000
# These are the built-in commands verified with safe-mode, --print and a
# structured user message. Never infer a safe allowlist from CLI init/skills.
NATIVE_SLASH = {
    "context": {"description": "查看当前会话的上下文占用", "hint": "可能向当前供应商请求 token 计数。"},
    "compact": {"description": "压缩当前会话的上下文", "hint": "可选：在命令后写要保留的重点。压缩会调用当前供应商，不删除墨港历史。"},
}
_SLASH_TOKEN = re.compile(r"^/([a-zA-Z0-9_:-]+)(?=$|\s)")


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def jread(path):
    return json.loads(path.read_text("utf-8-sig"))


def official_cli():
    # Never run a .cmd/.ps1 or look up an executable in the working directory.
    folders = [
        Path(x.strip('"'))
        for x in os.get_exec_path()
        if x and Path(x.strip('"')).is_absolute()
    ]
    folders += [Path.home() / ".local" / "bin"]
    if WIN and os.getenv("APPDATA"):
        folders += [Path(os.environ["APPDATA"]) / "npm"]
    for d in folders:
        native = d / ("claude.exe" if WIN else "claude")
        if native.is_file() and os.access(native, os.X_OK):
            return [str(native)]
        if not WIN:
            continue
        pkg = d / "node_modules" / "@anthropic-ai" / "claude-code"
        try:
            meta = jread(pkg / "package.json")
            if meta.get("name") != "@anthropic-ai/claude-code":
                continue
        except (OSError, ValueError):
            continue
        native = pkg / "bin" / "claude.exe"
        if native.is_file():
            return [str(native)]
        entry = meta.get("bin", {})
        entry = entry.get("claude") if isinstance(entry, dict) else entry
        if not isinstance(entry, str):
            continue
        js = (pkg / entry).resolve()
        if (
            js.is_relative_to(pkg.resolve())
            and js.is_file()
            and js.suffix in {".js", ".cjs", ".mjs"}
        ):
            node = next(
                (x / "node.exe" for x in folders if (x / "node.exe").is_file()), None
            )
            if node:
                return [str(node), str(js)]
    return None


def cc_switch_exe():
    if not WIN:
        return None
    roots = [
        (os.getenv("LOCALAPPDATA"), "Programs"),
        (os.getenv("ProgramFiles"), ""),
        (os.getenv("ProgramFiles(x86)"), ""),
    ]
    for base, sub in roots:
        if not base or not Path(base).is_absolute():
            continue
        for name in ("cc-switch.exe", "CC Switch.exe"):
            app = Path(base) / sub / "CC Switch" / name
            if app.is_file():
                return app
    return None


def open_switch():
    app = cc_switch_exe()
    if not app:
        raise Problem("没有找到 CC Switch。请从 Windows 开始菜单打开。", 404)
    # User-initiated convenience only. No deep link, profile arguments, or access to credentials.
    try:
        subprocess.Popen(
            [str(app)],
            cwd=app.parent,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=HIDDEN,
        )
    except OSError:
        raise Problem("Windows 未能启动 CC Switch，请从开始菜单打开。")


def cli_info(workspace, efforts=None, features=None, permissions=None):
    if efforts is not None:
        efforts.clear()
    if features is not None:
        features.clear()
    if permissions is not None:
        permissions.clear()
    cmd = official_cli()
    if not cmd:
        return None, "未找到 Claude Code；请先安装官方 CLI。"
    try:

        def call(flag):
            return subprocess.run(
                [*cmd, flag],
                cwd=workspace,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=HIDDEN,
                timeout=12,
                check=True,
            ).stdout.decode("utf-8", "replace")

        version = re.search(r"\b\d+\.\d+\.\d+\b", call("--version"))
        helptext = call("--help")
        if not version or any(
            f not in helptext
            for f in (
                "--safe-mode",
                "--session-id",
                "--resume",
                "--tools",
                "--include-partial-messages",
                "--setting-sources",
                "--settings",
                "--strict-mcp-config",
                "--disable-slash-commands",
            )
        ):
            return None, "此 Claude Code 版本缺少所需选项，请先更新官方 CLI。"
        if efforts is not None:
            found = re.search(r"--effort\s+<[^>]+>[^\n]*\n?\s*\(([^)]+)\)", helptext)
            if found:
                efforts.extend(
                    x for x in EFFORTS if re.search(r"\b" + x + r"\b", found.group(1))
                )
        # The checkpoint switch is not listed in --help. Gate on the first
        # hermetically tested build as well as the public fork switch.
        if features is not None and tuple(map(int, version.group(0).split("."))) >= (2, 1, 185):
            if "--fork-session" in helptext:
                features.add("fork")
            if all(flag in helptext for flag in ("--input-format", "stream-json", "--no-session-persistence")):
                features.add("slash")
            if all(flag in helptext for flag in ("--input-format", "stream-json", "--settings", "--no-session-persistence")):
                features.add("skills")
        if permissions is not None and all(flag in helptext for flag in ("--permission-prompt-tool", "--input-format", "stream-json")):
            permissions.update(discover_permissions(helptext))
        return cmd, version.group(0)
    except (OSError, subprocess.SubprocessError):
        return None, "Claude Code 没有正常启动，请检查安装后重新检测。"


def user_turn(data):
    text = data.get("text", "")
    files = data.get("files", [])
    model = data.get("model", "default")
    if not isinstance(model, str) or model not in MODELS:
        raise Problem("模型选项无效。")
    if not isinstance(text, str) or len(text) > MAX_PROMPT or "\x00" in text:
        raise Problem("输入须为不超过 24,000 字符的文本。")
    try:
        attachments = decode_attachments(files)
        text.encode("utf-8")
    except AttachmentError as exc:
        raise Problem(str(exc)) from None
    except UnicodeError:
        raise Problem("输入文本编码无效。") from None
    # Reject an empty/whitespace-only turn without changing ordinary text.
    if not text.strip():
        raise Problem("请先输入消息；附件不会单独发送。" if attachments else "请先输入消息。")
    return text, attachments, text, model


def parse_native_slash(text, skill=None):
    """Recognize only supported native commands and explicitly selected Skills."""
    if skill is not None and (not isinstance(skill, str) or not SKILL_NAME.fullmatch(skill) or skill in RESERVED):
        raise Problem("Skill 名称无效。")
    # A plain message retains leading whitespace as the literal escape. An
    # explicit Skill choice may remove indentation *before* the command name;
    # everything after the name goes to Claude as one native argument block.
    line = text.lstrip(" \t\r\n\u00a0\u3000") if skill is not None else text.rstrip()
    if line == "/" or re.match(r"^/\s", line):
        raise Problem("请在斜杠菜单中选择命令。如需发送字面文本，请在 / 前加空格。")
    match = _SLASH_TOKEN.match(line)
    if not match:
        if skill is not None:
            raise Problem("Skill 与本轮输入不匹配。")
        return None
    name = match[1].lower()
    if skill is not None:
        if name != skill:
            raise Problem("Skill 与本轮输入不匹配。")
        return name, "/" + name + line[match.end():]
    if name not in NATIVE_SLASH:
        raise Problem("这不是墨港可提交给 Claude Code 的斜杠命令。发送字面文本时，请在 / 前加空格。")
    if re.search(r"[\r\n\u2028\u2029]", line):
        raise Problem("此命令必须单独写在一行。发送字面文本时，请在 / 前加空格。")
    argument = line[match.end():].strip()
    if argument and name != "compact":
        raise Problem(f"/{name} 不接受参数，请单独发送。")
    return name, "/" + name + (" " + argument if argument else "")


def cli_stdin(prompt, slash=None, blocks=()):
    if slash is None and not blocks:
        return prompt.encode("utf-8")
    # On resume, text input (or a JSON string content field) can be joined to
    # pending local-command output before the CLI looks for the leading slash.
    # A native text block keeps the new command separate even after /compact.
    return (json.dumps({
        "type": "user", "session_id": "", "parent_tool_use_id": None,
        "message": {"role": "user", "content": [{"type": "text", "text": prompt}, *blocks]},
    }, ensure_ascii=False) + "\n").encode("utf-8")


def cli_env(profile=None, *, access="read"):
    env = {**os.environ, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
           "CLAUDE_CODE_MAX_RETRIES": "0", "CLAUDE_CODE_RETRY_WATCHDOG": "0",
           "CLAUDE_CODE_RESUME_INTERRUPTED_TURN": "0"}
    if profile:
        env.update(profile.settings.get("env", {}))
    if access == "read":
        env["ENABLE_TOOL_SEARCH"] = "false"
    return env


def cli_args(cmd, native_id, resumed, model, effort="auto", project=False, fork=None, *, slash=None, access="read", native_access="dontAsk", profile=None, attachments=False, attachment_dir=None):
    if not confirmed_mode(access, native_access) or (slash and (access != "read" or profile or attachments)):
        raise Problem("工具权限选项无效。")
    interactive = access != "read"
    settings = dict(profile.settings) if profile else {}
    if access == "read" and not slash:
        # New Claude Code versions hub deferred tool definitions across resumed
        # turns. With search off the provider sees only this turn's tool list.
        settings["env"] = {**settings.get("env", {}), "ENABLE_TOOL_SEARCH": "false"}
    blocked = EXTRA_PROMPTS if interactive else ()
    if interactive and access not in ("dontAsk", "bypassPermissions"):
        blocked += MANUAL_DETACHED
    if profile:
        # User selected one native slash skill; don't let the model dispatch
        # additional installed skills through a tool in the same turn.
        blocked += ("Skill",)
    if slash is not None and (slash not in NATIVE_SLASH or not resumed or fork):
        raise Problem("原生斜杠命令必须使用已有的 CLI 会话。")
    # CLI --fork-session is paired with a fixed assistant UUID from its own
    # stdout. Never resume a branch from a moving source or fall back to text.
    source, anchor = fork if fork else (native_id, None)
    return (
        [
            *cmd,
            "--print",
            "--verbose",
            "--input-format",
            "stream-json" if slash or interactive or profile or attachments else "text",
            "--output-format",
            "stream-json",
            "--include-partial-messages",
            *([] if profile and profile.local else ["--safe-mode"]),
            "--setting-sources",
            profile.sources if profile else "user",
            "--strict-mcp-config",
            "--mcp-config",
            '{"mcpServers":{}}',
            "--permission-mode",
            native_access,
            "--tools",
            "default" if interactive else "Read,Glob,Grep" if project else "",
            "--resume" if resumed or fork else "--session-id",
            source,
        ]
        + (["--permission-prompt-tool", "stdio"] if interactive else [])
        + (["--add-dir", str(attachment_dir)] if attachment_dir else [])
        + (["--disallowedTools", ",".join(blocked)] if blocked else [])
        + (["--settings", json.dumps(settings, ensure_ascii=False, separators=(",", ":"))] if settings else [])
        + (["--disable-slash-commands"] if slash is None and not profile else
           ["--no-session-persistence"] if slash == "context" else [])
        + (["--fork-session", "--session-id", native_id, "--resume-session-at", anchor] if fork else [])
        + ([] if model == "default" else ["--model", model])
        + ([] if effort == "auto" else ["--effort", effort])
    )


class Transcript:
    def __init__(self, access="read"):
        self.access = access
        self.parts = OrderedDict()
        self.current = "_"
        self.result = None
        self.error = ""
        self.model = ""
        self.sid = None
        self.anchor = None
        self.tools = {}
        self.native_commands = set()
        self.invokable_names = set()
        self.permission_mode = None
        self.manual_compact = False

    def feed(self, item):
        if not isinstance(item, dict):
            return
        typ = item.get("type")
        event = item.get("event") or {}
        msg = item.get("message") or {}
        if typ == "system" and item.get("subtype") == "init":
            self.model = str(item.get("model", ""))[:100]
            self.permission_mode = item.get("permissionMode")
            available = item.get("slash_commands")
            if isinstance(available, list):
                self.native_commands.update(n for n in available if isinstance(n, str) and n in NATIVE_SLASH)
                self.invokable_names.update(n for n in available if isinstance(n, str) and SKILL_NAME.fullmatch(n))
        elif typ == "system" and item.get("subtype") == "compact_boundary":
            meta = item.get("compact_metadata")
            if isinstance(meta, dict) and meta.get("trigger") == "manual":
                self.manual_compact = True
        elif typ == "stream_event":
            e = event.get("type")
            i = event.get("index", 0)
            if e == "message_start":
                self.current = event.get("message", {}).get("id") or "_"
            if (
                e == "content_block_start"
                and event.get("content_block", {}).get("type") == "text"
            ):
                self.parts.setdefault(self.current, {})[i] = event["content_block"].get(
                    "text", ""
                )
            if (
                e == "content_block_delta"
                and event.get("delta", {}).get("type") == "text_delta"
            ):
                b = self.parts.setdefault(self.current, {})
                b[i] = b.get(i, "") + event["delta"].get("text", "")
        elif typ == "assistant":
            if item.get("error"):
                self.error = str(item["error"])
                return
            key = msg.get("id") or self.current
            if item.get("parent_tool_use_id") is None:
                actual_model = msg.get("model")
                if isinstance(actual_model, str) and re.fullmatch(r"[A-Za-z0-9_./:@-]{1,100}", actual_model):
                    self.model = actual_model
                names = [b.get("name") for b in (msg.get("content") or []) if isinstance(b, dict) and b.get("type") == "tool_use"]
                self.tools[key] = [n for n in names if isinstance(n, str) and
                                   (n in ("Read", "Glob", "Grep") or self.access != "read" and TOOL_NAME.fullmatch(n))]
            blocks = {
                i: b["text"]
                for i, b in enumerate(msg.get("content") or [])
                if b.get("type") == "text" and isinstance(b.get("text"), str)
            }
            if blocks:
                self.parts[key] = blocks
                anchor = item.get("uuid")
                if item.get("parent_tool_use_id") is None and isinstance(anchor, str) and re.fullmatch(
                    r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", anchor, re.I
                ):
                    self.anchor = anchor.lower()
        elif typ == "result":
            self.result = item
            self.sid = item.get("session_id")
            if item.get("is_error") or item.get("subtype") != "success":
                self.error = str(
                    item.get("result")
                    or item.get("errors")
                    or item.get("subtype")
                    or "error"
                )[:4000]
            elif not self.text and isinstance(item.get("result"), str):
                self.parts["_"] = {0: item["result"]}

    def skill_succeeded(self, name):
        result = self.result or {}
        if name not in self.invokable_names or not self.text.strip():
            return False
        # Inline/prompt skills send a normal native turn. Forked prompt skills
        # can report zero main-thread turns but non-zero native model usage.
        turns = result.get("num_turns")
        model_usage = result.get("modelUsage")
        return (type(turns) is int and turns > 0 or turns == 0 and isinstance(model_usage, dict) and any(
            isinstance(row, dict) and type(row.get("outputTokens")) is int and row["outputTokens"] > 0
            for row in model_usage.values()))

    @property
    def forked_skill(self):
        return bool(self.result and self.result.get("num_turns") == 0)

    def slash_result(self, name):
        """Interpret only confirmed CLI output, never a regular model reply."""
        result = self.result or {}
        value = result.get("result")
        # A CLI can exit 0 with "Unknown command" or even send a normal prompt
        # when dispatch fails. Never present that as a succeeded command.
        if name not in self.native_commands or result.get("num_turns") != 0:
            return "", "Claude Code 未确认执行此命令。没有自动重试。"
        if name == "context" and isinstance(value, str) and value.startswith("## Context Usage\n"):
            return value.rstrip(), ""
        if name == "compact":
            if self.manual_compact:
                return "Claude Code 已压缩当前会话的上下文。墨港中的历史记录未删除。", ""
            if "not enough messages to compact" in self.text.lower() or "no messages to compact" in self.text.lower():
                return "", "当前上下文太短，Claude Code 没有压缩。继续对话后可再试。"
            return "", "Claude Code 没有确认压缩完成。没有自动重试。"
        return "", "Claude Code 没有返回上下文报告。没有自动重试。"

    @property
    def metadata(self):
        # Only typed, bounded native fields; no raw CLI payloads, hidden thought,
        # environment, tool inputs/results, or model credentials enter the UI.
        result = self.result or {}
        usage = result.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        fields = {label: usage.get(key) for label, key in (
            ("input", "input_tokens"), ("output", "output_tokens"),
            ("cacheRead", "cache_read_input_tokens"), ("cacheWrite", "cache_creation_input_tokens"),
        )}
        fields["durationMs"] = result.get("duration_ms")
        out = {k: v for k, v in fields.items() if type(v) is int and 0 <= v <= 10**9}
        if re.fullmatch(r"[A-Za-z0-9_./:@-]{1,100}", self.model):
            out["model"] = self.model
        tools = [n for names in self.tools.values() for n in names][:120]
        if tools:
            out["tools"] = tools
        return out

    @property
    def text(self):
        return "\n\n".join(
            x for b in self.parts.values() for _, x in sorted(b.items()) if x
        )


def explain_error(s, code=None):
    s = s.lower()
    if ("bypasspermissions" in s or "--dangerously-skip-permissions" in s) and any(
        marker in s for marker in ("cannot", "not allowed", "disabled", "not permitted", "sudo", "root")
    ):
        return "Claude Code 未允许完全访问。请切到「手动审批」重试；工作台不会自动重发。"
    if any(
        x in s
        for x in (
            "401",
            "403",
            "authentication",
            "invalid api key",
            "unauthorized",
            "not logged in",
        )
    ):
        return "认证没有通过。请在 Claude Code 中检查当前账号或供应商配置，再重新发送。"
    if any(
        x in s
        for x in (
            "429",
            "rate_limit",
            "overloaded",
            "quota",
            "credit",
            "balance",
            "insufficient",
            "concurren",
            "402",
        )
    ):
        return "服务商提示限流、并发或额度不足。请查看当前服务商的用量与余额；工作台不会自动重发。"
    if "no conversation found" in s or "session not found" in s:
        return (
            "CLI 找不到原生会话记录（可能已清理）。请新建对话；工作台内的历史仍可导出。"
        )
    if "effort" in s or "adaptive thinking" in s:
        return "模型或服务商未接受所选思考深度。请改为「自动」或更换模型；本轮不会自动降档重试。"
    if "model" in s and (
        "not found" in s or "not support" in s or "unavailable" in s or "404" in s
    ):
        return "当前订阅可能不支持这个模型，请切回「跟随 CLI」重试。"
    if any(x in s for x in ("invalid_request", "bad request", "api error: 400", "status code 400")):
        return "服务商拒绝了本轮请求。请检查当前模型与工具权限是否受供应商支持；工作台不会自动重发。"
    if any(
        x in s
        for x in (
            "connect",
            "timed out",
            "timeout",
            "econn",
            "network",
            "502",
            "503",
            "504",
        )
    ):
        return "CLI 无法连接服务商。请检查网络、本机代理或 CC Switch 后再试。"
    return "Claude Code 没有完成本轮。请重新检测连接；工作台不会自动重发。" + (
        f"（退出码 {code}）" if code not in (0, None) else ""
    )


def kill_owned(p):
    if p is None or p.poll() is not None:
        return
    try:
        if WIN:
            path = (
                Path(os.getenv("SystemRoot", r"C:\Windows"))
                / "System32"
                / "taskkill.exe"
            )
            subprocess.run(
                [str(path), "/PID", str(p.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=HIDDEN,
            )
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    if p.poll() is None:
        try:
            p.kill()
        except OSError:
            pass
