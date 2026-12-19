"""Inside an ephemeral container with loopback only. No runner credentials or reports."""
import hashlib
import os
import re
from pathlib import Path
import select
import shutil
import socket
import ssl
import socketserver
import subprocess
import sys
import threading
import urllib.request

ROOT=Path("/source")
ANDROID=ROOT/"android"
REPORTS=ANDROID/"app/build/test-results/testProdDebugUnitTest"
HOST="127.0.0.1"
PORT=18080
# Robolectric API 35 and target SDK artifacts used by this production debug task.
PINS={
    "15-robolectric-13954326-i7":(
        "5fc64ffccf4788154162686b3966ddd63abea8326542c465e2a7f0129fc92770d0e1e8ddcfabd7f1500e491ec02e3b4104b9e51b61fccd9cf08006c9dc02987c",
        "e16eb42ba12b823ede906bec317f73688c58d05ebc7f6f4c39ff555c08926515aac59dbddddd888b87c85a022d756d6aa1520cc0276e2adee2caf946ad79e659"),
    "16-robolectric-13921718-i7":(
        "0576318b89abb0a1c9a760a61bb68ccd2d509b33164b8265d6b1fb587a4b7629e1e805b6c7f8fbefab94fc03c8db8100b1d4856a32728803c242d2677aa7ec76",
        "1638998c677480fb21c074cc66ce286123f581b6c6a9c7b82fdc13f2b1f3ae806bcadb790c8fb73c2606e63bcef71ef9e26c75e874bf94a02caf028a098333d6"),
}


def need(ok):
    if not ok:
        raise ValueError()


