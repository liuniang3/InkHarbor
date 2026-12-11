"""Offline E2E with untouched v1.10.5 and signed release bytes; no model or GitHub calls.

A per-child SSL_CERT_FILE trusts a throwaway loopback fixture (no Windows trust
store, DNS, system proxy, credential or running app change). The fixture serves
only the old redirect and the two pinned GitHub release paths.
"""

import argparse, datetime, hashlib, json, os, re, shutil, socketserver, sqlite3, ssl, subprocess, sys, tempfile, threading, time
from pathlib import Path
from urllib import request
from urllib.parse import urlsplit
from uuid import uuid4
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app_version import EXE, LEGACY_EXE, LEGACY_REPOSITORY, PRODUCT, REPOSITORY, UPDATE_STEM, VERSION
from update_crypto import manifest, sha_file
from engine import kill_owned

HOSTS = {"github.com", "release-assets.githubusercontent.com"}
OLD_HASH = "5796f2e10e983c25ea73bf0b26defbfdd4790a0ba0d29d6c280e074853c7ad15"


def fixture_tls(root):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subj = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Disposable CC Frontstage QA")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(subj).issuer_name(subj).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(days=1))
        .not_valid_after(now+datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(h) for h in sorted(HOSTS)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True).sign(key, hashes.SHA256()))
    crt, pem = root / "loopback-crt.pem", root / "loopback-key.pem"
    crt.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(crt, pem)
    pem.unlink()  # no persistent private material, even for the disposable TLS fixture
    return ctx, crt


class Proxy(socketserver.StreamRequestHandler):
    @staticmethod
    def headers(stream):
        request_line = stream.readline(8193).decode("ascii").strip().split()
        head = {}
        for _ in range(30):
            line = stream.readline(8193).decode("ascii").strip()
            if not line: break
            key, value = line.split(":", 1); head[key.casefold()] = value.strip()
        return request_line, head

    def handle(self):
        self.request.settimeout(12)
        try:
            (method, authority, _), headers = self.headers(self.rfile)
            if method != "CONNECT" or authority not in {h+":443" for h in HOSTS} or "proxy-authorization" in headers:
                return
            self.request.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            with self.server.tls.wrap_socket(self.request, server_side=True) as conn, conn.makefile("rb") as stream:
                (verb, url, _), hdr = self.headers(stream)
                if verb != "GET" or "authorization" in hdr or "cookie" in hdr: return
                host, path = authority.split(":", 1)[0], urlsplit(url).path
                with self.server.guard:
                    self.server.paths.append((host, path))
                def reply(status, body=b"", **response):
                    parts = ["HTTP/1.1 " + status, "Connection: close", f"Content-Length: {len(body)}"]
                    parts += [f"{k.replace('_','-')}: {v}" for k,v in response.items()]
                    conn.sendall(("\r\n".join(parts) + "\r\n\r\n").encode("ascii") + body)
                if host == "github.com":
                    prefix = f"/{LEGACY_REPOSITORY}/releases/"
                    if path.startswith(prefix):
                        return reply("301 Moved Permanently", Location=f"https://github.com/{REPOSITORY}/releases/"+url[len(prefix):])
                    prefix = f"/{REPOSITORY}/releases/"
                    if not path.startswith(prefix): return reply("404 Not Found")
                    asset = path[len(prefix):]
                    known = f"download/v{VERSION}/"
                    if asset in ("latest/download/update.json", f"latest/download/{UPDATE_STEM}.json") or asset.startswith(known):
                        name = asset.rsplit("/",1)[-1]
                        if name in self.server.assets:
                            return reply("302 Found", Location=f"https://release-assets.githubusercontent.com/qa/{name}")
                elif path.startswith("/qa/"):
                    data = self.server.assets.get(path[4:])
                    if data is not None:
                        m = re.fullmatch(r"bytes=(\d+)-(\d+)",hdr.get("range", ""))
                        if not m: return reply("200 OK", data)
                        lo,hi = map(int,m.groups())
                        if 0 <= lo <= hi < len(data):
                            return reply("206 Partial Content", data[lo:hi+1],Content_Range=f"bytes {lo}-{hi}/{len(data)}")
                reply("404 Not Found")
        except (OSError, ValueError):
            return


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True


