"""Explicit file inputs for the CLI; never concatenate instructions into user text."""

import base64
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory

MAX_FILES = 4
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 12 * 1024 * 1024
MAX_TURN_BODY = (MAX_TOTAL_BYTES + 2) // 3 * 4 + 150_000
INVALID_COMPONENT = re.compile(r'[\x00-\x1f\x7f-\x9f\ud800-\udfff\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069<>:"/\\|?*]')
DEVICE = re.compile(r'(?:CON|CONIN\$|CONOUT\$|CLOCK\$|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]) *(?:\.|$)', re.I)
FILE_REPARSE = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)


def safe_component(value):
    return (isinstance(value, str) and 1 <= len(value) <= 180
            and not value.endswith((' ', '.')) and not INVALID_COMPONENT.search(value) and not DEVICE.match(value))


class AttachmentError(ValueError):
    pass


@dataclass(frozen=True)
class Attachment:
    name: str
    data: bytes

    @property
    def media(self):
        data = self.data
        if data.startswith(b'\x89PNG\r\n\x1a\n'):
            return 'image/png'
        if data.startswith(b'\xff\xd8\xff'):
            return 'image/jpeg'
        if data.startswith((b'GIF87a', b'GIF89a')):
            return 'image/gif'
        if data.startswith(b'RIFF') and data[8:12] == b'WEBP':
            return 'image/webp'
        if data.startswith(b'%PDF-'):
            return 'application/pdf'
        return None

    def inline(self):
        media = self.media
        if not media:
            return None
        return {'type': 'image' if media.startswith('image/') else 'document',
                'source': {'type': 'base64', 'media_type': media, 'data': base64.b64encode(self.data).decode('ascii')},
                **({'title': self.name} if media == 'application/pdf' else {})}

    def transfer(self):
        return {'name': self.name, 'data': base64.b64encode(self.data).decode('ascii'), 'size': len(self.data)}


