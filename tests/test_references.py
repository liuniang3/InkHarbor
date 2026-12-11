"""Reference grammar, ownership, consent, native stdin and historical stable IDs."""

import os, sqlite3, sys, uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import Problem, user_turn
from references import LINKS, prepare_references
from store import Store
from offline_lab import Lab


def uri(c, m):
    return f"inkharbor://chat/{c}/message/{m}"


@pytest.fixture
def source(tmp_path):
    db = Store(tmp_path / "history.sqlite3")
    cid = db.create()
    db.rename(cid, "合成来源标题")
    mid, _, _ = db.begin(cid, "neighboring private text", [], "default")
    db.save(cid, mid, "🌿\r\n唯一允许的引文\r后段", "done", "")
    yield db, cid, mid, uri(cid, mid)
    db.db.close()


def test_reference_preserves_link_and_adds_address_without_original_body(source):
    db, cid, _, link = source
    text, attachments, prompt, _ = user_turn({"text": f"参见（{link}）。[副本]({link})", "files": [{"name": "a.txt", "text": link}]})
    sent, receipts, additions = prepare_references(db, text, prompt, {})
    assert sent.count(link) == 2 and not receipts and additions == [sent.split("（", 1)[1].split("）。", 1)[0]]
    assert cid in additions[0] and "唯一允许" not in sent
    # An explicitly selected file remains byte-for-byte content, not part of
    # composer-link processing; its literal text still cannot resolve a chat.
    assert attachments[0].data == link.encode('utf-8')
    for bad in (
        "bad" + link,
        "https://example.invalid/" + link,
        link + "?more",
        link + "/bad",
        link + ".invalid",
        link + "#key=x",
        link + "0",
    ):
        assert not LINKS.search(bad)


def test_only_selected_normalized_unicode_and_no_recursive_lookup(source):
    db, c, m, link = source
    nested = uri(str(uuid.uuid4()), str(uuid.uuid4()))
    db.save(c, m, "🌿\r\n唯一允许的引文 " + nested + " NEVER_INCLUDE_TAIL", "done", "")
    row = db.reference(c, m)
    assert set(row) == {"id", "title", "role", "text"} and row["text"][1] == "\n"
    item = {"uri": link, "start": 2, "end": row["text"].index(" NEVER")}
    data = {"quotedReferences": [item], "referenceRoute": "A"}
    sent, rec, additions = prepare_references(db, link, link, data)
    assert rec == [item] and f"唯一允许的引文 {nested}" in sent
    for x in ("🌿", "NEVER_", "neighboring private text"):
        assert x not in sent
    b = db.create()
    db.begin(b, link, [], "default", quotes=rec)
    assert (
        db.detail(b)["messages"][0]["quotes"] == rec
        and db.detail(b)["messages"][0]["text"] == link
    )
    assert db.detail(b)["title"] == "引用消息"
    db.rename(c, "renamed")
    assert db.reference(c, m)["title"] == "renamed"
    db.remove(c)
    with pytest.raises(Problem) as e:
        prepare_references(db, link, link, data)
    assert e.value.status == 404


@pytest.mark.parametrize(
    "case",
    [
        "wrong-owner",
        "wrong-message",
        "duplicate",
        "not-mentioned",
        "too-many",
        "negative",
        "too-long",
        "empty",
        "past-end",
        "bool",
        "client-text",
        "non-list",
        "unfinished",
    ],
)
def test_bad_reference_refused(source, case):
    db, c, m, link = source
    item = {"uri": link, "start": 0, "end": 1}
    data = {"quotedReferences": [item], "referenceRoute": "A"}
    text = link
    if case == "wrong-owner":
        item["uri"] = text = uri(db.create(), m)
    elif case == "wrong-message":
        item["uri"] = text = uri(c, str(uuid.uuid4()))
    elif case == "duplicate":
        data["quotedReferences"] *= 2
    elif case == "not-mentioned":
        text = "different turn"
    elif case == "too-many":
        data["quotedReferences"] *= 5
    elif case == "negative":
        item["start"] = -1
    elif case == "too-long":
        item["end"] = 6001
    elif case == "empty":
        item["end"] = 0
    elif case == "past-end":
        item["end"] = 99
    elif case == "bool":
        item["start"] = False
    elif case == "client-text":
        item["text"] = "unreviewed client material"
    elif case == "non-list":
        data["quotedReferences"] = link
    elif case == "unfinished":
        db.save(c, m, "still writing", "running", "")
    with pytest.raises(Problem):
        prepare_references(db, text, text, data)


