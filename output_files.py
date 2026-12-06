"""Windows output cards. Only correlated native file evidence can register a path."""

import os
from pathlib import Path
import re
import stat
import time
from urllib.parse import unquote
from uuid import uuid4

from attachments import _no_reparse, is_local_drive, safe_component

FILE_TOOLS = {'Write': 'file_path', 'Edit': 'file_path', 'MultiEdit': 'file_path', 'NotebookEdit': 'notebook_path'}
SHELL_TOOLS = {'Bash', 'PowerShell'}
# Explicitly exclude shell/script/shortcut/web/macro-capable types, even if
# Windows would normally launch them via an association. They may be revealed.
OPEN_TYPES = frozenset('''
.txt .md .markdown .log .json .jsonl .csv .tsv .xml .yaml .yml .toml .ini .rst
.pdf .docx .xlsx .pptx .odt .ods .odp
.png .jpg .jpeg .gif .webp .bmp .tiff .tif .ico .mp3 .wav .flac .m4a .ogg .mp4 .webm .mkv .mov
'''.split())
MAX_OUTPUTS = 24
SNAP_LIMIT = 8000
UNLINKED_LIMIT = 8
# Dependencies/tool caches are not user-facing build outputs.
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "site-packages"}
LINK = re.compile(r'\]\(\s*(?:<([^<>\r\n]{1,1500})>|((?:\\[()]|[^()\s]){1,1500}))(?:\s+(?:"[^"\r\n]*"|\'[^\'\r\n]*\'))?\s*\)')
TOOL_ID = re.compile(r'[A-Za-z0-9_.:-]{1,140}')


def relative_path(folder, raw):
    if not isinstance(raw, str) or not 0 < len(raw) <= 1500 or raw.startswith(('\\\\', '//')):
        return None
    try:
        # Validate components before Windows can collapse traversal, trailing
        # dots, alternate streams or device names during resolution.
        raw = raw.replace('\\', '/')
        if raw.startswith('./'):
            raw = raw[2:]
        path = Path(raw)
        prefix = str(path.anchor).replace('\\', '/')
        raw_parts = raw[len(prefix):].split('/') if prefix else raw.split('/')
        if not all(safe_component(p) and not p.startswith('.') for p in raw_parts):
            return None
        if not path.is_absolute():
            if prefix:
                return None  # drive-relative or rooted without a drive
            path = folder / path
        rel = path.relative_to(folder)
        return rel.as_posix() if rel.parts else None
    except (ValueError, OSError):
        return None


def checked_file(folder, relative):
    rel = relative_path(folder, relative)
    if rel != relative or not rel or not is_local_drive(folder):
        return None
    try:
        if folder.resolve(strict=True) != folder or not _no_reparse(folder.lstat()):
            return None
        current = folder
        for component in rel.split('/'):
            current = current / component
            attrs = current.lstat()
            if not _no_reparse(attrs):
                return None
        if not stat.S_ISREG(attrs.st_mode) or attrs.st_nlink != 1 or current.resolve(strict=True) != current:
            return None
        return current, attrs
    except (OSError, RuntimeError, ValueError):
        return None


def _signature(s):
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def snapshot(folder):
    """Bounded baseline for shell-generated files. Partial scans prove nothing."""
    if not is_local_drive(folder):
        return None
    queue = [(folder, '')]
    result = {}
    count = 0
    expiry = time.monotonic() + 0.6
    try:
        while queue:
            path, prefix = queue.pop()
            with os.scandir(path) as entries:
                for entry in entries:
                    count += 1
                    if count > SNAP_LIMIT or time.monotonic() > expiry:
                        return None
                    name = entry.name
                    if not safe_component(name) or name.startswith('.'):
                        continue
                    rel = prefix + name
                    if len(rel) > 1500:
                        continue
                    s = os.lstat(entry.path)  # DirEntry stat omits inode/device on Windows.
                    if not _no_reparse(s):
                        continue
                    if stat.S_ISDIR(s.st_mode):
                        if name.casefold() not in SKIP_DIRS:
                            queue.append((Path(entry.path), rel + '/'))
                    elif stat.S_ISREG(s.st_mode):
                        result[os.path.normcase(rel)] = (rel, _signature(s))
    except OSError:
        return None
    return result


def _linked_names(text):
    # Only Markdown local link destinations are hints; prose paths and URLs
    # are never capabilities. The filesystem difference must back shell links.
    for m in LINK.finditer(text[:200_000]):
        raw = m[1] or m[2]
        name = unquote(raw.replace('\\(', '(').replace('\\)', ')'))
        if name.lower().startswith('file:///'):
            name = name[8:] if os.name == 'nt' else name[7:]
        yield raw, name


