"""Native picker integration. Address only the dialog in our isolated test process tree."""

import os, time
from concurrent.futures import ThreadPoolExecutor
import pytest
from offline_lab import Lab


@pytest.mark.skipif(os.name != "nt", reason="Native Windows dialog")
def test_packaged_folder_dialog_select_and_cancel(tmp_path):
    import ctypes as c, ctypes.wintypes as w
    import psutil

    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    pool = ThreadPoolExecutor(max_workers=1)
    u = c.windll.user32
    u.GetWindow.argtypes = [w.HWND, w.UINT]
    u.GetWindow.restype = w.HWND
    u.GetWindowLongPtrW.argtypes = [w.HWND, c.c_int]
    u.GetWindowLongPtrW.restype = c.c_ssize_t
    u.IsWindowVisible.argtypes = [w.HWND]
    u.IsWindowVisible.restype = w.BOOL
    u.IsWindow.argtypes = [w.HWND]
    u.IsWindow.restype = w.BOOL
    try:
        folder = tmp_path / "已选 项目"
        folder.mkdir()
        first = lab.api("projects", "POST", {"path": str(folder)})["project"]
        for cmd in (1, 2):
            req = pool.submit(
                lab.api, "projects/pick", "POST", {"project": first["id"]}
            )
            until = time.monotonic() + 8
            to = []
            while not to and not req.done() and time.monotonic() < until:
                procs = {
                    lab.proc.pid,
                    *(
                        p.pid
                        for p in psutil.Process(lab.proc.pid).children(recursive=True)
                    ),
                }

                @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
                def each(hwnd, _):
                    pid = w.DWORD()
                    u.GetWindowThreadProcessId(hwnd, c.byref(pid))
                    if pid.value in procs:
                        t = c.create_unicode_buffer(200)
                        u.GetWindowTextW(hwnd, t, 200)
                        if (
                            t.value == "选择 Claude Code 的项目文件夹"
                            and u.IsWindowVisible(hwnd)
                        ):
                            to.append(hwnd)
                    return True

                u.EnumWindows(each, 0)
                time.sleep(0.07)
            assert to, (
                req.result()
                if req.done()
                else "No native picker in our isolated process"
            )
            dialog = to[0]
            assert u.GetWindowLongPtrW(dialog, -20) & 0x00000008, "picker is not topmost"
            owner = u.GetWindow(dialog, 4)  # GW_OWNER
            pid = w.DWORD()
            assert owner and u.GetWindowThreadProcessId(w.HWND(owner), c.byref(pid))
            assert pid.value in procs and not u.IsWindowVisible(owner)
            time.sleep(0.3)
            u.PostMessageW(w.HWND(dialog), 0x111, cmd, 0)
            result = req.result(timeout=8)["project"]
            assert result["id"] == first["id"] if cmd == 1 else result is None
            assert not u.IsWindow(dialog) and not u.IsWindow(owner)
        assert lab.api("projects")["projects"] == [first]
    finally:
        lab.close()
        pool.shutdown(wait=False, cancel_futures=True)