class Bridge(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.socket(socket.AF_UNIX) as upstream:
            upstream.connect("/gateway/socket")
            a,b=upstream,self.request
            while ready:=select.select([a,b],[],[],120)[0]:
                for src in ready:
                    buf=src.recv(65536)
                    if not buf:
                        return
                    (b if src is a else a).sendall(buf)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def dependency_url(version, ext):
    need(version in PINS and ext in ("jar","pom"))
    # Large JARs redirect on the canonical host. Use the already permitted
    # Maven Central mirror directly, with the same checked-in SHA-512.
    base = ("https://storage.googleapis.com/maven-central/maven2/" if ext=="jar"
            else "https://repo.maven.apache.org/maven2/")
    return base+f"org/robolectric/android-all-instrumented/{version}/android-all-instrumented-{version}.{ext}"


# The native runtime JAR is also above Central's redirect threshold.
# No repository override for any other coordinate. The local copy is pinned
# and rechecked before the network-free phase.
NATIVE_PINS={
    "jar":"72e49291888ccccbfb1321f5d116a9b636064aa3c84ed3e4f57e648156c43e83d53ec8331c0bcc5dca579a44bd1b5963116c5ee08752c048ceb673d0430b229d",
    "pom":"4cc720caab0c9adcbd63dac9b8cb584504269a3801336f1e03e7d3b0c2a3f0693fe80c47f893a67bfb9fa1d736bcfbae3a2e74129b67ee89134839940148159e",
}
NATIVE_PATH="org/robolectric/nativeruntime-dist-compat/1.0.19/nativeruntime-dist-compat-1.0.19."
NATIVE_ROOT=Path("/home/worker/native-repo")
NATIVE_INIT="""settingsEvaluated { settings ->
    def repos = settings.dependencyResolutionManagement.repositories
    repos.exclusiveContent {
        forRepository {
            repos.maven {
                name = "VerifiedNativeRuntime"
                url = new File("/home/worker/native-repo").toURI()
                metadataSources { mavenPom() }
            }
        }
        filter { includeVersion("org.robolectric", "nativeruntime-dist-compat", "1.0.19") }
    }
}
"""


def native_url(ext):
    need(ext in NATIVE_PINS)
    base=("https://storage.googleapis.com/maven-central/maven2/" if ext=="jar"
          else "https://repo.maven.apache.org/maven2/")
    return base+NATIVE_PATH+ext


def native(client=None):
    expected=set()
    for ext,pin in NATIVE_PINS.items():
        file=NATIVE_ROOT/(NATIVE_PATH+ext)
        need(file.resolve()==file)
        if client is not None:
            file.parent.mkdir(parents=True,exist_ok=True)
            url=native_url(ext)
            with client.open(url,timeout=90) as response,file.open("xb") as out:
                need(response.status==200 and response.url==url)
                shutil.copyfileobj(response,out)
        with file.open("rb") as data:
            need(hashlib.file_digest(data,"sha512").hexdigest()==pin)
        expected.add(file)
    need({p for p in NATIVE_ROOT.rglob("*") if not p.is_dir()}==expected)
    with Path("/tmp/native.init.gradle").open("x") as script:
        script.write(NATIVE_INIT)


def libraries():
    proxy=urllib.request.ProxyHandler({"https":f"http://{HOST}:{PORT}"})
    client=urllib.request.build_opener(proxy,NoRedirect())
    native(client)
    for version,digests in PINS.items():
        folder=f"org/robolectric/android-all-instrumented/{version}"
        dest=Path.home()/".m2/repository"/folder
        dest.mkdir(parents=True,exist_ok=True)
        for ext,pin in zip(("jar","pom"),digests,strict=True):
            name=f"android-all-instrumented-{version}.{ext}"
            url=dependency_url(version,ext)
            with client.open(url,timeout=90) as response,(dest/name).open("xb") as f:
                need(response.status==200 and response.url==url)
                shutil.copyfileobj(response,f)
            with (dest/name).open("rb") as f:
                need(hashlib.file_digest(f,"sha512").hexdigest()==pin)
            (dest/(name+".sha512")).write_text(pin)


def origin(script):
    prefix,=re.findall(r'findProperty\("([a-z0-9]+\.)\$name"\)',script)
    key,=re.findall(r'val productionApi = prop\("([a-zA-Z]+)"\)',script)
    url,=re.findall(r'check\(endpoint == "(https://[a-z0-9.-]+)"\)',script)
    need(hashlib.sha256(url.encode()).hexdigest()=="30013b75c7ec6925e4f7e4f246fd70add97fc94e8cb059d4f020be91ac6a41c3")
    return "-P"+prefix+key+"="+url


def category(chunk):
    for code,words in ((76,(b"gcp.mirrors.maven.org",)),
                       (77,(b"Could not resolve",b"Could not download",b"Could not GET",b"Could not HEAD",b"PKIX path",b"HTTP 429",b"Read timed out")),
                       (78,(b"Java heap space",b"OutOfMemoryError",b"No space left",b"daemon disappeared")),
                       (79,(b"Compilation error",b"Compilation failed")),
                       (80,(b"No tests found",b"No matching tests",b"failed to discover"))):
        if any(word in chunk for word in words):
            return code
    return 73


def gradle(preparing):
    args=["./gradlew","--init-script","/tmp/native.init.gradle","--no-daemon","--no-parallel","--max-workers=1","--no-build-cache",
          "--no-configuration-cache","--console=plain",
          "-Dorg.gradle.jvmargs=-Xmx4g -XX:+UseParallelGC -Dfile.encoding=UTF-8",
          "-Pkotlin.compiler.execution.strategy=in-process"]
    args.append(origin((ANDROID/"app/build.gradle.kts").read_text(encoding="utf8")))
    env=dict(os.environ)
    if preparing:
        env["JAVA_TOOL_OPTIONS"]=f"-Dhttps.proxyHost={HOST} -Dhttps.proxyPort={PORT}"
    else:
        args.append("--offline")
    args.extend([":app:testProdDebugUnitTest","--test-dry-run" if preparing else "--rerun"])
    if not preparing:
        subprocess.run(args,cwd=ANDROID,env=env,check=True,stdin=subprocess.DEVNULL)
        return
    global failure
    # Bounded in-memory classification only. No private log, file or command output.
    verdict=73
    tail=b""
    with subprocess.Popen(args,cwd=ANDROID,env=env,stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.STDOUT) as child:
        while chunk:=child.stdout.read(16384):
            data=tail+chunk
            current=category(data)
            if current==76 or verdict==73:
                verdict=current
            tail=data[-128:]
        if child.wait()!=0:
            failure=verdict
            raise ValueError()


def run(stage):
    global failure
    need(stage in ("prepare","verify") and Path.cwd()==ROOT and os.getuid()!=0)
    need(Path.home()==Path("/home/worker"))
    need(not any(x.startswith(("GITHUB_","RUNNER_","ACTIONS_","GH_")) for x in os.environ))
    need(REPORTS.resolve()==REPORTS)
    need(ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt").cert_store_stats()["x509_ca"]>0)
    need(Path("/sdk/platforms/android-37.0/android.jar").is_file())
    tools=sorted(Path("/sdk/build-tools").glob("*/aapt2"))
    need(tools)
    subprocess.run([str(tools[-1]),"version"],check=True,timeout=10)
    version=subprocess.check_output(["/jdk/bin/java","-version"],stderr=subprocess.STDOUT,timeout=10)
    need(b'version "21.' in version and Path("/jdk/bin/javac").is_file())
    if stage=="prepare":
        need(not REPORTS.exists())
        failure=72
        with socketserver.ThreadingTCPServer((HOST,PORT),Bridge) as server:
            server.daemon_threads=True
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                libraries()
                failure=73
                gradle(True)
            finally:
                server.shutdown()
        need(REPORTS.resolve()==REPORTS and REPORTS.is_dir())
        shutil.rmtree(REPORTS)
    else:
        need(not Path("/gateway").exists() and not REPORTS.exists())
        failure=74
        native()
        gradle(False)
        failure=75
        need(REPORTS.resolve()==REPORTS)
        subprocess.run([sys.executable,"-IB","/checks/suite_gate.py",str(REPORTS)],check=True)


if __name__=="__main__":
    failure=71
    try:
        need(len(sys.argv)==2)
        run(sys.argv[1])
    except Exception:
        sys.exit(failure)
