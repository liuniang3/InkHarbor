"""Run native CLI turns independently, with one writer per native session."""

import json, os, queue, re, subprocess, threading, time, traceback
from pathlib import Path
from diagnostics import clean
from collections import deque
from app_version import VERSION
from attachments import AttachmentError, MAX_TOTAL_BYTES, StagedAttachments, clipboard_attachments, decode_attachments
from cli_control import (
    CONTROL_ID, PERMISSION_NAME, approval_preview, init_payload, canonical_access,
    initialize, permission_reply, send_json,
)
from engine import (
    HIDDEN,
    EFFORTS,
    NATIVE_SLASH,
    WIN,
    Problem,
    ProcessTree,
    Transcript,
    cc_switch_exe,
    cli_args,
    cli_info,
    cli_stdin, cli_env,
    explain_error,
    kill_owned,
    parse_native_slash,
    RouteGuard,
    user_turn,
)
from native_models import model_catalogue, session_context
from metrics import model_id
from native_history import confirmed_turn, discover
from native_console import Console, native_status, attach_target, registration
from terminal_journal import TerminalJournal
from quota import Quota
from folders import local_folder, choose_folder
from skills_catalog import skill_profile, native_skill_entries
from store import Store, uid
from references import prepare_references
from output_files import OPEN_TYPES, OutputTracker, checked_file, reveal_file, snapshot as file_snapshot


# With open stdin Claude can start a notification turn after the task event.
# If it does not, send EOF when the stream has gone idle. This never kills a CLI.
NOTIFICATION_DRAIN_SECONDS = 1


