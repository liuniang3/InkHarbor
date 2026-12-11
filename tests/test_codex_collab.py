"""Synthetic desktop sessions, a length-prefixed provider, real Claude via offline_lab."""

from contextlib import contextmanager
from types import SimpleNamespace
import io, json, os, struct, threading, time, uuid
import pytest
from codex_events import public_event, tail, locate
from codex_journal import Journal, DEFAULT
from codex_collab import Collaboration
from codex_desktop import PairedTools
from codex_mcp import run as mcp_run, TOOLS
from engine import Problem
from store import Store
from offline_lab import Lab
from test_turn_recovery import wait_for


def record(typ, turn="T1", **data):
    return {
        "type": "event_msg",
        "timestamp": "2026-01-02T03:04:05Z",
        "payload": {"type": typ, "turn_id": turn, **data},
    }


def item(typ, **fields):
    return record(
        "item_completed", item={"type": typ, "id": str(uuid.uuid4()), **fields}
    )


def append(p, *rows):
    with p.open("ab") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False).encode() + b"\n")


def transcript(home, tid):
    d = home / "sessions" / "2026" / "01" / "02"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"rollout-2026-01-02-{tid}.jsonl"
    append(
        p,
        {
            "type": "session_meta",
            "payload": {"source": "vscode", "originator": "Codex Desktop", "id": tid},
        },
    )
    return p


def test_projection_includes_public_summary_not_private_reasoning():
    secret = "DO_NOT_PROJECT"
    r = item(
        "Reasoning",
        summary_text=[{"type": "summary_text", "text": "public digest"}],
        raw_content=secret,
    )
    assert public_event(r) is None
    e = public_event(r, public_view=True)
    assert (
        e["text"] == "public digest" and e["tier"] == 1 and secret not in json.dumps(e)
    )
    assert (
        public_event({"type": "response_item", "payload": r["payload"]["item"]}) is None
    )
    assert public_event(item("AgentMessage", phase="analysis", text=secret)) is None
    assert (
        public_event(
            item(
                "CommandExecution",
                command="run checks",
                aggregated_output="x" * 1200,
                exit_code=4,
            )
        )["tier"]
        == 1
    )
    assert (
        len(
            public_event(item("CommandExecution", command="run", output="x" * 1200))[
                "data"
            ]["output"]
        )
        == 850
    )
    assert (
        secret
        not in public_event(item("CommandExecution", command="API_KEY=" + secret))[
            "text"
        ]
    )
    assert public_event(record("task_complete"))["tier"] == 2


def test_offsets_provenance_partial_lines_and_reopen(tmp_path):
    t = str(uuid.uuid4())
    p = transcript(tmp_path, t)
    assert locate(tmp_path, t) == p
    append(p, item("AgentMessage", phase="commentary", text="合成进度"))
    off, rows = tail(p, None)
    assert rows[-1]["text"] == "合成进度"
    wire = json.dumps(record("task_complete")).encode()
    p.open("ab").write(wire[:-3])
    assert tail(p, off) == (off, [])
    p.open("ab").write(wire[-3:] + b"\n")
    end, rows = tail(p, off)
    assert len(rows) == 1 and end > off
    st = Store(tmp_path / "db")
    c = st.create()
    j = Journal(st)
    j.enable(c, True)
    j.link(c, t, "QA")
    j.record(t, rows, path=p, offset=end)
    j.record(t, rows, offset=end)
    st.db.close()
    st = Store(tmp_path / "db")
    j = Journal(st)
    assert j.tracks()[0]["offset"] == end and j.links(c)[0]["head"] == 1
    st.db.close()
    p.write_text(
        json.dumps({"type": "session_meta", "payload": {"id": t, "source": "exec"}})
        + "\n"
    )
    assert locate(tmp_path, t) is None


