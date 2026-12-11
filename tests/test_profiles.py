import hashlib, json, os, sqlite3, subprocess, sys
from pathlib import Path

import pytest
from offline_lab import Lab, ROOT
from app_version import PRODUCT
import profiles
from store import Store


def seed(root):
    root.mkdir(parents=True)
    store = Store(root / "history.sqlite3")
    cid = store.create(None)
    with store.db:
        store.db.execute("update chats set title=?,native=? where id=?",
                         ("旧会话 · 本地夹具", "23000000-0000-4000-8000-000000000001", cid))
        store.db.execute("insert or replace into prefs(key,val) values('defaultEffort','high')")
    store.db.close()
    paths = {"WebView2/Default/Preferences": b"{\"example\":true}",
             "pingcodes.quota.dpapi": b"opaque fixture, not a credential",
             "images/fixture.png": b"local image bytes", "attachments/note.txt": b"attachment",
             "turn-files-fixture/1/x.txt": b"interrupted attachment",
             "workspace/generated.txt": b"native cwd content"}
    for name, raw in paths.items():
        p = root / name; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(raw)
    return cid, paths


@pytest.mark.parametrize("prior", ["InkHarbor", "PingDesk"])
def test_default_migrate_once_and_keep_original_workspace(tmp_path, monkeypatch, prior):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    old = tmp_path / prior
    cid, files = seed(old)
    storage = profiles.default_data_root()
    assert storage == tmp_path / PRODUCT and not storage.exists()
    result = profiles.choose_profile(old)
    try:
        assert result.root == storage and result.workspace == old / "workspace"
        assert profiles.origin_of(storage) == prior
        assert profiles.update_status_root(old) == storage
        for name, raw in files.items():
            assert (old / name).read_bytes() == raw
            if not name.startswith("workspace/"):
                assert (storage / name).read_bytes() == raw
        with sqlite3.connect(storage / "history.sqlite3") as db:
            assert db.execute("select title from chats where id=?",(cid,)).fetchone()[0]=="旧会话 · 本地夹具"
        assert not (storage / "instance.json").exists()
        with pytest.raises(profiles.ProfileBusy):
            profiles.choose_profile()
    finally:
        result.close()
    (storage / "attachments/note.txt").write_text("new active value")
    again = profiles.choose_profile()
    try:
        assert again.root == storage and again.workspace == old / "workspace"
        assert (storage / "attachments/note.txt").read_text() == "new active value"
        assert (old / "attachments/note.txt").read_bytes() == b"attachment"
    finally:
        again.close()


def test_failed_migration_continues_using_old_profile_and_retries(tmp_path, monkeypatch):
    old = tmp_path / "InkHarbor"
    _, files = seed(old)
    before = hashlib.sha256((old / "history.sqlite3").read_bytes()).hexdigest()
    original = profiles._copy_tree
    def fail(s, d, web=False):
        if s.name == "WebView2": raise PermissionError()
        return original(s, d, web)
    with monkeypatch.context() as patch:
        patch.setattr(profiles, "_copy_tree", fail)
        fallback = profiles.choose_profile(base=tmp_path)
        try:
            assert fallback.fallback and fallback.root == old and fallback.workspace == old / "workspace"
            assert not (tmp_path / PRODUCT).exists()
            assert hashlib.sha256((old / "history.sqlite3").read_bytes()).hexdigest() == before
        finally:
            fallback.close()
    repaired = profiles.choose_profile(base=tmp_path)
    try: assert repaired.root == tmp_path / PRODUCT and not repaired.fallback
    finally: repaired.close()


def test_migration_declines_while_old_profile_is_in_use(tmp_path):
    old = tmp_path / "InkHarbor"
    seed(old)
    with profiles.instance_lock(old):
        with pytest.raises(profiles.ProfileBusy): profiles.choose_profile(base=tmp_path)
        assert not (tmp_path / PRODUCT).exists()


def test_isolated_default_launcher_migrates_and_recovers_on_restart(tmp_path):
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        lab.halt()
        base = Path(lab.env["LOCALAPPDATA"])
        old = base / "InkHarbor"
        cid, _ = seed(old)
        lab.base_data = base / PRODUCT  # same selection path as a new launch/update
        lab.start()
        assert lab.api("chats/"+cid)["title"] == "旧会话 · 本地夹具"
        lab.api("chats/"+cid, "PATCH", {"title":"新版保存"})
        assert json.loads((lab.data / "instance.json").read_bytes())["app"] == PRODUCT
        lab.halt(); lab.start()
        assert lab.api("chats/"+cid)["title"] == "新版保存"
        with sqlite3.connect(old / "history.sqlite3") as db:
            assert db.execute("select title from chats where id=?", (cid,)).fetchone()[0] == "旧会话 · 本地夹具"
        assert not lab.mock.calls
    finally:
        lab.close()
