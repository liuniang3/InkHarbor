"""Authenticated raster/vector previews for one local chat; never proxy remote URLs."""

import base64
import hashlib
import os
import re
import stat
from pathlib import Path
from urllib.parse import unquote, urlsplit

from attachments import _no_reparse, is_local_drive
from engine import Problem

IMAGE_ID = r"[a-f0-9]{64}"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".jfif", ".gif", ".webp", ".bmp", ".ico", ".avif", ".svg"}


def image_type(data, name=""):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM") and len(data) >= 14 and data[6:10] == b"\0" * 4:
        return "image/bmp"
    if data.startswith(b"\0\0\x01\0"):
        return "image/x-icon"
    if data[4:8] == b"ftyp" and any(x in data[8:48] for x in (b"avif", b"avis")):
        return "image/avif"
    if name.lower().endswith(".svg") and re.search(rb"<svg(?:[\s>]|/>)", data[:8192], re.I):
        return "image/svg+xml"
    return None


class ImageVault:
    def __init__(self, root):
        self.root = root / "images"

    def save(self, chat, name, data):
        mime = image_type(data, name)
        if not mime:
            return None
        digest = hashlib.sha256(data).hexdigest()
        # Keep these copies independently of temporary CLI attachments. Content
        # addressing deduplicates native tool replays and repeated attachments.
        try:
            dst = self.root / chat / (digest + (".svg" if mime == "image/svg+xml" else ""))
            dst.parent.mkdir(parents=True, exist_ok=True)
            with dst.open("xb") as fp:
                fp.write(data)
        except FileExistsError:
            pass
        except OSError:
            return None
        return {"id": digest, "name": name, "mime": mime}

    def attachments(self, chat, items):
        return [x for f in items if (x := self.save(chat, f.name, f.data))]

    def blocks(self, chat, content):
        result = {}
        for b in content if isinstance(content, list) else []:
            src = b.get("source") if isinstance(b, dict) and b.get("type") == "image" else None
            if not isinstance(src, dict) or src.get("type") != "base64" or not isinstance(src.get("data"), str):
                continue
            try:
                data = base64.b64decode(src["data"], validate=True)
            except (ValueError, UnicodeError):
                continue
            image = self.save(chat, "工具图片", data)
            if image:
                result[image["id"]] = image
        return list(result.values())

    def blob(self, chat, digest):
        path = self.root / chat / digest
        return path if path.is_file() else path.with_suffix(".svg")


def project_image(folder, source):
    """Resolve Markdown's project-relative or explicit absolute local image path."""
    try:
        source = unquote(source)
        if source.lower().startswith("file:"):
            u = urlsplit(source)
            if u.netloc:
                raise ValueError()
            source = u.path
            if os.name == "nt" and re.match(r"^/[A-Za-z]:/", source):
                source = source[1:]
        if not source or source.startswith(("//", "\\\\")):
            raise ValueError()
        raw = Path(source)
        # Reject device/alternate streams, rather than reading a Windows pseudo-file.
        if (raw.anchor and not raw.is_absolute()) or any(":" in part for part in raw.parts[1 if raw.anchor else 0:]):
            raise ValueError()
        path = Path(os.path.abspath(folder / raw))
        if path.suffix.lower() not in IMAGE_SUFFIXES:
            raise ValueError()
        if not is_local_drive(path) or not raw.is_absolute() and not path.is_relative_to(folder):
            raise ValueError()
        # Do not follow a junction to a network share in response to Markdown.
        # Check from the drive root down, not from the leaf after traversal.
        if any(not _no_reparse(parent.lstat()) for parent in reversed(path.parents)):
            raise ValueError()
        info = path.lstat()
        if not _no_reparse(info) or not stat.S_ISREG(info.st_mode):
            raise ValueError()
        return path
    except (OSError, RuntimeError, ValueError):
        raise Problem("找不到此本机图片。", 404) from None