class Job:
    def __init__(self, chat, mid, access="manual", route=None, index_changed=None):
        self.id = uid()
        self.chat = chat
        self.mid = mid
        self.rev = 0
        self.state = "running"
        self.phase = "generating"
        self.index_changed = index_changed or (lambda: None)
        self.text = ""
        self.note = ""
        self.model = ""
        self.meta = {}
        self.proc = None
        self.tree = None
        self.access = access
        self.route = route
        self.pending = {}
        self.accepting = True
        self.input_lock = threading.Lock()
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
                state=self.state, phase=self.phase,
                text=self.text,
                note=self.note,
                model=self.model, meta=self.meta,
                access=self.access,
                approvals=[entry[0] for entry in self.pending.values()],
            )

    def index(self):
        with self.cond:
            return {"id": self.id, "chat": self.chat, "phase": self.phase,
                    "approvals": [entry[0] for entry in self.pending.values()]}

    def approval_changed(self):
        self.publish()
        self.index_changed()

    def publish(self, **changes):
        with self.cond:
            moved = "phase" in changes and changes["phase"] != self.phase
            for k, v in changes.items():
                setattr(self, k, v)
            self.rev += 1
            self.cond.notify_all()
            if moved:
                self.index_changed()

    def write(self, frame):
        with self.input_lock:
            send_json(self.proc.stdin, frame)

    def close_input(self):
        with self.input_lock:
            if self.proc and self.proc.stdin:
                self.proc.stdin.close()

    def retire(self):
        with self.cond:
            self.accepting = False
            if self.pending:
                self.pending.clear()
                self.approval_changed()

    def control(self, event):
        request_id = event.get("request_id")
        if not isinstance(request_id, str) or not CONTROL_ID.fullmatch(request_id):
            return
        if event.get("type") == "control_cancel_request":
            with self.cond:
                for key, (_, rid, _) in tuple(self.pending.items()):
                    if rid == request_id:
                        self.pending.pop(key)
                        self.approval_changed()
                        break
            return
        req = event.get("request")
        if not isinstance(req, dict) or req.get("subtype") != "can_use_tool":
            self.write({"type": "control_response", "response": {
                "request_id": request_id, "subtype": "error", "error": "Unsupported control request",
            }})
            return
        tool, args = req.get("tool_name"), req.get("input")
        preview = approval_preview(tool, args)
        with self.cond:
            if any(item[1] == request_id for item in self.pending.values()):
                return
            if preview is not None and self.accepting and not self.stop_reason:
                key = uid()
                self.pending[key] = ({"id": key, "tool": tool, "input": preview,
                                      "at": time.time_ns() // 1_000_000}, request_id, args)
                self.approval_changed()
                return
        self.write(permission_reply(request_id, reason="工作台无法安全展示或授权此请求，已拒绝。", interrupt=True))

    def decide(self, key, decision, *, answers=None):
        if not isinstance(decision, str) or decision not in ("allow", "deny"):
            raise Problem("请选择仅允许此次或拒绝。")
        with self.cond:
            if not self.accepting or self.stop_reason or key not in self.pending:
                raise Problem("此授权请求已结束。", 409)
            item, rid, args = self.pending[key]
            if item["tool"] == "AskUserQuestion" and decision == "allow":
                questions = args.get("questions")
                names = [q.get("question") for q in questions if isinstance(q, dict)] if isinstance(questions, list) else []
                if not names or not all(isinstance(n, str) for n in names) or not isinstance(answers, dict) or set(answers) != set(names) or not all(isinstance(v, str) and v.strip() for v in answers.values()):
                    raise Problem("请先填写 CLI 提出的每个问题。")
                args = {**args, "answers": answers}
            elif answers is not None:
                raise Problem("此请求不接受附加答复。")
            self.pending.pop(key)
            self.approval_changed()
            try:
                self.write(permission_reply(rid, args if decision == "allow" else None))
            except (OSError, ValueError):
                raise Problem("此授权请求已结束。", 409) from None

    def stop(self, reason):
        with self.cond:
            if self.state != "running":
                return
            self.stop_reason = self.stop_reason or reason
            self.retire()
            tree = self.tree
        if tree:
            tree.terminate()


class Desk:
    def __init__(self, root):
        self.guard = RouteGuard()
        self.root = root
        self.workspace = root / "workspace"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.store = Store(root / "history.sqlite3")
        self.lock = threading.RLock()
        self.jobs = {}
        self.active = {}  # chat -> running Job
        self.terminals = {}  # chat -> most recent owned lease
        self.index_cond = threading.Condition()
        self.index_rev = 0
        self.scanned_known = False
        self.quota = Quota(root)
        self.closing = False
        self.efforts, self.features, self.permissions = [], set(), {}
        self.folder_lock = threading.Lock()
        self.clipboard_lock = threading.Lock()
        self.cmd, self.version = cli_info(self.workspace, self.efforts, self.features, self.permissions)

    def index_changed(self):
        # This condition is separate: a Job may signal while holding its lock.
        with self.index_cond:
            self.index_rev += 1
            self.index_cond.notify_all()

    def run_index(self, after=-1):
        with self.index_cond:
            if after == self.index_rev:
                self.index_cond.wait_for(lambda: after != self.index_rev, 12)
            rev = self.index_rev
        with self.lock:
            return {"rev": rev, "runs": [j.index() for j in self.active.values()],
                    "terminalChats": [t.chat for t in self.terminals.values() if not t.released]}

    def has_activity(self):
        with self.lock:
            return bool(self.active or any(not t.released for t in self.terminals.values()))

    def writer(self, cid, native):
        # Call under the desk lock, including the check/reservation at launch.
        for j in self.active.values():
            if j.chat == cid or native and j.native == native:
                return j
        for t in self.terminals.values():
            if not t.released and (t.chat == cid or native and t.native == native):
                return t
        return None

    def health(self, refresh=False):
        if refresh:
            efforts, features, permissions = [], set(), {}
            cmd, version = cli_info(self.workspace, efforts, features, permissions)
            with self.lock:
                self.cmd, self.version, self.efforts, self.features, self.permissions = cmd, version, efforts, features, permissions
        route = self.guard.check()
        index = self.run_index()
        first = next(iter(index["runs"]), {})
        return {
            **route,
            "ready": bool(self.cmd) and route["ready"],
            "cli": bool(self.cmd),
            "ccSwitch": bool(cc_switch_exe()),
            "version": self.version,
            "appVersion": VERSION,
            "efforts": list(self.efforts),
            "fork": "fork" in self.features,
            "permissionModes": list(self.permissions),
            "nativePermissionModes": dict(self.permissions),
            "fileClipboard": WIN,
            "skillsAvailable": "skills" in self.features,
            "activeRuns": [{k: j[k] for k in ("id", "chat", "phase")} for j in index["runs"]],
            "terminalChats": index["terminalChats"],
            # Legacy clients display one run. Current UI uses the run index.
            "activeRun": first.get("id"),
            "slashCommands": [
                {"name": n, **config, "available": "slash" in self.features}
                for n, config in NATIVE_SLASH.items()
            ],
            "terminalChat": next(iter(index["terminalChats"]), None),
            "busy": first.get("chat"),
        }

    def paste_files(self, data):
        remaining = data.get("remaining")
        if set(data) - {"count", "remaining"} or type(remaining) is not int or not 0 <= remaining <= MAX_TOTAL_BYTES:
            raise Problem("附件请求无效。")
        if not self.clipboard_lock.acquire(False):
            raise Problem("正在读取剪贴板。", 409)
        try:
            return {"files": clipboard_attachments(remaining)}
        except AttachmentError as exc:
            raise Problem(str(exc)) from None
        finally:
            self.clipboard_lock.release()

    def prefs(self, data):
        if not data or set(data) - {"defaultEffort", "lastProject", "fullAccessConfirmed", "detailsWidth"}:
            raise Problem("设置字段无效。")
        if "defaultEffort" in data and (
            not isinstance(data["defaultEffort"], str)
            or data["defaultEffort"] not in ("auto", *EFFORTS)
        ):
            raise Problem("当前 CLI 不支持此默认思考深度。")
        if "detailsWidth" in data and (type(data["detailsWidth"]) is not int or not 0 <= data["detailsWidth"] <= 1100):
            raise Problem("详情面板宽度无效。")
        if "fullAccessConfirmed" in data:
            if data["fullAccessConfirmed"] is not True:
                raise Problem("无效的完全访问确认。")
            data = {**data, "fullAccessConfirmed": "1"}
        return self.store.set_prefs(data)

    def add_project(self, path):
        project = self.store.add_project(local_folder(path))
        return {"project": project, "scan": self.refresh_project(project["id"])}

    def refresh_project(self, pid):
        project = self.store.project(pid, listed=True)
        folder = local_folder(project["path"], bound=True)
        with self.lock:
            skip = {j.native for j in self.active.values()}
            skip.update(t.native for t in self.terminals.values() if not t.released)

        def merge(project, sid, mark, title, rows):
            with self.lock:
                # Reading a large transcript must not block polling/stopping a live CLI.
                if self.closing or self.writer(None, sid):
                    return None
                return self.store.merge_native(project, sid, mark, title, rows)

        return discover(self.store, pid, folder, skip=skip, merge=merge)

    def refresh_known_projects(self):
        """Once per launch, after the first view is ready. Offline folders do not block the UI."""
        counts = {"added": 0, "updated": 0, "skipped": 0}
        with self.lock:
            if self.scanned_known:
                return counts
            self.scanned_known = True
            projects = self.store.projects()
        for project in projects:
            if self.closing:
                break
            try:
                result = self.refresh_project(project["id"])
                for key in counts:
                    counts[key] += result[key]
            except (OSError, Problem):
                counts["skipped"] += 1
        return counts

    def terminal_state(self, cid):
        with self.lock:
            chat, _ = self.context(cid)
            owner = self.writer(cid, chat["native"])
            if isinstance(owner, Job):
                return {"kind": "print", "status": "waiting" if owner.index()["approvals"] else owner.phase}
            if owner:
                return {"kind": "owned", "status": owner.view["status"], "sessionChanged": owner.view["sessionChanged"],
                        **({"lease": owner.id, **owner.dims} if owner.chat == cid else {})}
            ext = native_status(chat["native"])
            if ext:
                return {k: ext[k] for k in ("kind", "status")}
            return {"kind": "idle" if chat["native"] else "empty", "status": "idle"}

    def start_terminal(self, cid, data):
        with self.lock:
            if self.closing:
                raise Problem("工作台正在退出。", 409)
            chat, folder = self.context(cid)
            if self.writer(cid, chat["native"]):
                raise Problem("请先等待或停止当前回合。", 409)
            if not WIN or not self.cmd:
                raise Problem("需要 Windows 和 Claude Code。", 412)
            if chat["fork_native"] and not chat["native"]:
                raise Problem("请先在对话中发送一条消息以建立原生分叉。", 409)
            ext = native_status(chat["native"])
            if ext and ext["kind"] != "background":
                raise Problem("同一会话正在外部终端使用。", 409)
            mode = "attach" if ext else "resume" if chat["native"] else "new"
            native = chat["native"] or uid()
            route = self.guard.check()["routeId"]
            model = data.get("model", chat["model"])
            effort = data.get("effort", chat["effort"])
            access = data.get("access", "manual")
            if not model_id(model) or not isinstance(effort, str) or effort not in ("auto", *EFFORTS) or not isinstance(access, str) or not PERMISSION_NAME.fullmatch(access):
                raise Problem("无效的 CLI 启动选项。")
            access = canonical_access(access)
            if access == "bypassPermissions" and not self.store.preference("fullAccessConfirmed"):
                raise Problem("首次启用完全访问须确认。", 409)
            args = ["attach", attach_target(self.cmd, native, folder)] if ext else [
                "--resume" if chat["native"] else "--session-id", native,
                "--permission-mode", self.permissions.get(access, "default" if access == "manual" else access),
                *([] if model == "default" else ["--model", model]), *([] if effort == "auto" else ["--effort", effort]),
            ]
            journal = TerminalJournal(folder, native, route)
            term = Console(cid, route, [*self.cmd, *args], folder, mode, data)
            term.native, term.journal = native, journal
            term.writer_pid = ext["pid"] if ext else term.pid
            self.terminals[cid] = term
            self.index_changed()
            term.monitor = threading.Thread(target=self._watch_terminal, args=(term,), daemon=True)
            term.monitor.start()
            threading.Thread(target=term.pump, args=(self._terminal_done,), daemon=True).start()
            return {"lease": term.id, "mode": mode}

    def _terminal_tick(self, t, closing=False):
        reg = registration(t.writer_pid)
        switched = bool(reg and reg["native"] != t.native)
        status = reg["status"] if reg and not switched else "idle" if switched else "starting"
        if status == "idle" and not switched and (reg["statusAt"] == t.submitted_status
                    and time.monotonic() - t.submitted_at < .75):
            status = "busy"
        # Drain the original file even on /clear; don't mislabel the new session
        # (or /resume selection) as a turn in this chat.
        turns = t.journal.poll(status, closing=closing or switched, interrupted=t.interrupted)
        changes = self.store.save_terminal(t.chat, t.native, t.route, turns) if turns else ()
        t.update_view(changes, status=status, sessionChanged=switched, background=not switched and t.journal.has_background, done=closing)

    def _watch_terminal(self, t):
        while not t.monitor_end.wait(.2):
            self._terminal_tick(t)

    def _terminal_done(self, t):
        with t.finish_lock:
            if t.released:
                return
            t.monitor_end.set()
            t.monitor.join()
            self._terminal_tick(t, closing=True)
            with t.lock:
                for item in t.staged:
                    item.close()
                t.staged.clear()
            with self.lock:
                t.released = True
                self.index_changed()

    def terminal_material(self, t, data):
        try:
            materials = decode_attachments(data.get("files", []))
        except AttachmentError as exc:
            raise Problem(str(exc)) from None
        with t.lock:
            if t.finished or t.view["sessionChanged"]:
                raise Problem("终端已退出或切换会话。", 409)
            try:
                local = StagedAttachments(self.root, materials, paths_only=True)
            except AttachmentError as exc:
                raise Problem(str(exc)) from None
            t.staged.append(local)
            return {"paths": [b["text"] for b in local.blocks]}

    def terminal_lease(self, cid, lease):
        with self.lock:
            t = self.terminals.get(cid)
            if not t or t.id != lease:
                raise Problem("此终端连接已结束。", 404)
            return t

    def pick_project(self, pid=None):
        if not self.folder_lock.acquire(False):
            raise Problem("已有一个文件夹选择窗口。", 409)
        try:
            project = self.store.project(pid)
            path = choose_folder(project["path"] if project else None)
            return self.add_project(path) if path else {"project": None}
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

    def open_output(self, cid, mid, oid, action, confirm=False):
        if not WIN:
            raise Problem("此操作需要 Windows。", 409)
        relative = self.store.output(cid, mid, oid)
        _, folder = self.context(cid)
        checked = checked_file(folder, relative)
        if not checked:
            raise Problem("文件已移动、删除或不再位于当前项目的安全路径中。", 404)
        path, _ = checked
        suffix = path.suffix.lower() or "(none)"
        if action == "open" and suffix not in OPEN_TYPES and not self.store.preference("openType:" + suffix):
            if not confirm:
                raise Problem("确认后可用 Windows 默认程序打开此类型文件。", 409)
            self.store.set_prefs({"openType:" + suffix: "1"})
        try:
            if action == "open":
                os.startfile(str(path), "open")
            else:
                reveal_file(path)
        except OSError:
            raise Problem("Windows 未能完成操作，可能未安装此文件类型的默认应用。", 409) from None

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
            running = self.active.get(cid)
            if running and data.get("archived") is True and not stop_active:
                raise Problem("这段会话正在生成，请明确确认停止并归档。", 409)
            self.store.update_chat(cid, data)
            if running and data.get("archived") is True:
                job = running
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
            route = self.guard.check()["routeId"]
            r["routeChanged"] = bool(r["nativeReady"] and (not r["lastRoute"] or r["lastRoute"] != route))
            if r["nativeReady"]:
                folder = r["workspace"]["path"] if r["workspace"] else str(self.workspace)
                quoted = "'" + folder.replace("'", "''") + "'"
                r["resumeCommand"] = f"Set-Location -LiteralPath {quoted} -ErrorAction Stop; claude --resume {r['nativeId']}"

            j = self.active.get(cid)
            terminal = self.terminals.get(cid)
            r["terminalLease"] = terminal.id if terminal and not terminal.released else None
            r["active"] = j.id if j else None
            r["activeAccess"] = j.access if j else None
            if j:
                snap = j.snapshot()
                for m in r["messages"]:
                    if m["id"] == j.mid:
                        m["text"] = snap["text"]
                        m["meta"] = snap["meta"]
            return r

    def model_names(self, folder):
        return model_catalogue(self.cmd, folder)

    def models(self, data):
        if "project" not in data:
            raise Problem("模型目录请求无效。")
        project = self.store.project(data["project"])
        folder = local_folder(project["path"], bound=True) if project else self.workspace
        return {"models": self.model_names(folder)}

    def context_usage(self, cid, data):
        if set(data) - {"expectedRoute", "model", "confirmLegacyRoute"}:
            raise Problem("上下文请求无效。")
        chat, folder = self.context(cid)
        selection = data.get("model", chat["model"])
        if not model_id(selection):
            raise Problem("模型编号无效。")
        if not chat["native"]:
            raise Problem("此会话还没有原生记录。", 409)
        # This control query uses --no-session-persistence and submits no user turn.
        return session_context(self.cmd, folder, chat["native"], selection)

    def _discover_skills(self, folder, project):
        if "skills" not in self.features or not self.cmd:
            raise Problem("当前 Claude Code 不支持 Skills 列表，请更新 CLI。", 412)
        profile = skill_profile(folder, project)
        args = cli_args(self.cmd, uid(), False, "default", native_access=self.permissions.get("manual", "manual")) + [
            "--no-session-persistence", "--setting-sources", profile.sources,
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--settings", json.dumps(profile.settings),
            *([] if profile.local else ["--safe-mode"])]
        try:
            proc = subprocess.run(args, cwd=folder, env=cli_env(),
                                  input=(json.dumps(initialize()) + "\n").encode("utf-8"),
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  creationflags=HIDDEN, timeout=14)
            if proc.returncode != 0:
                raise ValueError()
            for row in proc.stdout.splitlines():
                try:
                    event = json.loads(row)
                except (ValueError, UnicodeError):
                    continue
                result = init_payload(event) if isinstance(event, dict) else None
                if result is not None and isinstance(result.get("commands"), list):
                    return profile, native_skill_entries(result, profile)
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            pass
        raise Problem("未能读取 Claude Code 的原生 Skills 列表，请重新检测 CLI。", 502)

    def skills_catalog(self, data):
        if "project" not in data or (data["project"] is not None and not isinstance(data["project"], str)):
            raise Problem("无效的 Skills 目录请求。")
        project = self.store.project(data["project"])
        folder = local_folder(project["path"], bound=True) if project else self.workspace
        profile, rows = self._discover_skills(folder, bool(project))
        return {"skills": list(rows.values()), "note": profile.note}

    def submit(self, cid, data):
        text, files, prompt, model = user_turn(data)
        names = [item.name for item in files]
        access = data.get("access", "manual")
        if not isinstance(access, str):
            raise Problem("工具权限选项无效。")
        access = canonical_access(access)
        skill = data.get("skill")
        invocation = parse_native_slash(text, skill)
        slash = invocation[0] if invocation and invocation[0] in NATIVE_SLASH and skill is None else None
        if invocation:
            prompt = invocation[1]
        with self.lock:
            if self.closing:
                raise Problem("工作台正在退出。", 409)
            chat, folder = self.context(cid)
            if self.writer(cid, chat["native"]) or native_status(chat["native"]):
                raise Problem("此原生会话正在使用。", 409)
            effort = data.get("effort", chat["effort"])
            if not isinstance(effort, str) or effort not in ("auto", *EFFORTS):
                raise Problem("思考深度无效。")
            if not PERMISSION_NAME.fullmatch(access):
                raise Problem("工具权限选项无效。")
            if access == "bypassPermissions" and not self.store.preference("fullAccessConfirmed"):
                if data.get("confirmFullAccess") is not True:
                    raise Problem("首次启用完全访问须确认。", 409)
                self.store.set_prefs({"fullAccessConfirmed": "1"})
            if not self.cmd:
                raise Problem(self.version, 412)
            route = self.guard.check()["routeId"]
            prompt, quotes, additions = prepare_references(self.store, text, prompt, data, self.workspace)
            fork = None
            if not chat["native"] and chat.get("fork_native"):
                fork = (chat["fork_native"], chat["fork_anchor"])
            try:
                staged = StagedAttachments(self.root, files)
            except AttachmentError as exc:
                raise Problem(str(exc)) from None
            if staged.folder:
                additions += [b['text'] for b in staged.blocks if b.get('type') == 'text' and
                              b.get('text', '').startswith('@"' + staged.folder.as_posix() + '/')]
            try:
                mid, native, resume = self.store.begin(
                    cid, text, names, model, effort, route, quotes, slash=slash,
                    skill=skill, access=access, additions=additions
                )
            except Exception:
                staged.close()
                raise
            j = Job(cid, mid, access, route, self.index_changed)
            j.native = native
            j.model_selection = model
            self.jobs[j.id] = j
            self.active[cid] = j
            # Keep recent completed runs for clients already polling them, never evict a live run.
            completed = [rid for rid, old in self.jobs.items() if old.done.is_set()]
            for rid in completed[:-32]:
                self.jobs.pop(rid)
            self.index_changed()
            args = cli_args(
                self.cmd,
                native,
                resume,
                model,
                effort,
                project=chat["project"] is not None,
                fork=fork,
                slash=slash,
                access=j.access, native_access=self.permissions.get(j.access, "default" if j.access == "manual" else j.access), literal_slash=not invocation and prompt.lstrip().startswith("/"),
                attachment_dir=staged.folder, stream_features=self.features,
            )
            threading.Thread(
                target=self._run, args=(j, args, prompt, native, folder, slash, skill, staged), daemon=True
            ).start()
            return j.id

    def job(self, rid):
        with self.lock:
            if rid not in self.jobs:
                raise Problem("任务已结束，请刷新对话历史。", 404)
            return self.jobs[rid]

    def approval(self, rid, key, decision, answers=None):
        j = self.job(rid)
        j.decide(key, decision, answers=answers)

    def remove(self, cid):
        with self.lock:
            if self.writer(cid, self.store.chat(cid)["native"]):
                raise Problem("请先停止此会话的任务或终端。", 409)
            self.store.remove(cid)
            self.terminals.pop(cid, None)

    def shutdown(self):
        with self.lock:
            self.closing = True
            jobs = list(self.active.values())
            terms = [t for t in self.terminals.values() if not t.released]
        for j in jobs:
            j.stop("exit")
        for t in terms:
            try:
                t.stop(graceful=True)
                self._terminal_done(t)
            except Problem:
                continue
        deadline = time.monotonic() + 7
        for j in jobs:
            j.done.wait(max(0, deadline - time.monotonic()))

    def _run(self, j, args, prompt, native, folder, slash=None, skill=None, staged=None):
        proc = tree = stderr_thread = drain = None
        out = Transcript(j.access)
        err = deque(maxlen=20)
        state, note, command_text = "error", "Claude Code 未完成。", ""
        goodnative = None
        last_save = last_emit = 0
        reader_done = threading.Event()
        frames = queue.Queue(256)
        phase = "generating"
        initialized = False
        main_in_flight = True
        user_id = None
        tracker = OutputTracker(folder, WIN and j.access != "plan")
        outputs = []
        blocks = staged.blocks if staged else ()

        def answer():
            if slash:
                return command_text or out.text
            return out.text or (out.skill_text() if out.forked_skill() else "")

        def run_metadata():
            meta = out.metadata
            if slash:
                meta["slash"] = slash
            if skill:
                meta["skill"] = skill
            meta["access"] = j.access
            meta["modelSelection"] = j.model_selection
            meta["metricRoute"] = j.route
            if out.result_count:
                meta["nativeResults"] = out.result_count
            if not main_in_flight:
                meta["activity"]["phase"] = "background" if out.activity.tasks else "finishing"
            if goodnative:
                meta["nativeSession"] = goodnative
            if outputs:
                meta["outputs"] = outputs
            return meta

        def stderr_tail():
            return clean("\n".join(list(err)[-5:]), 1600)

        def details(summary, code=None):
            diagnostic = out.error or stderr_tail()
            if diagnostic and diagnostic not in summary:
                summary += "\n" + diagnostic
            if out.error and (tail := stderr_tail()) and tail not in summary:
                summary += "\nstderr：" + tail
            if code:
                if f"退出码 {code}" not in summary:
                    summary += f"（退出码 {code}）"
            return summary

        def stderr_read():
            try:
                for b in proc.stderr:
                    err.append(clean(b.decode("utf-8", "replace"), 1600))
            except (ValueError, OSError):
                pass

        def eof_input():
            try:
                j.close_input()
            except (OSError, ValueError):
                pass  # The child may have closed its end already.

        def update_drain(typ, subtype, event, had_tasks):
            nonlocal drain, main_in_flight
            # A CLI notification can start another turn without a second user message.
            # Leave stdin available for that turn's permission prompts.
            followup = (
                typ in ("assistant", "stream_event") and not event.get("parent_tool_use_id")
                or typ == "system" and (subtype == "init" or subtype == "status" and event.get("status") == "requesting")
                or typ == "command_lifecycle" and event.get("state") == "started"
            )
            with j.cond:
                if followup:
                    main_in_flight = True
                if (followup or out.activity.tasks or typ == "result") and drain:
                    drain.cancel()
                    drain = None
                if typ == "result":
                    main_in_flight = False
                    if not out.activity.tasks and not j.pending:
                        eof_input()
                elif had_tasks and not out.activity.tasks and not main_in_flight:
                    # If no notification turn follows (older CLI/terminal task), EOF is
                    # just a one-turn input boundary, not a deadline for the process.
                    def quiet_eof():
                        with j.cond:
                            if drain is timer and not main_in_flight and not j.pending and not j.stop_reason:
                                eof_input()
                    timer = threading.Timer(NOTIFICATION_DRAIN_SECONDS, quiet_eof)
                    timer.daemon = True
                    drain = timer
                    timer.start()

        def emit_frame(force=False):
            nonlocal last_save, last_emit
            t = time.monotonic()
            if not force and t - last_emit < .12:
                return False
            live_text = "" if slash else answer()
            meta = run_metadata()
            if (live_text, out.model, meta, phase) != (j.text, j.model, j.meta, j.phase):
                j.publish(text=live_text, model=out.model, meta=meta, phase=phase)
                last_emit = t
                if force or t - last_save >= 1:
                    self.store.save(j.chat, j.mid, live_text, "running", "", goodnative, meta=meta)
                    last_save = t
            return True

        def read_frames():
            def put(line):
                while not reader_done.is_set():
                    try:
                        frames.put(line, timeout=.25)
                        return True
                    except queue.Full:
                        pass
                return False
            try:
                for line in proc.stdout:
                    if not put(line):
                        return
            finally:
                put(None)

        try:
            user_id = self.store.turn_user(j.chat, j.mid)
            j.publish(meta=run_metadata())
            if tracker.can_write:
                tracker.baseline = file_snapshot(folder)
            proc = subprocess.Popen(
                args, cwd=folder, env=cli_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, creationflags=HIDDEN, start_new_session=not WIN,
            )
            tree = ProcessTree(proc)
            with j.cond:
                j.tree, j.proc = tree, proc
                stopped = j.stop_reason
            if stopped:
                tree.terminate()
            stderr_thread = threading.Thread(target=stderr_read, daemon=True)
            stderr_thread.start()
            j.write(initialize())
            # A result is a turn boundary, not a process boundary. Drain to stdout EOF.
            threading.Thread(target=read_frames, daemon=True).start()
            dirty = False
            while True:
                try:
                    line = frames.get(timeout=.12 if dirty else None)
                except queue.Empty:
                    dirty = not emit_frame()
                    continue
                if line is None:
                    if dirty:
                        emit_frame(force=True)
                    break
                try:
                    ev = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(ev, dict):
                    continue
                init = init_payload(ev)
                if init is not None and not initialized:
                    if j.stop_reason:
                        break
                    with j.input_lock:
                        proc.stdin.write(cli_stdin(prompt, True, blocks, user_id=user_id))
                        proc.stdin.flush()
                    initialized = True
                    continue
                typ, subtype = ev.get("type"), ev.get("subtype")
                had_tasks = bool(out.activity.tasks)
                out.feed(ev)
                tracker.feed(ev)
                if typ in ("control_request", "control_cancel_request"):
                    j.control(ev)
                if typ == "result" and slash != "context" and out.init_sid == out.sid == native:
                    goodnative = native
                update_drain(typ, subtype, ev, had_tasks)
                phase = ("generating" if main_in_flight else
                         "background" if out.activity.tasks else "finishing")
                # Coalesce text and usage together; a lone usage event is still
                # published before the next token or tool event arrives.
                dirty = not emit_frame(force=typ == "result")
            eof_input()
            code = proc.wait()  # A quiet CLI is still stoppable; no implicit process-tree kill.
            stderr_thread.join(0.3)
            if out.error or code or out.result is None:
                diagnostics = out.error + " " + stderr_tail()
                if "--fork-session" in args and any(p in diagnostics.lower() for p in (
                    "no message found", "unknown option", "no conversation found", "session not found",
                )):
                    note = "Claude Code 找不到这个分叉位置。"
                else:
                    note = explain_error(diagnostics, code)
                note = details(note, code)
            elif out.sid != native or out.init_sid != native:
                note = "CLI 返回的会话编号不匹配。"
            elif slash:
                command_text, note = out.slash_result(slash)
                if not note:
                    state = "done"
            else:
                state, note = "done", ""
                outputs = tracker.finish(answer()) if tracker.can_write else []
                if out.forked_skill():
                    out.anchor = None  # Child output is not a main-session checkpoint.
        except Exception as exc:
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            where = f"{Path(frame.filename).name}:{frame.lineno} {frame.name}"
            note = details(f"CLI 处理异常（{type(exc).__name__}，{where}）。", proc.poll() if proc else None)
        finally:
            reader_done.set()
            with j.cond:
                if drain:
                    drain.cancel()
                j.retire()
            if proc and proc.poll() is None:
                # Only an explicit stop or broken host transport reaches this branch.
                if tree:
                    tree.terminate()
                else:
                    kill_owned(proc)
                proc.wait()
            if tree:
                tree.close()
            if proc:
                eof_input()
                proc.stdout.close()
                if stderr_thread is None or not stderr_thread.is_alive():
                    proc.stderr.close()
            # The authoritative init+result pair bypasses JSONL heuristics completely.
            # For an interrupted stream, bind only when our exact user turn was saved.
            if (slash != "context" and out.result is None and initialized and out.init_sid == native
                    and user_id and confirmed_turn(folder, native, user_id)):
                goodnative = native
            if staged:
                staged.close()
            with self.lock:
                if j.stop_reason:
                    state, outputs = "stopped", []
                    note = {"archive": "已停止并归档。", "exit": "已停止并退出工作台。"}.get(j.stop_reason, "已停止，已收到的回复已保留。")
                    note = details(note)
                if slash != "context" and state != "done":
                    if goodnative:
                        note += "\n下条消息将接续原生会话。"
                    elif "--fork-session" in args:
                        note += "\n下条消息将从原位置分叉。"
                    elif "--session-id" in args:
                        note += "\n未确认原生记录；下条消息将开启新上下文。"
                out.activity.finish(stopped=bool(j.stop_reason))
                txt, meta = answer(), run_metadata()
                meta["activity"].pop("phase", None)
                try:
                    if goodnative:
                        self.store.mark_user_native(user_id, native)
                    self.store.save(j.chat, j.mid, txt, state, note, goodnative,
                                    out.anchor if goodnative else None, meta)
                finally:
                    j.publish(text=txt, state=state, note=note, model=out.model, meta=meta)
                    j.done.set()
                    if self.active.get(j.chat) is j:
                        del self.active[j.chat]
                        self.index_changed()
