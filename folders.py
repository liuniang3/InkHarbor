"""Explicit user project selection. Picking a directory never uploads its files."""

import os
from pathlib import Path
from engine import Problem


def local_folder(value, *, bound=False):
    if (
        not isinstance(value, str)
        or not (0 < len(value.strip()) <= 4096)
        or any(ord(c) < 32 for c in value)
    ):
        raise Problem("请填写项目文件夹的本机绝对路径。")
    raw = value.strip().strip('"')
    p = Path(raw)
    if not p.is_absolute() or raw.startswith(("\\\\", "//")):
        raise Problem("请选择本机的绝对路径，不支持网络共享或设备路径。")
    try:
        path = p.resolve(strict=True)
        if not path.is_dir():
            raise OSError("not a directory")
        if str(path).startswith(("\\\\", "//")) or path == Path(path.anchor):
            raise Problem("请选择具体的本机项目文件夹，而不是整个磁盘或网络路径。")
        if bound and os.path.normcase(str(p)) != os.path.normcase(str(path)):
            raise Problem("项目路径已重定向，请重新选择目录并新建对话。", 409)
        return path
    except (OSError, RuntimeError, ValueError) as exc:
        raise Problem(
            "项目文件夹不存在或无法访问；不会切换到其他目录。请恢复原目录或另选项目。",
            409,
        ) from exc



def _picker_owner(user, kernel):
    """Hidden, short-lived owner: only its own native picker can be topmost."""
    import ctypes as c
    from ctypes import wintypes as wt

    create = user.CreateWindowExW
    create.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                       c.c_int, c.c_int, c.c_int, c.c_int, wt.HWND, wt.HMENU,
                       wt.HINSTANCE, c.c_void_p]
    create.restype = wt.HWND
    module = kernel.GetModuleHandleW
    module.argtypes = [wt.LPCWSTR]
    module.restype = wt.HMODULE
    user.DestroyWindow.argtypes = [wt.HWND]
    user.DestroyWindow.restype = wt.BOOL
    # WS_EX_TOPMOST | WS_EX_TOOLWINDOW; WS_POPUP with no WS_VISIBLE or taskbar entry.
    return create(0x00000008 | 0x00000080, "STATIC", "", 0x80000000,
                  0, 0, 0, 0, None, None, module(None), None)

def choose_folder(initial=None):
    if os.name != "nt":
        raise Problem("请粘贴项目文件夹的完整路径。", 503)
    # Common Item Dialog, one STA per HTTP handler. No shell, subprocess or GUI toolkit.
    import ctypes as c
    import uuid

    P = c.c_void_p
    U = c.c_uint32
    H = c.c_int32
    W = c.c_wchar_p
    ref = c.byref
    ole = c.WinDLL("ole32")
    shell = c.WinDLL("shell32")
    user = c.WinDLL("user32")
    kernel = c.WinDLL("kernel32")
    ptr = c.POINTER

    def guid(s):
        return (c.c_ubyte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)

    cls = guid("dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7")
    iface = guid("d57c7288-d4ad-4768-be02-9d969532d960")
    itemif = guid("43826d1e-e718-42ee-bc55-a1e261c37bfe")

    def method(obj, slot, ret, *kinds):
        vt = c.cast(obj, ptr(ptr(P))).contents
        return c.WINFUNCTYPE(ret, P, *kinds)(vt[slot])

    def check(hr):
        if hr < 0:
            raise OSError(f"Folder dialog HRESULT 0x{hr & 0xffffffff:08x}")

    ole.CoInitializeEx.argtypes = [P, U]
    ole.CoInitializeEx.restype = H
    ole.CoCreateInstance.argtypes = [P, P, U, P, ptr(P)]
    ole.CoCreateInstance.restype = H
    ole.CoTaskMemFree.argtypes = [P]
    ole.CoTaskMemFree.restype = None
    shell.SHCreateItemFromParsingName.argtypes = [W, P, P, ptr(P)]
    shell.SHCreateItemFromParsingName.restype = H
    dialog = P()
    res = P()
    initial_item = P()
    string = P()
    init = False
    owner = None
    try:
        check(ole.CoInitializeEx(None, 2))
        init = True
        check(ole.CoCreateInstance(ref(cls), None, 1, ref(iface), ref(dialog)))
        flags = U()
        check(
            method(dialog, 10, H, ptr(U))(dialog, ref(flags))
        )  # IFileDialog::GetOptions/SetOptions
        check(
            method(dialog, 9, H, U)(
                dialog, flags.value | 0x20 | 0x40 | 0x800 | 0x8 | 0x02000000
            )
        )
        check(method(dialog, 17, H, W)(dialog, "选择 Claude Code 的项目文件夹"))
        if (
            initial
            and Path(initial).is_dir()
            and shell.SHCreateItemFromParsingName(
                str(initial), None, ref(itemif), ref(initial_item)
            )
            >= 0
        ):
            check(
                method(dialog, 12, H, P)(dialog, initial_item)
            )  # SetFolder only when an existing project is selected.
        owner = _picker_owner(user, kernel)
        if not owner:
            raise OSError("cannot create folder picker owner")
        # IModalWindow::Show. The browser is deliberately not disabled, reparented,
        # or made topmost. The owned dialog stays above ordinary windows until it closes.
        hr = method(dialog, 3, H, P)(dialog, owner)
        if hr & 0xFFFFFFFF == 0x800704C7:
            return None
        check(hr)
        check(method(dialog, 20, H, ptr(P))(dialog, ref(res)))
        check(
            method(res, 5, H, U, ptr(P))(res, 0x80058000, ref(string))
        )  # SIGDN_FILESYSPATH
        return c.wstring_at(string)
    except OSError as exc:
        raise Problem(
            "系统文件夹选择器不可用，请粘贴项目文件夹的完整路径。", 503
        ) from exc
    finally:
        if string:
            ole.CoTaskMemFree(string)
        for obj in (res, initial_item, dialog):
            if obj:
                method(obj, 2, U)(obj)
        if owner:
            user.DestroyWindow(owner)
        if init:
            ole.CoUninitialize()
