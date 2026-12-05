"""DSH session actions through the local API and the real isolated Claude Code CLI."""
import os
import re
import uuid
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest
from offline_lab import Lab


@pytest.fixture
def lab(tmp_path):
    server = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        yield server
    finally:
        server.close()


def new(lab, name, project=None):
    cid = lab.api("chats", "POST", {"project": project})["id"]
    lab.api(f"chats/{cid}", "PATCH", {"title": name})
    return cid


def run(lab, cid, prompt):
    result, _ = lab.finish(lab.turn(cid, prompt))
    assert result["state"] == "done", result.get("note")
    return result


def reject(status, call):
    with pytest.raises(HTTPError) as e:
        call()
    assert e.value.code == status


def test_projects_sort_and_filter_settings_and_safe_removal(lab):
    a, b = lab.root / "one", lab.root / "two"
    a.mkdir(); b.mkdir()
    (a / "keep.txt").write_text("opaque local project data", "utf-8")
    p = lab.api("projects", "POST", {"path": str(a)})["project"]["id"]
    q = lab.api("projects", "POST", {"path": str(b)})["project"]["id"]
    x, y, z = [new(lab, name, folder) for name, folder in (("A", p), ("B", p), ("C", q))]
    for group, src, dst in (("projects", q, p), ("chats", y, x)):
        lab.api(f"sidebar/order/{group}", "POST", {"id": src, "target": dst, "placement": "after"})
        left, right = ({r["id"]: r["manualRank"] for r in lab.api(group)[group]}[i] for i in (src, dst))
        assert left > right
    reject(409, lambda: lab.api("sidebar/order/chats", "POST", {"id": x, "target": z, "placement": "after"}))
    reject(400, lambda: lab.api("sidebar/view", "PATCH", {"archive": "garbage"}))
    view = {"group": "tree", "order": "updated", "archive": "only"}
    assert lab.api("sidebar/view", "PATCH", view) == view
    reject(409, lambda: lab.api("sidebar/order/chats", "POST", {"id": x, "target": y, "placement": "after"}))
    lab.api(f"projects/{p}", "PATCH", {"name": "实验文件夹"})
    assert lab.api(f"chats/{x}")["workspace"]["name"] == "实验文件夹"
    assert not lab.mock.calls
    run(lab, x, "PINE-27 search needle 跨会话检索")
    original = lab.api(f"chats/{x}/identity")
    lab.api("preferences", "PATCH", {"lastProject": p})
    lab.api(f"sidebar/projects/{p}", "PATCH", {"pinned": True, "collapsed": True})
    lab.api(f"projects/{p}", "DELETE", {})
    assert (a / "keep.txt").read_text("utf-8") == "opaque local project data"
    assert {row["id"] for row in lab.api("projects")["projects"]} == {q}
    assert lab.api("preferences")["lastProject"] is None and p not in lab.api("sidebar")["projects"]
    d = lab.api(f"chats/{x}")
    assert d["project"] == p and d["workspace"]["listed"] == 0 and d["workspace"]["path"] == str(a)
    reject(404, lambda: lab.api("chats", "POST", {"project": p}))
    reject(400, lambda: lab.api(f"projects/{p}/show", "POST", {"path": str(b)}))
    lab.halt(); lab.start()
    assert lab.api("sidebar/view") == view
    assert "search needle" in lab.api("sidebar/search?q=NEEDLE")["snippets"][x]
    assert "PINE-27" in run(lab, x, "RECALL_MARKER")["text"]
    assert lab.api(f"chats/{x}/identity") == original
    restored = lab.api("projects", "POST", {"path": str(a)})["project"]
    assert restored["id"] == p and restored["name"] == "实验文件夹"