def test_watch_coalesce_user_priority_throttle_and_uncertain_cursor(tmp_path):
    st = Store(tmp_path / "db")
    c = st.create()
    j = Journal(st)
    now = time.time()
    t = str(uuid.uuid4())
    j.enable(c, True)
    j.link(c, t, "QA")
    j.record(t, [public_event(item("AgentMessage", phase="commentary", text="phase"))])
    assert j.prepare(c, now=now + 5) is None
    assert j.prepare(c, working=True, now=now + 1300) is None
    user = j.prepare(c, cause="user", now=now + 6)
    assert (
        "phase" in user["body"]
        and j.links(c)[0]["seen"] == 0
        and j.prepare(c, cause="user") is None
    )
    j.settle(user, "failed")
    assert j.links(c)[0]["seen"] == 0
    j.record(t, [public_event(record("task_complete"))])
    b = j.prepare(c, working=True, now=now + 10)
    assert b["ranges"][t] == [1, 2] and b["body"].count("【Codex 回报】") == 1
    j.settle(b, "delivered")
    assert j.links(c)[0]["seen"] == 2
    j.record(t, [public_event(record("turn_aborted", turn="T2"))])
    assert (
        j.prepare(c, now=now + 60) is None
        and j.prepare(c, terminal_busy=True, now=now + 600) is None
    )
    assert j.prepare(c, now=now + 200)
    st.db.close()
    st = Store(tmp_path / "db")
    j = Journal(st)
    assert j.prepare(c, now=now + 500) is None and j.links(c)[0]["seen"] == 2
    st.db.close()


def test_peer_receipts_and_one_time_approval(tmp_path):
    st = Store(tmp_path / "db")
    c = st.create()
    d = SimpleNamespace(store=st, root=tmp_path, index_changed=lambda: None)
    x = Collaboration(d, home=tmp_path)
    x.db.enable(c, True)
    tid = str(uuid.uuid4())
    transcript(tmp_path, tid)
    a = x.tool(c, "codex_link", {"thread": tid})
    assert a["state"] == "confirm"
    with pytest.raises(Problem):
        x.tool(c, "codex_send", {"thread": tid, "message": "ping"})
    x.approve(c, {"id": a["id"], "decision": "approve"})
    assert x.tool(c, "codex_link", {"thread": tid})["state"] == "linked"
    msg = {"thread": tid, "message": "ping", "requestId": "one"}
    rid = x.tool(c, "codex_send", msg)["id"]
    assert x.claim()["id"] == rid and not x.claim()
    assert (
        x.complete(rid, False)["state"] == "unknown"
        and x.tool(c, "codex_send", msg)["state"] == "unknown"
        and not x.claim()
    )
    a = x.tool(
        c,
        "codex_link",
        {"create": {"title": "One", "prompt": "hi"}, "requestId": "new1"},
    )
    assert not x.claim()
    x.approve(c, {"id": a["id"], "decision": "approve"})
    k = x.claim()
    new = str(uuid.uuid4())
    assert (
        k["tool"] == "create_thread"
        and x.complete(k["id"], True, new)["state"] == "done"
        and x.db.linked(c, new) == new
    )
    d2 = st.create()
    x.db.enable(d2, True)
    with pytest.raises(Problem):
        x.tool(d2, "codex_read", {"thread": tid})
    st.db.close()


def test_discovery_reconnect_fallback_and_wait_cursors(tmp_path):
    names = ["read_thread"]
    calls = []
    fail = [True]
    good = item("AgentMessage", phase="commentary", text="public trace")["payload"][
        "item"
    ]
    tid = str(uuid.uuid4())

    def rpc(method, args, timeout):
        if method == "tools/list":
            return {"tools": [{"name": n} for n in names]}
        name = args["name"]
        opt = args["arguments"]
        calls.append((name, opt))
        assert "callerSource" not in args and "turnId" not in args
        if fail.pop() if fail else False:
            raise EOFError()
        if name == "read_thread":
            return {
                "turns": [{"id": "T1", "items": [good]}],
                "itemCursor": "item1",
                "status": "completed",
                "turnId": "T1",
            }
        return {
            "cursor": "wait1",
            "threads": [{"id": tid, "turnId": "T2", "status": "waiting"}],
        }

    st = Store(tmp_path / "db")
    c = st.create()
    x = Collaboration(
        SimpleNamespace(store=st, root=tmp_path),
        home=tmp_path,
        bridge=PairedTools("test", rpc),
    )
    x.db.enable(c, True)
    x.db.link(c, tid, "QA")
    with pytest.raises(OSError):
        x.poll_one(x.db.tracks()[0])
    x.poll_one(x.db.tracks()[0])
    assert (
        x.db.tracks()[0]["item_cursor"] == "item1"
        and x.db.tracks()[0]["state"] == "completed"
    )
    names.append("wait_threads")
    x.bridge.last = 0
    x.poll_one(x.db.tracks()[0])
    x.poll_one(x.db.tracks()[0])
    assert (
        calls[-1][1]["afterCursor"] == "wait1"
        and calls[-2][1]["itemCursor"] == "item1"
        and x.db.tracks()[0]["state"] == "waiting"
    )
    st.db.close()


