"""Read-only host smoke: packaged UI + real local settings. Never sends a turn."""

import json, os, pathlib, sys, subprocess, tempfile, time
from urllib.request import Request, urlopen
from playwright.sync_api import sync_playwright, expect

exe = pathlib.Path(sys.argv[1]).resolve()
qa = pathlib.Path(sys.argv[2]).resolve()
root = pathlib.Path(tempfile.mkdtemp(dir=qa.parent, prefix="host-preflight-"))
proc = subprocess.Popen(
    [str(exe), "--no-browser", "--data-dir", str(root)],
    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
)
mark = root / "instance.json"
try:
    end = time.monotonic() + 30
    while not mark.exists() and time.monotonic() < end:
        time.sleep(0.1)
    info = json.loads(mark.read_text())
    origin = "http://127.0.0.1:" + str(info["port"])
    hdr = {
        "Origin": origin,
        "Authorization": "Bearer " + info["key"],
        "Content-Type": "application/json",
    }

    def api(path, data=None):
        with urlopen(
            Request(origin + "/api/" + path, data=data, headers=hdr), timeout=15
        ) as r:
            return json.load(r)

    h = api("health")
    assert h["cli"] and "version" in h
    print(
        "HOST PREFLIGHT:",
        h["appVersion"],
        "CLI present:",
        h["cli"],
        "route ready:",
        h["ready"],
    )
    assert api("chats")["chats"] == []
    second = subprocess.run(
        [str(exe), "--no-browser", "--data-dir", str(root)],
        timeout=15,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    assert second.returncode == 0 and json.loads(mark.read_text()) == info
    with sync_playwright() as pw:
        br = pw.chromium.launch(
            channel="msedge" if os.name == "nt" else "chromium", headless=True
        )
        ctx = br.new_context(
            viewport={"width": 1366, "height": 844},
            locale="zh-CN",
            reduced_motion="reduce",
        )
        page = ctx.new_page()
        page.goto(origin + "/#key=" + info["key"])
        expect(page.get_by_role("heading", name="今天，想从哪里开始？")).to_be_visible()
        expect(
            page.get_by_role(
                "button", name="CLI 已就绪" if h["ready"] else "连接待设置"
            )
        ).to_be_visible()
        page.screenshot(path=str(qa / "actual-home.png"))
        page.get_by_role("button", name="连接与设置", exact=True).click()
        expect(page.get_by_role("dialog", name="连接与设置")).to_be_visible()
        page.screenshot(path=str(qa / "actual-setup.png"))
        assert (
            page.get_by_role("button", name="打开 CC Switch", exact=True).is_visible()
            == h["ccSwitch"]
        )
        ctx.close()
        br.close()
    assert api("chats")["chats"] == []
    api("quit", b"{}")
    assert proc.wait(12) == 0
    assert not mark.exists()
    (qa / "host-status.json").write_text(
        json.dumps(
            {**h, "smoke": "packaged UI and singleton; no model request", "turns": 0},
            ensure_ascii=False,
            indent=2,
        ),
        "utf-8",
    )
finally:
    if proc.poll() is None:
        proc.kill()
        proc.wait()
