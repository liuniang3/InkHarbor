"""Start a real v1.0 executable, then upgrade the same isolated history to InkHarbor."""

import json, pathlib, sys, tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tests"))
from offline_lab import Lab

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app_version import VERSION

old, new, output = (pathlib.Path(v).resolve() for v in sys.argv[1:4])
root = pathlib.Path(tempfile.mkdtemp(dir=output.parent, prefix="upgrade-"))
lab = Lab(root, old)
try:
    # Old PingDesk only allowed this synthetic provider label/URL in its guard. Actual traffic remains loopback.
    import sqlite3

    with sqlite3.connect(lab.cc / "cc-switch.db") as old_db:
        old_db.execute(
            "update providers set settings_config=?",
            (json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://api.pingcodes.cc"}}),),
        )
    h0 = lab.api("health")
    assert h0.get("appVersion", "1.0").startswith("1.")
    cid = lab.api("chats", "POST", {})["id"]
    first = lab.finish(lab.turn(cid, "remember PINE-27"))[0]
    assert first["state"] == "done"
    lab.api("chats/" + cid, "PATCH", {"title": "升级前对话"})
    lab.halt()
    lab.exe = new
    lab.start()
    h1 = lab.api("health")
    assert h1["appVersion"] == VERSION
    d = lab.api("chats/" + cid)
    assert (
        d["title"] == "升级前对话"
        and d["project"] is None
        and d["effort"] == "auto"
        and len(d["messages"]) == 2
    )
    assert d["needsRouteConfirmation"]
    run = lab.api(
        "chats/" + cid + "/turn",
        "POST",
        {"text": "RECALL_MARKER", "confirmLegacyRoute": h1["routeId"]},
    )["run"]
    result = lab.finish(run)[0]
    assert (
        result["state"] == "done"
        and "PINE-27" in result["text"]
        and lab.mock.calls[-1]["prior_marker"]
    )
    report = {
        "oldVersion": h0.get("appVersion", "1.0"),
        "newVersion": h1["appVersion"],
        "historyPreserved": True,
        "nativeResumePreserved": True,
        "onDeviceFixtureOnly": True,
    }
    output.write_text(json.dumps(report, indent=2), "utf-8")
    print(report)
finally:
    lab.close()
