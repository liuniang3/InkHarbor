"""Test NSIS upgrade/uninstall in a disposable HKCU namespace and mock shell folders.

The actual release setup is separately extracted and compared to its signed EXE.
The QA setup and shell bridge use the same NSIS code/payload, with only the registry
and shell destinations redirected. Never run this against the user's installation.
"""
import argparse, os, shutil, subprocess, sys, tempfile, time, winreg
from pathlib import Path
from uuid import uuid4
from win32com.client import Dispatch

ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from app_version import EXE, LEGACY_EXE, PRODUCT, UPDATE_STEM, VERSION
from update_crypto import manifest, sha_file

READ=winreg.KEY_READ | winreg.KEY_WOW64_64KEY
WRITE=winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
NAME="CC Frontstage.lnk"
OLD_NAME="墨港 InkHarbor.lnk"


def values(key):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,key,0,READ) as h:
            return dict(winreg.EnumValue(h,i)[:2] for i in range(winreg.QueryInfoKey(h)[1]))
    except FileNotFoundError:
        return {}


def seed(key, rows):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,key,0,WRITE) as h:
        for k,v in rows.items(): winreg.SetValueEx(h,k,0,winreg.REG_SZ,v)


def run(program, *args, timeout=45, **kwargs):
    return subprocess.run([str(program),*map(str,args)],timeout=timeout,check=True,**kwargs)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--release",type=Path,required=True)
    ap.add_argument("--old",type=Path,required=True)
    ap.add_argument("--make-nsis",type=Path,required=True)
    ap.add_argument("--work-dir",type=Path,required=True)
    args=ap.parse_args()
    d=args.release.resolve(); src=d/EXE; old=args.old.resolve(strict=True)
    signed=manifest((d/(UPDATE_STEM+'.json')).read_bytes(),(d/(UPDATE_STEM+'.sig')).read_bytes(),'v'+VERSION)
    assert signed['sha256']==sha_file(src)
    setup=d/f'{PRODUCT}-Setup-{VERSION}-x64.exe'
    seven=shutil.which('7z') or Path(os.environ['ProgramFiles'])/'7-Zip'/'7z.exe'
    actual=run(seven,'x','-so',setup,'CCFrontstage-install.tmp',capture_output=True).stdout
    assert actual==src.read_bytes()
    args.work_dir.mkdir(parents=True,exist_ok=True)
    q=Path(tempfile.mkdtemp(prefix='nsis-fixture-',dir=args.work_dir)).resolve()
    assert q.parent==args.work_dir.resolve()
    scope=r'Software\CCFrontstage-Release-QA-'+uuid4().hex
    uninstall=scope+'\\Uninstall'; oldentry=uninstall+'\\InkHarbor'; entry=uninstall+'\\CCFrontstage'; runkey=scope+'\\Run'
    shell=q/'fake shell'; shellpaths=[shell/n for n in ('Desktop','Programs','Startup')]
    for p in shellpaths: p.mkdir(parents=True)
    prior=q/'墨港 旧版'; prior.mkdir(); alias=prior/LEGACY_EXE
    destination=q/'CC Frontstage 新版'
    kept=prior/'user-kept.txt'; kept.write_text('not an installer file')
    profile=q/'local'/'InkHarbor'; profile.mkdir(parents=True); history=profile/'history.fixture'; history.write_text('old history fixture')
    shutil.copyfile(old,alias); (prior/'Uninstall.exe').write_bytes(b'legacy remover fixture; never executed')
    nsis=args.make_nsis.resolve(strict=True)
    reg_options=(f'/DSCOPE={uninstall}',f'/DRUN_KEY={runkey}',f'/DTEST_LINK_ROOT={shell}')
    icon=ROOT/'packaging/ccfrontstage.ico'; icon_name='ccfrontstage-'+sha_file(icon)[:16]+'.ico'
    common=(f'/DICON_NAME={icon_name}','/INPUTCHARSET','UTF8','/V2',f'/DVERSION={VERSION}',f'/DICON={ROOT / "packaging/ccfrontstage.ico"}',*reg_options)
    bridge=q/'bridge-fixture.exe'; fixture=q/'setup-fixture.exe'
    run(nsis,*common,f'/DOUTPUT={bridge}','/DLEGACY_BRIDGE',ROOT/'packaging/windows.nsi')
    run(nsis,*common,f'/DOUTPUT={fixture}',f'/DPAYLOAD={src}',ROOT/'packaging/windows.nsi')
    ws=Dispatch('WScript.Shell')
    def shortcuts(path,name):
        for folder in shellpaths:
            link=folder/name
            assert link.is_file()
            item=ws.CreateShortcut(str(link))
            raw, index=item.IconLocation.rsplit(',',1)
            assert Path(item.TargetPath)==path and Path(raw.strip('"'))==path.parent/icon_name and int(index)==0
            assert (path.parent/icon_name).read_bytes()==icon.read_bytes()
    def nsis_install(program, dest):
        subprocess.run(f'"{program}" /S /D={dest}',cwd=q,check=True,timeout=60)
    try:
        seed(oldentry, {'InstallLocation':str(prior),'UninstallString':f'"{prior / "Uninstall.exe"}"'})
        seed(runkey, {'InkHarbor':f'"{alias}" --action open', 'OtherApp':'unrelated command'})
        for folder in shellpaths:
            link=ws.CreateShortcut(str(folder/OLD_NAME)); link.TargetPath=str(alias); link.Save()
        # Simulate the byte-for-byte swap done by the real, separately verified updater.
        shutil.copyfile(src,alias)
        nsis_install(bridge,prior)
        assert values(entry)['ApplicationExe']==LEGACY_EXE and not values(oldentry)
        assert values(entry)['DisplayName']=='CC Frontstage' and sha_file(alias)==signed['sha256']
        assert values(runkey)=={'CCFrontstage':f'"{alias}" --action open','OtherApp':'unrelated command'}
        assert not any((folder/OLD_NAME).exists() for folder in shellpaths)
        shortcuts(alias,NAME)
        # Now install canonically: old/alias registries, binaries and paths do not multiply.
        for _ in range(2):
            nsis_install(fixture,destination)
            target=destination/EXE
            assert sha_file(target)==signed['sha256'] and not alias.exists()
            registered=values(entry)
            assert not values(oldentry) and registered['ApplicationExe']==EXE
            assert Path(registered['InstallLocation'])==destination and registered['DisplayVersion']==VERSION
            assert values(runkey)=={'CCFrontstage':f'"{target}" --action open','OtherApp':'unrelated command'}
            shortcuts(target,NAME)
            assert kept.exists() and history.exists()
        run(destination/'Uninstall.exe','/S',cwd=q)
        deadline=time.monotonic()+15
        while time.monotonic()<deadline and (target.exists() or values(entry)): time.sleep(.1)
        assert not target.exists() and not values(entry) and not any((p/NAME).exists() for p in shellpaths)
        assert values(runkey)=={'OtherApp':'unrelated command'}
        assert kept.read_text()=='not an installer file' and history.read_text()=='old history fixture'
        # Fresh setup does not turn on Startup or duplicate an old uninstall entry.
        nsis_install(fixture,destination)
        assert (shellpaths[0]/NAME).exists() and (shellpaths[1]/NAME).exists() and not (shellpaths[2]/NAME).exists()
        assert values(runkey)=={'OtherApp':'unrelated command'}
        run(destination/'Uninstall.exe','/S',cwd=q)
        print('NSIS: signed real payload; isolated legacy bridge, registration, desktop/Start/Startup, canonical overwrite and uninstall preserve data: PASS')
    finally:
        for key in (entry,oldentry,uninstall,runkey,scope):
            try: winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER,key,winreg.KEY_WOW64_64KEY)
            except FileNotFoundError: pass


if __name__=='__main__': main()