def decode_attachments(value):
    if not isinstance(value, list) or len(value) > MAX_FILES:
        raise AttachmentError('一次最多添加 4 个附件。')
    items = []
    total = 0
    for row in value:
        if not isinstance(row, dict) or not safe_component(row.get('name')):
            raise AttachmentError('附件名称无效。请选择本机文件，不支持路径或设备名。')
        if set(row) == {'name', 'data'}:
            payload = row['data']
            if not isinstance(payload, str) or len(payload) > ((MAX_FILE_BYTES + 2) // 3) * 4:
                raise AttachmentError('单个附件不能超过 5 MiB。')
            try:
                data = base64.b64decode(payload, validate=True)
            except (ValueError, UnicodeError):
                raise AttachmentError('附件编码无效。') from None
        elif set(row) == {'name', 'text'}:  # v1.7.0 request compatibility
            text = row['text']
            if not isinstance(text, str) or '\x00' in text:
                raise AttachmentError('附件不是可读文本。')
            try:
                data = text.encode('utf-8')
            except UnicodeError:
                raise AttachmentError('附件编码无效。') from None
        else:
            raise AttachmentError('附件格式无效。')
        if len(data) > MAX_FILE_BYTES:
            raise AttachmentError('单个附件不能超过 5 MiB。')
        total += len(data)
        if total > MAX_TOTAL_BYTES:
            raise AttachmentError('附件合计不能超过 12 MiB。')
        items.append(Attachment(row['name'], data))
    return items


class StagedAttachments:
    def __init__(self, app_root, items):
        self.temporary = None
        self.folder = None
        self.blocks = []
        try:
            for index, item in enumerate(items):
                block = item.inline()
                if block is None:
                    if self.temporary is None:
                        # Unique directory under the local app data root. Only this
                        # turn's attachments are exposed through --add-dir.
                        self.temporary = TemporaryDirectory(prefix='turn-files-', dir=app_root,
                                                            ignore_cleanup_errors=True)
                        self.folder = Path(self.temporary.name)
                    target = self.folder / str(index + 1) / item.name
                    target.parent.mkdir()
                    target.write_bytes(item.data)
                    block = {'type': 'text', 'text': '@"' + target.as_posix() + '"'}
                self.blocks.append(block)
        except (OSError, ValueError):
            self.close()
            raise AttachmentError('无法暂存这些附件，请检查本机数据目录。') from None

    def close(self):
        if self.temporary:
            self.temporary.cleanup()


def _clipboard_paths(limit):
    """Windows Explorer's CF_HDROP only. Never reads text, URLs or virtual files."""
    import ctypes as c
    from ctypes import wintypes as w

    user = c.WinDLL('user32', use_last_error=True)
    shell = c.WinDLL('shell32', use_last_error=True)
    user.IsClipboardFormatAvailable.argtypes = [w.UINT]
    user.IsClipboardFormatAvailable.restype = w.BOOL
    user.OpenClipboard.argtypes = [w.HWND]
    user.OpenClipboard.restype = w.BOOL
    user.GetClipboardData.argtypes = [w.UINT]
    user.GetClipboardData.restype = w.HANDLE
    user.CloseClipboard.argtypes = []
    shell.DragQueryFileW.argtypes = [w.HANDLE, w.UINT, w.LPWSTR, w.UINT]
    shell.DragQueryFileW.restype = w.UINT
    fmt = 15  # CF_HDROP
    if not user.IsClipboardFormatAvailable(fmt):
        return []
    if not user.OpenClipboard(None):
        raise AttachmentError('剪贴板正在使用，请再粘贴一次。')
    try:
        hdrop = user.GetClipboardData(fmt)
        if not hdrop:
            return []
        count = shell.DragQueryFileW(hdrop, 0xffffffff, None, 0)
        if count > limit:
            raise AttachmentError('一次最多添加 4 个附件。')
        paths = []
        for index in range(count):
            size = shell.DragQueryFileW(hdrop, index, None, 0)
            if not 0 < size <= 4096:
                raise AttachmentError('剪贴板中的文件路径无效。')
            buf = c.create_unicode_buffer(size + 1)
            if shell.DragQueryFileW(hdrop, index, buf, size + 1) != size:
                raise AttachmentError('无法读取剪贴板中的文件。')
            paths.append(buf.value)
        return paths
    finally:
        user.CloseClipboard()


def is_local_drive(path):
    if not path.is_absolute() or str(path).startswith(('\\\\', '//')):
        return False
    if os.name != 'nt':
        return True
    from ctypes import WinDLL, wintypes as w
    drive_type = WinDLL('kernel32').GetDriveTypeW
    drive_type.argtypes = [w.LPCWSTR]
    drive_type.restype = w.UINT
    return drive_type(path.anchor) in (2, 3, 5, 6)  # removable, fixed, CD-ROM, RAM disk


def _no_reparse(s):
    return not (stat.S_ISLNK(s.st_mode) or getattr(s, 'st_file_attributes', 0) & FILE_REPARSE)


def clipboard_attachments(limit, remaining):
    if os.name != 'nt':
        return []
    result = []
    try:
        for raw in _clipboard_paths(limit):
            path = Path(raw)
            if not is_local_drive(path) or not path.name or not all(safe_component(p) for p in path.parts[1:]):
                raise AttachmentError('剪贴板只支持本机普通文件。')
            s = path.lstat()
            if not stat.S_ISREG(s.st_mode) or not _no_reparse(s) or any(not _no_reparse(p.lstat()) for p in path.parents):
                raise AttachmentError('不能粘贴文件夹、链接或尚未下载到本机的文件。')
            cap = min(remaining, MAX_FILE_BYTES)
            if s.st_size > cap:
                raise AttachmentError('单个附件不能超过 5 MiB，合计不能超过 12 MiB。')
            with path.open('rb') as f:
                buf = f.read(cap + 1)
            if len(buf) > cap:
                raise AttachmentError('单个附件不能超过 5 MiB，合计不能超过 12 MiB。')
            remaining -= len(buf)
            result.append(Attachment(path.name, buf).transfer())
    except (OSError, RuntimeError):
        raise AttachmentError('无法访问剪贴板选中的文件。') from None
    return result
