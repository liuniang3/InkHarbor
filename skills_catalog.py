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
# Only these project settings can be loaded in the Skill profile. Never load a
# project's env/auth, plugin or agent configuration into a provider-bound chat.
PROJECT_KEYS = {"$schema", "permissions", "hooks", "disableAllHooks", "disableSkillShellExecution"}
SKILL_ENV = {
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "CLAUDE_CODE_SYNC_PLUGINS": "0",
    "CLAUDE_CODE_SYNC_SKILLS": "0",
    "CLAUDE_CODE_ENABLE_BACKGROUND_PLUGIN_REFRESH": "0",
}
PROJECT_LIMIT = "项目有额外的 Claude 配置，暂不加载项目 Skills；仍可使用个人和内置 Skills。"
USER_LIMIT = "个人配置含当前工作台尚未支持的定制项；暂仅显示内置 Skills。"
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


def no_folder_plugins(root):
    # A skills-directory plugin can also contain agents, modules and hooks.
    # Do not activate one as a side effect of browsing commands.
    try:
        for p in (root / "skills").iterdir():
            if (p / ".claude-plugin").exists():
                return False
    except FileNotFoundError:
        pass
    return True


def project_config_safe(folder, user_dir):
    for cwd in (folder, *folder.parents):
        root = cwd / ".claude"
        if root.resolve() != user_dir:
            settings = setting_file(root / "settings.json")
            if set(settings) - PROJECT_KEYS or not no_folder_plugins(root):
                return False
            permissions = settings.get("permissions", {})
            if not isinstance(permissions, dict) or set(permissions) - {"allow", "ask", "deny"}:
                return False
        git = cwd / ".git"
        if git.is_dir() and (git / "HEAD").is_file() and (git / "objects").is_dir():
            break
        # A linked worktree has a .git file. Checking its ancestors is conservative
        # and keeps unrecognized parent configuration from changing the route.
    return True


def skill_profile(folder, project):
    base = {"disableAllHooks": True, "disableSkillShellExecution": True, "autoMemoryEnabled": False,
            "outputStyle": "default", "env": dict(SKILL_ENV)}
    try:
        user_dir = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").resolve()
        config = setting_file(user_dir / "settings.json")
        # A custom main agent could replace the normal CLI prompt/permissions.
        if config.get("agent") or not no_folder_plugins(user_dir):
            return SkillProfile("user", base, False, USER_LIMIT)
        plugins = config.get("enabledPlugins", {})
        if not isinstance(plugins, dict) or any(not re.fullmatch(r"[a-zA-Z0-9_.@-]{1,180}", p) for p in plugins):
            return SkillProfile("user", base, False, USER_LIMIT)
        # Disable existing user-installed plugin activation for this invocation
        # only. The native CLI still enforces its own organization policies.
        if plugins:
            base["enabledPlugins"] = dict.fromkeys(plugins, False)
    except (OSError, ValueError, RuntimeError, UnicodeError):
        return SkillProfile("user", base, False, USER_LIMIT)
    if project:
        try:
            if project_config_safe(folder, user_dir):
                return SkillProfile("user,project", base)
        except (OSError, ValueError, RuntimeError, UnicodeError):
            pass
        return SkillProfile("user", base, True, PROJECT_LIMIT)
    return SkillProfile("user", base)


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
        elif name in BUNDLED and not source and not description.startswith("("):
            kind, description = "bundled", BUNDLED[name]
        else:
            continue
        items.setdefault(name, {"name": name, "description": description[:250] or "Claude Code 原生 Skill",
                                "source": kind, "argument": tiny_text(entry.get("argumentHint"), 100), "available": True})
    return dict(sorted(items.items(), key=lambda row: (row[1]["source"] == "bundled", row[0])))