def test_archive_active_restore_and_read_flags(lab):
    c = new(lab, "运行中的会话")
    run(lab, c, "PINE-27 baseline")
    route_calls = len(lab.mock.calls)
    assert lab.api(f"chats/{c}")["unread"] == 1
    lab.api(f"chats/{c}", "PATCH", {"unread": False})
    assert lab.api(f"chats/{c}")["unread"] == 0
    rid = lab.turn(c, "SLOW_REQUEST")
    assert lab.api(f"runs/{rid}")["state"] == "running"
    reject(409, lambda: lab.api(f"chats/{c}", "PATCH", {"archived": True}))
    lab.api(f"chats/{c}", "PATCH", {"archived": True, "stopActive": True})
    assert lab.finish(rid)[0]["state"] == "stopped"
    assert lab.api(f"chats/{c}")["archived"]
    assert lab.api("health")["busy"] is None
    before = len(lab.mock.calls)
    reject(409, lambda: lab.turn(c, "不会被发送"))
    lab.api(f"chats/{c}", "PATCH", {"archived": False})
    assert len(lab.mock.calls) == before and before - route_calls <= 1
    assert not lab.api(f"chats/{c}")["archived"]
    assert "PINE-27" in run(lab, c, "RECALL_MARKER")["text"]


def test_fork_uses_exact_native_checkpoint_and_never_autosends(lab):
    assert lab.api("health")["fork"]
    c = new(lab, "来源会话")
    reject(409, lambda: lab.api(f"chats/{c}/fork", "POST", {}))
    run(lab, c, "分叉前的第一轮普通消息")
    first = lab.api(f"chats/{c}")["messages"][-1]
    assert first["canFork"] and first["meta"]["model"] and first["meta"]["input"] > 0
    assert "native_anchor" not in first
    run(lab, c, "PINE-27 只有第二轮才有的标记")
    total = len(lab.mock.calls)
    reject(409, lambda: lab.api(f"chats/{c}/fork", "POST", {"message": str(uuid.uuid4())}))
    b = lab.api(f"chats/{c}/fork", "POST", {"message": first["id"]})["id"]
    newer = lab.api(f"chats/{c}/fork", "POST", {})["id"]
    assert len(lab.mock.calls) == total
    d = lab.api(f"chats/{b}")
    assert d["pendingFork"] and d["fork_source"] == c and len(d["messages"]) == 2
    assert "fork_native" not in d and "fork_anchor" not in d and all(not m["canFork"] for m in d["messages"])
    assert lab.api(f"chats/{b}/identity") == {"id": b, "native": False}
    nid = lab.api(f"chats/{c}/identity")["id"]
    assert str(uuid.UUID(nid)) == nid and nid != c
    assert nid not in str(d)
    reject(401, lambda: urlopen(lab.origin + f"/api/chats/{c}/identity", timeout=3))
    lab.halt(); lab.start()
    assert "没有见过" in run(lab, b, "RECALL_MARKER")["text"] and not lab.mock.calls[-1]["prior_marker"]
    assert not lab.api(f"chats/{b}")["pendingFork"]
    first_fork_id = lab.api(f"chats/{b}/identity")
    assert first_fork_id["native"] and first_fork_id["id"] not in {nid, b, c}
    assert "PINE-27" in run(lab, newer, "RECALL_MARKER")["text"] and lab.mock.calls[-1]["prior_marker"]
    run(lab, b, "PINE-27 分支上自己的第三轮")
    assert "PINE-27" in run(lab, b, "RECALL_MARKER")["text"]
    assert lab.api(f"chats/{b}/identity") == first_fork_id
    assert lab.api(f"chats/{c}/identity")["id"] == nid and len(lab.api(f"chats/{c}")["messages"]) == 4


def test_session_link_is_not_native_address_or_implicit_context(lab):
    from engine import user_turn
    from references import prepare_references
    a, b = new(lab, "来源"), new(lab, "另一段会话")
    run(lab, a, "NEVER_INCLUDE_SESSION PINE-27")
    uri = "inkharbor://session/" + a
    text = "CHECK_LOCAL_REFERENCE " + uri + "。"
    class Uncallable:
        def reference(self, *_):
            pytest.fail("Should not look up linked session or message when not requested")
    original, _, prompt, _ = user_turn({"text": text})
    assert prepare_references(Uncallable(), original, prompt, {}, None) == ("CHECK_LOCAL_REFERENCE 〔本机会话链接〕。", [])
    reject(400, lambda: lab.api(f"chats/{b}/turn", "POST", {"text": text, "quotedReferences": [{"uri": uri, "start": 0, "end": 1}], "referenceRoute": lab.api("health")["routeId"]}))
    assert "只有定位标记" in run(lab, b, text)["text"]
    assert lab.api(f"chats/{b}")["messages"][0]["text"] == text
    assert not lab.mock.calls[-1]["prior_marker"]
    assert lab.key not in uri and not re.search(r"[?#]", uri)
