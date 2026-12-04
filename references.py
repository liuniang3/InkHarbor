"""Local message references. A link alone must never fetch or disclose its target to the CLI."""

import re
from engine import Problem

ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
URI = rf"inkharbor://chat/({ID})/message/({ID})"
# Keep the grammar in sync with ui/references.jsx. Never activate part of a larger URL.
LINKS = re.compile(r"(?<![A-Za-z0-9_./:@%+?#=&-])" + URI + r"(?![A-Za-z0-9_/:@%+?#=&-]|\.[A-Za-z0-9])")
MAX_QUOTES = 4
MAX_CHARS = 6000


def prepare_references(store, text, prompt, data, route):
    """Return native stdin and a small local receipt, never a second copy of another chat."""
    refs = {s: i for i, s in enumerate(dict.fromkeys(m[0] for m in LINKS.finditer(text)), 1)}
    requested = data.get("quotedReferences", [])
    if not isinstance(requested, list) or len(requested) > MAX_QUOTES:
        raise Problem("每轮最多附上 4 段引用原文。")
    if requested and data.get("referenceRoute") != route:
        raise Problem("接收引用的 CLI 连接已变化，请重新预览并确认。", 409)
    receipt, parts, seen = [], [], set()
    for item in requested:
        if not isinstance(item, dict) or set(item) != {"uri", "start", "end"}:
            raise Problem("引用选区无效，请重新选择。")
        uri, start, end = item["uri"], item["start"], item["end"]
        if not isinstance(uri, str) or uri not in refs or uri in seen:
            raise Problem("只能附上本轮消息中明确引用的原文，且不能重复。")
        if type(start) is not int or type(end) is not int or not 0 <= start < end or end - start > MAX_CHARS:
            raise Problem("每段引用请选择 1–6,000 字。")
        source = store.reference(*re.fullmatch(URI, uri).groups())
        if end > len(source["text"]):
            raise Problem("原文选区已失效，请重新选择。", 409)
        # All offsets count Unicode code points in LF-normalized text (also used for preview).
        excerpt = LINKS.sub("〔本机消息链接〕", source["text"][start:end])
        seen.add(uri)
        receipt.append({"uri": uri, "start": start, "end": end})
        parts.append(f"\n\n--- 引用 {refs[uri]}（用户附上的资料）---\n{excerpt}\n--- 引用结束 ---")

    def substitute(m):
        i = refs.get(m[0])
        if i is None:
            return "〔本机消息链接〕"
        suffix = "" if m[0] in seen else "，未附原文"
        return f"〔本机引用 {i}{suffix}〕"

    return LINKS.sub(substitute, prompt) + "".join(parts), receipt
