"""Exercise a real Win32 window/WebView2 on an isolated profile, no provider credentials."""

import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError

import pytest
from offline_lab import Lab, ROOT

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows shell integration")


def until(fn, seconds=18):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(0.08)
    raise AssertionError("Timed out waiting for desktop state")


class DesktopLab(Lab):
    launch_flags = ()

    def start(self):
        for folder in ("Desktop", "Documents", "Downloads"):
            (self.home / folder).mkdir(parents=True, exist_ok=True)
        # Let COM resolve its standard shell folders inside the disposable profile.
        appdata = self.home / "AppData" / "Roaming"
        self.env["APPDATA"] = str(appdata)
        self.env["LOCALAPPDATA"] = str(self.home / "AppData" / "Local")
        for sub in (
            "Recent/CustomDestinations",
            "Recent/AutomaticDestinations",
            "Start Menu/Programs",
        ):
            (appdata / "Microsoft" / "Windows" / sub).mkdir(parents=True, exist_ok=True)
        Path(self.env["LOCALAPPDATA"]).mkdir(parents=True, exist_ok=True)
        super().start()

    def second(self, action):
        cmd = (
            [str(self.exe)]
            if self.exe
            else [sys.executable, str(ROOT / "inkharbor.py")]
        )
        return subprocess.run(
            [*cmd, "--data-dir", str(self.data), "--action", action],
            env=self.env,
            cwd=self.root,
            timeout=25,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).returncode

    def window(self):
        import win32gui as g, win32process as proc

        pid = json.loads((self.data / "instance.json").read_text())["pid"]

        def find():
            found = []
            g.EnumWindows(
                lambda w, _: (
                    found.append(w)
                    if g.GetClassName(w) == "InkHarbor.Desktop"
                    and proc.GetWindowThreadProcessId(w)[1] == pid
                    else None
                ),
                None,
            )
            return found[0] if found else None

        return until(find)


@pytest.fixture
def desktop(tmp_path):
    lab = DesktopLab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        yield lab
    finally:
        lab.close()


def control(app, kind, name, seconds=10):
    el = app.child_window(title=name, control_type=kind)
    return el.wait("exists visible", timeout=seconds)


def send_desktop_text(app, text):
    import win32gui
    from pywinauto import Desktop as UI

    # A UIA element can report focus in a WebView whose Win32 window is not
    # in front. Real SendInput goes to the foreground window instead.
    hwnd = app.handle
    UI(backend="win32").window(handle=hwnd).set_focus()
    until(lambda: win32gui.GetForegroundWindow() == hwnd)
    editor = app.child_window(title="消息", control_type="Edit")
    # WebView can swap focus after an asynchronous tray activation. Reacquire
    # the fixture editor before typing; never submit until its text is exact.
    for attempt in range(3):
        box = editor.wait("exists visible enabled", timeout=10)
        box.set_focus()
        until(lambda: win32gui.GetForegroundWindow() == hwnd and box.has_keyboard_focus())
        if box.get_value() != text:
            box.type_keys("^a{BACKSPACE}" + text, with_spaces=True, turn_off_numlock=False,
                          set_foreground=False)
        try:
            until(lambda: editor.get_value() == text, seconds=2)
        except AssertionError:
            if attempt == 2:
                raise
        else:
            break
    app.child_window(title="发送", control_type="Button").wait(
        "exists visible enabled", timeout=10
    ).invoke()


def tray_labels(w):
    import win32gui as g, win32con as c, win32process

    u = ctypes.windll.user32
    # Ask the real window to perform the Explorer context-menu callback; inspect
    # the actual native popup HWND and HMENU, then dismiss only that popup.
    g.PostMessage(w, c.WM_APP + 42, (110 << 16) | 110, c.WM_CONTEXTMENU)
    thread = win32process.GetWindowThreadProcessId(w)[0]

    def popup():
        found = []
        g.EnumThreadWindows(
            thread,
            lambda h, _: found.append(h) if g.GetClassName(h) == "#32768" else None,
            None,
        )
        return found[0] if found else None

    m = until(popup)
    handle = g.SendMessage(m, 0x01E1, 0, 0)  # MN_GETHMENU
    labels = []
    for i in range(g.GetMenuItemCount(handle)):
        text = ctypes.create_unicode_buffer(100)
        u.GetMenuStringW(ctypes.c_void_p(handle), i, text, len(text), c.MF_BYPOSITION)
        if text.value:
            labels.append(text.value)
    g.PostMessage(m, c.WM_KEYDOWN, c.VK_ESCAPE, 0)
    until(lambda: not g.IsWindow(m))
    return labels