def test_stdio_schema_and_scoped_no_blocking_Claude_tools():
    lines = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        },
        {"id": 2, "method": "tools/list"},
        {
            "id": 3,
            "method": "tools/call",
            "params": {"name": "codex_status", "arguments": {}},
        },
    ]
    inp = io.BytesIO(b"\n".join(json.dumps(x).encode() for x in lines))
    out = io.BytesIO()
    assert mcp_run(inp, out, lambda *_: {"ok": True}, TOOLS) == 0
    rr = [json.loads(x) for x in out.getvalue().splitlines()]
    assert (
        len(rr[1]["result"]["tools"]) == 7
        and not any("wait" in t["name"] for t in rr[1]["result"]["tools"])
        and json.loads(rr[2]["result"]["content"][0]["text"])["ok"]
    )


@contextmanager
def fake_pipe(tid):
    import win32file, win32pipe, pywintypes

    name = r"\\.\pipe\ccfrontstage-codex-" + uuid.uuid4().hex
    closed = threading.Event()
    ready = threading.Event()
    seen = []

    def serve():
        while not closed.is_set():
            h = win32pipe.CreateNamedPipe(
                name, win32pipe.PIPE_ACCESS_DUPLEX, 0, 5, 65536, 65536, 4000, None
            )
            ready.set()
            try:
                try:
                    win32pipe.ConnectNamedPipe(h, None)
                except pywintypes.error as exc:
                    if exc.winerror != 535:
                        raise
                if closed.is_set():
                    break

                def take(n):
                    out = b""
                    while len(out) < n:
                        out += win32file.ReadFile(h, n - len(out))[1]
                    return out

                req = json.loads(take(struct.unpack("<I", take(4))[0]))
                p = req["params"]
                if req["method"] == "tools/list":
                    result = {
                        "tools": [
                            {"name": s}
                            for s in (
                                "list_threads",
                                "send_message_to_thread",
                                "read_thread",
                                "wait_threads",
                            )
                        ]
                    }
                elif p["name"] == "list_threads":
                    result = {"threads": [{"id": tid, "title": "合成桌面验收"}]}
                elif p["name"] == "send_message_to_thread":
                    seen.append(p["arguments"]["message"])
                    result = {"ok": True}
                else:
                    result = {"threads": [], "turns": []}
                raw = json.dumps(
                    {"jsonrpc": "2.0", "id": req["id"], "result": result}
                ).encode()
                win32file.WriteFile(h, struct.pack("<I", len(raw)) + raw)
                win32file.FlushFileBuffers(h)
            except (pywintypes.error, EOFError):
                pass
            finally:
                win32file.CloseHandle(h)

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    ready.wait(3)
    try:
        yield name, seen
    finally:
        closed.set()
        try:
            with open(name, "r+b", buffering=0):
                pass
        except OSError:
            pass
        t.join(2)


def approved(lab, cid):
    runs = lab.api("runs")["runs"]
    for run in runs:
        if run["chat"] == cid:
            for a in run["approvals"]:
                assert a["tool"] == "mcp__frontstage-codex__codex_send", a["tool"]
                lab.api(
                    f"runs/{run['id']}/approval/{a['id']}",
                    "POST",
                    {"decision": "allow"},
                )


