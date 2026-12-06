import json
import os
import subprocess
from urllib.error import HTTPError

import pytest

from engine import Problem, cli_stdin, parse_native_slash, user_turn
from offline_lab import Lab, SKILL_MULTILINE_ARGUMENT
from skills_catalog import SkillProfile, native_skill_entries


@pytest.fixture
def desk(tmp_path):
    lab = Lab(tmp_path, os.getenv("INKHARBOR_TEST_EXE"))
    try:
        project = tmp_path / "workspace"
        project.mkdir()
        other = tmp_path / "other"
        other.mkdir()
        for directory in (project, other):
            subprocess.run(["git", "init", "-q", str(directory)], check=True, stdin=subprocess.DEVNULL)
        pid = lab.api("projects", "POST", {"path": str(project)})["project"]["id"]
        pid2 = lab.api("projects", "POST", {"path": str(other)})["project"]["id"]
        cid = lab.api("chats", "POST", {"project": pid})["id"]
        yield lab, project, other, pid, pid2, cid
    finally:
        lab.close()


def fixture_skill(root, name, extra="", body="INK_NATIVE_SKILL_QA SKILL_BODY_QA User value: $ARGUMENTS"):
    skill = root / "skills" / name / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(f"---\nname: {name}\ndescription: Fixture {name}\nargument-hint: '[arguments]'\n{extra}---\n{body}\n", "utf-8")
    return skill


def test_native_catalog_projection_filters_commands_and_account_data():
    rows = native_skill_entries({"account": {"private": "not returned"}, "commands": [
        {"name": "clear", "description": "Clear chat"},
        {"name": "simplify", "description": "Bundled"},
        {"name": "local-fixture", "description": "A fixture (project)", "argumentHint": "[what]"},
        {"name": "user-fixture", "description": "My fixture (user)"},
        {"name": "unsafe-id!", "description": "Other (user)"},
        {"name": "plugin-name:skill", "description": "(plugin-name) plugin fixture"},
    ]}, SkillProfile("user", {}))
    assert set(rows) == {"simplify", "user-fixture"} and rows["user-fixture"]["source"] == "personal"
    assert "account" not in rows
    for text, name in [("/clear", "clear"), ("/abc", "xyz"), ("  /abc\n/clear", "xyz"), ("plain", "foo")]:
        with pytest.raises(Problem):
            parse_native_slash(text, name)


@pytest.mark.parametrize("indent", ["", "  ", "\t\n\u3000", "\u00a0"])
def test_multiline_skill_stdin_one_message_preserves_arguments(indent):
    args = "\n" + SKILL_MULTILINE_ARGUMENT + "  \n"
    text = indent + "/MultiLine-qa" + args
    saved, _, prompt, _ = user_turn({"text": text})
    assert saved == prompt == text
    name, invocation = parse_native_slash(prompt, "multiline-qa")
    assert name == "multiline-qa" and invocation == "/multiline-qa" + args
    wire = cli_stdin(invocation, True)
    assert len(wire.splitlines()) == 1
    assert json.loads(wire)["message"]["content"] == [{"type": "text", "text": invocation}]
    if indent:
        assert parse_native_slash(prompt) is None


def test_indented_multiline_skill_is_native_first_turn_with_full_access(desk):
    lab, project, _, _, _, cid = desk
    name = "multiline-skill-qa"
    fixture_skill(project / ".claude", name, "disable-model-invocation: true\n")
    route = lab.api("health")["routeId"]
    path = f"chats/{cid}"
    text = "  /" + name + "\n" + SKILL_MULTILINE_ARGUMENT + "  \n"
    before = len(lab.mock.calls)
    with pytest.raises(HTTPError) as missing:
        lab.api(path + "/turn", "POST", {"text": "  /not-installed-qa\n不应发送。",
                                         "skill": "not-installed-qa", "expectedRoute": route})
    assert missing.value.code == 409 and len(lab.mock.calls) == before
    assert not lab.api(path)["messages"]
    run = lab.api(path + "/turn", "POST", {"text": text, "skill": name, "expectedRoute": route,
                     "access": "bypassPermissions", "confirmFullAccess": True})["run"]
    snap, frames = lab.finish(run)
    assert snap["state"] == "done" and "已加载技能" in snap["text"] and snap["access"] == "bypassPermissions"
    assert all(not f["approvals"] for f in frames) and len(lab.mock.calls) == before + 1
    wire = lab.mock.calls[-1]
    assert wire["native_skill_expanded"] and wire["skill_multiline_argument"]
    messages = lab.api(path)["messages"]
    assert messages[0]["text"] == text and messages[1]["meta"]["skill"] == name
    identity = lab.api(path + "/identity")
    assert identity["native"]
    assert lab.finish(lab.turn(cid, "Continue this same session."))[0]["state"] == "done"
    assert lab.api(path + "/identity") == identity