def test_desktop_window_shell_and_real_session(desktop, tmp_path):
    import win32gui as g, win32con as c, win32process
    from win32com.shell import shell
    from win32com.propsys import propsys, pscon
    import pythoncom, psutil
    from pywinauto import Desktop as UI

    lab = desktop
    w = lab.window()
    app = UI(backend="uia").window(handle=w)
    prefs = lambda: lab.api("desktop/preferences")
    state = until(lambda: (s if (s := prefs())["ready"] else None))
    assert all(state[k] for k in ("closeToTray", "tray", "shortcut", "tasks"))
    assert (
        g.IsWindowVisible(w) and g.GetWindowLong(w, c.GWL_EXSTYLE) & c.WS_EX_APPWINDOW
    )
    window_pid = win32process.GetWindowThreadProcessId(w)[1]
    link = pythoncom.CoCreateInstance(
        shell.CLSID_ShellLink,
        None,
        pythoncom.CLSCTX_INPROC_SERVER,
        shell.IID_IShellLink,
    )
    link.QueryInterface(pythoncom.IID_IPersistFile).Load(
        str(lab.data / "墨港 InkHarbor.lnk")
    )
    assert Path(link.GetPath(0)[0]).name.lower() == (
        "inkharbor.exe" if lab.exe else "pythonw.exe"
    )
    assert str(lab.data) in link.GetArguments() and "#key=" not in link.GetArguments()
    aid = (
        link.QueryInterface(propsys.IID_IPropertyStore)
        .GetValue(pscon.PKEY_AppUserModel_ID)
        .GetValue()
    )
    assert aid.startswith("InkHarbor.Desktop.")
    assert (
        propsys.SHGetPropertyStoreForWindow(w, propsys.IID_IPropertyStore)
        .GetValue(pscon.PKEY_AppUserModel_ID)
        .GetValue()
        == aid
    )
    indirect = (
        propsys.SHGetPropertyStoreForWindow(w, propsys.IID_IPropertyStore)
        .GetValue(pscon.PKEY_AppUserModel_RelaunchDisplayNameResource)
        .GetValue()
    )
    pretty = ctypes.create_unicode_buffer(256)
    assert (
        ctypes.windll.shlwapi.SHLoadIndirectString(indirect, pretty, 256, None) == 0
        and pretty.value == "墨港 InkHarbor"
    )
    taskfiles = list(
        (lab.home / "AppData/Roaming/Microsoft/Windows/Recent/CustomDestinations").glob(
            "*.customDestinations-ms"
        )
    )
    tasks = b"".join(f.read_bytes() for f in taskfiles)
    for cmd in ("new", "project", "search", "settings", "updates"):
        assert ("--action " + cmd).encode("utf-16le") in tasks
    assert lab.key.encode("utf-16le") not in tasks
    processes = [
        psutil.Process(window_pid),
        *psutil.Process(window_pid).children(recursive=True),
    ]
    assert any(p.name().lower() == "msedgewebview2.exe" for p in processes)
    assert all(
        lab.key not in " ".join(p.cmdline()) for p in processes if p.is_running()
    )
    assert tray_labels(w) == [
        "打开墨港",
        "新建对话",
        "添加项目文件夹…",
        "搜索会话",
        "连接与设置",
        "软件更新",
        "退出墨港…",
    ]
    box = control(app, "Edit", "消息")
    box.set_edit_text("未发送的桌面草稿")
    g.PostMessage(w, c.WM_CLOSE, 0, 0)
    until(lambda: not g.IsWindowVisible(w))
    assert lab.api("health")["desktop"] and lab.second("open") == 0
    until(lambda: g.IsWindowVisible(w))
    assert lab.window() == w
    assert control(app, "Edit", "消息").get_value() == "未发送的桌面草稿"
    g.ShowWindow(w, c.SW_MINIMIZE)
    until(lambda: g.IsIconic(w))
    assert g.IsWindowVisible(w)
    g.PostMessage(w, c.WM_APP + 42, 0, 0x400)  # NIN_SELECT
    until(lambda: g.IsWindowVisible(w) and not g.IsIconic(w))
    assert lab.second("updates") == 0
    check = control(app, "Button", "检查更新")
    until(check.has_keyboard_focus)
    control(app, "CheckBox", "关闭窗口时驻留通知区").toggle()
    until(lambda: not prefs()["closeToTray"])
    control(app, "Button", "关闭弹窗").invoke()
    g.PostMessage(w, c.WM_CLOSE, 0, 0)
    control(app, "Button", "取消").invoke()
    assert lab.second("search") == 0
    search = control(app, "Edit", "搜索对话")
    until(search.has_keyboard_focus)
    assert lab.second("project") == 0
    control(app, "Button", "关闭弹窗").invoke()
    assert lab.second("new") == 0
    send_desktop_text(app, "PINE-27")
    control(app, "Text", "收到。这里是本机验收回复，不消耗线上额度。", 30)
    cid = lab.api("chats")["chats"][0]["id"]
    assert lab.api(f"chats/{cid}")["messages"][0]["text"] == "PINE-27"
    until(lambda: not lab.api("health")["busy"])
    app.child_window(title="停止", control_type="Button").wait_not(
        "visible", timeout=10
    )
    send_desktop_text(app, "RECALL_MARKER")
    control(app, "Text", "记得：PINE-27。", 30)
    assert lab.mock.calls[-1]["prior_marker"]
    with pytest.raises(HTTPError) as err:
        lab.api("desktop/activate", "POST", {"action": "not-a-command"})
    assert err.value.code == 400
    with pytest.raises(HTTPError) as err:
        lab.api("desktop/preferences", "PATCH", {"closeToTray": "true"})
    assert err.value.code == 400
    g.PostMessage(w, c.WM_CLOSE, 0, 0)
    control(app, "Button", "确认退出").invoke()
    assert lab.proc.wait(timeout=20) == 0 and not (lab.data / "instance.json").exists()
    lab.start()
    until(lambda: prefs()["ready"])
    assert prefs()["closeToTray"] is False and len(lab.api("chats")["chats"]) == 1


