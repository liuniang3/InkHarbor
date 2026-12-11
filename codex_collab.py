"""Opt-in Codex collaboration for desktop-visible chats; the CLI remains the only Claude writer."""

import hmac
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4
from codex_desktop import (
    PairedTools,
    desktop_index,
    open_desktop,
    watch_directory,
    DesktopPresence,
)
from codex_events import ident, locate, tail, tidy, public_event, LABELS
from codex_journal import Journal, policy
from engine import Problem

TOOLS = (
    "codex_threads",
    "codex_link",
    "codex_send",
    "codex_read",
    "codex_watch",
    "codex_open",
    "codex_status",
)


def projected(page):
    for turn in page.get("turns", []):
        for item in turn.get("items", []):
            event = public_event(
                {
                    "type": "event_msg",
                    "timestamp": item.get("timestamp") or "",
                    "payload": {
                        "type": "item_completed",
                        "turn_id": turn.get("id"),
                        "item": item,
                    },
                },
                public_view=True,
            )
            if event:
                yield event


def writer_command(flag, path):
    return [
        sys.executable,
        *(
            []
            if getattr(sys, "frozen", False)
            else [str(Path(__file__).with_name("inkharbor.py"))]
        ),
        flag,
        str(path),
    ]


class Collaboration:
    def __init__(self, desk, *, home=None, bridge=None, clock=time.time):
        self.desk = desk
        self.db = Journal(desk.store)
        self.home = Path(home or os.getenv("CODEX_HOME") or Path.home() / ".codex")
        self.home_root = desk.root / "codex-collaboration"
        self.clock = clock
        self.bridge = bridge or PairedTools(os.getenv("CCFRONTSTAGE_CODEX_BRIDGE"))
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.workers = []
        self.locks = {}
        self.guard = threading.RLock()
        self.tokens = {}
        self.endpoint = None
        self.last_peer = 0
        self.last_clean = 0
        self.last_search = {}
        self.peer_path = self.home_root / "desktop-relay.json"
        self.peer_active = False
        self.holds = {}
        self.pending_state = {}
        self.presence = DesktopPresence()

    def bind(self, port):
        self.endpoint = f"http://127.0.0.1:{port}"
        if self.peer_path.is_file():
            self.peer_config()
        if self.db.get("select 1 from cx_chats where enabled limit 1"):
            self.start()

    def start(self):
        with self.guard:
            if self.workers:
                self.ready.set()
                return
            for fn in (
                self.loop,
                self.poll_tools,
                self.send_tools,
                lambda: watch_directory(self.home / "sessions", self.stop, self.ready),
            ):
                t = threading.Thread(target=fn, daemon=True)
                self.workers.append(t)
                t.start()

    def lock(self, cid):
        with self.guard:
            return self.locks.setdefault(cid, threading.RLock())

    def shutdown(self):
        self.stop.set()
        self.ready.set()
        for t in self.workers:
            if t is not threading.current_thread():
                t.join(2)

    def config(self, cid):
        if not self.endpoint or not self.db.enabled(cid):
            return []
        return ["--mcp-config", str(self.config_file(cid))]

    def config_file(self, cid):
        cid = ident(cid)
        self.home_root.mkdir(exist_ok=True, mode=0o700)
        with self.guard:
            token = self.tokens.setdefault(cid, secrets.token_urlsafe(32))
            path = self.home_root / (cid + ".json")
            command = writer_command(
                "--frontstage-codex-mcp", self.home_root / (cid + ".rpc")
            )
            self.put_file(
                self.home_root / (cid + ".rpc"),
                {"url": self.endpoint + "/frontstage/codex/" + cid, "cap": token},
            )
            self.put_file(
                path,
                {
                    "mcpServers": {
                        "frontstage-codex": {
                            "type": "stdio",
                            "command": command[0],
                            "args": command[1:],
                        }
                    }
                },
            )
            return path

    def put_file(self, path, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf8")
        self.home_root.mkdir(exist_ok=True, mode=0o700)
        if path.is_file() and path.read_bytes() == raw:
            return
        tmp = path.with_suffix("." + uuid4().hex + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        os.replace(tmp, path)

    def peer_config(self):
        with self.guard:
            token = self.tokens.setdefault("peer", secrets.token_urlsafe(32))
            self.put_file(
                self.peer_path,
                {
                    "url": self.endpoint + "/frontstage/codex/peer",
                    "cap": token,
                    "peer": True,
                },
            )
            self.peer_active = True
            return writer_command("--frontstage-codex-mcp", self.peer_path)

    def authorized(self, cid, provided):
        with self.guard:
            token = self.tokens.get(cid)
        return bool(
            token
            and hmac.compare_digest(("Bearer " + token).encode(), provided.encode())
            and (cid == "peer" or self.db.enabled(cid))
        )

    def list_threads(self, query=""):
        if "list_threads" in self.bridge.discover():
            try:
                r = self.bridge.call("list_threads", {"limit": 50})
                return [
                    {"id": ident(x["id"]), "title": tidy(x.get("title"), 160)}
                    for x in r.get("pinnedThreads", []) + r.get("threads", [])
                    if query.casefold() in (x.get("title") or "").casefold()
                ]
            except (OSError, KeyError, Problem):
                pass
        return desktop_index(self.home, query)

    def list_actions(self, cid):
        rows = self.db.get(
            "select id,kind,thread,args,state from cx_actions where chat=? and state not in ('dismissed','done') order by at",
            (cid,),
        )
        return [{**r, "args": json.loads(r["args"])} for r in rows]

    def decorate(self, cid, messages):
        targets = [
            m
            for m in messages
            if m.get("role") == "user"
            and "【Codex 回报】" in m.get("text", "")
            and not m.get("meta", {}).get("codexReport")
        ]
        if not targets:
            return
        batches = self.db.get(
            "select body from cx_batches where chat=? and state='delivered' order by at desc",
            (cid,),
        )
        for m in targets:
            hit = next((b["body"] for b in batches if b["body"] in m["text"]), None)
            if hit:
                m.setdefault("meta", {})["codexReport"] = hit

    def pending_counts(self):
        return {
            r["chat"]: r["n"]
            for r in self.db.get(
                "select l.chat,count(*) as n from cx_links l join cx_chats c on c.chat=l.chat join cx_events e on e.thread=l.thread and e.seq>l.seen where c.enabled and e.tier>=1 group by l.chat"
            )
        }

    def panel(self, cid):
        flags = self.db.get("select enabled,focus from cx_chats where chat=?", (cid,))
        links = self.db.links(cid)
        peer = time.monotonic() - self.last_peer < 90 if self.last_peer else False
        return {
            "enabled": bool(flags and flags[0]["enabled"]),
            "focus": flags[0]["focus"] if flags else 0,
            "links": links,
            "actions": self.list_actions(cid),
            "provider": bool(self.bridge.names),
            "desktopRunning": self.presence.get(),
            "relay": peer,
            "unknown": self.db.get(
                "select id from cx_batches where chat=? and state='unknown'", (cid,)
            ),
            "receipts": self.db.get(
                "select id,state,kind,thread from cx_actions where chat=? order by at desc limit 20",
                (cid,),
            ),
            "pending": sum(
                1
                for l in links
                if l["head"] > l["seen"]
                and self.db.get(
                    "select 1 from cx_events where thread=? and seq>? and tier>=1 limit 1",
                    (l["id"], l["seen"]),
                )
            ),
        }

    def tool(self, cid, name, args):
        if not self.db.enabled(cid) or name not in TOOLS:
            raise Problem("此会话未启用 Codex 协作。", 403)
        self.db.focus(cid)
        self.desk.index_changed()
        a = args
        tid = a.get("thread") or a.get("threadId")
        if name == "codex_threads":
            return {"threads": self.list_threads(str(a.get("query") or ""))}
        if name == "codex_status":
            return self.panel(cid)
        if name == "codex_link":
            if isinstance(a.get("create"), dict):
                c = a["create"]
                params = {
                    k: tidy(c.get(k), 12000 if k == "prompt" else 400)
                    for k in ("title", "prompt", "project", "model", "thinking")
                }
                return self.db.action(
                    cid, "create", "", params, a.get("requestId"), True
                )
            tid = ident(tid)
            title = tidy(a.get("title"), 160) or tid
            if any(l["id"] == tid for l in self.db.links(cid)):
                return {"state": "linked", "thread": tid}
            return self.db.action(cid, "link", tid, {"title": title}, confirm=True)
        if name == "codex_open" and not tid:
            return open_desktop()
        tid = self.db.linked(cid, tid)
        if name == "codex_send":
            msg = a.get("message")
            if not isinstance(msg, str) or not msg.strip():
                raise Problem("消息不能为空。")
            if tidy(msg, max(1, len(msg))) != msg:
                raise Problem("不能转发含敏感字段或控制字符的消息。")
            r = self.db.action(
                cid,
                "send",
                tid,
                {
                    "message": msg,
                    **{
                        k: a[k]
                        for k in ("model", "thinking")
                        if isinstance(a.get(k), str)
                    },
                },
                a.get("requestId"),
            )
            self.ready.set()
            return r
        if name == "codex_read":
            return self.db.read(
                cid,
                tid,
                a.get("since", 0),
                a.get("level") == "full",
                a.get("includeOutputs") is True,
            )
        if name == "codex_open":
            return open_desktop(tid)
        if name == "codex_watch":
            mode = policy(a.get("policy"))
            with self.db.lock, self.db.db:
                self.db.db.execute(
                    "update cx_links set policy=? where chat=? and thread=?",
                    (mode, cid, tid),
                )
            return {"policy": mode}

    def ui(self, cid, op, a):
        self.desk.store.chat(cid)
        if op == "state":
            return self.panel(cid)
        if op == "enable":
            self.db.enable(cid, a.get("enabled") is True)
            self.start()
            self.desk.index_changed()
            return self.panel(cid)
        if not self.db.enabled(cid):
            raise Problem("请先启用 Codex 协作。", 409)
        if op == "relay":
            return {"command": self.peer_config()}
        if op == "list":
            return {"threads": self.list_threads(str(a.get("query", "")))}
        if op == "open":
            return open_desktop(a.get("thread"))
        if op == "link":
            tid = ident(a.get("thread"))
            self.link_thread(cid, tid, tidy(a.get("title"), 160) or tid)
            self.ready.set()
            return self.panel(cid)
        if op == "unlink":
            with self.lock(cid), self.db.lock, self.db.db:
                tid = self.db.linked(cid, a.get("thread"))
                self.db.db.execute(
                    "delete from cx_links where chat=? and thread=?", (cid, tid)
                )
                self.db.db.execute(
                    "update cx_actions set state='dismissed' where chat=? and thread=? and state in ('queued','confirm')",
                    (cid, tid),
                )
            return self.panel(cid)
        if op == "read":
            return self.db.read(cid, a.get("thread"), a.get("since", 0), True, True)
        if op == "watch":
            return self.tool(cid, "codex_watch", a)
        if op == "forward":
            tid = self.db.linked(cid, a.get("thread"))
            seq = int(a.get("seq", 0))
            if not self.db.get(
                "select 1 from cx_events where thread=? and seq=?", (tid, seq)
            ):
                raise Problem("这条事件已过期。", 404)
            with self.db.lock, self.db.db:
                self.db.db.execute(
                    "update cx_links set force_seq=? where chat=? and thread=?",
                    (seq, cid, tid),
                )
            self.ready.set()
            return {"queued": True}
        if op == "resolve":
            # User has inspected the native history; do not silently replay an uncertain write.
            with self.db.lock, self.db.db:
                item = self.db.get(
                    "select * from cx_batches where id=? and chat=? and state='unknown'",
                    (a.get("id"), cid),
                )
                if item:
                    self.db.db.execute(
                        "update cx_batches set state='writing' where id=?",
                        (item[0]["id"],),
                    )
                    self.db.settle(
                        {**item[0], "ranges": json.loads(item[0]["ranges"])},
                        "delivered" if a.get("delivered") is True else "failed",
                    )
            return self.panel(cid)
        if op == "action":
            return self.approve(cid, a)
        raise Problem("未知协作操作。", 404)

    def approve(self, cid, a):
        with self.lock(cid), self.db.lock, self.db.db:
            rows = self.db.get(
                "select * from cx_actions where chat=? and id=?", (cid, a.get("id"))
            )
            if not rows:
                raise Problem("请求不存在。", 404)
            r = rows[0]
            args = json.loads(r["args"])
            action = a.get("decision")
            state = r["state"]
            if action == "dismiss" and state in (
                "unknown",
                "confirm",
                "queued",
                "draft",
            ):
                new = "dismissed"
            elif action == "approve" and state == "confirm":
                if r["kind"] == "link":
                    self.link_thread(cid, r["thread"], args.get("title"))
                    new = "done"
                else:
                    new = "queued"
            elif (
                action == "openDraft"
                and state == "queued"
                and r["kind"] in ("create", "send")
            ):
                if r["kind"] == "create":
                    open_desktop(prompt=args.get("prompt"), project=args.get("project"))
                else:
                    open_desktop(r["thread"])
                new = "draft"
            elif action == "confirmSent" and state == "draft":
                if r["kind"] == "create":
                    self.link_thread(
                        cid, ident(a.get("thread")), args["title"], fresh=True
                    )
                new = "done"
            else:
                return self.panel(cid)
            self.db.db.execute(
                "update cx_actions set state=? where id=?", (new, r["id"])
            )
            self.ready.set()
        return self.panel(cid)

    def claim(self, capable=None):
        with self.db.lock, self.db.db:
            rows = self.db.get(
                "select a.* from cx_actions a join cx_chats c on a.chat=c.chat where c.enabled and a.state='queued' and a.kind in ('send','create') order by a.at"
            )
            for r in rows:
                name = (
                    "send_message_to_thread" if r["kind"] == "send" else "create_thread"
                )
                if capable is not None and name not in capable:
                    continue
                # The UI approved the link/create, not a broader set of desktop operations.
                if r["kind"] == "send" and not self.db.get(
                    "select 1 from cx_links where chat=? and thread=?",
                    (r["chat"], r["thread"]),
                ):
                    continue
                self.db.db.execute(
                    "update cx_actions set state='claimed',at=? where id=?",
                    (self.clock(), r["id"]),
                )
                return {
                    "id": r["id"],
                    "tool": name,
                    "thread": r["thread"],
                    "arguments": json.loads(r["args"]),
                }

    def complete(self, aid, ok, thread=None):
        with self.db.lock, self.db.db:
            rows = self.db.get(
                "select * from cx_actions where id=? and state='claimed'", (aid,)
            )
            if not rows:
                return {"accepted": False}
            r = rows[0]
            new = "done" if ok else "unknown"
            if ok and r["kind"] == "create":
                try:
                    self.db.link(
                        r["chat"],
                        ident(thread),
                        json.loads(r["args"])["title"],
                        fresh=True,
                    )
                except Problem:
                    new = "unknown"
            self.db.db.execute("update cx_actions set state=? where id=?", (new, aid))
            return {"accepted": True, "state": new}

    def peer(self, name, a):
        self.last_peer = time.monotonic()
        if name == "desktop_next":
            action = None if self.stop.is_set() else self.claim()
            return {"action": action, "idle": action is None}
        if name == "desktop_receipt":
            return self.complete(a.get("id"), a.get("ok") is True, a.get("thread"))
        raise Problem("未知中继工具。")

    def link_thread(self, cid, tid, title, *, fresh=False):
        path = locate(self.home, tid)
        if not path and not self.bridge.discover() and not self.last_peer:
            raise Problem(
                "找不到对应的桌面会话记录；请在 Codex 中打开该会话后重试。", 404
            )
        with self.db.lock:
            self.db.link(cid, tid, title, fresh=fresh)
            if path:
                record = self.db.get("select * from cx_threads where id=?", (tid,))[0]
                self.refresh(record)

    def send_tools(self):
        while not self.stop.is_set():
            try:
                self.provider_cycle()
            except (OSError, Problem, ValueError):
                pass
            self.stop.wait(1)

    def refresh(self, l):
        tid = l["id"]
        path = Path(l["path"]) if l["path"] else None
        now = self.clock()
        first = path is None
        if path is None or not path.is_file():
            if now - self.last_search.get(tid, -3600) < 20:
                return
            self.last_search[tid] = now
            path = locate(self.home, tid)
        if not path:
            return
        if not first and path.stat().st_size == l["offset"]:
            return
        offset, rows = tail(path, l["offset"])
        self.db.record(
            tid,
            rows,
            path=path,
            offset=offset,
            baseline=first and l["offset"] is None,
            now=now,
        )

    def pending_mode(self, cid):
        d = self.desk
        with d.lock:
            chat = d.store.chat(cid)
            owner = d.writer(cid, chat["native"])
            archived = bool(chat.get("archived"))
            if owner and owner.chat != cid:
                return "busy"
            if archived or d.closing:
                return "busy"
            if owner is None:
                return (
                    "resume"
                    if chat["native"]
                    else "new"
                    if self.db.get(
                        "select 1 from cx_links where chat=? and force_seq>0", (cid,)
                    )
                    else "busy"
                )
            if owner is d.terminals.get(cid):
                return (
                    "terminal"
                    if owner.view.get("status") == "idle"
                    and owner.bracketed
                    and not owner.finished
                    else "busy"
                )
            if (
                not owner.input_ready.is_set()
                or not owner.input_open
                or owner.read_only
                or owner.pending
            ):
                return "busy"
            return "working" if owner.phase == "generating" else "stream"

    def wake(self, cid):
        if self.stop.is_set():
            return
        with self.lock(cid):
            if self.holds.get(cid, 0) > time.monotonic():
                return
            mode = self.pending_mode(cid)
            if mode == "busy":
                return
            batch = self.db.prepare(cid, working=mode == "working", now=self.clock())
            if not batch:
                return
            if self.holds.get(cid, 0) > time.monotonic():
                self.db.settle(batch, "failed")
                return
            self.send_batch(cid, mode, batch)

    def send_batch(self, cid, mode, batch):
        try:
            if mode == "terminal":
                t = self.desk.terminals[cid]
                with t.lock:
                    if t.view.get("status") != "idle":
                        self.db.settle(batch, "failed")
                        return
                    self.desk.terminal_send(
                        t, {"text": batch["body"]}, report=batch, idle_only=True
                    )
            else:
                chat = self.desk.store.chat(cid)
                self.desk._submit(
                    cid,
                    {
                        "text": batch["body"],
                        "model": chat["model"],
                        "effort": chat["effort"],
                        "supplement": True,
                    },
                    report=batch,
                )
        except (Problem, OSError, ValueError, KeyError):
            self.db.settle(batch, "failed")

    def loop(self):
        while not self.stop.is_set():
            try:
                now = self.clock()
                tracks = self.db.tracks()
                for l in tracks:
                    try:
                        self.refresh(l)
                    except OSError:
                        continue
                    if l["state"] == "running" and now - l["activity"] >= 30 * 60:
                        current = self.db.get(
                            "select activity,state from cx_threads where id=?",
                            (l["id"],),
                        )[0]
                        if (
                            current["activity"] == l["activity"]
                            and current["state"] == "running"
                        ):
                            self.db.record(
                                l["id"],
                                [
                                    {
                                        "key": "stalled:" + str(l["head"]),
                                        "turn": l["turn"],
                                        "ts": "",
                                        "kind": "stalled",
                                        "tier": 2,
                                        "title": LABELS["stalled"],
                                        "text": "30 分钟未收到进展",
                                        "data": {},
                                    }
                                ],
                                now=now,
                            )
                for row in self.db.get("select chat from cx_chats where enabled"):
                    self.wake(row["chat"])
                counts = self.pending_counts()
                if counts != self.pending_state:
                    self.pending_state = counts
                    self.desk.index_changed()
                if now - self.last_clean > 86400:
                    self.db.cleanup(now)
                    self.last_clean = now
            except (Problem, OSError, ValueError):
                pass
            self.ready.wait(2)
            self.ready.clear()
            self.stop.wait(0.18)

    def provider_cycle(self):
        names = self.bridge.discover()
        if not names:
            return False
        action = self.claim(names)
        if action:
            params = dict(action["arguments"])
            if action["thread"]:
                params["threadId"] = action["thread"]
            try:
                res = self.bridge.call(action["tool"], params)
                self.complete(
                    action["id"],
                    res.get("ok") is not False,
                    res.get("threadId") or res.get("id"),
                )
            except (OSError, ValueError):
                self.complete(action["id"], False)
        return True

    def poll_tools(self):
        # Long-polling is independent of user sends, filesystem tailing and delivery.
        while not self.stop.is_set():
            try:
                if self.bridge.discover():
                    for l in self.db.tracks():
                        if self.stop.is_set():
                            break
                        self.poll_one(l)
            except (OSError, Problem, ValueError, TypeError):
                pass
            self.stop.wait(3)

    def poll_one(self, l, timeout_ms=2000):
        names = self.bridge.discover()
        tid = l["id"]
        cursor = l["wait_cursor"]
        item = l["item_cursor"]
        if "read_thread" in names:
            page = self.bridge.call(
                "read_thread",
                {
                    "threadId": tid,
                    "itemCursor": item or None,
                    "includeOutputs": False,
                    "turnLimit": 2,
                },
            )
            nc = (
                (page.get("page") or {}).get("nextItemCursor")
                or page.get("itemCursor")
                or item
            )
            self.db.record(
                tid,
                list(projected(page)),
                item_cursor=nc,
                baseline=not item and not l["head"] and l["offset"] is None,
            )
        if "wait_threads" in names:
            info = self.bridge.call(
                "wait_threads",
                {
                    "threadIds": [tid],
                    "afterCursor": cursor or None,
                    "timeoutMs": min(120000, max(0, int(timeout_ms))),
                },
                min(120000, max(0, int(timeout_ms))) / 1000 + 4,
            )
            nc = info.get("nextCursor") or info.get("cursor") or cursor
        elif "read_thread" in names:
            info = page
            nc = cursor
        else:
            return
        items = info.get("threads") or [info]
        ev = []
        for x in items:
            if not isinstance(x, dict) or x.get("id", x.get("threadId", tid)) != tid:
                continue
            st = x.get("status")
            typ = (
                {
                    "completed": "task_complete",
                    "failed": "turn_failed",
                    "interrupted": "turn_aborted",
                    "needsAttention": "request_user_input",
                    "waiting": "request_user_input",
                    "waiting_for_approval": "exec_approval_request",
                }.get(st)
                if isinstance(st, str)
                else None
            )
            if typ and (x.get("turnId") or nc):
                e = public_event(
                    {
                        "type": "event_msg",
                        "payload": {"type": typ, "turn_id": x.get("turnId") or str(nc)},
                    }
                )
                if e:
                    ev.append(e)
        self.db.record(
            tid,
            ev,
            wait_cursor=nc,
            baseline=not cursor and not l["head"] and l["offset"] is None,
        )
        self.ready.set()
