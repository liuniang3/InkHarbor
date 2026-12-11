"""Anonymous, bounded HTTPS transport for the pinned public GitHub release feed."""

import http.client, json, re, time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app_version import EXE, PRODUCT, REPOSITORY, UPDATE_STEM, VERSION
from engine import Problem
from update_crypto import MAX_EXE, MANIFEST_LIMIT, SIG_BYTES, manifest

HOSTS = frozenset(("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"))
ASSETS = frozenset((EXE, UPDATE_STEM + ".json", UPDATE_STEM + ".sig"))
TAG_PATTERN = r"v(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}"
TAG = re.compile(TAG_PATTERN)
DOWNLOAD = re.compile(rf"download/({TAG_PATTERN})/(?:" + "|".join(map(re.escape, sorted(ASSETS))) + ")")
UNAVAILABLE = "无法下载 GitHub 发行附件。请检查网络或系统代理，或从发布页下载安装包。"
LATEST = f"latest/download/{UPDATE_STEM}.json"
BAD_FEED = "GitHub 稳定版缺少完整的签名更新文件，未安装。"


class RangeUnsupported(Exception):
    pass


def allowed_https(url):
    try:
        u = urlsplit(url)
        return (u.scheme == "https" and u.hostname in HOSTS and u.port in (None, 443)
                and u.username is None and u.password is None and not u.fragment)
    except ValueError:
        return False


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_https(newurl):
            fp.close()
            raise Problem("更新链接跳转到了非 GitHub 地址，已停止。", 422)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def target(path, byte_range):
    if path == LATEST and byte_range is None:
        return f"https://github.com/{REPOSITORY}/releases/{LATEST}"
    if not isinstance(path, str) or not DOWNLOAD.fullmatch(path):
        raise Problem("无效的更新资源。", 422)
    dest = f"https://github.com/{REPOSITORY}/releases/{path}"
    if byte_range:
        # Distinguish file segments for intermediate HTTP caches.
        dest += "?" + urlencode({"inkharbor_part": byte_range[0]})
    return dest


def query(path, limit, output=None, timeout=45, byte_range=None):
    dest = target(path, byte_range)
    # urllib's normal proxy and TLS setup is allowed. Never consult gh, read a
    # model/GitHub credential, attach cookies, or accept cross-origin redirects.
    headers = {
        "Accept": "application/octet-stream",
        "Accept-Encoding": "identity",
        "User-Agent": PRODUCT + "/" + VERSION,
    }
    if byte_range is not None:
        start, end = byte_range
        headers["Range"] = f"bytes={start}-{end}"
    req = Request(dest, headers=headers, method="GET")
    deadline = time.monotonic() + timeout
    parts = bytearray()
    n = 0
    try:
        with build_opener(GitHubRedirect()).open(req, timeout=min(timeout, 20)) as response:
            if not allowed_https(response.geturl()):
                raise Problem("更新链接跳转到了非 GitHub 地址，已停止。", 422)
            if byte_range is not None:
                if response.status == 200:
                    raise RangeUnsupported()
                cr = re.fullmatch(r"bytes ([0-9]+)-([0-9]+)/([0-9]+)", response.headers.get("Content-Range", ""), re.I)
                if response.status != 206 or not cr or (int(cr[1]), int(cr[2])) != byte_range or int(cr[3]) <= end:
                    raise Problem("发布服务器返回了错误的文件段，未安装。", 422)
            elif response.status != 200:
                raise Problem(UNAVAILABLE, 503)
            length = response.headers.get("Content-Length")
            if length is not None and (not length.isdecimal() or int(length) > limit):
                raise Problem("更新文件超过允许大小，已停止。", 422)
            read = getattr(response, "read1", response.read)
            while True:
                if time.monotonic() > deadline:
                    raise Problem("下载超时，旧版本未改变。", 503)
                block = read(min(64 * 1024, limit - n + 1))
                if not block:
                    break
                n += len(block)
                if n > limit:
                    raise Problem("更新文件超过允许大小，已停止。", 422)
                if output is None:
                    parts.extend(block)
                else:
                    output.write(block)
    except HTTPError as exc:
        exc.close()
        if exc.code in (403, 429):
            raise Problem("GitHub 暂时限制请求或拒绝访问，请稍后重试或手动下载便携包。", 503) from None
        raise Problem(UNAVAILABLE, 503) from None
    except (URLError, OSError, http.client.HTTPException):
        # A redirected asset URL can contain temporary download credentials;
        # neither it nor raw network errors belong in the UI.
        raise Problem(UNAVAILABLE, 503) from None
    return bytes(parts) if output is None else n


def asset_path(tag, name):
    if not isinstance(tag, str) or not TAG.fullmatch(tag) or not isinstance(name, str) or name not in ASSETS:
        raise ValueError("invalid tag or asset")
    return f"download/{tag}/{name}"


class Feed:
    def latest(self):
        try:
            # GitHub's latest-release permalink excludes drafts and prereleases
            # and avoids the unauthenticated REST API's shared quota. Fetch a
            # detached signature at the declared tag so a concurrent release
            # cannot pair the manifest with a different version's signature.
            raw = query(LATEST, MANIFEST_LIMIT)
            info = json.loads(raw)
            if not isinstance(info, dict) or not isinstance(info.get("version"), str):
                raise ValueError()
            tag = "v" + info["version"]
            sig = query(asset_path(tag, UPDATE_STEM + ".sig"), SIG_BYTES)
            return manifest(raw, sig, tag), raw, sig, tag
        except (KeyError, ValueError, TypeError):
            raise Problem(BAD_FEED, 422) from None

    def download(self, tag, size, fp):
        try:
            path = asset_path(tag, EXE)
        except ValueError:
            raise Problem("无效的更新版本。", 422) from None
        chunk = 512 * 1024
        if type(size) is not int or not 0 < size <= MAX_EXE:
            raise Problem("不支持的更新大小。", 422)
        if size <= chunk:
            return query(path, size, output=fp, timeout=90)

        def part(start):
            n = min(size - start, chunk)
            for attempt in range(3):
                try:
                    data = query(path, n, timeout=90, byte_range=(start, start + n - 1))
                    if len(data) != n:
                        raise Problem("分段下载未完成。", 503)
                    return data
                except Problem as exc:
                    if exc.status != 503:
                        raise
                    if attempt == 2:
                        raise Problem(UNAVAILABLE, 503) from None
                    time.sleep((0.35, 1.0)[attempt])

        # Bound memory and concurrent requests. Hash the reassembled image before execution.
        try:
            first = part(0)
        except RangeUnsupported:
            return query(path, size, output=fp, timeout=600)
        count = fp.write(first)
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                for batch in range(chunk, size, 4 * chunk):
                    for block in pool.map(part, range(batch, min(size, batch + 4 * chunk), chunk)):
                        count += fp.write(block)
        except RangeUnsupported:
            raise Problem("发布服务器未返回请求的文件段，请重新检查网络或使用完整便携包。", 422)
        return count
