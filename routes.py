"""Read-only CLI route description. No provider allowlist, token lookups, or model requests."""

import hashlib, ipaddress, json, os, re, sqlite3
from pathlib import Path
from urllib.parse import urlsplit

LOOP = {"127.0.0.1", "localhost", "::1"}
CLOUDS = {
    "CLAUDE_CODE_USE_BEDROCK": "Amazon Bedrock",
    "CLAUDE_CODE_USE_VERTEX": "Google Vertex AI",
    "CLAUDE_CODE_USE_FOUNDRY": "Microsoft Foundry",
    "CLAUDE_CODE_USE_MANTLE": "AWS Mantle",
}


def read(p):
    return json.loads(p.read_text("utf-8-sig"))


def endpoint(value):
    if (
        not isinstance(value, str)
        or len(value) > 2048
        or re.search(r"[\x00-\x20\x7f\\?#@]", value)
    ):
        raise ValueError()
    p = urlsplit(value)
    host = p.hostname
    if (
        not host
        or p.username is not None
        or p.password is not None
        or not (p.scheme == "https" or p.scheme == "http" and host in LOOP)
    ):
        raise ValueError()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if len(host) > 253 or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part, re.I)
            for part in host.split(".")
        ):
            raise ValueError()
    port = p.port or (443 if p.scheme == "https" else 80)
    if p.port == 0 or p.netloc.endswith(":"):
        raise ValueError()
    return p.scheme, host, port, p.path.rstrip("/")


def display(name, fallback):
    if (
        not isinstance(name, str)
        or not name.strip()
        or len(name) > 60
        or not re.fullmatch(r"[\w .()（）-]+", name)
        or re.search(
            r"(?:sk-|gh[pousr]_|token|secret|password|[a-z0-9_-]{27})", name, re.I
        )
    ):
        return fallback
    return name.strip()


def no(note):
    return {
        "ready": False,
        "route": "未确认",
        "routeId": None,
        "provider": "CLI",
        "note": note,
    }


def yes(label, kind, ids, note):
    ident = hashlib.sha256(
        json.dumps([kind, *ids], ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "ready": True,
        "route": label,
        "routeId": ident,
        "provider": label,
        "note": note,
    }


class RouteGuard:
    def check(self):
        try:
            path = (
                Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
                / "settings.json"
            )
            cfg = read(path) if path.is_file() else {}
            env = cfg.get("env", {})
            if not isinstance(env, dict):
                return no("Claude Code 用户配置格式不正确。")
            cloud = [
                v
                for k, v in CLOUDS.items()
                if any(
                    str(x or "").lower() not in ("", "0", "false", "none")
                    for x in (env.get(k), os.getenv(k))
                )
            ]
            urls = [
                endpoint(v)
                for v in (
                    env.get("ANTHROPIC_BASE_URL"),
                    os.getenv("ANTHROPIC_BASE_URL"),
                )
                if v
            ]
            if len(set(urls)) > 1 or len(cloud) > 1 or cloud and urls:
                return no(
                    "检测到多条互相冲突的 CLI 路由。请先在 Claude Code 中确认使用哪一个，再重新检测。"
                )
            if cloud:
                return yes(
                    cloud[0],
                    "cloud",
                    cloud,
                    "沿用 Claude Code 的云平台配置。没有读取云凭据或验证余额。",
                )
            if not urls:
                return yes(
                    "Claude Code 默认连接",
                    "default",
                    [],
                    "未指定自定义端点。由原版 CLI 自行认证；墨港不提供 Claude.ai 登录、不接收订阅凭证。开发集成请使用自己的 API Key 或受支持云平台。",
                )
            scheme, host, port, path = urls[0]
            ep = urls[0]
            if host not in LOOP:
                return yes(
                    host,
                    "endpoint",
                    ep,
                    "沿用 CLI 配置中的 HTTPS 地址。仅展示主机名，不验证余额或账号，也不会切换供应商。",
                )
            cc = Path.home() / ".cc-switch"
            dbfile = cc / "cc-switch.db"
            if dbfile.is_file():
                db = sqlite3.connect(dbfile.as_uri() + "?mode=ro", uri=True, timeout=1)
                try:
                    db.execute("BEGIN")
                    cols = {r[1] for r in db.execute("pragma table_info(proxy_config)")}
                    extra = "".join(
                        "," + k for k in ("enabled", "proxy_enabled") if k in cols
                    )
                    proxy = db.execute(
                        "select listen_address,listen_port,auto_failover_enabled"
                        + extra
                        + " from proxy_config where app_type='claude'"
                    ).fetchone()
                    if proxy and int(proxy[1]) == port:
                        if (
                            proxy[0] not in LOOP
                            or (
                                proxy[0] != host and "localhost" not in (proxy[0], host)
                            )
                            or any(x != 1 for x in proxy[3:])
                        ):
                            return no(
                                "此端口属于 CC Switch，但 Claude 代理未启用或监听地址不匹配。"
                            )
                        if proxy[2] != 0:
                            return no(
                                "CC Switch 的 Claude 自动故障转移未关闭；请先固定所用配置，避免会话被转给意外的供应商。"
                            )
                        cols = {
                            r[1] for r in db.execute("pragma table_info(providers)")
                        }
                        namecol = "name" if "name" in cols else "NULL"
                        rows = db.execute(
                            "select id,"
                            + namecol
                            + ",json_extract(settings_config,'$.env.ANTHROPIC_BASE_URL') from providers where app_type='claude' and is_current=1"
                        ).fetchall()
                        dev = cc / "settings.json"
                        selected = (
                            read(dev).get("currentProviderClaude")
                            if dev.is_file()
                            else None
                        )
                        if (
                            len(rows) != 1
                            or not rows[0][0]
                            or (selected and rows[0][0] != selected)
                        ):
                            return no(
                                "CC Switch 的 Claude 当前配置不一致，请确认选择后再发送。"
                            )
                        sid, name, base = rows[0]
                        up = endpoint(base) if base else ()
                        label = display(name, up[1] if up else "当前配置")
                        return yes(
                            "CC Switch → " + label,
                            "ccswitch",
                            [sid, up, ep],
                            "已核对 CC Switch 当前选择和本机代理。不会替你切换账号；首次实际回复才验证服务是否可用。",
                        )
                finally:
                    db.close()
            return yes(
                "本机代理 · "
                + ("[" + host + "]" if ":" in host else host)
                + ":"
                + str(port),
                "loopback",
                ep,
                "这是自定义本机代理；工作台无法判断它的上游供应商。请自行确认代理设置。",
            )
        except (
            ValueError,
            UnicodeError,
            OSError,
            TypeError,
            AttributeError,
            sqlite3.Error,
        ):
            return no(
                "无法识别 CLI 连接。仅接受有效的 HTTPS 端点或回环 HTTP；不要在地址中嵌入密钥、查询串或密码。"
            )


def route_status():
    return RouteGuard().check()
