"""Optional PingCodes account quota. No model traffic, CLI credentials, callbacks or browser storage access."""

import ctypes
import json
import math
import os
import re
import tempfile
import threading
import time
from ctypes import wintypes
from datetime import datetime
from urllib import request, error
from engine import Problem

ORIGIN = "https://api.pingcodes.cc"
PORTAL = ORIGIN + "/subscriptions"
SUBS = "/api/v1/subscriptions"
RENEW = "/api/v1/auth/refresh"


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def dpapi(data, protect):
    if os.name != "nt":
        raise Problem("保存额度凭证需要 Windows 当前用户加密。", 412)
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32")
    buf = ctypes.create_string_buffer(data)
    src = Blob(len(data), ctypes.addressof(buf))
    out = Blob()
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes = [
        ctypes.POINTER(Blob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(Blob),
    ]
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):
        raise Problem("当前 Windows 用户无法读写额度凭证，请重新绑定。", 409)
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree.restype = ctypes.c_void_p
        kernel.LocalFree(out.data)


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(path, token):
    if path not in (SUBS, RENEW):
        raise ValueError("Unknown account operation")
    renew = path == RENEW
    req = request.Request(
        ORIGIN + path,
        method="POST" if renew else "GET",
        headers={
            "Accept": "application/json",
            "User-Agent": "CC Frontstage quota monitor",
            **(
                {"Content-Type": "application/json"}
                if renew
                else {"Authorization": "Bearer " + token}
            ),
        },
        data=json.dumps({"refresh_token": token}).encode() if renew else None,
    )
    try:
        with request.build_opener(NoRedirect()).open(req, timeout=9) as r:
            raw = r.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError()
        obj = json.loads(raw)
        if (
            not isinstance(obj, dict)
            or type(obj.get("code")) != int
            or obj["code"] != 0
            or "data" not in obj
        ):
            raise ValueError()
        return obj["data"]
    except error.HTTPError as e:
        status = e.code
        e.close()
        raise Problem(
            "登录凭证已过期或无权限。"
            if status in (401, 403)
            else "额度服务暂时不可用。",
            401 if status in (401, 403) else 502,
        ) from None
    except (OSError, ValueError, RecursionError):
        raise Problem("无法取得额度数据，请检查网络后刷新。", 502) from None


def timestamp(v):
    if not isinstance(v, str):
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return dt.timestamp() if dt.tzinfo else None
    except (ValueError, OverflowError, OSError):
        return None


def amount(v):
    if type(v) not in (float, int, str):
        return None
    try:
        x = float(v)
    except (ValueError, OverflowError):
        return None
    return x if math.isfinite(x) and 0 <= x <= 1e15 else None


def plans(payload, now):
    if not isinstance(payload, list):
        raise Problem("额度服务返回了未知格式。", 502)
    result = []
    for row in payload:
        if not isinstance(row, dict) or row.get("status") != "active":
            continue
        g = row.get("group")
        start = timestamp(row.get("starts_at"))
        end = timestamp(row.get("expires_at"))
        if (
            not isinstance(g, dict)
            or str(g.get("platform", "")).lower() not in ("claude", "anthropic")
            or start is None
            or end is None
            or not start <= now < end
        ):
            continue
        windows = []
        for scope, days in [("daily", 1), ("weekly", 7), ("monthly", 30)]:
            limit = amount(g.get(scope + "_limit_usd"))
            used = amount(row.get(scope + "_usage_usd"))
            at = timestamp(row.get(scope + "_window_start"))
            if not limit:
                continue
            reset = at + days * 86400 if at is not None else 0
            windows.append(
                {
                    "scope": scope,
                    "limit": limit,
                    "used": used,
                    "resetAt": int(reset * 1000) if now < reset < end else None,
                }
            )
        name = g.get("name")
        result.append(
            {
                "name": " ".join(name.split())[:60]
                if isinstance(name, str) and name.strip()
                else "Claude 订阅",
                "expiresAt": int(end * 1000),
                "windows": windows,
            }
        )
    return result


def valid(token):
    return (
        isinstance(token, str)
        and re.fullmatch(r"[A-Za-z0-9._~+/=-]{12,8000}", token)
        and not token.lower().startswith("sk-")
    )


class Quota:
    def __init__(self, root, transport=fetch):
        self.path = root / "pingcodes.quota.dpapi"
        self.transport = transport
        self.lock = threading.RLock()
        self.cache = None
        self.last = 0
        self.note = ""

    def save(self, access, refresh):
        cipher = dpapi(json.dumps([access, refresh]).encode(), True)
        with tempfile.NamedTemporaryFile(
            dir=self.path.parent, prefix=".quota-", delete=False
        ) as f:
            tmp = f.name
            f.write(cipher)
        try:
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def bind(self, data):
        a = data.get("access")
        b = data.get("refresh", "")
        if (
            set(data) - {"access", "refresh"}
            or not valid(a)
            or (b != "" and not valid(b))
        ):
            raise Problem("请使用你自己的 PingCodes 后台登录凭证，而非模型 API Key。")
        with self.lock:
            t = time.time()
            rows = plans(self.transport(SUBS, a), t)
            self.save(a, b)
            self.cache = {"plans": rows, "at": int(t * 1000)}
            self.last = t
            self.note = ""
            return self.view()

    def view(self):
        return {
            "bound": self.path.is_file(),
            "note": self.note,
            **(self.cache or {"plans": [], "at": None}),
        }

    def status(self, force=False):
        with self.lock:
            t = time.time()
            if not self.path.is_file() or t - self.last < (3 if force else 300):
                return self.view()
            self.last = t
            try:
                if self.path.stat().st_size > 65536:
                    raise ValueError()
                a, b = json.loads(dpapi(self.path.read_bytes(), False))
                if not valid(a) or b != "" and not valid(b):
                    raise ValueError()
                try:
                    rows = self.transport(SUBS, a)
                except Problem as e:
                    if e.status != 401 or not b:
                        raise
                    new = self.transport(RENEW, b)
                    if (
                        not isinstance(new, dict)
                        or not valid(new.get("access_token"))
                        or not valid(new.get("refresh_token"))
                    ):
                        raise Problem("无法续期，请重新绑定。", 401)
                    a = new["access_token"]
                    self.save(a, new["refresh_token"])
                    rows = self.transport(SUBS, a)
                self.cache = {"plans": plans(rows, t), "at": int(t * 1000)}
                self.note = ""
            except Problem as e:
                self.note = str(e)
            except (OSError, ValueError, TypeError):
                self.note = "本机凭证不可用，请解除后重新绑定。"
            return self.view()

    def forget(self):
        with self.lock:
            self.path.unlink(missing_ok=True)
            self.cache = None
            self.last = 0
            self.note = ""
            return self.view()
