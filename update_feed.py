"""Private GitHub Releases transport. gh owns its own authentication; no model keys are passed."""

import json, os, subprocess, threading
from pathlib import Path
from engine import HIDDEN, Problem
from app_version import REPOSITORY
from update_crypto import MAX_EXE, MANIFEST_LIMIT, SIG_BYTES, manifest, version_key


def gh_binary():
    for base, sub in (
        (os.getenv("ProgramW6432"), "GitHub CLI"),
        (os.getenv("ProgramFiles"), "GitHub CLI"),
        (os.getenv("LOCALAPPDATA"), "Programs/GitHub CLI"),
    ):
        if base and Path(base).is_absolute():
            f = Path(base) / sub / "gh.exe"
            if f.is_file():
                return f.resolve()
    raise Problem(
        "私有更新需要 GitHub CLI。请安装官方 gh 并登录有本仓库读取权的 GitHub 账号，或使用管理员提供的便携包。",
        503,
    )


def gh_environment():
    # Use gh's local login/keyring only. Never forward ANTHROPIC_*, provider or CI token variables.
    allow = {
        "APPDATA",
        "LOCALAPPDATA",
        "USERPROFILE",
        "HOME",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "SYSTEMDRIVE",
        "HOMEDRIVE",
        "HOMEPATH",
        "PATH",
        "PROGRAMFILES",
        "PROGRAMW6432",
        "PROGRAMFILES(X86)",
        "GH_CONFIG_DIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allow}
    env.update(
        GH_HOST="github.com",
        GH_PROMPT_DISABLED="1",
        GH_PAGER="cat",
        GH_NO_UPDATE_NOTIFIER="1",
        GH_NO_EXTENSION_UPDATE_NOTIFIER="1",
        GH_NO_TTY="1",
        NO_COLOR="1",
    )
    return env


def query(path, limit, output=None, timeout=45):
    gh = gh_binary()
    args = [
        str(gh),
        "api",
        "--hostname",
        "github.com",
        "--method",
        "GET",
        "-H",
        "Accept: "
        + (
            "application/octet-stream"
            if "/assets/" in path
            else "application/vnd.github+json"
        ),
        f"repos/{REPOSITORY}/releases/" + path,
    ]
    try:
        proc = subprocess.Popen(
            args,
            cwd=gh.parent,
            env=gh_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=HIDDEN,
        )
    except OSError:
        raise Problem("未能启动 GitHub CLI。请检查安装。", 503)
    expired = threading.Event()

    def stop():
        expired.set()
        try:
            proc.kill()
        except OSError:
            pass

    timer = threading.Timer(timeout, stop)
    timer.daemon = True
    timer.start()
    parts = bytearray()
    n = 0
    try:
        with proc.stdout:
            while block := proc.stdout.read(64 * 1024):
                n += len(block)
                if n > limit:
                    raise Problem("更新文件超过允许大小，已停止。", 422)
                if output is not None:
                    output.write(block)
                else:
                    parts.extend(block)
        rc = proc.wait()
        if rc or expired.is_set():
            raise Problem(
                "无法访问 GitHub 私有发布。请检查网络、GitHub CLI 的登录状态和仓库读取权限；现有版本未改变。",
                503,
            )
        return bytes(parts) if output is None else n
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def asset_id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError()
    return value


class Feed:
    def latest(self):
        try:
            meta = json.loads(query("latest", 512 * 1024))
            if (
                not isinstance(meta, dict)
                or meta.get("draft") is not False
                or meta.get("prerelease") is not False
            ):
                raise ValueError()
            tag = meta["tag_name"]
            version_key(tag.removeprefix("v"))
            assets = {}
            for a in meta["assets"]:
                nm = a.get("name")
                if nm not in ("update.json", "update.sig", "PingDesk.exe"):
                    continue
                if (
                    nm in assets
                    or a.get("state") != "uploaded"
                    or type(a.get("size")) is not int
                ):
                    raise ValueError()
                assets[nm] = (asset_id(a["id"]), a["size"])
            mid, ms = assets["update.json"]
            sid, ss = assets["update.sig"]
            eid, es = assets["PingDesk.exe"]
            if not (0 < ms <= MANIFEST_LIMIT and ss == SIG_BYTES and 0 < es <= MAX_EXE):
                raise ValueError()
            raw = query(f"assets/{mid}", ms)
            sig = query(f"assets/{sid}", ss)
            info = manifest(raw, sig, tag)
            if len(raw) != ms or info["bytes"] != es:
                raise ValueError()
            return info, raw, sig, eid
        except (KeyError, ValueError, TypeError, AttributeError):
            raise Problem("GitHub 稳定版缺少完整的签名更新文件，未安装。", 422)

    def download(self, eid, size, fp):
        return query(f"assets/{asset_id(eid)}", size, output=fp, timeout=180)