def wait(fn, seconds=38):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        try:
            if value:=fn(): return value
        except (OSError, ValueError): pass
        time.sleep(.12)
    raise TimeoutError("isolated instance not ready")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old",type=Path,required=True)
    parser.add_argument("--release",type=Path,required=True)
    parser.add_argument("--work-dir",type=Path,required=True)
    args=parser.parse_args()
    assert args.old.name == LEGACY_EXE and sha_file(args.old)==OLD_HASH, "Expected the unchanged published v1.10.5 fixture."
    files={name:(args.release/name).read_bytes() for name in (EXE,LEGACY_EXE,"update.json","update.sig",UPDATE_STEM+".json",UPDATE_STEM+".sig")}
    assert files[EXE]==files[LEGACY_EXE]
    expected=hashlib.sha256(files[EXE]).hexdigest()
    for stem,legacy in [("update",True),(UPDATE_STEM,False)]:
        m=manifest(files[stem+".json"],files[stem+".sig"],"v"+VERSION,legacy=legacy)
        assert m["sha256"]==expected
    args.work_dir.mkdir(parents=True,exist_ok=True)
    root=Path(tempfile.mkdtemp(prefix="brand-bridge-",dir=args.work_dir)).resolve()
    profile=root/"local"; legacy=profile/"InkHarbor"; canonical=profile/PRODUCT
    home=root/"home"; cli=home/"empty-cli"; exe=root/LEGACY_EXE
    for d in (cli, root/"roaming", root/"empty-gh", profile): d.mkdir(parents=True)
    shutil.copy2(args.old,exe)
    ctx,crt=fixture_tls(root)
    open_local=request.build_opener(request.ProxyHandler({}))

    def api(path, data, method="GET", obj=None):
        info=json.loads((path/"instance.json").read_bytes())
        addr="http://127.0.0.1:"+str(info["port"])
        hdr={"Authorization":"Bearer "+info["key"],"Origin":addr,"Content-Type":"application/json"}
        req=request.Request(addr+"/api/"+data,headers=hdr,method=method,data=None if obj is None else json.dumps(obj).encode())
        with open_local.open(req,timeout=45) as stream: return stream.status,json.load(stream)

    with Server(("127.0.0.1",0),Proxy) as fixture:
        fixture.tls,fixture.assets,fixture.paths,fixture.guard=ctx,files,[],threading.Lock()
        threading.Thread(target=fixture.serve_forever,daemon=True).start()
        necessary={"SYSTEMROOT","WINDIR","SYSTEMDRIVE","PATH","PATHEXT","COMSPEC","TEMP","TMP","PROGRAMFILES","PROGRAMFILES(X86)","PROGRAMW6432","PROCESSOR_ARCHITECTURE","NUMBER_OF_PROCESSORS","PROGRAMDATA","PUBLIC","ALLUSERSPROFILE"}
        env={k:v for k,v in os.environ.items() if k.upper() in necessary}
        env.update(USERPROFILE=str(home),HOME=str(home),LOCALAPPDATA=str(profile),APPDATA=str(root/"roaming"),CLAUDE_CONFIG_DIR=str(cli),GH_CONFIG_DIR=str(root/"empty-gh"),SSL_CERT_FILE=str(crt),HTTPS_PROXY=f"http://127.0.0.1:{fixture.server_address[1]}",NO_PROXY="127.0.0.1,localhost")
        old=subprocess.Popen([str(exe),"--no-browser"],env=env,cwd=root,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            assert wait(lambda: api(legacy,"health")[1])["appVersion"]=="1.10.5"
            cid=api(legacy,"chats","POST",{})[1]["id"]
            title="升级前的合成会话"; message="升级后保留这段文字。"
            api(legacy,"chats/"+cid,"PATCH",{"title":title})
            api(legacy,"preferences","PATCH",{"defaultEffort":"high"})
            with sqlite3.connect(legacy/"history.sqlite3") as db:
                db.execute("insert into messages(id,chat,role,text,files,state,note,created) values(?,?,'user',?,'[]','done','',?)",(str(uuid4()),cid,message,int(time.time()*1000)))
            (legacy/"workspace"/"original.txt").write_text("generated fixture")
            assert api(legacy,"updates/check","POST",{})[1]["latest"]==VERSION
            assert api(legacy,"updates/install","POST",{"version":VERSION})[0]==202
            assert old.wait(timeout=40)==0
            assert wait(lambda: api(canonical,"health")[1])["appVersion"]==VERSION
            assert sha_file(exe)==expected
            chat=api(canonical,"chats/"+cid)[1]
            assert chat["title"]==title and [m["text"] for m in chat["messages"]]==[message]
            assert api(canonical,"preferences")[1]["defaultEffort"]=="high"
            assert (legacy/"history.sqlite3").is_file() and (legacy/"workspace"/"original.txt").is_file()
            assert (canonical/".migrated-profile").read_text("ascii")=="InkHarbor"
            latest=api(canonical,"updates/check","POST",{})[1]
            assert latest["current"]==latest["latest"]==VERSION and not latest["available"]
            assert wait(lambda: "已安装" in api(canonical,"health")[1]["lastUpdate"])
            assert wait(lambda: not list(root.glob(".inkharbor-update-*")))
            assert ("github.com",f"/{LEGACY_REPOSITORY}/releases/latest/download/update.json") in fixture.paths
            assert ("github.com",f"/{REPOSITORY}/releases/latest/download/{UPDATE_STEM}.json") in fixture.paths
            assert ("release-assets.githubusercontent.com",f"/qa/{LEGACY_EXE}") in fixture.paths
            report={"from":"1.10.5","to":VERSION,"outcome":"passed","githubRedirectSimulated":True,"realOldExecutable":True,"pinnedSignatures":True,"canonicalProfile":True,"savedHistoryAndSettings":True,"legacyWorkspacePreserved":True,"canonicalFeedVerified":True,"exeSHA256":expected,"modelRequests":0}
            (root/"result.json").write_text(json.dumps(report,indent=2),"utf-8")
            print(json.dumps(report),flush=True)
        finally:
            for d in (canonical,legacy):
                try: api(d,"quit","POST",{})
                except (OSError,ValueError): pass
            if old.poll() is None:
                try: old.wait(timeout=10)
                except subprocess.TimeoutExpired: kill_owned(old)
            fixture.shutdown()


if __name__=="__main__": main()
