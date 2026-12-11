"""Preserve old profiles and the cwd of existing native Claude Code sessions."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
import os, shutil

from app_version import LEGACY_PRODUCT, PRODUCT
from engine import WIN

ORIGIN = ".migrated-profile"
OLD_NAMES = (LEGACY_PRODUCT, "PingDesk")
PROFILE_FILES = ("history.sqlite3", "history.sqlite3-wal", "history.sqlite3-journal", "pingcodes.quota.dpapi", "update-result.json")
PROFILE_DIRS = ("WebView2", "images", "attachments")
WEB_CACHE = {"Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache", "Crashpad"}


def instance_lock(root):
    f = (root / "instance.lock").open("a+b")
    if f.tell() == 0:
        f.write(b"0")
        f.flush()
    f.seek(0)
    try:
        if WIN:
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def data_base():
    return Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share").resolve()


def default_data_root():
    return data_base() / PRODUCT


def origin_of(root):
    try:
        name = (root / ORIGIN).read_text("ascii").strip()
    except (OSError, UnicodeError):
        return None
    return name if name in OLD_NAMES else None


def _is_link(path):
    return path.is_symlink() or path.is_junction()


def _copy_tree(source, dest, web=False):
    if _is_link(source):
        raise OSError("Legacy application data is a link")
    if source.is_file():
        shutil.copy2(source, dest)
    elif source.is_dir():
        dest.mkdir()
        for item in source.iterdir():
            if web and (item.name in WEB_CACHE or item.name.startswith("Singleton") or item.name in {"LOCK", "lockfile"}):
                continue
            # Do not traverse links from a browser profile. The old folder is kept.
            if web and _is_link(item):
                continue
            _copy_tree(item, dest / item.name, web)


def _legacy_at(base):
    legacy, ping = (base / n for n in OLD_NAMES)
    for old in (legacy, ping):
        if (old / "history.sqlite3").is_file():
            return old
    for old in (legacy, ping):
        if any((old / name).exists() for name in (*PROFILE_FILES, *PROFILE_DIRS, "workspace")):
            return old
    return None


class ProfileBusy(Exception):
    def __init__(self, root, old):
        self.roots = (root, old)


@dataclass
class Profile:
    root: Path
    workspace: Path
    leases: tuple = ()
    fallback: bool = False

    def close(self):
        for handle in reversed(self.leases):
            handle.close()


def choose_profile(requested=None, *, base=None):
    base = (base or data_base()).resolve()
    default = base / PRODUCT
    requested = (requested or default).resolve()
    if requested not in (default, *(base / name for name in OLD_NAMES)):
        return Profile(requested, requested / "workspace")  # user-chosen profiles stay put
    origin = origin_of(default) if default.is_dir() else None
    if origin:
        old = base / origin
    elif default.exists():
        return Profile(default, default / "workspace")  # never overlay an existing profile
    else:
        old = _legacy_at(base)
    if not old or not old.is_dir():
        return Profile(default, default / "workspace")
    if _is_link(old):
        # Do not copy a redirected directory; keep using the user's explicit mapping.
        return Profile(old.resolve(), old.resolve() / "workspace", fallback=True)
    lease = instance_lock(old)
    if not lease:
        raise ProfileBusy(default, old)
    try:
        if not default.exists():
            try:
                # SQLite WAL is copied with the DB while the old app is stopped.
                # Do not decrypt quota credentials or rewrite data in the old directory.
                with TemporaryDirectory(prefix=".ccfrontstage-migrate-", dir=base) as work:
                    snapshot = Path(work) / PRODUCT
                    snapshot.mkdir()
                    for name in (*PROFILE_FILES, *PROFILE_DIRS):
                        _copy_tree(old / name, snapshot / name, name == "WebView2")
                    for d in old.glob("turn-files-*"):
                        _copy_tree(d, snapshot / d.name)
                    (snapshot / ORIGIN).write_text(old.name, "ascii")
                    snapshot.rename(default)
            except OSError:
                # Keep the old store authoritative on a failed copy, e.g. a busy WebView profile.
                # Never open a partial replacement or delete the old directory.
                return Profile(old, old / "workspace", (lease,), True)
        if origin_of(default) != old.name:
            lease.close()
            return Profile(default, default / "workspace")
        # Plain chats were started in this exact cwd. Keeping it avoids splitting
        # native /resume history or losing paths to previously generated files.
        return Profile(default, old / "workspace", (lease,))
    except BaseException:
        lease.close()
        raise


def update_status_root(original):
    default = original.parent / PRODUCT
    return default if original.name in OLD_NAMES and origin_of(default) == original.name else original