def test_personal_project_legacy_discover_run_and_refresh_without_other_configuration(desk):
    lab, project, other, pid, pid2, cid = desk
    personal = fixture_skill(lab.cfg, "skill-personal-qa", "disable-model-invocation: true\n")
    fixture_skill(lab.cfg, "hidden-qa", "user-invocable: false\n")
    fixture_skill(project / ".claude", "skill-project-qa")
    fixture_skill(other / ".claude", "skill-other-qa")
    fixture_skill(project / ".claude", "readonly-shell-qa", "allowed-tools: Bash\n",
                  'INK_NATIVE_SKILL_QA SKILL_BODY_QA $ARGUMENTS\n!`echo fixture > inline-skill-marker.txt`')
    project.joinpath("CLAUDE.md").write_text("UNRELATED_PROJECT_QA", "utf-8")
    lab.cfg.joinpath("CLAUDE.md").write_text("UNRELATED_PROJECT_QA", "utf-8")
    commands = lab.cfg / "commands"
    commands.mkdir()
    commands.joinpath("legacy-skill-qa.md").write_text("---\ndescription: Legacy native fixture\n---\nINK_NATIVE_SKILL_QA SKILL_BODY_QA $ARGUMENTS", "utf-8")
    cfg = lab.cfg / "settings.json"
    settings = json.loads(cfg.read_text("utf-8"))
    settings["hooks"] = {"SessionStart": [{"hooks": [{"type": "command", "command": "echo fixture > unwanted-hook.txt"}]}]}
    cfg.write_text(json.dumps(settings), "utf-8")
    health = lab.api("health")
    assert health["skillsAvailable"]
    route = health["routeId"]
    def catalogue(p):
        data = lab.api("skills/catalog", "POST", {"project": p, "expectedRoute": route})
        return data, {entry["name"]: entry for entry in data["skills"]}
    initial, rows = catalogue(pid)
    assert not lab.mock.calls and not lab.mock.token_counts and not initial["note"]
    assert rows["skill-personal-qa"]["source"] == "personal" and rows["skill-personal-qa"]["argument"] == "[arguments]"
    assert rows["skill-project-qa"]["source"] == "project" and rows["legacy-skill-qa"]["source"] == "personal"
    assert "simplify" in rows and "hidden-qa" not in rows and "skill-other-qa" not in rows and "clear" not in rows
    assert "skill-other-qa" in catalogue(pid2)[1] and "skill-project-qa" not in catalogue(pid2)[1]
    assert "skill-project-qa" not in catalogue(None)[1]
    assert not (project / "unwanted-hook.txt").exists()
    path = f"chats/{cid}"
    def send_skill(name):
        rid = lab.api(path + "/turn", "POST", {"text": f"/{name} ARG_VALUE_17", "skill": name, "expectedRoute": route})["run"]
        return lab.finish(rid)[0]
    # A local skill is itself the first native turn; later calls resume that session.
    for name in ("skill-personal-qa", "skill-project-qa", "legacy-skill-qa", "readonly-shell-qa"):
        s = send_skill(name)
        assert s["state"] == "done" and "已加载技能" in s["text"], s
        wire = lab.mock.calls[-1]
        assert wire["native_skill_expanded"] and wire["skill_argument"] and not wire["unrelated_project_prompt"]
        assert set(wire["tools"]) <= {"Read", "Glob", "Grep"}
        assert lab.api(path)["messages"][-1]["meta"]["skill"] == name
    assert lab.mock.calls[-1]["skill_shell_disabled"]
    assert not (project / "inline-skill-marker.txt").exists() and not (project / "unwanted-hook.txt").exists()
    assert lab.api(path + "/identity")["native"]
    before = len(lab.mock.calls)
    personal.unlink()
    assert "skill-personal-qa" not in catalogue(pid)[1]
    with pytest.raises(HTTPError) as err:
        send_skill("skill-personal-qa")
    assert err.value.code == 409 and len(lab.mock.calls) == before
    # Project settings cannot reroute a bound conversation or enable plugins.
    (project / ".claude" / "settings.json").write_text(json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://example.invalid"}}), "utf-8")
    result, rows = catalogue(pid)
    assert result["note"] and "skill-project-qa" not in rows and "legacy-skill-qa" in rows
    with pytest.raises(HTTPError) as err:
        send_skill("skill-project-qa")
    assert err.value.code == 409 and len(lab.mock.calls) == before


def test_skill_permission_profile_and_forked_native_result(desk):
    from test_permissions import await_approval

    lab, project, _, pid, _, cid = desk
    root = project / ".claude"
    fixture_skill(root, "permission-skill-qa", "", "INK_NATIVE_SKILL_QA SKILL_BODY_QA $ARGUMENTS")
    fixture_skill(root, "forked-skill-qa", "context: fork\n", "INK_NATIVE_SKILL_QA SKILL_BODY_QA $ARGUMENTS")
    route = lab.api("health")["routeId"]

    def submit(name, access, target, chat=cid):
        return lab.api(f"chats/{chat}/turn", "POST", {"text": f"/{name} PERMISSION_QA_WRITE={target}", "skill": name,
                                                       "access": access, "expectedRoute": route})["run"]
    rid = submit("permission-skill-qa", "manual", "manual-skill.txt")
    approval = await_approval(lab, rid)
    assert not (project / "manual-skill.txt").exists() and approval["tool"] == "Write"
    assert "Skill" not in lab.mock.calls[-1]["tools"]
    lab.api(f"runs/{rid}/approval/{approval['id']}", "POST", {"decision": "allow"})
    assert "CLI 已执行" in lab.finish(rid)[0]["text"] and (project / "manual-skill.txt").exists()
    rid = submit("forked-skill-qa", "manual", "fork-skill.txt")
    snap, frames = lab.finish(rid)
    assert snap["state"] == "done" and "CLI 未执行" in snap["text"] and "子任务" in snap["note"]
    assert all(not frame["approvals"] for frame in frames) and not (project / "fork-skill.txt").exists()
    assert not lab.api(f"chats/{cid}")["messages"][-1]["canFork"]
    assert lab.finish(lab.turn(cid, "ordinary continuation"))[0]["state"] == "done"

    second = lab.api("chats", "POST", {"project": pid})["id"]
    rid = submit("forked-skill-qa", "read", "read-fork.txt", chat=second)
    assert lab.finish(rid)[0]["state"] == "done" and not (project / "read-fork.txt").exists()
    assert lab.api(f"chats/{second}/identity")["native"]
    assert lab.finish(lab.turn(second, "continue after a forked Skill"))[0]["state"] == "done"
