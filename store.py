"""Local UI history. CLI alone owns the native conversation transcript."""

import os
import json, sqlite3, threading, time, uuid
from engine import Problem
from references import LINKS


PERSONAL_COLLAPSED = "sidebar.personalCollapsed"


def uid():
    return str(uuid.uuid4())


def now():
    return int(time.time() * 1000)


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.executescript("""PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY,title TEXT NOT NULL,updated INTEGER NOT NULL,native TEXT,model TEXT NOT NULL DEFAULT 'default');
            CREATE TABLE IF NOT EXISTS messages(seq INTEGER PRIMARY KEY,id TEXT UNIQUE NOT NULL,chat TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,role TEXT NOT NULL,text TEXT NOT NULL,files TEXT NOT NULL,state TEXT NOT NULL,note TEXT NOT NULL,created INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS by_chat ON messages(chat,seq);""")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,path TEXT NOT NULL,pathkey TEXT NOT NULL UNIQUE,updated INTEGER NOT NULL)"
            )
            self.db.execute(
                "create table if not exists prefs (key text primary key, val text)"
            )
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS sidebar_projects(
                    project TEXT PRIMARY KEY NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    pinned_at INTEGER,
                    collapsed INTEGER NOT NULL CHECK (collapsed IN (0,1))
                );
                CREATE TABLE IF NOT EXISTS sidebar_chats(
                    chat TEXT PRIMARY KEY NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                    pinned_at INTEGER NOT NULL
                );
            """)
            if "quotes" not in {r[1] for r in self.db.execute("pragma table_info(messages)")}:
                self.db.execute("ALTER TABLE messages ADD COLUMN quotes TEXT NOT NULL DEFAULT '[]'")
            columns = {r[1] for r in self.db.execute("pragma table_info(chats)")}
            if "route_key" not in columns:
                self.db.execute("ALTER TABLE chats ADD COLUMN route_key TEXT")
            if "project" not in columns:
                self.db.execute(
                    "ALTER TABLE chats ADD COLUMN project TEXT REFERENCES projects(id)"
                )
            if "effort" not in columns:
                self.db.execute(
                    "ALTER TABLE chats ADD COLUMN effort TEXT NOT NULL DEFAULT 'auto'"
                )
            self.db.execute(
                "UPDATE messages SET state='stopped',note='工作台上次退出，未自动重发本轮。' WHERE state='running'"
            )

    def rows(self):
        with self.lock:
            return [
                dict(r)
                for r in self.db.execute(
                    "select id,title,updated,model,project,effort from chats order by updated desc,rowid desc"
                )
            ]

    def prefs(self):
        with self.lock:
            return {
                "defaultEffort": "auto",
                "lastProject": None,
                **dict(self.db.execute(
                    "select key,val from prefs where key in ('defaultEffort', 'lastProject')"
                ).fetchall()),
            }

    def set_prefs(self, data):
        with self.lock, self.db:
            if "lastProject" in data:
                self.project(data["lastProject"])
            self.db.executemany(
                "insert into prefs(key,val) values(?,?) on conflict(key) do update set val=excluded.val",
                data.items(),
            )
            return self.prefs()

    def sidebar(self):
        # Kept separate from history so polling and chat order do not overwrite sidebar state.
        with self.lock:
            return {
                "projects": {
                    pid: {"pinnedAt": pinned_at, "collapsed": bool(collapsed)}
                    for pid, pinned_at, collapsed in self.db.execute(
                        "select project,pinned_at,collapsed from sidebar_projects"
                    )
                },
                "chats": dict(self.db.execute("select chat,pinned_at from sidebar_chats").fetchall()),
                "personalCollapsed": self.db.execute(
                    "select 1 from prefs where key=? and val='1'", (PERSONAL_COLLAPSED,)
                ).fetchone() is not None,
            }

    def update_sidebar(self, group, ident, data):
        allowed = {
            "projects": {"pinned", "collapsed"},
            "chats": {"pinned"},
            "personal": {"collapsed"},
        }[group]
        if not data or set(data) - allowed or any(type(v) is not bool for v in data.values()):
            raise Problem("侧边栏设置无效。")
        with self.lock, self.db:
            if group == "personal":
                collapsed = data["collapsed"]
                if collapsed:
                    self.db.execute("insert or replace into prefs(key,val) values(?, '1')", (PERSONAL_COLLAPSED,))
                else:
                    self.db.execute("delete from prefs where key=?", (PERSONAL_COLLAPSED,))
                return {"collapsed": collapsed}
            if group == "chats":
                self.chat(ident)
                if not data["pinned"]:
                    self.db.execute("delete from sidebar_chats where chat=?", (ident,))
                    return {"pinnedAt": None}
                self.db.execute(
                    "insert into sidebar_chats(chat,pinned_at) values(?,?) on conflict(chat) do nothing",
                    (ident, now()),
                )
                stamp = self.db.execute("select pinned_at from sidebar_chats where chat=?", (ident,)).fetchone()[0]
                return {"pinnedAt": stamp}

            self.project(ident)
            row = self.db.execute("select pinned_at,collapsed from sidebar_projects where project=?", (ident,)).fetchone()
            pinned_at, collapsed = row if row else (None, False)
            if "pinned" in data:
                pinned_at = (pinned_at if pinned_at is not None else now()) if data["pinned"] else None
            collapsed = data.get("collapsed", bool(collapsed))
            if pinned_at is None and not collapsed:
                self.db.execute("delete from sidebar_projects where project=?", (ident,))
            else:
                self.db.execute(
                    "insert into sidebar_projects(project,pinned_at,collapsed) values(?,?,?) "
                    "on conflict(project) do update set pinned_at=excluded.pinned_at,collapsed=excluded.collapsed",
                    (ident, pinned_at, int(collapsed)),
                )
            return {"pinnedAt": pinned_at, "collapsed": collapsed}

    def projects(self):
        with self.lock:
            return [
                dict(r)
                for r in self.db.execute(
                    "select id,name,path from projects order by updated desc,rowid desc"
                )
            ]

    def add_project(self, path):
        key = os.path.normcase(str(path))
        ident = uid()
        with self.lock, self.db:
            self.db.execute(
                "insert into projects(id,name,path,pathkey,updated) values(?,?,?,?,?) on conflict(pathkey) do update set updated=excluded.updated",
                (ident, path.name, str(path), key, now()),
            )
            return dict(
                self.db.execute(
                    "select id,name,path from projects where pathkey=?", (key,)
                ).fetchone()
            )

    def project(self, pid):
        if pid is None:
            return None
        if not isinstance(pid, str):
            raise Problem("项目编号无效。")
        with self.lock:
            row = self.db.execute(
                "select id,name,path from projects where id=?", (pid,)
            ).fetchone()
            if not row:
                raise Problem("没有这个项目，请重新选择文件夹。", 404)
            return dict(row)

    def create(self, project=None):
        cid = uid()
        with self.lock, self.db:
            self.project(project)
            self.db.execute(
                "insert into chats(id,title,updated,project,effort) values(?,?,?,?,?)",
                (cid, "新对话", now(), project, self.prefs()["defaultEffort"]),
            )
        return cid

    def chat(self, cid):
        with self.lock:
            r = self.db.execute("select * from chats where id=?", (cid,)).fetchone()
        if not r:
            raise Problem("这段对话不存在。", 404)
        return dict(r)

    def detail(self, cid):
        with self.lock:
            r = self.chat(cid)
            r["needsRouteConfirmation"] = bool(
                r.pop("native") and not r.get("route_key")
            )
            r.pop("route_key", None)
            r["messages"] = []
            for m in self.db.execute(
                "select id,role,text,files,state,note,created,quotes from messages where chat=? order by seq",
                (cid,),
            ):
                d = dict(m)
                d["files"] = json.loads(d["files"])
                d["quotes"] = json.loads(d["quotes"])
                r["messages"].append(d)
            return r

    def reference(self, cid, mid):
        with self.lock:
            r = self.db.execute(
                "select m.id,m.role,m.text,m.state,c.title from messages m join chats c on c.id=m.chat where m.chat=? and m.id=?",
                (cid, mid),
            ).fetchone()
            if not r:
                raise Problem("找不到引用的消息。原会话可能已删除，或不在这份本机历史中。", 404)
            if r["state"] == "running" or not r["text"].strip():
                raise Problem("这条消息还没有可以引用的稳定正文。", 409)
            return {"id": r["id"], "title": r["title"], "role": r["role"],
                    "text": r["text"].replace("\r\n", "\n").replace("\r", "\n")}

    def begin(self, cid, text, names, model, effort="auto", route=None, quotes=()):
        mid = uid()
        stamp = now()
        with self.lock, self.db:
            chat = self.chat(cid)
            native = chat["native"]
            title = chat["title"]
            if (
                not self.db.execute(
                    "select 1 from messages where chat=? limit 1", (cid,)
                ).fetchone()
                and title == "新对话"
            ):
                title = " ".join(LINKS.sub("引用消息", text).split())[:28]
            self.db.execute(
                "update chats set updated=?,title=?,model=?,effort=?,route_key=COALESCE(route_key,?) where id=?",
                (stamp, title, model, effort, route, cid),
            )
            self.db.executemany(
                "insert into messages(id,chat,role,text,files,state,note,created,quotes) values(?,?,?,?,?,?,?,?,?)",
                [
                    (
                        uid(),
                        cid,
                        "user",
                        text,
                        json.dumps(names, ensure_ascii=False),
                        "done",
                        "",
                        stamp,
                        json.dumps(quotes),
                    ),
                    (mid, cid, "assistant", "", "[]", "running", "", stamp, "[]"),
                ],
            )
        return mid, native or uid(), bool(native)

    def save(self, cid, mid, text, state, note, native=None):
        with self.lock, self.db:
            self.db.execute(
                "update messages set text=?,state=?,note=? where id=?",
                (text, state, note, mid),
            )
            if native:
                self.db.execute("update chats set native=? where id=?", (native, cid))

    def rename(self, cid, title):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 60:
            raise Problem("标题须为 1–60 个字符。")
        with self.lock, self.db:
            self.chat(cid)
            self.db.execute("update chats set title=? where id=?", (title.strip(), cid))

    def remove(self, cid):
        with self.lock, self.db:
            self.chat(cid)
            self.db.execute("delete from chats where id=?", (cid,))
