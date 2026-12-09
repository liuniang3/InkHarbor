"""User-owned, in-memory Windows ConPTY. No shell, terminal log, or model API."""

import ctypes
import os
import json
import re
import stat
import subprocess
import threading
import time
from collections import deque
from ctypes import wintypes
from engine import HIDDEN, Problem, cli_env
from native_history import config_home, local_entry
from native_models import is_reader
from store import uid

STATUS = {
    "idle",
    "busy",
    "running",
    "working",
    "waiting",
    "waiting_for_input",
    "needs_attention",
    "starting",
    "blocked",
    "completed",
}


def alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return ctypes.get_last_error() == 5
    try:
        code = wintypes.DWORD()
        return bool(
            k.GetExitCodeProcess(wintypes.HANDLE(h), ctypes.byref(code))
            and code.value == 259
        )
    finally:
        k.CloseHandle(wintypes.HANDLE(h))


def native_status(sid, folder):
    if not sid:
        return None
    d = config_home() / "sessions"
    target = os.path.normcase(os.path.normpath(str(folder)))
    if not local_entry(d, stat.S_ISDIR):
        return None
    for p in d.glob("*.json"):
        if not re.fullmatch(r"[0-9]{1,10}", p.stem) or not local_entry(p, stat.S_ISREG):
            continue
        try:
            if p.stat().st_size > 32000:
                continue
            r = json.loads(p.read_bytes())
            pid = r.get("pid")
            cwd = r.get("cwd")
            if (
                r.get("sessionId") != sid
                or type(pid) != int
                or str(pid) != p.stem
                or not isinstance(cwd, str)
                or os.path.normcase(os.path.normpath(cwd)) != target
                or is_reader(pid)
                or not alive(pid)
            ):
                continue
            return {
                "kind": "background"
                if r.get("kind") in ("bg", "background")
                else "external",
                "status": r.get("status") if r.get("status") in STATUS else "running",
            }
        except (ValueError, OSError, AttributeError, TypeError, RecursionError):
            continue
    return None


def attach_target(cmd, sid, folder):
    # `claude attach` takes the *job* ID, not the native session UUID. Never guess its prefix.
    try:
        result = subprocess.run(
            [*cmd, "agents", "--json", "--cwd", str(folder)],
            cwd=folder,
            env=cli_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=HIDDEN,
            timeout=8,
            check=True,
        )
        if len(result.stdout) > 1_000_000:
            raise ValueError()
        agents = json.loads(result.stdout)
        key = os.path.normcase(os.path.normpath(str(folder)))
        matches = [
            a.get("id")
            for a in agents
            if isinstance(a, dict)
            and a.get("sessionId") == sid
            and a.get("kind") == "background"
            and isinstance(a.get("cwd"), str)
            and os.path.normcase(os.path.normpath(a["cwd"])) == key
        ]
        if (
            len(matches) == 1
            and isinstance(matches[0], str)
            and re.fullmatch(r"[0-9a-f]{8,32}", matches[0])
            and sum(isinstance(a, dict) and a.get("id") == matches[0] for a in agents)
            == 1
        ):
            return matches[0]
    except (ValueError, OSError, TypeError, subprocess.SubprocessError):
        pass
    raise Problem("CLI 未确认此目录和会话的后台任务编号，不会打开另一个终端。", 409)


def dimensions(data):
    w, h = data.get("cols", 80), data.get("rows", 24)
    if type(w) != int or type(h) != int or not 12 <= w <= 420 or not 4 <= h <= 160:
        raise Problem("终端窗口大小无效。")
    return w, h


class Console:
    def __init__(self, chat, route, argv, folder, mode, data):
        try:
            from winpty import PTY, Backend
        except ImportError:
            raise Problem(
                "缺少 Windows 原生终端组件。请安装完整版或按源码说明安装 pywinpty。",
                412,
            ) from None
        self.chat = chat
        self.route = route
        self.id = uid()
        self.mode = mode
        self.lock = threading.RLock()
        self.stop_lock = threading.Lock()
        self.buffer = deque()
        self.rev = self.size = 0
        self.finished = False
        self.released = False
        self.touched = time.monotonic()
        try:
            self.pty = PTY(*dimensions(data), backend=Backend.ConPTY)
            env = {**cli_env(), "TERM": "xterm-256color"}
            self.pty.spawn(
                argv[0],
                cmdline=" " + subprocess.list2cmdline(argv[1:]),
                cwd=str(folder),
                env="\0".join(k + "=" + v for k, v in sorted(env.items())) + "\0",
            )
            self.pid = self.pty.pid
        except (RuntimeError, OSError):
            raise Problem(
                "无法在该目录启动原生终端。请检查 Windows 和 CLI 安装。", 412
            ) from None

    def pump(self, on_end):
        try:
            while True:
                with self.lock:
                    if self.finished:
                        break
                    data = self.pty.read()
                    running = self.pty.isalive()
                    if data:
                        data = data[-131072:]
                        self.rev += 1
                        self.buffer.append((self.rev, data))
                        self.size += len(data)
                        while self.size > 524288:
                            _, old = self.buffer.popleft()
                            self.size -= len(old)
                    stale = time.monotonic() - self.touched > 120
                if not running and not data or stale:
                    break
                time.sleep(0.015 if data else 0.045)
        except (OSError, RuntimeError, EOFError):
            pass
        finally:
            self.stop()
            on_end(self)
            with self.lock:
                self.pty = None

    def stop(self):
        with self.stop_lock:
            with self.lock:
                if self.finished:
                    return
                running = self.pty.isalive()
            if running:
                exe = os.path.join(os.environ["SystemRoot"], "System32", "taskkill.exe")
                # An attached client is a viewer of an *existing* worker. Never terminate that worker.
                subprocess.run(
                    [
                        exe,
                        "/PID",
                        str(self.pid),
                        *(["/T"] if self.mode == "resume" else []),
                        "/F",
                    ],
                    creationflags=HIDDEN,
                    capture_output=True,
                    timeout=8,
                )
            with self.lock:
                deadline = time.monotonic() + 3
                while alive(self.pid) and time.monotonic() < deadline:
                    time.sleep(0.05)
                if alive(self.pid):
                    raise Problem("原生终端尚未退出，已保持写入锁定。", 409)
                self.finished = True

    def poll(self, after):
        with self.lock:
            self.touched = time.monotonic()
            lost = bool(self.buffer and after < self.buffer[0][0] - 1)
            packets = []
            size = 0
            rev = after
            for n, text in self.buffer:
                if n > after:
                    packets.append(text)
                    size += len(text)
                    rev = n
                    if size >= 65536:
                        break
            return {
                "data": "".join(packets),
                "rev": rev,
                "lost": lost,
                "done": self.finished and self.released and rev >= self.rev,
            }

    def input(self, data):
        with self.lock:
            if self.finished:
                raise Problem("终端已退出。", 409)
            self.touched = time.monotonic()
            if (
                set(data) == {"text"}
                and isinstance(data["text"], str)
                and 0 < len(data["text"]) <= 16384
            ):
                self.pty.write(data["text"])
            elif set(data) == {"cols", "rows"}:
                self.pty.set_size(*dimensions(data))
            else:
                raise Problem("终端输入无效。")
