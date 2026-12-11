"""In-process Windows shell. Only fixed UI actions cross the single-instance boundary."""

import ctypes
import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from tempfile import NamedTemporaryFile

from engine import Problem
from app_version import LEGACY_EXE

ACTIONS = {"open": 1, "new": 2, "project": 3, "search": 4, "settings": 5, "updates": 6}


def shell_icon(source, folders):
    """Explorer caches icons by path. Publish complete, content-addressed bytes once."""
    data = source.read_bytes()
    name = "ccfrontstage-" + hashlib.sha256(data).hexdigest()[:16] + ".ico"
    for folder in folders:
        target = folder / name
        temp = None
        try:
            if target.is_file() and target.read_bytes() == data:
                return target, False
            folder.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=folder, prefix=".ccfrontstage-icon-", delete=False) as f:
                temp = Path(f.name)
                f.write(data)
            temp.replace(target)
            return target, True
        except OSError:
            continue  # A read-only portable directory can use its writable profile.
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
    return None, False


def launch_spec(root, default, *, frozen=None, executable=None):
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    exe = Path(executable or sys.executable).resolve()
    isolated = root != default
    # Keep the frozen AUMID stable for taskbar pins and Jump Lists through renaming.
    app_id = "InkHarbor.Desktop" if frozen and not isolated else "CCFrontstage.Desktop" + ("" if frozen else ".Source")
    args = []
    if not frozen:
        pythonw = exe.with_name("pythonw.exe")
        exe = pythonw if pythonw.is_file() else exe
        args.append(str(Path(__file__).with_name("inkharbor.py").resolve()))
    if isolated:
        app_id += (
            "." + hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()[:16]
        )
        args.extend(["--data-dir", str(root)])
    bundle = Path(__file__).resolve().parent
    source = bundle / "packaging" / "ccfrontstage.ico"
    folders = ([exe.parent] if frozen else []) + [root / "shell-icons"]
    icon, changed = shell_icon(source, folders)
    shortcut = str(root / "CC Frontstage.lnk") if isolated or not frozen else ""
    # Unlike the one-file unpack directory, the display-name resource must survive exit.
    display = exe if frozen else bundle / ".native" / "CCFrontstageNative.dll"
    return str(exe), subprocess.list2cmdline(args), str(icon or (exe if frozen else source)), app_id, shortcut, str(display), changed


def refresh_legacy_install():
    """Refresh visible shell entries for a legacy install updated in place."""
    if not getattr(sys, "frozen", False) or Path(sys.executable).name != LEGACY_EXE:
        return
    import winreg

    exe = Path(sys.executable).resolve()
    entry = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\InkHarbor"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, entry, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            path = Path(winreg.QueryValueEx(key, "InstallLocation")[0]).resolve()
            if path != exe.parent:
                return  # Never register an arbitrary portable or test copy.
        helper = Path(sys._MEIPASS) / "LegacyShell.exe"
        # Run before the one-file bundle can close; silent and current-user only.
        subprocess.run(f'"{helper}" /S /D={exe.parent}', cwd=exe.parent,
                       timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass  # The old launcher still works if Windows refuses to rewrite a shortcut.


def activate_existing(info, command):
    # Never follow a redirect, proxy setting or URL from the instance marker.
    if info.get("desktop") is not True or command not in ACTIONS:
        return False
    pid = info.get("pid")
    if type(pid) is int and 0 < pid < 2**32:
        ctypes.windll.user32.AllowSetForegroundWindow(ctypes.c_ulong(pid))
    port = int(info["port"])
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request(
            "POST",
            "/api/desktop/activate",
            json.dumps({"action": command}),
            {
                "Authorization": "Bearer " + info["key"],
                "Origin": f"http://127.0.0.1:{port}",
                "Content-Type": "application/json",
            },
        )
        return conn.getresponse().status == 202
    except OSError:
        return False
    finally:
        conn.close()


class Desktop:
    def __init__(self, desk, default_root, initial):
        self.desk = desk
        bundle = Path(
            getattr(sys, "_MEIPASS", Path(__file__).resolve().parent / ".native")
        )
        self.lib = ctypes.WinDLL(str(bundle / "CCFrontstageNative.dll"))
        self.notify_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_int)
        self.lib.InkRun.argtypes = [ctypes.c_wchar_p] * 9 + [ctypes.c_int,
            ctypes.c_int,
            self.notify_type,
        ]
        self.lib.InkRun.restype = ctypes.c_int
        self.lib.InkStatus.argtypes = []
        self.lib.InkStatus.restype = ctypes.c_uint
        self.lib.InkAction.argtypes = [ctypes.c_int]
        self.lib.InkAction.restype = ctypes.c_int
        self.spec = launch_spec(desk.root, default_root)
        self.lock = threading.Lock()
        self.pending = [] if initial == "open" else [ACTIONS[initial]]
        self.window = False

    def post(self, code):
        with self.lock:
            if self.window:
                return bool(self.lib.InkAction(code))
            if code == 8:  # Shutdown wins even if an activation burst filled the queue.
                self.pending = [8]
            elif len(self.pending) < 32:
                self.pending.append(code)
            else:
                return False
            return True

    def activate(self, body):
        if (
            set(body) != {"action"}
            or type(body["action"]) is not str
            or body["action"] not in ACTIONS
        ):
            raise Problem("无效的桌面菜单操作。")
        if not self.post(ACTIONS[body["action"]]):
            raise Problem("桌面窗口暂时不可用。", 409)

    def settings(self, body=None):
        with self.desk.store.lock, self.desk.store.db as db:
            if body is not None:
                if (
                    set(body) != {"closeToTray"}
                    or type(body["closeToTray"]) is not bool
                ):
                    raise Problem("无效的关窗偏好。")
                to_tray = body["closeToTray"]
                db.execute(
                    "insert or replace into prefs(key,val) values('desktop.closeToTray',?)",
                    (str(int(to_tray)),),
                )
                self.post(9 if to_tray else 10)
            else:
                row = db.execute(
                    "select val from prefs where key='desktop.closeToTray'"
                ).fetchone()
                to_tray = not row or row[0] != "0"
        flags = self.lib.InkStatus()
        return {
            "closeToTray": to_tray,
            "tray": bool(flags & 1),
            "shortcut": bool(flags & 2),
            "tasks": bool(flags & 4),
            "ready": bool(flags & 8),
        }

    def run(self, server, on_ready):
        @self.notify_type
        def event(code):
            if code == 1:
                with self.lock:
                    self.window = True
                    for cmd in self.pending:
                        self.lib.InkAction(cmd)
                    self.pending.clear()
            elif code == 2:
                on_ready()
            elif code == 3:
                with self.desk.lock:
                    if self.desk.has_activity():
                        return 0
                    self.desk.closing = True
                threading.Thread(target=server.shutdown, daemon=True).start()
            return 1

        return self.lib.InkRun(
            f"http://127.0.0.1:{server.server_port}",
            server.token,
            str(self.desk.root / "WebView2"),
            *self.spec,
            self.settings()["closeToTray"],
            event,
        )
