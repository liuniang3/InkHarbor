"""Local session/message links. They never authorize sending another chat to the CLI."""

import json, re
from native_history import UUID, display_path, transcript_paths
from engine import Problem

ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
SCHEME = r"(?:ccfrontstage|inkharbor)"
MESSAGE_URI = rf"{SCHEME}://chat/({ID})/message/({ID})"
SESSION_URI = rf"{SCHEME}://session/{ID}"
# Keep the grammar in sync with ui/references.jsx. Never activate part of a larger URL.
LINKS = re.compile(
    rf"(?<![A-Za-z0-9_./:@%+?#=&-])(?:(?P<session>{SESSION_URI})|{MESSAGE_URI})"
    r"(?![A-Za-z0-9_/:@%+?#=&-]|\.[A-Za-z0-9])"
)


def prepare_references(store, text, prompt, data, workspace=None):
    """Return native stdin and a small local receipt, never a second copy of another chat."""
    messages = dict.fromkeys(m[0] for m in LINKS.finditer(text) if not m["session"])
    refs = {uri: i for i, uri in enumerate(messages, 1)}
    requested = data.get("quotedReferences", [])
    if not isinstance(requested, list):
        raise Problem("引用格式无效。")
    receipt, parts, seen = [], [], set()
    for item in requested:
        if not isinstance(item, dict) or set(item) != {"uri", "start", "end"}:
            raise Problem("引用选区无效，请重新选择。")
        uri, start, end = item["uri"], item["start"], item["end"]
        if not isinstance(uri, str) or uri not in refs or uri in seen:
            raise Problem("只能附上本轮消息中明确引用的原文，且不能重复。")
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            raise Problem("引用选区无效。")
        source = store.reference(*re.fullmatch(MESSAGE_URI, uri).groups())
        if end > len(source["text"]):
            raise Problem("原文选区已失效，请重新选择。", 409)
        # All offsets count Unicode code points in LF-normalized text (also used for preview).
        excerpt = source["text"][start:end]  # selected verbatim; do not resolve nested links
        seen.add(uri)
        receipt.append({"uri": uri, "start": start, "end": end})
        parts.append(f"\n\n--- 引用 {refs[uri]}（用户附上的资料）---\n{excerpt}\n--- 引用结束 ---")

    links = {m[0]: m for m in LINKS.finditer(text)}
    locators = {}
    for uri, match in links.items():
        cid, mid = (uri.rsplit("/", 1)[1], None) if match["session"] else match.groups()[1:]
        row = store.reference_location(cid, mid)
        address = {"CC Frontstage chat id": cid}
        if mid:
            address["CC Frontstage message id"] = mid
        if row:
            folder = row["path"] or workspace
            address.update({"标题": row["title"], "项目目录": str(folder) if folder else None})
            address["Claude Code 原生会话"] = [
                {"session id": sid, "jsonl": [display_path(p) for p in transcript_paths(folder, sid)] if folder else []}
                for sid in row["sessions"] if isinstance(sid, str) and UUID.fullmatch(sid)
            ]
            if mid and row["anchor"]:
                address["native_anchor"] = row["anchor"]
        else:
            address["状态"] = "本机历史中没有找到目标"
        locators[uri] = "〔CC Frontstage 定位信息：" + json.dumps(address, ensure_ascii=False) + "〕"
    added = set()

    def append_locator(match):
        uri = match[0]
        if uri not in locators or uri in added:
            return uri
        added.add(uri)
        return uri + locators[uri]

    sent = LINKS.sub(append_locator, prompt) + "".join(parts)
    return sent, receipt, [uri + locators[uri] for uri in locators if uri in added] + parts


def compose_with_report(store, text, prompt, data, workspace, report=None):
    """Only the user's own text opts into reference resolution, never a peer's quoted report."""
    suffix = "\n\n" + report["body"] if report else ""
    if suffix and text.endswith(suffix) and prompt.endswith(suffix):
        user = text[:-len(suffix)]
        rendered, quotes, extras = prepare_references(store, user, prompt[:-len(suffix)], {**data,"text":user}, workspace)
        return rendered + suffix, quotes, extras
    return prepare_references(store, text, prompt, data, workspace)
