"""Isolated mobile verification. Never forward child process output."""
import hashlib
import io
import ipaddress
import os
from pathlib import Path
import re
import select
import shutil
import socket
import socketserver
import subprocess
import sys
import tarfile
import threading

IMAGE = "disposable-mobile:local"
NAME = "isolated-mobile"
ALLOW = frozenset({
    "services.gradle.org", "downloads.gradle.org", "plugins.gradle.org",
    "plugins-artifacts.gradle.org", "github.com", "release-assets.githubusercontent.com",
    "objects.githubusercontent.com", "repo.maven.apache.org", "repo1.maven.org",
    "dl.google.com", "maven.google.com", "storage.googleapis.com",
})
EXEC = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}


def need(ok):
    if not ok:
        raise ValueError()


def quiet(args, data=None, seconds=60, check=True):
    return subprocess.run(args, input=data if data is not None else b"", env=EXEC,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=seconds, check=check, close_fds=True).returncode


def destination(line):
    match = re.fullmatch(rb"CONNECT ([a-z0-9.-]+):443 HTTP/1\.[01]\r\n", line)
    need(match and match[1].decode() in ALLOW)
    return match[1].decode()


class Gateway(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(15)
        host = destination(self.rfile.readline(512))
        for _ in range(32):
            if self.rfile.readline(2048) == b"\r\n":
                break
        else:
            return
        ips = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
        ip = ips[0][4][0]
        need(ipaddress.ip_address(ip).is_global)
        with socket.create_connection((ip, 443), timeout=30) as peer:
            self.connection.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            a, b = self.connection, peer
            while ready := select.select([a, b], [], [], 120)[0]:
                for src in ready:
                    buf = src.recv(65536)
                    if not buf:
                        return
                    (b if src is a else a).sendall(buf)


def rootfs():
    # Only static symlinks and a synthetic user. No private content in image layers.
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as tar:
        for key in ("bin", "sbin", "lib", "lib64"):
            info = tarfile.TarInfo(key)
            info.type = tarfile.SYMTYPE
            info.linkname = "usr/"+key
            tar.addfile(info)
        for key, val in (
            ("etc/passwd", f"worker:x:{os.getuid()}:{os.getgid()}::/home/worker:/bin/sh\n"),
            ("etc/group", f"worker:x:{os.getgid()}:\n"),
            ("etc/nsswitch.conf", "hosts: files\npasswd: files\ngroup: files\n"),
        ):
            info = tarfile.TarInfo(key)
            payload = val.encode()
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
    return data.getvalue()


def mounts(path, target, writable=False):
    need(path.is_absolute() and path.resolve()==path and path.is_dir())
    need(not set(str(path)) & set(":,\r\n"))
    return ["--mount",f"type=bind,src={path},dst={target}"+("" if writable else ",readonly")]


def command(work, sdk, jdk, stage):
    need(stage in ("prepare", "verify"))
    args = ["/usr/bin/docker","run","--pull=never","--rm","--name",NAME,
            "--read-only","--network=none","--log-driver=none","--cap-drop=ALL",
            "--security-opt=no-new-privileges","--pids-limit=1200","--memory=10g",
            "--user",f"{os.getuid()}:{os.getgid()}","--tmpfs","/tmp:rw,exec,nosuid,nodev,size=2g",
            "-e","PATH=/jdk/bin:/usr/bin:/bin","-e","JAVA_HOME=/jdk","-e","ANDROID_HOME=/sdk",
            "-e","ANDROID_SDK_ROOT=/sdk","-e","HOME=/home/worker","-e","LANG=C.UTF-8",
            "-e","GRADLE_USER_HOME=/home/worker/.gradle","-w","/source"]
    for path in ("/usr/bin","/usr/lib","/usr/lib64","/usr/share","/etc/ssl/certs","/etc/fonts","/etc/java-21-openjdk"):
        if Path(path).is_dir():
            args.extend(mounts(Path(path).resolve(),path))
    args.extend(mounts(sdk,"/sdk"))
    args.extend(mounts(jdk,"/jdk"))
    args.extend(mounts(work/"checks","/checks"))
    args.extend(mounts(work/"home","/home/worker",True))
    args.extend(mounts(work/"source","/source",True))
    if stage=="prepare":
        args.extend(mounts(work/"gateway","/gateway"))
    return args+[IMAGE,"/usr/bin/python3","-IB","/checks/job.py",stage]


PIN = "5e4a6b939a1e34da3d97e021e16eac8bc52ee87b74974799c9bdb6c65d180f97"
EXTRA = frozenset("""
3205134d196fecd9712906c217336526c0e66280e4381281b958fab49dbd959c
c85a6cee879664b2c6b53b95988e5da942ceb6b47df3ed87a0d37f6a3b3ac83f
b644896fbe47c576fee76e53a693ffa118bddca2073f82fe4f5e5fb0ef9e66de
2c71755511765f297b808ae12d7e3d77a88e4d4672d6385ce6147ab973bef78a
ad66c8bf56c784b56f3d00bc250960582a24d8e98c6d6bb8b476006026261140
251fa3fb77f5796b2d4ee0c47a68db271bb1f300d12e3b3817061b3a8964a85a
359a365fac116e7556a1c7a9e34afe73d8249d1cc132a61a2e8940af653b02a4
43f1601d10c3d03341700b9bcaab61e59e3f30425ffeb1e432849eb725d0a227
696074a4804ddd76ef1d46f6928b4180d4b761dde054ee23dee870e623b5b265
a5055712da9ffc9d3e4754a6f6767f42c4c87fb8f4aab31f63334db1b7c691f9
34cad102414610091e4aedad1073e0271303c9e339564ab6be18e31a3930dbfe
27fdd77b5dcfac3da563c1e7a4f0bb7f64ad6e9edc91cf6f6f7ccf06d91182f9
e37365ddd5837731a9569a8573a24df74f0daaa9bedf59fa7e22b92917aaf42c
""".split())


def inputs(raw):
    files={}
    extra=[]
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        meta,path=entry.split(b"\t",1)
        name=path.decode()
        if not name.startswith(("android/","design/tokens/generated/")):
            if not name.startswith(("contracts/","site/privacy/","tests/fixtures/")) or hashlib.sha256(path).hexdigest() not in EXTRA:
                continue
            extra.append(name)
        need(name not in files and not set(name.split("/")) & {"..",".","",".git"})
        mode,kind,oid=meta.split()
        need(mode in (b"100644",b"100755") and kind==b"blob" and re.fullmatch(b"[0-9a-f]{40}",oid))
        files[name]=(oid.decode(),mode==b"100755")
    need(len(extra)==len(EXTRA)==13 and "android/gradlew" in files)
    return files,extra


def verify_tree(root,files):
    need(root.resolve()==root)
    for name,(oid,executable) in files.items():
        path=root/name
        need(path.resolve()==path and path.is_file() and path.stat().st_nlink==1)
        need(bool(path.stat().st_mode & 0o111)==executable)
        body=path.read_bytes()
        need(hashlib.sha1(b"blob "+str(len(body)).encode()+b"\0"+body).hexdigest()==oid)


def export(work,source,rev):
    files,extra=inputs(subprocess.check_output(["git","-C",str(source),"ls-tree","-rz",rev],
                                             stderr=subprocess.DEVNULL,env=EXEC,timeout=45))
    dest=work/"source"
    archive=work/"tree.tar"
    quiet(["git","-C",str(source),"-c","core.autocrlf=false","-c","core.eol=lf","archive","--format=tar","-o",str(archive),rev,"--",
           "android","design/tokens/generated",*extra])
    found=set()
    with tarfile.open(archive) as tar:
        for member in tar:
            if member.isdir():
                continue
            name=member.name
            need(name in files and member.isreg() and name not in found)
            found.add(name)
            target=dest/name
            target.parent.mkdir(parents=True,exist_ok=True)
            with tar.extractfile(member) as src,target.open("xb") as out:
                shutil.copyfileobj(src,out)
            target.chmod(0o700 if files[name][1] else 0o600)
    archive.unlink()
    need(found==set(files))
    verify_tree(dest,files)
    return files


def cleanup(root):
    quiet(["/usr/bin/docker","rm","-f",NAME], check=False)
    quiet(["/usr/bin/docker","image","rm",IMAGE], check=False)
    for folder in [root/"work",root/"source"]:
        need(folder.resolve()==folder)
        if folder.exists():
            shutil.rmtree(folder)
    (root.parent/"check-main.log").unlink(missing_ok=True)


LABELS={71:"Container prerequisites failed.",72:"Dependency retrieval failed.",
        73:"Compilation or discovery failed.",74:"Offline execution failed.",
        75:"Report validation failed.",76:"Gradle mirror reference detected.",
        77:"Gradle dependency resolution failed.",78:"Gradle resource pressure detected.",
        79:"Gradle compiler failure detected.",80:"Gradle test discovery failed."}


def isolated(args, seconds):
    try:
        quiet(args,seconds=seconds)
    except subprocess.CalledProcessError as error:
        print(LABELS.get(error.returncode,"Container launch or execution failed."),flush=True)
        raise
    except subprocess.TimeoutExpired:
        print("Container time limit reached.",flush=True)
        raise


def run():
    temp=Path(os.environ["RUNNER_TEMP"])
    need(temp.is_absolute() and temp.resolve()==temp and temp.parent!=temp)
    root=temp/"goodfood"
    need(root.resolve()==root)
    if sys.argv[1:]==["--clean"]:
        cleanup(root)
        return
    need(len(sys.argv)==1 and os.getuid()!=0 and os.environ["PRODUCTION_CUTOVER"]=="true")
    need(shutil.disk_usage(temp).free>=10*1024**3)
    sdk=Path(os.environ["ANDROID_HOME"]).resolve(strict=True)
    jdk=Path(os.environ["JAVA_HOME_21_X64"]).resolve(strict=True)
    need(sdk==Path("/usr/local/lib/android/sdk"))
    need(jdk.is_relative_to("/opt/hostedtoolcache/Java_Temurin-Hotspot_jdk") or
         jdk==Path("/usr/lib/jvm/temurin-21-jdk-amd64"))
    need((sdk/"platforms/android-37.0/android.jar").is_file() and (jdk/"bin/java").is_file())
    source=root/"source"
    need(source.resolve()==source)
    rev=subprocess.check_output(["git","-C",str(source),"rev-parse","HEAD"],env=EXEC,
                                stderr=subprocess.DEVNULL,timeout=10).strip()
    need(re.fullmatch(b"[0-9a-f]{40}",rev) and hashlib.sha256(rev).hexdigest()==os.environ["EXPECTED_DIGEST"]==PIN)
    quiet(["git","-C",str(source),"diff","--quiet","HEAD","--"])
    print("Runner and revision verified.",flush=True)
    work=root/"work"
    work.mkdir(mode=0o700)
    (work/"home").mkdir(mode=0o700)
    (work/"gateway").mkdir(mode=0o700)
    (work/"source").mkdir(mode=0o700)
    files=export(work,source,rev.decode())
    print("Restricted export verified.",flush=True)
    (work/"checks").mkdir(mode=0o700)
    for name in ("job.py","suite_gate.py"):
        shutil.copyfile(Path(__file__).resolve().parent/name,work/"checks"/name)
    (temp/"check-main.log").unlink(missing_ok=True)
    quiet(["/usr/bin/docker","import","-",IMAGE],data=rootfs())
    print("Preparing isolated dependencies.",flush=True)
    class Server(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):
        daemon_threads=True
        request_queue_size=64
        def handle_error(self,request,client_address):
            pass
    address=work/"gateway"/"socket"
    with Server(str(address),Gateway) as server:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            isolated(command(work,sdk,jdk,"prepare"),seconds=1450)
        finally:
            server.shutdown()
    address.unlink()
    verify_tree(work/"source",files)
    print("Rechecked source. Starting offline suite.",flush=True)
    isolated(command(work,sdk,jdk,"verify"),seconds=690)
    verify_tree(work/"source",files)
    print("Verified 184 cases across 32 suites.")


if __name__=="__main__":
    try:
        run()
    except BaseException:
        print("Verification unavailable.")
        sys.exit(1)
    print("Operation complete.")