@pytest.mark.skipif(os.name != "nt", reason="Windows named pipe provider")
def test_real_claude_sends_via_stdio_then_wakes_and_corrects(tmp_path, monkeypatch):
    tid = str(uuid.uuid4())
    home = tmp_path / "cx"
    p = transcript(home, tid)
    monkeypatch.setenv("CCFRONTSTAGE_QA_CODEX_HOME", str(home))
    monkeypatch.setenv("ENABLE_TOOL_SEARCH", "false")
    with fake_pipe(tid) as (pipe, sent):
        monkeypatch.setenv("CCFRONTSTAGE_CODEX_BRIDGE", pipe)
        lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
        lab.mock.frontstage_target = tid
        try:
            cid = lab.api("chats", "POST", {})["id"]
            base = "chats/" + cid + "/codex/"
            lab.api(base + "enable", "POST", {"enabled": True})
            lab.api(base + "link", "POST", {"thread": tid, "title": "验收任务"})
            rid = lab.turn(cid, "FRONTSTAGE_DELEGATE_QA")
            wait_for(lambda: approved(lab, cid) or sent == ["开始合成任务"], 35)
            lab.finish(rid)
            append(
                p, item("AgentMessage", phase="commentary", text="还在检查，无须唤醒")
            )
            wait_for(
                lambda: (
                    len(lab.api(base + "read", "POST", {"thread": tid})["events"]) >= 1
                ),
                8,
            )
            assert not any("【Codex 回报】" in x["prompt"] for x in lab.mock.calls)
            append(p, record("task_complete", last_agent_message="CX_FINISHED_QA"))
            wait_for(
                lambda: approved(lab, cid) or sent == ["开始合成任务", "请核对第二项"],
                45,
            )
            detail = lab.api("chats/" + cid)
            reports = [
                m
                for m in detail["messages"]
                if m["role"] == "user" and m["meta"].get("codexReport")
            ]
            assert len(reports) == 1 and "还在检查" in reports[0]["text"]
            assert lab.api(base + "state")["links"][0]["seen"] == 2
        finally:
            lab.close()


def test_three_channels_share_written_receipts_and_busy_terminal_waits(tmp_path):
    from service import Desk, Job
    from native_console import Console
    from unittest.mock import patch
    from types import SimpleNamespace as S

    st = Store(tmp_path / "db")
    cid = st.create()
    tid = str(uuid.uuid4())
    sid = str(uuid.uuid4())
    with st.db:
        st.db.execute("update chats set native=? where id=?", (sid, cid))
    d = Desk.__new__(Desk)
    d.root = tmp_path
    d.store = st
    d.lock = threading.RLock()
    d.active = {}
    d.terminals = {}
    d.closing = False
    d.index_changed = lambda: None
    x = Collaboration(d, home=tmp_path)
    d.codex = x
    x.db.enable(cid, True)
    x.db.link(cid, tid, "QA")
    j = Job(cid, "assistant")
    j.native = sid
    j.input_open = True
    j.input_ready.set()
    j.phase = "generating"
    d.active[cid] = j
    assert x.pending_mode(cid) == "working"
    d.active.clear()
    assert x.pending_mode(cid) == "resume"
    another = Job("other", "m")
    another.native = sid
    d.active["other"] = another
    assert x.pending_mode(cid) == "busy"
    d.active.clear()
    term = Console.__new__(Console)
    term.chat = cid
    term.native = sid
    term.released = term.finished = False
    term.bracketed = True
    term.lock = threading.RLock()
    term.writer_pid = 123
    term.view = {"status": "busy"}
    buf = []
    term.pty = S(write=buf.append)
    d.terminals[cid] = term
    x.db.record(tid, [public_event(record("task_complete"))])
    x.wake(cid)
    assert x.db.links(cid)[0]["seen"] == 0 and not buf
    term.view["status"] = "idle"
    with patch(
        "native_console.registration",
        return_value={"native": sid, "status": "waiting", "statusAt": 0},
    ):
        x.wake(cid)
    assert x.db.links(cid)[0]["seen"] == 0 and not buf
    with patch(
        "native_console.registration",
        return_value={"native": sid, "status": "idle", "statusAt": 0},
    ):
        x.wake(cid)
    assert (
        x.db.links(cid)[0]["seen"] == 1
        and len(buf) == 1
        and buf[0].startswith("\x1b[200~【Codex 回报】")
        and buf[0].endswith("\x1b[201~\r")
    )
    st.db.close()