def file_dialog(lab, title=None):
    import win32gui as g, win32process
    import psutil
    from pywinauto import Desktop as UI

    def find():
        p = psutil.Process(lab.proc.pid)
        pids = {p.pid, *(q.pid for q in p.children(recursive=True))}
        found = []
        g.EnumWindows(
            lambda w, _: (
                found.append(w)
                if g.IsWindowVisible(w)
                and g.GetClassName(w) == "#32770"
                and win32process.GetWindowThreadProcessId(w)[1] in pids
                and (not title or g.GetWindowText(w) == title)
                else None
            ),
            None,
        )
        if found:
            return UI(backend="win32").window(handle=found[0])

    return until(find)


def complete_file_dialog(dialog, path):
    import win32gui
    from pywinauto import Desktop as UI

    # Wait for the real filename editor and its committed value. Posting a
    # bare WM_COMMAND/IDOK as the shell initializes can accept an empty name.
    hwnd = dialog.handle
    root = UI(backend="uia").window(handle=hwnd)
    if win32gui.GetWindowText(hwnd) == "导出会话为 Markdown":
        edit = root.child_window(auto_id="FileNameControlHost", control_type="ComboBox").child_window(control_type="Edit")
    else:
        edit = root.child_window(auto_id="1148", control_type="Edit")
    edit.wait("visible enabled ready", timeout=10)
    edit.set_edit_text(str(path))
    until(lambda: edit.get_value() == str(path))
    accept = root.child_window(auto_id="1", control_type="Button")
    accept.wait("visible enabled ready", timeout=10).invoke()
    until(lambda: not win32gui.IsWindowVisible(hwnd))


