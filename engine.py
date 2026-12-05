"""Local CLI adapter. No model HTTP client, credentials store, or shell execution."""

import json, os, re, shutil, signal, sqlite3, subprocess, sys, threading, uuid
from collections import OrderedDict
from pathlib import Path
from routes import RouteGuard, route_status

WIN = os.name == "nt"
HIDDEN = subprocess.CREATE_NO_WINDOW if WIN else 0
MODELS = {"default", "sonnet", "opus", "haiku"}
EFFORTS = ("low", "medium", "high", "xhigh", "max")
EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".log"}
MAX_FILES, MAX_FILE_BYTES, MAX_PROMPT = 4, 96 * 1024, 24000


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


def cli_info(workspace, efforts=None, features=None):
    if efforts is not None:
        efforts.clear()
    if features is not None:
        features.clear()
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
                "--strict-mcp-config",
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
        if features is not None and "--fork-session" in helptext and tuple(map(int, version.group(0).split("."))) >= (2, 1, 185):
            features.add("fork")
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
    if not isinstance(files, list) or len(files) > MAX_FILES:
        raise Problem("一次最多添加 4 份文本材料。")
    total = 0
    names = []
    parts = []
    for f in files:
        if not isinstance(f, dict):
            raise Problem("材料格式无效。")
        name = f.get("name")
        body = f.get("text")
        if (
            not isinstance(name, str)
            or not 1 <= len(name) <= 180
            or re.search(r"[\\/:\x00-\x1f]", name)
            or Path(name).suffix.lower() not in EXT
        ):
            raise Problem("仅接受 TXT、MD、CSV、TSV、JSON 或 LOG 文本。")
        if not isinstance(body, str) or "\x00" in body:
            raise Problem("文件不是可读文本。")
        total += len(body.encode("utf-8"))
        names.append(name)
        parts.append(f"\n\n--- 材料 {len(names)}：{name} ---\n{body}\n--- 材料结束 ---")
    if total > MAX_FILE_BYTES:
        raise Problem("所有材料合计不能超过 96 KiB。")
    text = text.strip()
    if not text:
        raise Problem("请先输入消息；附件不会单独发送。" if files else "请先输入消息。")
    return text, names, text + "".join(parts), model


def cli_args(cmd, native_id, resumed, model, effort="auto", project=False, fork=None):
    # CLI --fork-session is paired with a fixed assistant UUID from its own
    # stdout. Never resume a branch from a moving source or fall back to text.
    source, anchor = fork if fork else (native_id, None)
    return (
        [
            *cmd,
            "--print",
            "--verbose",
            "--input-format",
            "text",
            "--output-format",
            "stream-json",
            "--include-partial-messages",
            "--safe-mode",
            "--setting-sources",
            "user",
            "--strict-mcp-config",
            "--mcp-config",
            '{"mcpServers":{}}',
            "--disable-slash-commands",
            "--permission-mode",
            "dontAsk",
            "--tools",
            "Read,Glob,Grep" if project else "",
            "--resume" if resumed or fork else "--session-id",
            source,
        ]
        + (["--fork-session", "--session-id", native_id, "--resume-session-at", anchor] if fork else [])
        + ([] if model == "default" else ["--model", model])
        + ([] if effort == "auto" else ["--effort", effort])
    )


class Transcript:
    def __init__(self):
        self.parts = OrderedDict()
        self.current = "_"
        self.result = None
        self.error = ""
        self.model = ""
        self.sid = None
        self.anchor = None
        self.tools = {}

    def feed(self, item):
        if not isinstance(item, dict):
            return
        typ = item.get("type")
        event = item.get("event") or {}
        msg = item.get("message") or {}
        if typ == "system" and item.get("subtype") == "init":
            self.model = str(item.get("model", ""))[:100]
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
                self.tools[key] = [n for n in names if isinstance(n, str) and n in ("Read", "Glob", "Grep")]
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
