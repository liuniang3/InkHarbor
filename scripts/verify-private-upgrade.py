"""Opt-in real GitHub release acceptance; creates synthetic local history, never contacts any model."""

import argparse, hashlib, json, os, shutil, sqlite3, subprocess, sys, tempfile, time, uuid
from pathlib import Path
from urllib import request
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app_version import EXE, PROGRAM_NAMES, VERSION
from engine import kill_owned
from update_crypto import version_key, sha_file


def wait(fn, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            v = fn()
            if v:
                return v
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(0.18)
    raise TimeoutError()


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--old", type=Path, required=True)
    a.add_argument("--expected-exe", type=Path, required=True)
    a.add_argument("--work-dir", type=Path, required=True)
    a.add_argument("--confirm-github-download", action="store_true", required=True)
    a.add_argument("--anonymous-client", action="store_true", help="Remove GitHub token variables and isolate the gh configuration.")
    args = a.parse_args()
    qa = args.work_dir.resolve()
    qa.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="signed-update-", dir=qa))
    data = root / "data"
    proj = root / "临时 项目"
    proj.mkdir()
    other = root / "另一个项目"
    other.mkdir()
    inst = root / "便携 程序"
    inst.mkdir()
    exe = inst / (args.old.name if args.old.name in PROGRAM_NAMES else EXE)
    shutil.copy2(args.old.resolve(strict=True), exe)
    expected = sha_file(args.expected_exe.resolve(strict=True))
    marker = data / "instance.json"
    proc = None
    stage = "launch"
    report = {
        "modelMessagesSubmitted": 0,
        "source": "public GitHub stable release (anonymous)" if args.anonymous_client else "GitHub stable release",
        "outcome": "incomplete",
        "anonymousClient": args.anonymous_client,
    }
    op = request.build_opener(request.ProxyHandler({}))
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))
    }
    cfg = root / "empty-cli-configuration"
    cfg.mkdir()
    env["CLAUDE_CONFIG_DIR"] = str(cfg)
    if args.anonymous_client:
        gh = root / "empty-gh-configuration"
        gh.mkdir()
        env = {k: v for k,v in env.items() if k.upper() not in {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"}}
        env["GH_CONFIG_DIR"] = str(gh)

    def connect(info):
        origin = "http://127.0.0.1:" + str(int(info["port"]))
        hdr = {
            "Origin": origin,
            "Authorization": "Bearer " + info["key"],
            "Content-Type": "application/json",
        }

        def api(path, method="GET", body=None):
            rq = request.Request(
                origin + "/api/" + path,
                method=method,
                headers=hdr,
                data=json.dumps(body).encode() if body is not None else None,
            )
            with op.open(rq, timeout=10) as f:
                return json.load(f)

        return origin, api

    try:
        proc = subprocess.Popen(
            [str(exe), "--no-browser", "--data-dir", str(data)],
            env=env,
            cwd=inst,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        old = wait(lambda: json.loads(marker.read_text()), 45)
        origin, api = connect(old)
        h = api("health")
        assert version_key(h["appVersion"]) < version_key(VERSION)
        report["from"] = h["appVersion"]
        report["to"] = VERSION
        pid = api("projects", "POST", {"path": str(proj)})["project"]["id"]
        other_pid = api("projects", "POST", {"path": str(other)})["project"]["id"]
        cid = api("chats", "POST", {"project": pid})["id"]
        api("chats/" + cid, "PATCH", {"title": "升级前的本地记录"})
        api("preferences", "PATCH", {"lastProject": pid, "defaultEffort": "high"})
        texts = ["升级验收：保留此记录", "此为本地夹具，不是实时模型回复"]
        now = int(time.time() * 1000)
        # Seed a reference as plain text in the unmodified older app. Its stable IDs
        # must still open the original row after this real signed EXE replacement.
        ids = [str(uuid.uuid4()), str(uuid.uuid4())]
        citing = api("chats", "POST", {"project": pid})["id"]
        api("chats/" + citing, "PATCH", {"title": "升级前保存的内部引用"})
        link = f"inkharbor://chat/{cid}/message/{ids[1]}"
        whole = f"inkharbor://session/{cid}"
        if version_key(h["appVersion"]) >= version_key("1.5.0"):
            api(f"sidebar/projects/{other_pid}", "PATCH", {"pinned": True, "collapsed": True})
        with sqlite3.connect(data / "history.sqlite3") as db:
            for mid, role, text in zip(ids, ("user", "assistant"), texts):
                db.execute(
                    "insert into messages(id,chat,role,text,files,state,note,created) values(?,?,?,?,?,?,?,?)",
                    (mid, cid, role, text, "[]", "done", "", now),
                )
            db.execute(
                "insert into messages(id,chat,role,text,files,state,note,created) values(?,?,'user',?,'[]','done','',?)",
                (str(uuid.uuid4()), citing, link + "\n" + whole, now),
            )
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            pg = browser.new_page(
                locale="zh-CN", viewport={"width": 1260, "height": 840}
            )
            pg.goto(origin + "/#key=" + old["key"])
            stage = "check"
            pg.get_by_role("button", name="连接与设置", exact=True).click()
            pg.get_by_role("button", name="检查更新", exact=True).click()
            sec = pg.get_by_role("region", name="软件更新")
            expect(sec.locator(".updateNote")).to_contain_text(
                "有新版本 v" + VERSION, timeout=150000
            )
            stage = "install"
            pg.get_by_role("button", name="下载并安装 v" + VERSION, exact=True).click()
            expect(pg.get_by_role("dialog", name="安装并重启工作台？")).to_be_visible()
            pg.get_by_role("button", name="确认安装并重启", exact=True).click()
            expect(pg.get_by_role("heading", name="正在重启工作台")).to_be_visible(
                timeout=640000
            )
            stage = "restart"
            proc.wait(timeout=35)

            def fresh():
                x = json.loads(marker.read_text())
                return x if x["key"] != old["key"] else None

            new = wait(fresh, 85)
            origin, api = connect(new)
            assert api("health")["appVersion"] == VERSION and sha_file(exe) == expected
            d = api("chats/" + cid)
            assert (
                d["project"] == pid
                and d["title"] == "升级前的本地记录"
                and [m["text"] for m in d["messages"]] == texts
            )
            assert api("preferences")["defaultEffort"] == "high"
            assert {r["id"]: r["path"] for r in api("projects")["projects"]} == {
                pid: str(proj),
                other_pid: str(other),
            }
            stage = "sidebar"
            pg2 = browser.new_page(
                locale="zh-CN", viewport={"width": 1280, "height": 855}
            )
            pg2.goto(origin + "/#key=" + new["key"])
            nav = pg2.get_by_role("navigation", name="对话记录")
            group = nav.get_by_role("button", name=proj.name, exact=True)
            other_group = nav.get_by_role("button", name=other.name, exact=True)
            expect(group).to_be_visible()
            expect(other_group).to_be_visible()
            nav.get_by_role("button", name="升级前保存的内部引用", exact=True).click()
            if version_key(h["appVersion"]) >= version_key("1.5.0"):
                assert api("sidebar")["projects"][other_pid]["collapsed"] and api("sidebar")["projects"][other_pid]["pinnedAt"]
            pg2.locator('[data-ref-kind="message"]').click()
            expect(pg2.locator(".refTarget")).to_have_attribute(
                "data-message-id", ids[1]
            )
            expect(pg2.locator(".refTarget")).to_contain_text(texts[1])
            pg2.get_by_role("button", name="返回引用处", exact=True).click()
            expect(pg2.locator(".crumb b")).to_have_text("升级前保存的内部引用")
            pg2.locator('[data-ref-kind="session"]').click()
            expect(pg2.locator(".crumb b")).to_have_text("升级前的本地记录")
            expect(pg2.locator(".refTarget")).to_have_count(0)
            expect(pg2.get_by_text(texts[0], exact=True)).to_be_visible()
            expect(pg2.get_by_text(texts[1], exact=True)).to_be_visible()
            pg2.get_by_role("button", name="返回引用处", exact=True).click()
            nav.get_by_role(
                "button", name="置顶对话：升级前保存的内部引用", exact=True
            ).focus()
            pg2.keyboard.press("Enter")
            pinned = nav.get_by_role("region", name="置顶", exact=True)
            expect(
                pinned.get_by_role("button", name="升级前保存的内部引用", exact=True)
            ).to_be_visible()
            group.click()
            expect(group).to_have_attribute("aria-expanded", "false")
            nav.get_by_role("button", name=f"置顶项目：{proj.name}", exact=True).click()
            expect(
                pinned.get_by_role("button", name=proj.name, exact=True)
            ).to_have_attribute("aria-expanded", "false")
            assert (
                api("sidebar")["projects"][pid]["collapsed"]
                and citing in api("sidebar")["chats"]
            )
            pg2.reload()
            expect(other_group).to_be_visible()
            expect(
                pinned.get_by_role("button", name=proj.name, exact=True)
            ).to_have_attribute("aria-expanded", "false")
            expect(
                pinned.get_by_role("button", name="升级前保存的内部引用", exact=True)
            ).to_be_visible()
            expect(
                nav.get_by_role("button", name="升级前的本地记录", exact=True)
            ).to_have_count(0)
            stage = "check-latest"
            pg2.get_by_role("button", name="连接与设置", exact=True).click()
            pg2.get_by_role("button", name="检查更新", exact=True).click()
            expect(
                pg2.get_by_role("region", name="软件更新").locator(".updateNote")
            ).to_contain_text("当前已是最新稳定版（v" + VERSION + "）", timeout=150000)
            pg2.get_by_role("region", name="软件更新").screenshot(
                path=str(root / "update.png")
            )
            wait(lambda: not list(inst.glob(".inkharbor-update-*")), 18)
            assert "已安装" in api("health")["lastUpdate"]
            browser.close()
        report.update(
            outcome="passed",
            signedExeSHA256=expected,
            downloadedAndConfirmedInBrowser=True,
            restarted=True,
            projectAndHistoryPreserved=True,
            preferencesPreserved=True,
            savedMessageReferenceResolved=True,
            wholeSessionLinkResolved=True,
            sidebarWorksWithMigratedHistory=True,
            stagingCleaned=True,
            subsequentCheck="up-to-date",
        )
    except Exception as exc:
        report.update(stage=stage, errorClass=type(exc).__name__)
    finally:
        try:
            if marker.exists():
                _, api = connect(json.loads(marker.read_text()))
                api("quit", "POST", {})
        except Exception:
            pass
        if proc and proc.poll() is None:
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                kill_owned(proc)
        (root / "result.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
        )
        print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0 if report["outcome"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