def test_desktop_export_attachment_and_resident_generation(desktop, tmp_path):
    import threading
    import win32gui as g, win32con as c
    from pywinauto import Desktop as UI
    from concurrent.futures import ThreadPoolExecutor

    lab = desktop
    w = lab.window()
    app = UI(backend="uia").window(handle=w)
    until(lambda: lab.api("desktop/preferences")["ready"])
    sample = tmp_path / "桌面附件.txt"
    sample.write_text("南山样本", "utf8")
    with ThreadPoolExecutor(1) as workers:
        invoke = workers.submit(control(app, "Button", "添加材料").invoke)
        complete_file_dialog(file_dialog(lab), sample)
        invoke.result(timeout=8)
        control(app, "Button", "移除 桌面附件.txt")
        send_desktop_text(app, "FILE_MARKER")
        control(app, "Text", "材料摘要：南山样本。", 30)
        until(lambda: not lab.api("health")["busy"])
        # The WebView menu exposes keyboard activation (not always InvokePattern).
        control(app, "Button", "对话选项").type_keys("{ENTER}")
        export = control(app, "MenuItem", "导出 Markdown")
        invoke = workers.submit(export.type_keys, "{ENTER}")
        out = tmp_path / "导出 样本.md"
        complete_file_dialog(file_dialog(lab, "导出会话为 Markdown"), out)
        invoke.result(timeout=8)
        until(
            lambda: out.is_file()
            and "材料摘要：南山样本。" in out.read_text("utf-8-sig")
        )
    gate = lab.mock.markdown_continue = threading.Event()
    try:
        send_desktop_text(app, "MARKDOWN_STREAM_QA")
        until(lambda: lab.api("health")["busy"])
        g.PostMessage(w, c.WM_CLOSE, 0, 0)
        until(lambda: not g.IsWindowVisible(w))
        with pytest.raises(HTTPError) as blocked:
            lab.api("quit", "POST", {})
        assert blocked.value.code == 409 and lab.api("health")["busy"]
        gate.set()
        until(lambda: not lab.api("health")["busy"], 30)
        assert not g.IsWindowVisible(w) and lab.second("open") == 0
        control(app, "Text", "排版完成。", 20)
    finally:
        gate.set()


def test_tray_exit_confirms_and_stops_all_live_sessions(desktop):
    import threading
    import win32gui as g, win32con as c
    from pywinauto import Desktop as UI

    lab = desktop
    w = lab.window()
    app = UI(backend="uia").window(handle=w)
    until(lambda: lab.api("desktop/preferences")["ready"])
    gate = lab.mock.markdown_continue = threading.Event()
    ids = [lab.api("chats", "POST", {})["id"] for _ in range(2)]
    runs = [lab.turn(cid, "MARKDOWN_STREAM_QA") for cid in ids]
    try:
        for rid in runs:
            until(lambda: lab.api(f"runs/{rid}")["text"])
        g.PostMessage(w, c.WM_CLOSE, 0, 0)
        until(lambda: not g.IsWindowVisible(w))
        # Same native dispatcher as the tray's Quit command (desktop/shell.h).
        g.PostMessage(w, c.WM_APP + 41, 7, 0)
        control(app, "Button", "停止任务并退出").invoke()
        assert lab.proc.wait(timeout=25) == 0
        gate.set()
        lab.start()
        assert lab.api("runs")["runs"] == []
        for cid in ids:
            saved = lab.api(f"chats/{cid}")["messages"][-1]
            assert saved["state"] == "stopped" and "流式预览" in saved["text"]
    finally:
        gate.set()


def test_webview_zoom_shortcuts_resize_native_controls(desktop):
    import win32gui as g, win32con as c
    from pywinauto import Desktop as UI, keyboard

    w = desktop.window()
    app = UI(backend="uia").window(handle=w)
    until(lambda: desktop.api("desktop/preferences")["ready"])
    g.SetWindowPos(w, None, 0, 0, 930, 615, c.SWP_NOZORDER | c.SWP_NOMOVE)
    UI(backend="win32").window(handle=w).set_focus()
    control(app, "Edit", "消息").set_focus()
    target = control(app, "Button", "添加材料")
    original = target.rectangle().height()

    def send(keys):
        assert g.GetForegroundWindow() == w
        keyboard.send_keys(keys, vk_packet=False, turn_off_numlock=False)

    def height():
        return target.rectangle().height()

    send("^{VK_ADD}"); until(lambda: height() > original + 1)
    first_step = height()
    send("^{VK_ADD}"); until(lambda: height() > first_step + 1)
    send("^{VK_SUBTRACT}"); until(lambda: abs(height() - first_step) <= 1)
    send("^0"); until(lambda: abs(height() - original) <= 1)
    send("^{VK_SUBTRACT}"); until(lambda: height() < original - 1)
    send("^0"); until(lambda: abs(height() - original) <= 1)
    assert not desktop.mock.calls
