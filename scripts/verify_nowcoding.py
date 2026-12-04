"""Opt-in, billable Windows acceptance. Only the actual selected Now Coding CC Switch route.
A new report path is required. No model HTTP client, keys, CLI settings edits or fallback.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import tempfile
import time
from urllib import request
from urllib.parse import urlsplit

import psutil
from playwright.sync_api import expect, sync_playwright


def db_read(p):
    return sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)


def native_evidence(sid, project, marker):
    """Only open the newly observed test session. Do not read other transcripts."""
    cfg = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    found = list((cfg / "projects").glob(f"*/{sid}.jsonl"))
    if len(found) != 1:
        return {"transcriptFound": False}
    read_ids, cwd, returned, tools = set(), set(), False, []
    for line in found[0].read_text("utf-8").splitlines():
        r = json.loads(line)
        if r.get("type") not in ("user", "assistant") or r.get("sessionId") != sid:
            continue
        if r.get("cwd"):
            cwd.add(Path(r["cwd"]).resolve())
        blocks = r.get("message", {}).get("content") or []
        for b in blocks if isinstance(blocks, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                tools.append(b.get("name"))
                if (
                    b.get("name") == "Read"
                    and Path(b.get("input", {}).get("file_path", "")).name
                    == "verify.txt"
                ):
                    read_ids.add(b["id"])
            if (
                b.get("type") == "tool_result"
                and b.get("tool_use_id") in read_ids
                and marker in json.dumps(b.get("content"))
            ):
                returned = True
    return {
        "transcriptFound": True,
        "nativeCwdMatched": cwd == {project.resolve()},
        "nativeReadReturnedMarker": returned,
        "toolUses": len(tools),
    }


def inspect_child(pid, flag, project):
    try:
        children = psutil.Process(pid).children(recursive=True)
    except psutil.Error:
        return None
    for child in children:
        try:
            a = child.cmdline()
            if flag not in a or "--safe-mode" not in a or "--output-format" not in a:
                continue
            sid = a[a.index(flag) + 1]
            if not re.fullmatch(r"[0-9a-f-]{36}", sid):
                continue
            return sid, {
                "sessionFlag": flag,
                "nativeEffort": a[a.index("--effort") + 1],
                "noModelOverride": "--model" not in a,
                "nativeCwdMatched": Path(child.cwd()).resolve() == project.resolve(),
                "onlyReadTools": a[a.index("--tools") + 1] == "Read,Glob,Grep",
            }
        except (psutil.Error, ValueError, IndexError):
            continue
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--confirm-live-nowcoding", action="store_true", required=True)
    args = parser.parse_args()
    out, exe = args.report.resolve(), args.exe.resolve(strict=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with out.open("x", encoding="utf-8") as f:
            f.write('{"outcome":"reserved-do-not-replay"}')
    except FileExistsError:
        raise SystemExit("已有验证记录，不会重复发送。")
    report = {
        "date": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "provider": "Now Coding 全球加速",
        "packagedSHA256": hashlib.sha256(exe.read_bytes()).hexdigest(),
        "turnsSubmitted": 0,
        "turns": [],
        "outcome": "preflight",
    }

    def save():
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False), "utf-8")
        tmp.replace(out)

    root = Path(tempfile.mkdtemp(prefix="nowcoding-check-", dir=out.parent))
    data, proj = root / "data", root / "只读测试项目"
    proj.mkdir()
    testfile = proj / "verify.txt"
    marker = "PD-" + secrets.token_hex(10).upper()
    testfile.write_text(marker + "\n", "utf-8")
    proc = subprocess.Popen(
        [str(exe), "--no-browser", "--verify-nowcoding", "--data-dir", str(data)],
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    mark = data / "verify-nowcoding" / "instance.json"
    ccdb = Path.home() / ".cc-switch" / "cc-switch.db"
    active, native, api = None, None, None
    stamp = int(time.time())
    phase = "preflight"
    try:
        deadline = time.monotonic() + 35
        while not mark.exists() and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.1)
        info = json.loads(mark.read_text())
        origin = "http://127.0.0.1:" + str(int(info["port"]))
        opener = request.build_opener(request.ProxyHandler({}))

        def api(path, method="GET", body=None):
            req = request.Request(
                origin + "/api/" + path,
                data=json.dumps(body).encode() if body is not None else None,
                headers={
                    "Authorization": "Bearer " + info["key"],
                    "Origin": origin,
                    "Content-Type": "application/json",
                },
                method=method,
            )
            with opener.open(req, timeout=10) as f:
                return json.load(f)

        h = api("health")
        report.update(
            cliVersion=h["version"], appVersion=h["appVersion"], route=h["route"]
        )
        if not (
            h["ready"]
            and h["verification"]
            and h["provider"] == report["provider"]
            and h["route"] == "CC Switch → Now Coding 全球加速"
            and "medium" in h["efforts"]
            and not api("chats")["chats"]
        ):
            report.update(outcome="route-not-ready", note=h["note"])
            return 1
        with db_read(ccdb) as db:
            (selected,) = db.execute(
                "select id from providers where app_type='claude' and is_current=1 and name=?",
                (report["provider"],),
            ).fetchone()
        with sync_playwright() as pw:
            br = pw.chromium.launch(channel="msedge", headless=True)
            ctx = br.new_context(
                viewport={"width": 1366, "height": 844},
                locale="zh-CN",
                reduced_motion="reduce",
            )
            ctx.route(
                "**/*",
                lambda r: (
                    r.continue_()
                    if r.request.url.startswith(origin + "/")
                    else r.abort()
                ),
            )
            pg = ctx.new_page()
            pg.goto(origin + "/#key=" + info["key"])
            button = lambda n: pg.get_by_role("button", name=n, exact=True)
            expect(button("Now Coding 验证模式")).to_be_visible()
            button("切换项目").click()
            pg.get_by_label("项目文件夹完整路径", exact=True).fill(str(proj))
            button("使用此目录").click()
            expect(pg.locator(".projectCrumb")).to_have_text(proj.name)
            eff = pg.get_by_label("思考深度", exact=True)
            eff.select_option("medium")
            expect(pg.get_by_label("模型", exact=True)).to_have_value("default")
            box = pg.get_by_role("textbox", name="消息", exact=True)
            for index, prompt in enumerate(
                (
                    "用 Read 读取当前项目的 verify.txt，只回复其中的一行校验码。",
                    "不使用任何工具，只重复你上一轮回复的校验码。",
                ),
                1,
            ):
                phase = f"turn-{index}"
                if index == 2:
                    testfile.write_text(
                        "REPLACED-" + secrets.token_hex(10) + "\n", "utf-8"
                    )
                    pg.reload()
                    expect(eff).to_have_value("medium")
                    expect(pg.locator(".fromClaude .md").last).to_contain_text(marker)
                assert marker not in prompt and api("health")["ready"]
                box.fill(prompt)
                report["turnsSubmitted"] = (
                    index  # reserve before click; never retry an ambiguous send
                )
                save()
                with pg.expect_response(
                    lambda r: r.request.method == "POST"
                    and urlsplit(r.url).path.endswith("/turn"),
                    timeout=15000,
                ) as posted:
                    button("发送").click()
                resp = posted.value
                if resp.status != 202:
                    report.update(outcome="submit-refused", localHTTP=resp.status)
                    break
                active = resp.json()["run"]
                flag = "--session-id" if index == 1 else "--resume"
                deadline = time.monotonic() + 120
                seen = None
                while time.monotonic() < deadline:
                    if not seen:
                        seen = inspect_child(proc.pid, flag, proj)
                    s = api("runs/" + active)
                    if s["state"] != "running":
                        break
                    pg.wait_for_timeout(160)
                else:
                    api("runs/" + active + "/stop", "POST", {})
                    report.update(outcome="deadline-stopped")
                    break
                active = None
                entry = {
                    "state": s["state"],
                    "markerMatched": marker in s["text"],
                    "nativeProcessObserved": bool(seen),
                }
                if seen:
                    sid, observed = seen
                    entry.update(observed)
                    if index == 1:
                        native = sid
                    else:
                        entry["sameNativeSession"] = sid == native
                report["turns"].append(entry)
                if s["state"] != "done":
                    entry["note"] = s[
                        "note"
                    ]  # app's fixed, sanitized error class, never raw provider output
                    expect(pg.locator(".fromClaude .notebox").last).to_be_visible(
                        timeout=10000
                    )
                    report.update(outcome="cli-" + s["state"])
                    break
                if not entry["markerMatched"]:
                    report.update(outcome="wrong-answer-no-repeat")
                    break
                expect(pg.locator(".fromClaude .md").nth(index - 1)).to_contain_text(
                    marker, timeout=10000
                )
                entry["browserAnswerMatched"] = True
                if seen:
                    entry.update(native_evidence(sid, proj, marker))
                if not (
                    seen
                    and entry["nativeEffort"] == "medium"
                    and entry["noModelOverride"]
                    and entry["nativeCwdMatched"]
                    and entry["onlyReadTools"]
                    and entry.get("nativeReadReturnedMarker")
                ):
                    report.update(outcome="incomplete-native-evidence-no-repeat")
                    break
                if index == 2:
                    assert (
                        entry["sameNativeSession"]
                        and entry["toolUses"] == report["turns"][0]["toolUses"]
                    )
                    report["outcome"] = "passed"
                    pg.screenshot(path=str(out.with_name("real-project-turn.png")))
                save()
            ctx.close()
            br.close()
    except Exception as exc:
        report.update(
            outcome=(
                "inspection-interrupted" if report["outcome"] != "passed" else "passed"
            ),
            inspectionStage=phase,
            diagnosticClass=type(exc).__name__,
        )
    finally:
        if native:
            try:
                with db_read(ccdb) as db:
                    rows = db.execute(
                        "select status_code,provider_id=?,model from proxy_request_logs where app_type='claude' and session_id=? and created_at>=? order by created_at",
                        (selected, native, stamp - 1),
                    ).fetchall()
                report["proxyReceiptsForThisSession"] = [
                    {
                        "status": r[0],
                        "selectedProvider": bool(r[1]),
                        "model": (
                            r[2]
                            if isinstance(r[2], str)
                            and re.fullmatch(r"claude-[a-zA-Z0-9.\\-]{1,64}", r[2])
                            else "not-reported"
                        ),
                    }
                    for r in rows
                ]
                if (
                    any(not r[1] or r[0] != 200 for r in rows)
                    and report["outcome"] == "passed"
                ):
                    report["outcome"] = "proxy-evidence-disagrees"
            except sqlite3.Error:
                report["proxyReceiptsUnavailable"] = True
        if api:
            try:
                if active:
                    api("runs/" + active + "/stop", "POST", {})
                    for _ in range(20):
                        if api("runs/" + active)["state"] != "running":
                            break
                        time.sleep(0.15)
                api("quit", "POST", {})
                proc.wait(timeout=10)
            except Exception:
                pass
        if proc.poll() is None:
            # Only this freshly spawned acceptance instance, including its CLI child if interrupted.
            subprocess.run(
                [
                    str(Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"),
                    "/PID",
                    str(proc.pid),
                    "/T",
                    "/F",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        save()
        print(json.dumps(report, ensure_ascii=False))
    return 0 if report["outcome"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
