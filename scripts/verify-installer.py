"""Opt-in acceptance of the actual per-user installer. Never replace an existing installed copy."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import winreg

from win32com.client import Dispatch
from win32com.shell import shell, shellcon

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root / "tests")]
from app_version import VERSION
from offline_lab import Lab
from update_crypto import manifest, sha_file

ENTRY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\InkHarbor"

def registered():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ENTRY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return {k: winreg.QueryValueEx(key, k)[0] for k in ("InstallLocation", "DisplayVersion", "UninstallString")}
    except FileNotFoundError:
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--release", type=Path, required=True)
    ap.add_argument("--old", type=Path, required=True)
    ap.add_argument("--confirm-test-shortcuts", action="store_true", required=True)
    args = ap.parse_args(); d = args.release.resolve(); src = d / "InkHarbor.exe"
    assert manifest((d / 'update.json').read_bytes(), (d / 'update.sig').read_bytes(), 'v' + VERSION)['sha256'] == sha_file(src)
    setup = d / f"InkHarbor-Setup-{VERSION}-x64.exe"
    assert not registered(), "Existing per-user installation: use a clean Windows profile."
    ws = Dispatch("WScript.Shell")
    links = [Path(shell.SHGetFolderPath(0, id_, 0, 0)) / "墨港 InkHarbor.lnk" for id_ in (shellcon.CSIDL_DESKTOPDIRECTORY, shellcon.CSIDL_PROGRAMS)]
    previous = {p: p.read_bytes() if p.exists() else None for p in links}
    work = Path(tempfile.mkdtemp(prefix="ink-setup-")); dest = work / "带空格的 安装目录"; dest.mkdir()
    exe = dest / src.name; uninstall = dest / "Uninstall.exe"; keep = dest / "user-file.txt"; keep.write_text("keep", encoding="utf-8")
    lab = None
    try:
        shutil.copy2(args.old, exe)
        lab = Lab(work, exe)
        cid = lab.api('chats', 'POST', {'title': '安装迁移验收'})['id']; old = lab.api('health')['appVersion']
        assert old != VERSION; lab.halt()
        for _ in range(2):
            subprocess.run(f'"{setup}" /S /D={dest}', check=True, timeout=90)
            assert sha_file(exe) == sha_file(src) and keep.read_text() == 'keep' and uninstall.is_file()
            reg = registered(); assert reg and reg['DisplayVersion'] == VERSION and Path(reg['InstallLocation']) == dest
            for link in links:
                shortcut = ws.CreateShortcut(str(link))
                assert link.is_file() and Path(shortcut.TargetPath).samefile(exe) and not shortcut.Arguments
        # Start via the *actual desktop link*, with an isolated application profile and CLI environment.
        # The probe emits no model prompt and never prints its loopback bootstrap credential.
        helper = 'import win32api,sys; win32api.ShellExecute(0,"open",sys.argv[1],sys.argv[2],None,1)'
        subprocess.run([sys.executable, '-c', helper, str(links[0]), subprocess.list2cmdline(['--data-dir', str(lab.data)])], env=lab.env, check=True)
        deadline=time.monotonic()+35
        while time.monotonic()<deadline:
            try:
                mark=json.loads((lab.data/'instance.json').read_text()); lab.origin='http://127.0.0.1:'+str(mark['port']); lab.key=mark['key']
                if lab.api('health')['appVersion'] == VERSION and lab.api('chats/'+cid)['id'] == cid:break
            except (OSError,ValueError, KeyError):pass
            time.sleep(.15)
        else: raise AssertionError('Desktop shortcut did not open the upgraded application')
        lab.api('quit','POST',{}); deadline=time.monotonic()+20
        while (lab.data/'instance.json').exists() and time.monotonic()<deadline:time.sleep(.1)
        # The marker disappears before the native window and one-file bootloader exit.
        import psutil
        def running():
            return any(v.info.get('exe') and os.path.normcase(v.info['exe']) == os.path.normcase(str(exe)) for v in psutil.process_iter(['exe']))
        deadline=time.monotonic()+25
        while running() and time.monotonic()<deadline:time.sleep(.15)
        assert not running(), 'Installed process did not exit after quit'
        subprocess.run([str(uninstall), '/S'], cwd=work, check=True, timeout=60)
        deadline=time.monotonic()+25
        while (exe.exists() or registered() or uninstall.exists()) and time.monotonic()<deadline:time.sleep(.15)
        assert not exe.exists() and not uninstall.exists() and not registered() and not any(p.exists() for p in links), (exe.exists(),uninstall.exists(),bool(registered()),[p.exists() for p in links])
        assert keep.read_text()=='keep' and (lab.data/'history.sqlite3').is_file()
        print(f'{old} -> {VERSION}: installer, overwrite, correct desktop/Start links, real desktop launch, original history, uninstall and retained data: PASS')
    finally:
        if lab:lab.close()
        if uninstall.exists() and registered() and Path(registered()['InstallLocation'])==dest:
            subprocess.run([str(uninstall),'/S'], cwd=work,timeout=60); time.sleep(1)
        for path, raw in previous.items():
            if raw is not None:path.write_bytes(raw)
            elif path.exists() and Path(ws.CreateShortcut(str(path)).TargetPath)==exe:path.unlink()

if __name__ == '__main__':main()
