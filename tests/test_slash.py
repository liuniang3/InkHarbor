import json
import os
from urllib.error import HTTPError

import pytest

from engine import Problem, Transcript, cli_args, cli_stdin, parse_native_slash, user_turn
from offline_lab import Lab


@pytest.fixture
def lab(tmp_path):
    box = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        yield box
    finally:
        box.close()


@pytest.mark.parametrize("text", ["我想了解 /compact", "`/compact`", "提示\n/context", "/tmp/test.txt", "//server/share", " /compact", "\n/compact", "　/context"])
def test_literal_slash_input_is_not_a_command(text):
    saved, _, prompt, _ = user_turn({"text": text})
    assert saved == prompt == text and parse_native_slash(prompt) is None


@pytest.mark.parametrize("text", ["/", "/  ", "/context extra", "/compact\nmore", "/clear", "/plugin:skill", "/model sonnet"])
def test_unknown_or_invalid_commands_not_sent_as_prompts(text):
    with pytest.raises(Problem):
        parse_native_slash(user_turn({"text": text})[0])


def test_only_one_allowlisted_native_text_block_and_no_safety_relaxation():
    ordinary = cli_args(["claude"], "uuid", True, "default", project=True)
    assert "--disable-slash-commands" not in ordinary
    assert "--disable-slash-commands" in cli_args(["claude"], "uuid", True, "default", literal_slash=True)
    assert cli_stdin(" /compact") == b" /compact"
    command, text = parse_native_slash("/CoMPact\t保留重点")
    assert (command, text) == ("compact", "/compact 保留重点")
    for name in ("context", "compact"):
        args = cli_args(["claude"], "uuid", True, "default", project=True, slash=name)
        assert args[args.index("--input-format") + 1] == "stream-json"
        assert "--disable-slash-commands" not in args
        assert ("--no-session-persistence" in args) == (name == "context")
        assert "--resume" in args
        assert not set(args) & {"--safe-mode", "--strict-mcp-config", "--setting-sources", "--tools"}
        assert args[args.index("--permission-mode") + 1] == "manual"
    payload = cli_stdin(text, command).splitlines()
    assert len(payload) == 1
    assert json.loads(payload[0])["message"] == {"role": "user", "content": [{"type": "text", "text": text}]}
    for resumed, slash in [(True, "clear"), (False, "compact")]:
        with pytest.raises(Problem):
            cli_args(["claude"], "uuid", resumed, "default", slash=slash)


def test_command_result_requires_native_evidence_not_exit_zero():
    t = Transcript()
    t.feed({"type": "system", "subtype": "init", "slash_commands": ["context", "compact"]})
    for turns, text in [(1, "## Context Usage\nmodel-authored answer"), (0, "Unknown command: /context")]:
        t.feed({"type": "result", "subtype": "success", "num_turns": turns, "result": text})
        assert t.slash_result("context")[0] == ""
        assert t.slash_result("compact")[0] == ""
    t.feed({"type": "system", "subtype": "compact_boundary", "compact_metadata": {"trigger": "auto"}})
    assert t.slash_result("compact")[0] == ""


def test_native_context_compaction_resume_and_literal_wire(lab):
    h = lab.api("health")
    assert {c["name"] for c in h["slashCommands"] if c["available"]} == {"context", "compact"}
    cid = lab.api("chats", "POST", {})["id"]
    chat = f"chats/{cid}"

    def send(text):
        return lab.finish(lab.turn(cid, text))[0]

    for text in ("REMEMBER PINE-27", "原生对话二", "原生对话三", "原生对话四"):
        assert send(text)["state"] == "done"
    identity = lab.api(chat + "/identity")
    assert identity["native"] and lab.api(chat)["nativeReady"]
    cfg = lab.cfg.resolve()
    if os.name == "nt":
        # Claude encodes the full cwd in the project folder; pytest workdirs
        # can make the log path longer than the legacy Win32 limit.
        path = str(cfg)
        cfg = type(cfg)("\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path)
    native = next(cfg.glob("projects/*/" + identity["id"] + ".jsonl"))
    original_native = native.read_bytes()
    original = lab.api(chat)["messages"]
    before = len(lab.mock.calls)
    for _ in range(2):
        report = send("/context")
        assert report["state"] == "done" and "## Context Usage" in report["text"]
    assert len(lab.mock.calls) == before and lab.mock.token_counts
    assert native.read_bytes() == original_native

    result = send("/compact COMPACT_FOCUS_QA")
    assert result["state"] == "done" and "已压缩当前会话" in result["text"]
    assert len(lab.mock.calls) == before + 1 and lab.mock.calls[-1]["native_summary"]
    assert any(r.get("subtype") == "compact_boundary" and r.get("compactMetadata", {}).get("trigger") == "manual"
               for r in map(json.loads, native.read_text("utf-8").splitlines()))

    # Resume immediately after a persisted slash command: CLI text stdin can
    # otherwise combine pending local-command output with the next slash.
    assert send("/context")["state"] == "done"
    assert "已接回压缩后的上下文" in send("CHECK_COMPACT_RESUME")["text"]
    for _ in range(2):
        calls = len(lab.mock.calls)
        short = send("/compact")
        # The minimum compactable context is a native CLI decision, and changed
        # across releases. Either require the refusal or a genuine native summary.
        if short["state"] == "done":
            assert "已压缩当前会话" in short["text"]
            assert len(lab.mock.calls) == calls + 1 and lab.mock.calls[-1]["native_summary"]
        else:
            assert short["state"] == "error" and "上下文太短" in short["note"]
            assert len(lab.mock.calls) == calls
    after = lab.api(chat)["messages"]
    assert after[:len(original)] == original and lab.api(chat + "/identity") == identity
    for row in after[len(original) + 1::2]:
        if "slash" in row["meta"]:
            assert row["meta"]["slash"] in {"context", "compact"} and not row["canFork"]
    assert "收到字面斜杠" in send(" /compact SLASH_LITERAL_QA")["text"]
    assert send("/usr/share/example.md\n这是一条普通消息")["state"] == "done"


def test_rejected_native_turn_never_runs_or_alters_history(lab):
    cid = lab.api("chats", "POST", {})["id"]
    path = f"chats/{cid}"

    def reject(data, code):
        old = lab.api(path)["messages"]
        calls = len(lab.mock.calls), lab.mock.token_counts
        with pytest.raises(HTTPError) as err:
            lab.api(path + "/turn", "POST", data)
        assert err.value.code == code
        assert lab.api(path)["messages"] == old
        assert (len(lab.mock.calls), lab.mock.token_counts) == calls

    reject({"text": "/compact"}, 409)
    assert lab.finish(lab.turn(cid, "start"))[0]["state"] == "done"
    for data in (
        {"text": "/clear", "slash": "compact"},
        {"text": "/plugin:unknown"},
        {"text": "/context argument"},
        {"text": "/compact\n/clear"},
        {"text": "/compact", "files": [{"name": "never.md", "text": "never sent"}]},
        {"text": "/context", "quotedReferences": [{"uri": "never"}]},
        {"text": "/compact inkharbor://session/" + cid},
    ):
        reject(data, 400)
    reject({"text": "/compact", "expectedRoute": "changed"}, 409)
    lab.api(path, "PATCH", {"archived": True})
    reject({"text": "/context"}, 409)
