"""Run one native CLI turn at a time; expose resumable, coalesced text snapshots."""

import json, os, re, subprocess, threading, time
from collections import deque
from app_version import VERSION
from engine import (
    HIDDEN,
    NATIVE_SLASH,
    WIN,
    Problem,
    Transcript,
    cc_switch_exe,
    cli_args,
    cli_info,
    cli_stdin,
    explain_error,
    kill_owned,
    parse_native_slash,
    RouteGuard,
    user_turn,
)
from folders import local_folder, choose_folder
from store import Store, uid
from references import prepare_references


class Job:
    def __init__(self, chat, mid):
        self.id = uid()
        self.chat = chat
        self.mid = mid
        self.rev = 0
        self.state = "running"
        self.text = ""
        self.note = ""
        self.model = ""
        self.proc = None
        self.stop_reason = None
        self.cond = threading.Condition()
        self.done = threading.Event()

    def snapshot(self, after=-1):
        with self.cond:
            if after == self.rev and self.state == "running":
                self.cond.wait_for(
                    lambda: self.rev != after or self.state != "running", 12
                )
            return dict(
                id=self.id,
                chat=self.chat,
                message=self.mid,
                rev=self.rev,
                state=self.state,
                text=self.text,
                note=self.note,
                model=self.model,
            )

    def publish(self, **changes):
        with self.cond:
            for k, v in changes.items():
                setattr(self, k, v)
            self.rev += 1
            self.cond.notify_all()

    def stop(self, reason):
        with self.cond:
            if self.state != "running":
                return
            self.stop_reason = self.stop_reason or reason
            p = self.proc
        kill_owned(p)


