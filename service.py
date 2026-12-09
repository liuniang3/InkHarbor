"""Run one native CLI turn at a time; expose resumable, coalesced text snapshots."""

import json, os, re, subprocess, threading, time, traceback
from pathlib import Path
from diagnostics import clean
from collections import deque
from app_version import VERSION
from attachments import AttachmentError, MAX_FILES, MAX_TOTAL_BYTES, StagedAttachments, clipboard_attachments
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
from native_console import Console, native_status, attach_target
from quota import Quota
from folders import local_folder, choose_folder
from skills_catalog import skill_profile, native_skill_entries
from store import Store, uid
from references import prepare_references
from output_files import OPEN_TYPES, OutputTracker, checked_file, reveal_file, snapshot as file_snapshot


IDLE_SECONDS = 10 * 60
RESULT_EXIT_GRACE = 2


class Job:
    def __init__(self, chat, mid, access="manual", route=None):
        self.id = uid()
        self.chat = chat
        self.mid = mid
        self.rev = 0
        self.state = "running"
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
                state=self.state,
                text=self.text,
                note=self.note,
                model=self.model, meta=self.meta,
                access=self.access,
                approvals=[entry[0] for entry in self.pending.values()],
            )

    def publish(self, **changes):
        with self.cond:
            for k, v in changes.items():
                setattr(self, k, v)
            self.rev += 1
            self.cond.notify_all()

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
                self.publish()

    def control(self, event):
        request_id = event.get("request_id")
        if not isinstance(request_id, str) or not CONTROL_ID.fullmatch(request_id):
            return
        if event.get("type") == "control_cancel_request":
            with self.cond:
                for key, (_, rid, _) in tuple(self.pending.items()):
                    if rid == request_id:
                        self.pending.pop(key)
                        self.publish()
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
                self.pending[key] = ({"id": key, "tool": tool, "input": preview}, request_id, args)
                self.publish()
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
                if not names or not all(isinstance(n, str) for n in names) or not isinstance(answers, dict) or set(answers) != set(names) or not all(isinstance(v, str) and v.strip() and len(v) <= 8000 for v in answers.values()):
                    raise Problem("请先填写 CLI 提出的每个问题。")
                args = {**args, "answers": answers}
            elif answers is not None:
                raise Problem("此请求不接受附加答复。")
            self.pending.pop(key)
            self.publish()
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
        self.active = None
        self.terminal = None
        self.scanned_known = False
        self.quota = Quota(root)
        self.closing = False
        self.efforts, self.features, self.permissions = [], set(), {}
        self.folder_lock = threading.Lock()
        self.clipboard_lock = threading.Lock()
        self.cmd, self.version = cli_info(self.workspace, self.efforts, self.features, self.permissions)

    def health(self, refresh=False):
        if refresh:
            efforts, features, permissions = [], set(), {}
            cmd, version = cli_info(self.workspace, efforts, features, permissions)
            with self.lock:
                self.cmd, self.version, self.efforts, self.features, self.permissions = cmd, version, efforts, features, permissions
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
            "permissionModes": list(self.permissions),
            "nativePermissionModes": dict(self.permissions),
            "fileClipboard": WIN,
            "skillsAvailable": "skills" in self.features,
            "activeRun": self.active.id if self.active and self.active.state == "running" else None,
            "slashCommands": [
                {"name": n, **config, "available": "slash" in self.features}
                for n, config in NATIVE_SLASH.items()
            ],
            "terminalChat": self.terminal.chat if self.terminal and not self.terminal.released else None,
            "busy": (
                self.active.chat
                if self.active and self.active.state == "running"
                else None
            ),
        }

    def paste_files(self, data):
        count, remaining = data.get("count"), data.get("remaining")
        if set(data) != {"count", "remaining"} or type(count) is not int or not 0 <= count <= MAX_FILES or type(remaining) is not int or not 0 <= remaining <= MAX_TOTAL_BYTES:
            raise Problem("附件请求无效。")
        if not self.clipboard_lock.acquire(False):
            raise Problem("正在读取剪贴板。", 409)
        try:
            return {"files": clipboard_attachments(MAX_FILES - count, remaining)}
        except AttachmentError as exc:
            raise Problem(str(exc)) from None
        finally:
            self.clipboard_lock.release()

    def prefs(self, data):
        if not data or set(data) - {"defaultEffort", "lastProject", "fullAccessConfirmed"}:
            raise Problem("设置字段无效。")
        if "defaultEffort" in data and (
            not isinstance(data["defaultEffort"], str)
            or data["defaultEffort"] not in ("auto", *EFFORTS)
        ):
            raise Problem("当前 CLI 不支持此默认思考深度。")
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
            skip = set()
            if self.active and self.active.state == "running":
                skip.add(self.active.native)
            if self.terminal and not self.terminal.released:
                skip.add(self.store.chat(self.terminal.chat)["native"])

        def merge(project, sid, mark, title, rows):
            with self.lock:
                # Reading a large transcript must not block polling / stopping a live CLI.
                if (
                    self.closing
                    or self.active
                    and self.active.state == "running"
                    and self.active.native == sid
                ):
                    return None
                if (
                    self.terminal
                    and not self.terminal.released
                    and self.store.chat(self.terminal.chat)["native"] == sid
                ):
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
            chat, folder = self.context(cid)
            t = self.terminal
            if (
                self.active
                and self.active.chat == cid
                and self.active.state == "running"
            ):
                return {
                    "kind": "print",
                    "status": "waiting" if self.active.pending else "running",
                }
            ext = native_status(chat["native"], folder)
            if t and not t.released and t.chat == cid:
                return {"kind": "owned", "status": (ext or {}).get("status", "running")}
            if ext:
                return ext
            return {"kind": "idle" if chat["native"] else "empty", "status": "idle"}

    def start_terminal(self, cid, data):
        with self.lock:
            if (
                self.closing
                or self.active
                and self.active.state == "running"
                or self.terminal
                and not self.terminal.released
            ):
                raise Problem("已有任务或终端在运行，请先结束它。", 409)
            chat, folder = self.context(cid)
            route = self.guard.check()["routeId"]
            if not WIN or not self.cmd or not chat["native"]:
                raise Problem("需要可恢复的原生会话及 Claude Code。", 412)
            ext = native_status(chat["native"], folder)
            if ext and ext["kind"] != "background":
                raise Problem("此会话正在其他前台终端使用，不能同时接管。", 409)
            mode = "attach" if ext else "resume"
            args = (
                ["attach", attach_target(self.cmd, chat["native"], folder)]
                if ext
                else [
                    "--resume",
                    chat["native"],
                ]
            )
            term = Console(cid, route, [*self.cmd, *args], folder, mode, data)
            self.terminal = term
            if chat["route_key"] != route:
                with self.store.lock, self.store.db:
                    self.store.db.execute(
                        "update chats set route_key=? where id=?", (route, cid)
                    )
            threading.Thread(
                target=term.pump, args=(self._terminal_done,), daemon=True
            ).start()
            return {"lease": term.id, "mode": mode}

    def _terminal_done(self, t):
        with self.lock:
            if t.released:
                return
            try:
                chat, folder = self.context(t.chat)
                if not chat["archived"]:
                    discover(self.store, chat["project"], folder, only=chat["native"])
            except (Problem, OSError):
                pass
            finally:
                t.released = True

    def terminal_lease(self, cid, lease):
        with self.lock:
            t = self.terminal
            if not t or t.id != lease or t.chat != cid:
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
            if data.get('archived') and self.terminal and self.terminal.chat==cid and not self.terminal.released:raise Problem('请先退出原生终端再归档。',409)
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
            route = self.guard.check()["routeId"]
            r["routeChanged"] = bool(r["nativeReady"] and (not r["lastRoute"] or r["lastRoute"] != route))
            if r["nativeReady"]:
                folder = r["workspace"]["path"] if r["workspace"] else str(self.workspace)
                quoted = "'" + folder.replace("'", "''") + "'"
                r["resumeCommand"] = f"Set-Location -LiteralPath {quoted} -ErrorAction Stop; claude --resume {r['nativeId']}"

            j = (
                self.active
                if self.active
                and self.active.chat == cid
                and self.active.state == "running"
                else None
            )
            r["active"] = j.id if j else None
            r["activeAccess"] = j.access if j else None
            if j:
                snap = j.snapshot()
                for m in r["messages"]:
                    if m["id"] == j.mid:
                        m["text"] = snap["text"]
                        m["meta"].update(snap["meta"])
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
            if self.active and self.active.state == "running":
                raise Problem("已有对话在生成，请先停止或等待它完成。", 409)
            chat, folder = self.context(cid)
            if self.terminal and not self.terminal.released or native_status(chat['native'],folder):
                raise Problem('原生终端占用会话；请先结束终端，不会重复发送。',409)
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
            j = Job(cid, mid, access, route)
            j.native = native
            j.model_selection = model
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
                access=j.access, native_access=self.permissions.get(j.access, "default" if j.access == "manual" else j.access), literal_slash=not invocation and prompt.lstrip().startswith("/"),
                attachment_dir=staged.folder,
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
            if (
                self.active
                and self.active.chat == cid
                and self.active.state == "running"
            ):
                raise Problem("请先停止正在生成的对话。", 409)
            if self.terminal and self.terminal.chat==cid and not self.terminal.released:raise Problem("请先退出原生终端。",409)
            self.store.remove(cid)

    def shutdown(self):
        with self.lock:
            self.closing = True
            j,t = self.active,self.terminal
        if t and not t.released:
            t.stop(); self._terminal_done(t)
        if j and j.state == "running":
            j.stop("exit")
            j.done.wait(7)

    def _run(self, j, args, prompt, native, folder, slash=None, skill=None, staged=None):
        proc = None
        out = Transcript(j.access)
        err = deque(maxlen=20)
        state = "error"
        note = "Claude Code 未能完成本轮。"
        goodnative = None
        command_text = ""
        stderr_thread = None
        last_save = 0
        last_emit = 0
        initialized = False
        user_id = self.store.turn_user(j.chat, j.mid)
        last_probe = 0
        last_event = time.monotonic()
        tracker = OutputTracker(folder, WIN and j.access != "plan")
        outputs = []
        blocks = staged.blocks if staged else ()

        def run_metadata():
            meta = out.metadata
            if slash:
                meta["slash"] = slash
            if skill:
                meta["skill"] = skill
            meta["access"] = j.access
            meta["modelSelection"] = j.model_selection
            if goodnative:
                meta["nativeSession"] = goodnative
            if outputs:
                meta["outputs"] = outputs
            return meta

        def poll_deadline():
            nonlocal last_event
            while not j.done.wait(min(1, IDLE_SECONDS / 4)):
                with j.cond:
                    if j.pending:
                        last_event = time.monotonic()
                    expired = j.accepting and time.monotonic() - last_event >= IDLE_SECONDS
                    if expired and not j.stop_reason:
                        # Mark it while holding the same lock as the event clock.
                        j.stop_reason = "timeout"
                    else:
                        expired = False
                if expired:
                    j.stop("timeout")
                    return

        def verify_native():
            nonlocal goodnative
            if not goodnative and slash != "context" and initialized and out.init_sid == native and user_id:
                if confirmed_turn(folder, native, user_id):
                    goodnative = native

        def stderr_tail():
            return clean("\n".join(list(err)[-5:]), 1600)

        def details(note, code=None):
            if out.error:
                note += "\nCLI：" + out.error
            if code is not None:
                note += f"\nCLI 退出码：{code}"
            if tail := stderr_tail():
                note += "\nstderr：\n" + tail
            return note

        def stderr_read():
            try:
                for b in proc.stderr:
                    err.append(clean(b.decode("utf-8", "replace"), 1600))
            except (ValueError, OSError):
                pass

        try:
            j.publish(meta=run_metadata())
            # Explicit args, prompt over UTF-8 stdin; no shells, model SDKs or HTTP relays.
            child_env = cli_env()
            if tracker.can_write:
                tracker.baseline = file_snapshot(folder)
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
            tree = ProcessTree(proc)
            with j.cond:
                j.tree = tree
                j.proc = proc
                stopped = j.stop_reason
            if stopped:
                tree.terminate()
            threading.Thread(target=poll_deadline, daemon=True).start()
            stderr_thread = threading.Thread(target=stderr_read, daemon=True)
            stderr_thread.start()
            j.write(initialize())
            for line in proc.stdout:
                try:
                    ev = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(ev, dict):
                    continue
                with j.cond:
                    last_event = time.monotonic()
                init = init_payload(ev)
                if init is not None and not initialized:
                    if j.stop_reason:
                        break
                    with j.input_lock:
                        proc.stdin.write(cli_stdin(prompt, True, blocks, user_id=user_id))
                        proc.stdin.flush()
                    initialized = True
                    continue
                if ev.get("type") in ("control_request", "control_cancel_request"):
                    j.control(ev)
                out.feed(ev)
                tracker.feed(ev)
                t = time.monotonic()
                if t - last_probe >= 1:
                    verify_native()
                    last_probe = t
                if ev.get("type") == "result":
                    j.retire()
                    try:
                        j.close_input()
                    except (OSError, ValueError):
                        pass  # The result can race the CLI closing its end.
                    break
                live_text = "" if slash else out.text
                urgent = ev.get("type") != "stream_event" or not j.text and bool(live_text)
                if (urgent or t - last_emit >= 0.07) and (live_text != j.text or out.model != j.model or run_metadata() != j.meta):
                    j.publish(text=live_text, model=out.model, meta=run_metadata())
                    last_emit = t
                    if t - last_save >= 1:
                        self.store.save(j.chat, j.mid, j.text, "running", "", goodnative, meta=run_metadata())
                        last_save = t
            try:
                code = proc.wait(timeout=RESULT_EXIT_GRACE)
            except subprocess.TimeoutExpired:
                if out.result is None and not j.stop_reason:
                    raise
                # A terminal stream frame is authoritative; a background task
                # can still keep the process open. Do not classify our kill as CLI failure.
                tree.terminate()
                proc.wait(timeout=5)
                code = None
            stderr_thread.join(0.3)
            if out.error or code or out.result is None:
                diagnostics = out.error + " " + stderr_tail()
                if "--fork-session" in args and any(p in diagnostics.lower() for p in (
                    "no message found", "unknown option", "no conversation found", "session not found",
                )):
                    note = "Claude Code 无法载入这条分叉的原生位置。没有回退到其他会话。"
                else:
                    note = explain_error(diagnostics, code)
                note = details(note, code)
            elif out.sid != native or out.init_sid != native:
                note = "CLI 返回的会话编号不匹配，未绑定续聊。请新建对话。"
            elif slash:
                command_text, note = out.slash_result(slash)
                if not note:
                    # This is the same already-bound session. A synthetic
                    # command response is not an assistant checkpoint.
                    state = "done"
            elif not out.text.strip():
                note = "CLI 未返回可显示的文字。"
            else:
                state = "done"
                note = ""
                outputs = tracker.finish(out.text) if tracker.can_write else []
                if skill and out.forked_skill:
                    out.anchor = None  # Child output is not a main-session assistant checkpoint.
                    if j.access == "manual":
                        note = "此 Skill 由 CLI 子任务执行。子任务无法逐次弹窗审批，需授权的操作由 CLI 拒绝。"
        except Exception as exc:
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            where = f"{Path(frame.filename).name}:{frame.lineno} {frame.name}"
            note = details(f"CLI 处理异常（{type(exc).__name__}，{where}）。", proc.poll() if proc else None)
        finally:
            j.retire()
            if j.tree:
                j.tree.terminate()
                j.tree.close()
            else:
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
            verify_native()
            if staged:
                staged.close()
            with self.lock:
                if j.stop_reason:
                    state = "stopped"
                    outputs = []
                    note = {
                        "user": "已停止。本轮可能只保存了部分回答。",
                        "archive": "已停止并归档。",
                        "timeout": "CLI 连续 10 分钟没有输出事件，已停止。",
                        "exit": "工作台已退出。",
                    }.get(j.stop_reason, "已停止。")
                    note = details(note, proc.poll() if proc and not out.result else None)
                if slash != "context" and (state != "done" or not goodnative):
                    if goodnative:
                        note += "\n已保留原生上下文，下一条消息将接续本会话。"
                    elif "--fork-session" in args:
                        note += "\n未确认分叉已写入，下一条消息仍从同一个原生位置分叉。"
                    elif "--session-id" in args:
                        note += "\n未确认本轮写入原生记录，下一条消息将开启新的 CLI 上下文。"
                out.activity.finish()
                txt = (command_text or out.text) if slash else out.text
                try:
                    if goodnative:
                        self.store.mark_user_native(user_id, native)
                    self.store.save(j.chat, j.mid, txt, state, note, goodnative,
                                    out.anchor if goodnative else None, run_metadata())
                finally:
                    j.publish(text=txt, state=state, note=note, model=out.model, meta=run_metadata())
                    j.done.set()
