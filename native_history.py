"""Read only direct native JSONL transcripts for one registered working directory."""

import json
import os
import re
import stat
from datetime import datetime
from pathlib import Path
from attachments import MAX_TURN_BODY
from metrics import Meter, totals, model_id, number

UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
LINE_LIMIT = 2 * 1024**2
MAX_FILE = 256 * 1024**2
MAX_VISIBLE = 12 * 1024**2
# A persisted user row can include inline attachments. This budget is separate
# from the small rows shown by native-history import.
RECOVERY_LINE_LIMIT = MAX_TURN_BODY + 2 * 1024**2
INTERNAL = (
    "<local-command-",
    "<command-name>",
    "<command-message>",
    "<system-reminder>",
    "<task-notification>",
    "<bash-input>",
    "<bash-stdout>",
)


def local_entry(p, mode):
    try:
        st = p.lstat()
        return mode(st.st_mode) and not (
            getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        )
    except OSError:
        return False


def config_home():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def long_path(p):
    # CLI/Bun writes extended-length paths even when Win32 long paths are disabled for Python.
    path = os.path.abspath(p)
    if os.name == "nt" and not path.startswith("\\\\?\\"):
        path = (
            ("\\\\?\\UNC\\" + path[2:]) if path.startswith("\\\\") else "\\\\?\\" + path
        )
    return Path(path)


def buckets(folder):
    root = long_path(config_home() / "projects")
    if not local_entry(root, stat.S_ISDIR):
        return []
    # JS non-unicode regexp replaces each UTF-16 code unit separately.
    key = re.sub(
        r"[^a-zA-Z0-9]",
        "-",
        str(folder).encode("utf-16-le").decode("utf-16-le", "surrogatepass"),
    )
    wide = "".join(
        "--" if ord(c) > 0xFFFF else c if c.isascii() and c.isalnum() else "-"
        for c in str(folder)
    )
    out = []
    for k in dict.fromkeys([key, wide]):
        if len(k) <= 200:
            candidates = [root / k]
        else:
            candidates = root.glob(
                k[:200] + "-*"
            )  # Bun/Node hash suffix differs, cwd is still verified.
        for p in candidates:
            if p not in out and local_entry(p, stat.S_ISDIR):
                out.append(p)
    return out


def stamp(value):
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return int(dt.timestamp() * 1000) if dt.tzinfo else 0
    except (TypeError, AttributeError, ValueError, OverflowError, OSError):
        return 0


def visible(content):
    if isinstance(content, str):
        parts = [content]
    elif isinstance(content, list):
        parts = [
            b.get("text")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        ]
    else:
        return ""
    return "\n\n".join(
        x
        for x in parts
        if isinstance(x, str) and x.strip() and not x.lstrip().startswith(INTERNAL)
    )


def records(path, folder):
    """Return the latest main branch only. Never persist raw JSON, attachments, tool I/O or hidden thought."""
    sid = path.stem.lower()
    title = ""
    ledger = {}
    ledger_anchor = None
    windows = {}
    nodes = {}
    last = None
    chars = 0
    key = os.path.normcase(os.path.normpath(str(folder)))
    if path.stat().st_size > MAX_FILE:
        raise ValueError("oversize")
    with path.open("rb") as f:
        while line := f.readline(LINE_LIMIT + 1):
            if len(line) > LINE_LIMIT:
                # Large API debug blobs and base64 attachments are not UI messages.
                while line and not line.endswith(b"\n"):
                    line = f.readline(LINE_LIMIT)
                continue
            try:
                r = json.loads(line)
            except (ValueError, UnicodeError, RecursionError):
                if not line.endswith(b"\n"):
                    break  # concurrent writer
                raise ValueError("invalid record") from None
            if not isinstance(r, dict) or r.get("sessionId") != sid:
                continue
            typ = r.get("type")
            if (
                r.get("archived")
                or r.get("isArchived")
                or typ in ("archive", "archived")
            ):
                return None
            if typ == "cost-state":
                ledger_anchor = last
                models = r.get("modelUsage")
                windows = {k: v["contextWindow"] for k, v in models.items() if model_id(k) and isinstance(v, dict) and number(v.get("contextWindow"))} if isinstance(models, dict) and len(models) <= 128 else {}

                ledger = totals(
                    r.get("modelUsage"),
                    r.get("totalCostUSD"),
                    r.get("hasUnknownModelCost") is True,
                )
            if typ in ("custom-title", "ai-title"):
                v = r.get("customTitle") or (not title and r.get("aiTitle"))
                if isinstance(v, str):
                    title = " ".join(v.split())[:60]
            if r.get("isSidechain") or r.get("teamName") or r.get("parent_tool_use_id"):
                continue
            uid = r.get("uuid")
            parent = r.get("parentUuid")
            cwd = r.get("cwd")
            msg = r.get("message")
            if not isinstance(uid, str) or not UUID.fullmatch(uid):
                continue
            if parent is not None and (
                not isinstance(parent, str) or not UUID.fullmatch(parent)
            ):
                continue
            # Transparent nodes connect visible messages across tools/attachments/system entries.
            row = None
            if (
                typ in ("user", "assistant")
                and isinstance(msg, dict)
                and msg.get("role") == typ
            ):
                if (
                    not isinstance(cwd, str)
                    or not os.path.isabs(cwd)
                    or os.path.normcase(os.path.normpath(cwd)) != key
                ):
                    return None
                if not (
                    r.get("isMeta")
                    or r.get("isCompactSummary")
                    or r.get("isApiErrorMessage")
                    or r.get("isVisibleInTranscriptOnly")
                ):
                    text = visible(msg.get("content"))
                    if text:
                        chars += len(text)
                        if chars > MAX_VISIBLE:
                            raise ValueError("oversize text")
                    # Tool-only assistant requests still contribute to the following visible response.
                    if text or typ == "assistant":
                        row = (
                            typ,
                            text,
                            uid,
                            stamp(r.get("timestamp")),
                            {k: msg[k] for k in ("id", "model", "usage") if k in msg},
                        )
                    if text:
                        last = uid
            nodes[uid] = (parent, row)
            if len(nodes) > 100_000:
                raise ValueError("oversize branch")
    if not last:
        return None
    branch = []
    seen = set()
    while last in nodes and last not in seen:
        seen.add(last)
        last, row = nodes[last]
        if row:
            branch.append(row)
    branch.reverse()
    rows = []
    meter = Meter()
    answer = []
    turn_start = None

    def flush():
        if answer:
            _, _, anchor, when, _ = answer[-1]
            meta = meter.snapshot()
            meta["source"] = "native"
            if turn_start and when and 0 < when - turn_start <= 86400000:
                meta["durationMs"] = when - turn_start  # recorded user -> main assistant wall time
            if meta.get("contextModel"):
                meta["model"] = meta["contextModel"]
            rows.append(
                (anchor, "assistant", "\n\n".join(r[1] for r in answer), when, meta)
            )
            answer.clear()

    for item in branch:
        role, text, uid, when, msg = item
        if role == "user":
            flush()
            meter = Meter()
            turn_start = when
            rows.append((uid, role, text, when, {"source": "native"}))
        else:
            meter.observe({"type": "assistant", "message": msg})
            if text:
                answer.append(item)
    flush()
    if ledger:
        for row in reversed(rows):
            if row[1] == "assistant" and row[0] == ledger_anchor:
                row[4]["reportedTotals"] = ledger
                row[4].pop("unsettledUsage", None)
                if "costUsd" in ledger:
                    row[4].pop("estimatedCostUsd", None)
                    row[4].pop("estimateIncomplete", None)
                # Ledger is a latest-session snapshot, not evidence about earlier turns.
                model = row[4].get("contextModel")
                if model in windows and not any(key != model and key.removesuffix("[1m]") == model for key in windows):
                    row[4].update(contextWindow=windows[model], contextSource="cost-state")
                break
    if not any(r[1] == "user" for r in rows):
        return None
    title = (
        title
        or next((" ".join(r[2].split())[:48] for r in rows if r[1] == "user"), "")
        or "CLI 会话"
    )
    return title, rows