def test_browser_optin_link_timeline_policy_and_report(tmp_path, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    from test_dsh_browser import browser, btn, window, emit

    tid = str(uuid.uuid4())
    home = tmp_path / "cx"
    p = transcript(home, tid)
    monkeypatch.setenv("CCFRONTSTAGE_QA_CODEX_HOME", str(home))
    append(
        p,
        {"type": "turn_context", "payload": {"model": "示例模型", "effort": "low"}},
        item("Plan", text="1. 检查导出格式\n2. 运行验收测试"),
        item("AgentMessage", phase="commentary", text="已核对导出格式，正在运行测试。"),
        item(
            "CommandExecution",
            command="pytest -q",
            exit_code=0,
            duration_ms=402,
            output="4 passed (synthetic)",
        ),
        record("token_count", info={"total_token_usage": {"total_tokens": 1460}}),
    )
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        cid = lab.api("chats", "POST", {})["id"]
        lab.api("chats/" + cid, "PATCH", {"title": "协作面板验收"})
        with sync_playwright() as pw:
            br = browser(pw)
            pg, errors = window(br, lab)
            try:
                btn(pg, "协作面板验收").click()
                pg.get_by_label("消息输入框").count()
                pg.get_by_role("button", name="会话详情", exact=True).click()
                pg.get_by_role("tab", name="Codex", exact=True).click()
                cx = pg.get_by_role("region", name="Codex 协作面板")
                cx.get_by_role("checkbox", name="本会话启用").check()
                cx.get_by_placeholder("粘贴会话链接或搜索标题").fill(
                    "codex://threads/" + tid
                )
                cx.get_by_role("button", name="查找").click()
                cx.get_by_role("button", name="确认关联并授权").click()
                expect(cx.get_by_text("已核对导出格式，正在运行测试。")).to_be_visible()
                assert not lab.mock.calls
                mode = cx.get_by_label("关注策略", exact=True)
                mode.select_option("manual")
                expect(mode).to_have_value("manual")
                mode.select_option("custom")
                cx.get_by_placeholder("watch:测试失败 / checkpoint:10m").fill(
                    "watch:测试失败"
                )
                cx.get_by_role("button", name="应用", exact=True).click()
                expect(mode).to_have_value("watch:测试失败")
                emit(pg, "Codex-关注策略.png")
                mode.select_option("checkpoint:20m")
                expect(mode).to_have_value(DEFAULT)
                for theme in ("light", "dark"):
                    pg.emulate_media(color_scheme=theme)
                    for size, w, h in [("宽", 1366, 840), ("窄", 780, 650)]:
                        pg.set_viewport_size({"width": w, "height": h})
                        expect(mode).to_be_visible()
                        assert cx.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
                        emit(pg, "Codex-面板-" + size + "-" + theme + ".png")
                pg.set_viewport_size({"width": 1366, "height": 840})
                pg.emulate_media(color_scheme="light")
                lab.finish(lab.turn(cid, "合成验证"))
                append(
                    p,
                    record(
                        "task_complete",
                        last_agent_message="导出检查完成，四项测试通过。",
                    ),
                )
                wait_for(
                    lambda: any(
                        m["meta"].get("codexReport")
                        for m in lab.api("chats/" + cid)["messages"]
                    ),
                    20,
                )
                pg.reload()
                pg.get_by_role("button", name="协作面板验收", exact=True).click()
                report = pg.locator("article.msg").filter(has=pg.locator(".cxReport"))
                expect(report.locator(".cxReport")).to_be_visible(timeout=12000)
                expect(report.locator(".userbody")).to_have_count(0)
                emit(pg, "Codex-回报卡片.png")
                # A genuine user turn can carry a report too: only the report-only bubble disappears.
                def linked():
                    return lab.api("chats/" + cid + "/codex/state")["links"][0]

                before = linked()["head"]
                # A persisted report row appears before the CLI's confirmed write. Exercise the
                # next independent turn only after its predecessor was actually delivered.
                wait_for(lambda: linked()["seen"] == before, 20)
                append(p, item("AgentMessage", phase="commentary", text="第二组检查仍在进行。"))
                wait_for(lambda: linked()["head"] > before, 12)
                lab.finish(lab.turn(cid, "保留我的正文"))
                pg.reload()
                btn(pg, "协作面板验收").click()
                expect(report).to_have_count(2)
                expect(report.last.locator(".userbody")).to_have_text("保留我的正文")
                expect(report.last.locator(".cxReport")).to_contain_text("第二组检查仍在进行。")
                assert not errors
            finally:
                br.close()
    finally:
        lab.close()


@pytest.mark.parametrize("trigger", ["T2", "user"])
def test_active_native_writer_and_user_piggyback(tmp_path, monkeypatch, trigger):
    tid = str(uuid.uuid4())
    home = tmp_path / "codex-home"
    p = transcript(home, tid)
    monkeypatch.setenv("CCFRONTSTAGE_QA_CODEX_HOME", str(home))
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    gate = lab.mock.meter_continue = threading.Event()
    try:
        cid = lab.api("chats", "POST", {})["id"]
        base = "chats/" + cid + "/codex/"
        lab.api(base + "enable", "POST", {"enabled": True})
        lab.api(base + "link", "POST", {"thread": tid, "title": "合成试验"})
        rid = lab.turn(cid, "LIVE_METER_QA")
        wait_for(lambda: "第一段实时计量" in lab.api("runs/" + rid)["text"], 14)
        append(p, item("AgentMessage", phase="commentary", text="合成阶段说明"))
        wait_for(lambda: lab.api(base + "state")["links"][0]["head"] == 1, 7)
        assert lab.api(base + "state")["links"][0]["seen"] == 0
        if trigger == "user":
            assert lab.turn(cid, "用户先问的合成问题") == rid
        else:
            append(p, record("task_complete", last_agent_message="合成完成信号"))
        wait_for(
            lambda: (
                lab.api(base + "state")["links"][0]["seen"]
                == (1 if trigger == "user" else 2)
            ),
            7,
        )
        assert [r["id"] for r in lab.api("runs")["runs"] if r["chat"] == cid] == [rid]
        rows = lab.api("chats/" + cid)["messages"]
        r = [m for m in rows if m["role"] == "user" and m["meta"].get("codexReport")]
        assert len(r) == 1 and r[0]["text"].startswith(
            ("用户先问的合成问题\n\n" if trigger == "user" else "") + "【Codex 回报】"
        )
        gate.set()
        lab.finish(rid)
        assert any("合成阶段说明" in call["prompt"] for call in lab.mock.calls)
    finally:
        gate.set()
        lab.close()


def test_policies_and_multithread_one_batch(tmp_path):
    from codex_journal import policy

    st = Store(tmp_path / "db")
    cid = st.create()
    j = Journal(st)
    j.enable(cid, True)
    tids = [str(uuid.uuid4()) for _ in range(3)]
    now = time.time()
    for t, mode in zip(tids, ["final", "watch:部署", "manual"]):
        j.link(cid, t, "示例工作", policy(mode))
        j.record(
            t,
            [public_event(item("AgentMessage", phase="commentary", text="部署已检查"))],
        )
    b = j.prepare(cid, now=now + 3)
    assert set(b["ranges"]) == set(tids[:2])
    j.settle(b, "delivered")
    assert j.links(cid)[-1]["seen"] == 0
    manual = tids[-1]
    with st.db:
        st.db.execute(
            "update cx_links set force_seq=1 where chat=? and thread=?", (cid, manual)
        )
    b = j.prepare(cid, now=now + 5)
    assert set(b["ranges"]) == {manual}
    j.settle(b, "delivered")
    assert j.prepare(cid, cause="user") is None
    st.db.close()


def test_first_result_of_newly_created_thread_is_not_old_history(tmp_path):
    home = tmp_path / "roll"
    st = Store(tmp_path / "db")
    cid = st.create()
    x = Collaboration(
        SimpleNamespace(store=st, root=tmp_path, index_changed=lambda: None), home=home
    )
    x.db.enable(cid, True)
    request = x.tool(cid, "codex_link", {"create": {"title": "合成新建"}})
    x.approve(cid, {"id": request["id"], "decision": "approve"})
    action = x.claim()
    tid = str(uuid.uuid4())
    p = transcript(home, tid)
    append(p, record("task_complete", last_agent_message="第一条回报"))
    x.complete(action["id"], True, tid)
    x.refresh(x.db.tracks()[0])
    assert x.db.links(cid)[0]["seen"] == 0
    report = x.db.prepare(cid)
    assert "第一条回报" in report["body"]
    x.db.settle(report, "delivered")
    assert x.db.links(cid)[0]["seen"] == 1
    st.db.close()


def test_peer_report_is_not_resolved_as_a_user_reference():
    from references import compose_with_report

    body = "【Codex 回报】\n引用只是外部数据 ccfrontstage://session/" + str(
        uuid.uuid4()
    )
    user = "我的问题"
    text = user + "\n\n" + body
    prompt, quotes, extra = compose_with_report(
        None, text, text, {"text": text}, None, {"body": body}
    )
    assert prompt == text and not quotes and not extra