class OutputTracker:
    def __init__(self, folder, can_write, baseline=None):
        self.folder = folder
        self.baseline = baseline
        self.can_write = can_write
        self.pending = {}
        self.writes = {}
        self.shell = False

    def feed(self, event):
        if not self.can_write:
            return
        typ = event.get('type')
        message = event.get('message')
        blocks = message.get('content') if isinstance(message, dict) else None
        if not isinstance(blocks, list):
            return
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if typ == 'assistant' and block.get('type') == 'tool_use' and len(self.pending) < 256:
                tool_id, tool, args = block.get('id'), block.get('name'), block.get('input')
                if not isinstance(tool_id, str) or not TOOL_ID.fullmatch(tool_id) or not isinstance(tool, str) or not isinstance(args, dict):
                    continue
                field = FILE_TOOLS.get(tool)
                rel = relative_path(self.folder, args.get(field)) if field else None
                if rel or tool in SHELL_TOOLS:
                    self.pending[tool_id] = (tool, rel)
            elif typ == 'user' and block.get('type') == 'tool_result':
                key = block.get('tool_use_id')
                previous = self.pending.pop(key, None) if isinstance(key, str) else None
                if not previous or block.get('is_error'):
                    continue
                tool, rel = previous
                result = event.get('tool_use_result')
                if tool in SHELL_TOOLS:
                    self.shell |= not (isinstance(result, dict) and result.get('interrupted'))
                elif rel and len(self.writes) < MAX_OUTPUTS * 4:
                    actual = result.get('filePath') if isinstance(result, dict) else None
                    if actual is not None and relative_path(self.folder, actual) != rel:
                        continue
                    self.writes[os.path.normcase(rel)] = rel

    def finish(self, text):
        candidates = {k: [rel, []] for k, rel in self.writes.items()}
        for raw, name in _linked_names(text):
            rel = relative_path(self.folder, name)
            if not rel:
                continue
            key = os.path.normcase(rel)
            if key not in candidates:
                if not self.shell or self.baseline is None or len(candidates) >= MAX_OUTPUTS * 4:
                    continue
                checked = checked_file(self.folder, rel)
                if checked is None or _signature(checked[1]) == self.baseline.get(key, (None, None))[1]:
                    continue
                candidates[key] = [rel, []]
            urls = candidates[key][1]
            if len(urls) < 6 and raw not in urls:
                urls.append(raw)
        # Small sets of newly created, openable files also get a card if a
        # successful native shell call didn't mention them in the response.
        # Don't infer changes from an incomplete scan or list dependency floods.
        inferred = set()
        if self.shell and self.baseline is not None:
            current = snapshot(self.folder)
            if current is not None:
                new = [(k, rel) for k, (rel, _) in current.items() if k not in self.baseline and
                       k not in candidates and Path(rel).suffix.lower() in OPEN_TYPES]
                if len(new) <= UNLINKED_LIMIT:
                    for key, rel in sorted(new):
                        inferred.add(rel)
                        candidates[key] = [rel, []]
        outputs = []
        for rel, urls in candidates.values():
            checked = checked_file(self.folder, rel)
            if checked:
                path, _ = checked
                outputs.append({'id': str(uuid4()), 'name': path.name, 'relative': rel,
                                'links': urls, 'canOpen': path.suffix.lower() in OPEN_TYPES,
                                **({'detected': True} if rel in inferred else {})})
                if len(outputs) >= MAX_OUTPUTS:
                    break
        return outputs


def reveal_file(path):
    """Select the actual file in Explorer; never build an Explorer command line."""
    import ctypes as c
    from ctypes import wintypes as w

    ole = c.WinDLL('ole32')
    shell = c.WinDLL('shell32')
    p = c.c_void_p
    hr = c.c_long
    ole.CoInitializeEx.argtypes = [p, w.DWORD]
    ole.CoInitializeEx.restype = hr
    ole.CoUninitialize.argtypes = []
    ole.CoTaskMemFree.argtypes = [p]
    shell.SHParseDisplayName.argtypes = [w.LPCWSTR, p, c.POINTER(p), w.DWORD, p]
    shell.SHParseDisplayName.restype = hr
    shell.SHOpenFolderAndSelectItems.argtypes = [p, w.UINT, c.POINTER(p), w.DWORD]
    shell.SHOpenFolderAndSelectItems.restype = hr
    if ole.CoInitializeEx(None, 2) < 0:
        raise OSError('Explorer initialization failed')
    pidl = p()
    try:
        if shell.SHParseDisplayName(str(path), None, c.byref(pidl), 0, None) < 0 or not pidl:
            raise OSError('Explorer file selection failed')
        if shell.SHOpenFolderAndSelectItems(pidl, 0, None, 0) < 0:
            raise OSError('Explorer file selection failed')
    finally:
        if pidl:
            ole.CoTaskMemFree(pidl)
        ole.CoUninitialize()