def archived_index(directory):
    path = directory / "sessions-index.json"
    if not local_entry(path, stat.S_ISREG):
        return set()
    if path.stat().st_size > 8 * 1024**2:
        raise ValueError("oversize session index")
    idx = json.loads(path.read_bytes())
    if not isinstance(idx, dict) or not isinstance(idx.get("entries", []), list):
        raise ValueError("invalid session index")
    return {
        r["sessionId"]
        for r in idx.get("entries", [])
        if isinstance(r, dict)
        and isinstance(r.get("sessionId"), str)
        and (r.get("archived") or r.get("isArchived") or r.get("archivedAt"))
    }


def discover(store, project, folder, *, skip=(), only=None, merge=None):
    report = {"added": 0, "updated": 0, "skipped": 0}
    for d in buckets(folder):
        try:
            archived = archived_index(d)
        except (OSError, ValueError, RecursionError):
            report["skipped"] += 1
            continue
        for p in [d / (only + ".jsonl")] if only else d.glob("*.jsonl"):
            sid = p.stem.lower()
            if (
                not UUID.fullmatch(sid)
                or sid in skip
                or sid in archived
                or not local_entry(p, stat.S_ISREG)
            ):
                continue
            try:
                st = p.stat()
                mark = f"{st.st_size}:{st.st_mtime_ns}"
                if not store.native_needed(project, sid, mark):
                    continue
                value = records(p, folder)
                if value:
                    key = (merge or store.merge_native)(project, sid, mark, *value)
                    if key:
                        report[key] += 1
            except (OSError, ValueError, OverflowError, UnicodeError, RecursionError):
                report["skipped"] += 1
    return report


def transcript_paths(folder, sid):
    """Existing, direct JSONL paths only; do not guess long bucket hashes."""
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        return []
    return [p for b in buckets(folder) if local_entry(p := b / (sid.lower() + '.jsonl'), stat.S_ISREG)]


def display_path(path):
    value = str(path)
    if value.startswith('\\\\?\\UNC\\'):
        return '\\\\' + value[8:]
    return value[4:] if value.startswith('\\\\?\\') else value


def confirmed_turn(folder, sid, user_id):
    """Fallback for a stream without result; verify the exact persisted user UUID."""
    needle = user_id.encode('ascii')
    for path in transcript_paths(folder, sid):
        try:
            with path.open('rb') as f:
                while line := f.readline(RECOVERY_LINE_LIMIT + 1):
                    if not line.endswith(b'\n'):
                        while line and not line.endswith(b'\n'):
                            line = f.readline(LINE_LIMIT)
                        continue
                    if len(line) > RECOVERY_LINE_LIMIT or needle not in line:
                        continue
                    try:
                        r = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if (isinstance(r, dict) and r.get('type') == 'user' and r.get('uuid') == user_id
                            and r.get('sessionId') == sid and not r.get('isSidechain') and not r.get('isMeta')
                            and isinstance(r.get('message'), dict) and r['message'].get('role') == 'user'):
                        return True
        except OSError:
            continue
    return False
