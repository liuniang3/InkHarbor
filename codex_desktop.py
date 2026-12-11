"""Desktop integration via public links or a user-connected tool provider (never another chat's pipe)."""

import json
import os
import struct
import threading
import time
from urllib.parse import urlencode
from uuid import uuid4

from codex_events import ident, tidy
from engine import Problem


def open_desktop(tid=None, *, prompt=None, project=None):
    if tid:
        uri = "codex://threads/" + ident(tid)
    elif prompt or project:
        uri = "codex://new?" + urlencode(
            {k: v for k, v in {"prompt": prompt, "path": project}.items() if v}
        )
    else:
        uri = "codex://threads/new"
    try:
        os.startfile(uri)
    except (AttributeError, OSError):
        raise Problem("请安装或打开 Codex 桌面端。", 409) from None
    return {"opened": True, "draft": not tid}


def desktop_index(home, query=""):
    # This index contains titles, not conversation bodies. Never crawl unrelated transcripts.
    found = {}
    p = home / "session_index.jsonl"
    try:
        with p.open("rb") as f:
            n = max(0, p.stat().st_size - 1024 * 1024)
            f.seek(n)
            if n:
                f.readline()
            for line in f:
                try:
                    row = json.loads(line)
                    tid = ident(row["id"])
                    title = tidy(row.get("thread_name") or row.get("title"), 160)
                    if title and query.casefold() in (title + " " + tid).casefold():
                        found[tid] = {"id": tid, "title": title}
                except (ValueError, KeyError, TypeError, Problem):
                    continue
    except FileNotFoundError:
        pass
    return list(reversed(found.values()))


class PairedTools:
    """Optional third-party tool provider, explicitly paired by its owner. No private Codex identity/endpoint discovery."""

    def __init__(self, path=None, rpc=None):
        self.path = path
        self.rpc = rpc or self._pipe
        self.names = set()
        self.last = 0.0
        self.lock = threading.Lock()

    def _pipe(self, method, params, timeout):
        # Dedicated provider namespace, not the host application's internal pipes.
        if not self.path or not self.path.startswith(
            "\\\\.\\pipe\\ccfrontstage-codex-"
        ):
            raise OSError("No paired provider")
        import ctypes, msvcrt
        from ctypes import wintypes as w

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.WaitNamedPipeW.argtypes = [w.LPCWSTR, w.DWORD]
        if not k.WaitNamedPipeW(self.path, 1500):
            raise OSError("Provider unavailable")
        req = {"jsonrpc": "2.0", "id": uuid4().hex, "method": method, "params": params}
        raw = json.dumps(req, ensure_ascii=False).encode()
        expired = threading.Event()
        with open(self.path, "r+b", buffering=0) as f:
            # CancelIoEx cancels an outstanding read, not just the caller's wait.
            handle = w.HANDLE(msvcrt.get_osfhandle(f.fileno()))
            k.CancelIoEx.argtypes = [w.HANDLE, ctypes.c_void_p]

            def abort():
                expired.set()
                k.CancelIoEx(handle, None)

            timer = threading.Timer(timeout, abort)
            timer.daemon = True
            timer.start()
            try:

                def take(n):
                    out = bytearray()
                    while len(out) < n:
                        if expired.is_set():
                            raise TimeoutError()
                        part = f.read(n - len(out))
                        if not part:
                            raise EOFError()
                        out += part
                    return out

                f.write(struct.pack("<I", len(raw)) + raw)
                size = struct.unpack("<I", take(4))[0]
                if size > 8 * 1024 * 1024:
                    raise OSError("Invalid provider response")
                result = json.loads(take(size))
                if result.get("id") != req["id"] or "error" in result:
                    raise OSError("Provider did not confirm request")
                return result["result"]
            finally:
                timer.cancel()

    def discover(self):
        if not self.path:
            return set()
        with self.lock:
            if time.monotonic() - self.last < 4:
                return self.names.copy()
            try:
                self.names = {
                    x["name"]
                    for x in self.rpc("tools/list", {}, 3).get("tools", [])
                    if isinstance(x, dict) and isinstance(x.get("name"), str)
                }
            except (OSError, EOFError, ValueError, KeyError):
                self.names = set()
            self.last = time.monotonic()
            return self.names.copy()

    def call(self, name, args, timeout=15):
        if name not in self.discover():
            raise OSError("Provider capability unavailable")
        try:
            result = self.rpc("tools/call", {"name": name, "arguments": args}, timeout)
            if result.get("isError"):
                raise OSError("Tool not confirmed")
            if isinstance(result.get("structuredContent"), dict):
                return result["structuredContent"]
            if isinstance(result.get("content"), list):
                return json.loads(result["content"][0]["text"])
            return result
        except (OSError, ValueError, IndexError, KeyError, EOFError):
            with self.lock:
                self.names.clear()
                self.last = 0
            raise OSError("Provider disconnected") from None


def watch_directory(root, stop, changed):
    """OS notifications carry no file contents; the consumer stats only linked transcripts."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes as w

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.FindFirstChangeNotificationW.argtypes = [w.LPCWSTR, w.BOOL, w.DWORD]
    k.FindFirstChangeNotificationW.restype = w.HANDLE
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k.FindNextChangeNotification.argtypes = [w.HANDLE]
    k.FindCloseChangeNotification.argtypes = [w.HANDLE]
    while not stop.is_set():
        handle = k.FindFirstChangeNotificationW(str(root), True, 1 | 8 | 16)
        if handle in (None, ctypes.c_void_p(-1).value):
            stop.wait(3)
            continue
        try:
            while not stop.is_set():
                r = k.WaitForSingleObject(handle, 800)
                if r == 258:
                    continue
                if r != 0 or not k.FindNextChangeNotification(handle):
                    break
                changed.set()
                stop.wait(0.35)
        finally:
            k.FindCloseChangeNotification(handle)


class DesktopPresence:
    """Check only top-level window owners' Windows package names, not command lines."""

    def __init__(self):
        self.at = 0
        self.value = None

    def get(self):
        if os.name != "nt" or time.monotonic() - self.at < 5:
            return self.value
        import ctypes
        from ctypes import wintypes as w

        self.at = time.monotonic()
        found = False
        k = ctypes.WinDLL("kernel32")
        user = ctypes.WinDLL("user32")
        k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k.OpenProcess.restype = w.HANDLE
        k.CloseHandle.argtypes = [w.HANDLE]
        k.GetPackageFamilyName.argtypes = [w.HANDLE, ctypes.POINTER(w.UINT), w.LPWSTR]
        user.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        user.IsWindowVisible.argtypes = [w.HWND]
        fn = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        user.EnumWindows.argtypes = [fn, w.LPARAM]
        inspected = set()

        @fn
        def window(hwnd, _):
            nonlocal found
            if not user.IsWindowVisible(hwnd):
                return True
            pid = w.DWORD()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in inspected:
                return True
            inspected.add(pid.value)
            handle = k.OpenProcess(0x1000, False, pid.value)
            if handle:
                try:
                    buf = ctypes.create_unicode_buffer(256)
                    n = w.UINT(len(buf))
                    found = k.GetPackageFamilyName(
                        handle, ctypes.byref(n), buf
                    ) == 0 and buf.value.lower().startswith("openai.codex_")
                finally:
                    k.CloseHandle(handle)
            return not found

        user.EnumWindows(window, 0)
        self.value = found
        return self.value
