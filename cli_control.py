"""Small transport helpers for Claude Code's native streaming control messages."""

import json
import re

INIT_ID = "inkharbor-initialize"
NATIVE_ACCESS_ORDER = ("manual", "acceptEdits", "plan", "auto", "dontAsk", "bypassPermissions")
PERMISSION_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,40}")


def canonical_access(mode):
    return {"default": "manual", "full": "bypassPermissions"}.get(mode, mode)


def discover_permissions(helptext):
    """Read only the --permission-mode choice list, never another flag's enum."""
    option = re.search(r"(?:^|\n)\s*--permission-mode[ \t]+[^\n]+(?:\n(?!\s*--)[^\n]*)*", helptext)
    choices = re.search(r"\((?:choices:\s*)?([^()]*)\)", option.group(0)) if option else None
    if not choices:
        return {}
    raw = [token.strip().strip('"\'') for token in choices.group(1).split(',')]
    if len(raw) < 2 or not all(PERMISSION_NAME.fullmatch(token) for token in raw):
        return {}
    values = {canonical_access(token): token for token in raw if canonical_access(token) != "read"}
    if "manual" in raw:
        values["manual"] = "manual"
    return {key: values[key] for key in dict.fromkeys((*NATIVE_ACCESS_ORDER, *values)) if key in values}


def confirmed_mode(mode, observed):
    return isinstance(observed, str) and canonical_access(observed) == ("dontAsk" if mode == "read" else mode)

APPROVAL_SECONDS = 120
CONTROL_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
TOOL_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,100}")
# These tools need more than a yes/no UI or would change permissions mid-turn.
# Also avoid detached execution in modes where the host must manage approvals.
EXTRA_PROMPTS = ("AskUserQuestion", "EnterPlanMode", "ExitPlanMode", "EnterWorktree", "ExitWorktree",
                 "Workflow", "CronCreate", "CronDelete", "CronList", "ScheduleWakeup")
MANUAL_DETACHED = ("Agent",)


def send_json(pipe, value):
    pipe.write((json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))
    pipe.flush()


def initialize():
    return {"type": "control_request", "request_id": INIT_ID, "request": {"subtype": "initialize"}}


def init_payload(event):
    """A response to our initialize request, or None for unrelated frames."""
    if event.get("type") != "control_response" or not isinstance(event.get("response"), dict):
        return None
    reply = event["response"]
    if reply.get("request_id") != INIT_ID:
        return None
    return reply.get("response") if reply.get("subtype") == "success" and isinstance(reply.get("response"), dict) else {}


def permission_reply(request_id, tool_input=None, *, reason="用户拒绝了此次工具调用。", interrupt=False):
    value = ({"behavior": "allow", "updatedInput": tool_input} if tool_input is not None else
             {"behavior": "deny", "message": reason, **({"interrupt": True} if interrupt else {})})
    return {"type": "control_response", "response": {
        "subtype": "success", "request_id": request_id, "response": value,
    }}


def approval_preview(tool, tool_input):
    """Exact parameters, no suggestions or modified input; reject an unreviewable request."""
    if not isinstance(tool, str) or not TOOL_NAME.fullmatch(tool) or not isinstance(tool_input, dict):
        return None
    try:
        text = json.dumps(tool_input, ensure_ascii=False, indent=2, allow_nan=False)
        # Do not let terminal/control or bidi characters conceal the actual parameters.
        text = re.sub(r"[\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]",
                      lambda m: f"\\u{ord(m[0]):04x}", text)
        return text if len(text.encode("utf-8")) <= 32768 else None
    except (ValueError, UnicodeError, RecursionError):
        return None