def test_old_message_ids_survive_schema_migration(tmp_path):
    path = tmp_path / "history.sqlite3"
    c, m = str(uuid.uuid4()), str(uuid.uuid4())
    with sqlite3.connect(path) as legacy:
        legacy.executescript(
            'CREATE TABLE chats(id TEXT PRIMARY KEY,title TEXT NOT NULL,updated INTEGER NOT NULL,native TEXT,model TEXT NOT NULL DEFAULT "default"); CREATE TABLE messages(seq INTEGER PRIMARY KEY,id TEXT UNIQUE NOT NULL,chat TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,role TEXT NOT NULL,text TEXT NOT NULL,files TEXT NOT NULL,state TEXT NOT NULL,note TEXT NOT NULL,created INTEGER NOT NULL);'
        )
        legacy.execute(
            "insert into chats(id,title,updated) values(?,?,0)", (c, "older")
        )
        legacy.execute(
            "insert into messages(id,chat,role,text,files,state,note,created) values(?,?,'user','原消息','[]','done','',1)",
            (m, c),
        )
    for _ in range(2):
        db = Store(path)
        assert db.detail(c)["messages"][0]["quotes"] == []
        assert db.reference(c, m)["text"] == "原消息"
        db.db.close()


def test_authenticated_preview_and_failed_submit_no_cli(tmp_path):
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        c = lab.api("chats", "POST", {})["id"]
        b = lab.api("chats", "POST", {})["id"]
        m = str(uuid.uuid4())
        link = uri(c, m)
        with sqlite3.connect(lab.data / "history.sqlite3") as con:
            con.execute(
                "insert into messages(id,chat,role,text,files,state,note,created) values(?,?,'user','私有原文','[\"not-in-preview.txt\"]','done','',1)",
                (m, c),
            )
        path = f"chats/{c}/messages/{m}"
        assert lab.api(path) == {
            "id": m,
            "text": "私有原文",
            "role": "user",
            "title": "新对话",
        }
        with pytest.raises(HTTPError) as e:
            urlopen(lab.origin + "/api/" + path)
        assert e.value.code == 401
        with pytest.raises(HTTPError) as e:
            lab.api(f"chats/{b}/messages/{m}")
        assert e.value.code == 404
        payload = {
            "text": link,
            "quotedReferences": [{"uri": link, "start": 0, "end": 2}],
            "referenceRoute": "obsolete",
        }
        lab.api("chats/" + c, "DELETE", {})
        payload["referenceRoute"] = lab.api("health")["routeId"]
        with pytest.raises(HTTPError) as e:
            lab.api(f"chats/{b}/turn", "POST", payload)
        assert (
            e.value.code == 404
            and not lab.mock.calls
            and not lab.api("chats/" + b)["messages"]
        )
    finally:
        lab.close()


def test_more_than_twelve_links_and_four_full_excerpts(tmp_path):
    from references import prepare_references

    db = Store(tmp_path / "many.sqlite3")
    text = "合成正文" * 1600
    uris = []
    for _ in range(14):
        chat = db.create()
        mid, sid, _ = db.begin(chat, "source", [], "default")
        db.save(chat, mid, text, "done", "", sid)
        uris.append(f"inkharbor://chat/{chat}/message/{mid}")
    raw = "\n".join(uris)
    sent, receipts, additions = prepare_references(db, raw, raw, {
        "quotedReferences": [{"uri": uri, "start": 0, "end": len(text)} for uri in uris[:7]],
    })
    assert sent.count("CC Frontstage 定位信息") == 14 and all(uri in sent for uri in uris)
    assert len(receipts) == 7 and len(additions) == 21
    assert sent.count(text) == 7