class Desk:
    def __init__(self, root):
        self.guard = RouteGuard()
        self.root = root
        self.workspace = root / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.store = Store(root / "history.sqlite3")
        self.lock = threading.RLock()
        self.jobs = {}
        self.active = None
        self.closing = False
        self.efforts, self.features = [], set()
        self.folder_lock = threading.Lock()
        self.cmd, self.version = cli_info(self.workspace, self.efforts, self.features)

    def health(self, refresh=False):
        if refresh:
            efforts, features = [], set()
            cmd, version = cli_info(self.workspace, efforts, features)
            with self.lock:
                self.cmd, self.version, self.efforts, self.features = cmd, version, efforts, features
        route = self.guard.check()
        return {
            **route,
            "ready": bool(self.cmd) and route["ready"],
            "cli": bool(self.cmd),
            "ccSwitch": bool(cc_switch_exe()),
            "version": self.version,
            "appVersion": VERSION,
            "efforts": list(self.efforts),
            "fork": "fork" in self.features,
            "slashCommands": [
                {"name": n, **config, "available": "slash" in self.features}
                for n, config in NATIVE_SLASH.items()
            ],
            "busy": (
                self.active.chat
                if self.active and self.active.state == "running"
                else None
            ),
        }

    def prefs(self, data):
        if not data or set(data) - {"defaultEffort", "lastProject"}:
            raise Problem("设置字段无效。")
        if "defaultEffort" in data and (
            not isinstance(data["defaultEffort"], str)
            or data["defaultEffort"] not in ("auto", *self.efforts)
        ):
            raise Problem("当前 CLI 不支持此默认思考深度。")
        return self.store.set_prefs(data)

    def add_project(self, path):
        return self.store.add_project(local_folder(path))

    def pick_project(self, pid=None):
        if not self.folder_lock.acquire(False):
            raise Problem("已有一个文件夹选择窗口。", 409)
        try:
            project = self.store.project(pid)
            path = choose_folder(project["path"] if project else None)
            return self.add_project(path) if path else None
        finally:
            self.folder_lock.release()

    def show_project(self, pid):
        project = self.store.project(pid)
        if not project or not WIN:
            raise Problem("仅支持在 Windows 中打开已绑定的项目文件夹。", 409)
        folder = local_folder(project["path"], bound=True)
        try:
            os.startfile(str(folder), "explore")
        except OSError:
            raise Problem("Windows 未能打开项目文件夹。", 409)

    def fork(self, cid, data):
        if set(data) - {"message"} or ("message" in data and not (
            isinstance(data["message"], str) and re.fullmatch(r"[0-9a-f-]{36}", data["message"])
        )):
            raise Problem("无效的分叉位置。")
        with self.lock:
            if "fork" not in self.features:
                raise Problem("当前 Claude Code 不支持原生分叉。请更新 CLI。", 412)
            return self.store.fork(cid, data.get("message"))

    def update_chat(self, cid, data):
        if "project" in data:
            raise Problem("已有对话不能迁移到其他项目。", 409)
        stop_active = data.pop("stopActive", False)
        if type(stop_active) is not bool or (stop_active and data.get("archived") is not True):
            raise Problem("无效的归档确认。")
        job = None
        with self.lock:
            running = self.active and self.active.chat == cid and self.active.state == "running"
            if running and data.get("archived") is True and not stop_active:
                raise Problem("这段会话正在生成，请明确确认停止并归档。", 409)
            self.store.update_chat(cid, data)
            if running and data.get("archived") is True:
                job = self.active
                job.stop("archive")
        if job:
            job.done.wait(7)  # _run publishes the terminal state under this desk lock.

    def context(self, cid):
        chat = self.store.chat(cid)
        project = self.store.project(chat["project"])
        return chat, (
            local_folder(project["path"], bound=True) if project else self.workspace
        )

    def detail(self, cid):
        with self.lock:
            r = self.store.detail(cid)
            j = (
                self.active
                if self.active
                and self.active.chat == cid
                and self.active.state == "running"
                else None
            )
            r["active"] = j.id if j else None
            if j:
                snap = j.snapshot()
                for m in r["messages"]:
                    if m["id"] == j.mid:
                        m["text"] = snap["text"]
            return r

    def submit(self, cid, data):
        text, names, prompt, model = user_turn(data)
        invocation = parse_native_slash(text)
        slash = invocation[0] if invocation else None
        if invocation:
            if names or data.get("quotedReferences", []) != [] or "inkharbor://" in text.lower():
                raise Problem("原生命令请单独运行，不能附带材料、内部链接或引用原文。")
            prompt = invocation[1]
        with self.lock:
            if self.closing:
                raise Problem("工作台正在退出。", 409)
            if self.active and self.active.state == "running":
                raise Problem("已有对话在生成，请先停止或等待它完成。", 409)
            chat, folder = self.context(cid)
            if chat["archived"]:
                raise Problem("该会话已归档；恢复后才能继续发送。", 409)
            if "project" in data and data["project"] != chat["project"]:
                raise Problem("已有对话不能更换项目，请在目标项目中新建对话。", 409)
            if slash:
                if "slash" not in self.features:
                    raise Problem("当前 Claude Code 不支持工作台的原生命令，请更新 CLI。", 412)
                if not chat["native"]:
                    raise Problem("请先在此会话中完成一次 Claude Code 回复，再运行原生命令。", 409)
            effort = data.get("effort", chat["effort"])
            if not isinstance(effort, str) or effort not in ("auto", *self.efforts):
                raise Problem("当前 CLI 不支持这种思考深度，请选「自动」或更新 CLI。")
            h = self.health()
            if not h["ready"]:
                raise Problem(h["note"] if h["cli"] else h["version"], 412)
            route = h["routeId"]
            if "expectedRoute" in data and data["expectedRoute"] != route:
                raise Problem(
                    "发送前 CLI 连接发生变化。请重新检测，确认当前供应商后再发送。", 409
                )
            if chat.get("route_key") and chat["route_key"] != route:
                raise Problem(
                    "这段对话绑定的是另一条 CLI 连接，不会把原历史发给新供应商。请切回原连接，或新建对话。",
                    409,
                )
            if (
                chat["native"]
                and not chat.get("route_key")
                and data.get("confirmLegacyRoute") != route
            ):
                raise Problem(
                    "旧版对话没有记录供应商。请先在界面确认此对话允许使用当前连接。",
                    409,
                )
            quotes = []
            if not slash:
                prompt, quotes = prepare_references(self.store, text, prompt, data, route)
            fork = None
            if not chat["native"] and chat.get("fork_native"):
                if "fork" not in self.features:
                    raise Problem("当前 Claude Code 不支持原生分叉。请更新 CLI。", 412)
                fork = (chat["fork_native"], chat["fork_anchor"])
            mid, native, resume = self.store.begin(
                cid, text, names, model, effort, route, quotes, slash=slash
            )
            j = Job(cid, mid)
            self.jobs[j.id] = j
            self.active = j
            if len(self.jobs) > 16:
                self.jobs.pop(next(iter(self.jobs)))
            args = cli_args(
                self.cmd,
                native,
                resume,
                model,
                effort,
                project=chat["project"] is not None,
                fork=fork,
                slash=slash,
            )
            threading.Thread(
                target=self._run, args=(j, args, prompt, native, folder, slash), daemon=True
            ).start()
            return j.id

    def job(self, rid):
        with self.lock:
            if rid not in self.jobs:
                raise Problem("任务已结束，请刷新对话历史。", 404)
            return self.jobs[rid]

    def remove(self, cid):
        with self.lock:
            if (
                self.active
                and self.active.chat == cid
                and self.active.state == "running"
            ):
                raise Problem("请先停止正在生成的对话。", 409)
            self.store.remove(cid)

    def shutdown(self):
        with self.lock:
            self.closing = True
            j = self.active
        if j and j.state == "running":
            j.stop("exit")
            j.done.wait(7)

    def _run(self, j, args, prompt, native, folder, slash=None):
        proc = None
        out = Transcript()
        err = deque(maxlen=20)
        state = "error"
        note = "Claude Code 未能完成本轮。"
        goodnative = None
        command_text = ""
        stderr_thread = None
        last_save = 0
        last_emit = 0

        def poll_deadline():
            if not j.done.wait(12 * 60):
                j.stop("timeout")

        def stderr_read():
            try:
                for b in proc.stderr:
                    err.append(b[:1600].decode("utf-8", "replace"))
            except (ValueError, OSError):
                pass

        try:
            # Explicit args, prompt over UTF-8 stdin; no shells, model SDKs or HTTP relays.
            child_env = {
                **os.environ,
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                "CLAUDE_CODE_MAX_RETRIES": "0",
                "CLAUDE_CODE_RETRY_WATCHDOG": "0",
                "CLAUDE_CODE_RESUME_INTERRUPTED_TURN": "0",
            }
            proc = subprocess.Popen(
                args,
                cwd=folder,
                env=child_env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=HIDDEN,
                start_new_session=not WIN,
            )
            with j.cond:
                j.proc = proc
                stopped = j.stop_reason
            if stopped:
                kill_owned(proc)
            threading.Thread(target=poll_deadline, daemon=True).start()
            stderr_thread = threading.Thread(target=stderr_read, daemon=True)
            stderr_thread.start()
            try:
                proc.stdin.write(cli_stdin(prompt, slash))
                proc.stdin.close()
            except (OSError, ValueError):
                pass
            for line in proc.stdout:
                try:
                    ev = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                out.feed(ev)
                t = time.monotonic()
                if (
                    not slash and not out.error
                    and t - last_emit >= 0.07
                    and (out.text != j.text or out.model != j.model)
                ):
                    j.publish(text=out.text, model=out.model)
                    last_emit = t
                    if t - last_save >= 1:
                        self.store.save(j.chat, j.mid, j.text, "running", "")
                        last_save = t
            code = proc.wait(timeout=8)
            stderr_thread.join(1)
            if out.error or code or out.result is None:
                diagnostics = out.error + " " + "".join(err)
                if "--fork-session" in args and any(p in diagnostics.lower() for p in (
                    "no message found", "unknown option", "no conversation found", "session not found",
                )):
                    note = "Claude Code 无法载入这条分叉的原生位置。没有回退到其他会话，也没有自动重试。"
                else:
                    note = explain_error(diagnostics, code)
            elif out.sid != native:
                note = "CLI 返回的会话编号不匹配，未绑定续聊。请新建对话。"
            elif slash:
                command_text, note = out.slash_result(slash)
                if not note:
                    # This is the same already-bound session. A synthetic
                    # command response is not an assistant checkpoint.
                    state = "done"
            elif not out.text.strip():
                note = "CLI 未返回可显示的文字，没有自动重试。"
            else:
                state = "done"
                note = ""
                goodnative = native
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            note = "CLI 启动或输出异常。请重新检测连接后再试。"
        finally:
            kill_owned(proc)
            if proc:
                try:
                    proc.wait(timeout=4)
                except subprocess.SubprocessError:
                    pass
                for s in (proc.stdin, proc.stdout, proc.stderr):
                    try:
                        s.close()
                    except (OSError, AttributeError):
                        pass
            with self.lock:
                if j.stop_reason:
                    state = "stopped"
                    goodnative = None
                    note = {
                        "user": "已停止。本轮可能只保存了部分回答。",
                        "archive": "已停止并归档，不会自动重发。",
                        "timeout": "已达到 12 分钟等待上限，未自动重试。",
                        "exit": "工作台已退出，未自动重发。",
                    }.get(j.stop_reason, "已停止。")
                    if "--fork-session" in args:
                        note += " 分叉尚未绑定，下一条消息仍以同一个原生位置为起点。"
                    elif "--session-id" in args:
                        note += " 尚未完成首轮，下一条消息会开启新的 CLI 上下文。"
                meta = out.metadata
                if slash:
                    txt = command_text if state == "done" else ""
                    meta["slash"] = slash
                else:
                    txt = out.text if not out.error else ""
                try:
                    self.store.save(j.chat, j.mid, txt, state, note, goodnative,
                                    out.anchor if goodnative else None, meta)
                finally:
                    j.publish(text=txt, state=state, note=note, model=out.model)
                    j.done.set()
