"""Explicit Skill profile for the original CLI; no Skill body becomes an app prompt."""

from dataclasses import dataclass
import json
import os
import re
from pathlib import Path

SKILL_NAME = re.compile(r"[a-z0-9][a-z0-9_:-]{0,99}")
# The CLI's initialize reply mixes executable commands and skills. Only the
# documented/verified general-purpose bundled skills below are treated as skills.
BUNDLED = {
    "simplify": "检查并改进代码质量",
    "code-review": "检查代码并提出改进建议",
    "verify": "帮助核对实现和测试结果",
    "claude-api": "Claude API 开发参考",
}
RESERVED = frozenset({"help", "new", "model", "effort", "context", "compact", "skills", "reload-skills",
                      "clear", "exit", "quit", "config", "usage", "status", "init", "review", "goal",
                      "security-review", "heapdump", "insights", "team-onboarding"})
MAX_SETTINGS = 2 * 1024 * 1024


@dataclass
class SkillProfile:
    sources: str
    settings: dict
    local: bool = True
    note: str = ""


def setting_file(path):
    try:
        with path.open("rb") as f:
            raw = f.read(MAX_SETTINGS + 1)
    except FileNotFoundError:
        return {}
    if len(raw) > MAX_SETTINGS:
        raise ValueError("configuration too large")
    out = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(out, dict):
        raise ValueError("invalid settings")
    return out


def skill_profile(folder, project):
    # Discovery only. No prompt; don't fire hooks/inline shell merely by opening
    # a picker. A submitted skill uses the unmodified native runtime settings.
    return SkillProfile("user,project,local" if project else "user", {"disableAllHooks": True, "disableSkillShellExecution": True})


def tiny_text(value, limit):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split()).strip()[:limit]


def native_skill_entries(init, profile):
    """Project only displayable, invocable skills; never export account/agents/raw init."""
    commands = init.get("commands")
    if not isinstance(commands, list):
        return {}
    items = {}
    for entry in commands[:1000]:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not SKILL_NAME.fullmatch(name) or name in RESERVED:
            continue
        raw_description = entry.get("description")
        raw_description = raw_description.strip() if isinstance(raw_description, str) else ""
        source = re.search(r"\s+\((user|project|managed)\)$", raw_description)
        description = tiny_text(raw_description, 600)
        if source and profile.local and (source[1] != "project" or "project" in profile.sources.split(",")):
            kind = {"user": "personal", "project": "project", "managed": "managed"}[source[1]]
            description = tiny_text(raw_description[:source.start()], 250)
        elif ":" in name and re.match(r"^\([\w.@-]+\)\s", description):
            kind = "plugin"
        elif name in BUNDLED and not source and not description.startswith("("):
            kind, description = "bundled", BUNDLED[name]
        else:
            continue
        items.setdefault(name, {"name": name, "description": description[:250] or "Claude Code 原生 Skill",
                                "source": kind, "argument": tiny_text(entry.get("argumentHint"), 100), "available": True})
    return dict(sorted(items.items(), key=lambda row: (row[1]["source"] == "bundled", row[0])))
