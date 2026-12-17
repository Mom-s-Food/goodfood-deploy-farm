"""Manual GHCR readback. GET only. Never print or persist a response or exception."""
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlencode, urlsplit

import yaml


FARM = "Mom-s-Food/goodfood-deploy-farm"
SOURCE = "Mom-s-Food/goodfood-main"
RELEASE = "infra/deploy/prod/release.yaml"
API = "api.github.com"
REGISTRY = "ghcr.io"
CDN = "pkg-containers.githubusercontent.com"
LIMIT = 1 << 20
INDEX = "application/vnd.oci.image.index.v1+json"
IMAGE = "application/vnd.oci.image.manifest.v1+json"
CONFIG = "application/vnd.oci.image.config.v1+json"


def require(value):
    if not value:
        raise ValueError("Unexpected metadata")


def guard(env, event):
    require(env["GITHUB_REPOSITORY"] == FARM and env["GITHUB_REF"] == "refs/heads/main")
    require(env["GITHUB_WORKFLOW_REF"] == FARM + "/.github/workflows/test.yml@refs/heads/main")
    require(env["GITHUB_EVENT_NAME"] == "workflow_dispatch" and env["GITHUB_RUN_ATTEMPT"] == "1")
    require(env["PRODUCTION_CUTOVER"] == "true" and re.fullmatch("[0-9a-f]{40}", env["GITHUB_SHA"]))
    require(event["inputs"]["suite"] == "manifests")
    expected = event["inputs"]["source_digest"]
    require(re.fullmatch("[0-9a-f]{64}", expected) and expected != "0" * 64)
    return expected


def check_revision(revision, expected):
    require(re.fullmatch("[0-9a-f]{40}", revision))
    require(hashlib.sha256(revision.encode()).hexdigest() == expected)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def decode(data):
    obj = json.loads(data, object_pairs_hook=unique)
    require(isinstance(obj, dict))
    return obj


class Strict(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        return unique(self.construct_pairs(node, deep=deep))


def digest(value):
    require(re.fullmatch("sha256:[0-9a-f]{64}", value) and value != "sha256:" + "0" * 64)
    return value


def pins(data):
    chart, app = yaml.load_all(data, Loader=Strict)
    require(chart["kind"] == "OCIRepository" and chart["metadata"]["name"] == "goodfood-chart")
    require(app["kind"] == "HelmRelease" and app["metadata"]["name"] == "goodfood")
    spec = app["spec"]
    require(spec["suspend"] is True and spec["values"]["environment"] == "production")
    images = spec["values"]["images"]
    require(set(images) == {"api", "worker"})
    result = {}
    for kind in ("api", "worker"):
        image = images[kind]
        require(set(image) == {"repository", "digest"})
        require(image["repository"] == f"{REGISTRY}/{SOURCE.lower()}/{kind}")
        result[kind] = digest(image["digest"])
    require(result["api"] != result["worker"])
    return result


def checked(data, descriptor):
    require("sha256:" + hashlib.sha256(data).hexdigest() == descriptor["digest"])
    if "size" in descriptor:
        require(len(data) == descriptor["size"])
    return decode(data)


def platform(obj):
    require(obj["os"] == "linux" and obj["architecture"] == "arm64")
    require(obj.get("variant", "v8") in ("", "v8"))


def descriptor(obj, media):
    require(obj["mediaType"] == media and "urls" not in obj and "data" not in obj)
    digest(obj["digest"])
    require(type(obj["size"]) is int and 0 < obj["size"] <= LIMIT)


def select_image(index):
    require(index["schemaVersion"] == 2 and index["mediaType"] == INDEX)
    runnable, attestations = [], []
    for item in index["manifests"]:
        descriptor(item, IMAGE)
        os_arch = item["platform"]
        annotation = item.get("annotations", {})
        if os_arch.get("os") == "unknown" and os_arch.get("architecture") == "unknown":
            require(annotation.get("vnd.docker.reference.type") == "attestation-manifest")
            attestations.append(annotation["vnd.docker.reference.digest"])
        else:
            platform(os_arch)
            require("vnd.docker.reference.type" not in annotation)
            runnable.append(item)
    require(len(runnable) == 1 and all(ref == runnable[0]["digest"] for ref in attestations))
    return runnable[0]


def config_descriptor(manifest):
    require(manifest["schemaVersion"] == 2 and manifest["mediaType"] == IMAGE)
    require(isinstance(manifest["layers"], list) and manifest["layers"])
    descriptor(manifest["config"], CONFIG)
    return manifest["config"]


def blob_path(url):
    require(url.isascii() and all(33 <= ord(c) < 127 for c in url) and "\\" not in url)
    parsed = urlsplit(url)
    require(parsed.scheme == "https" and parsed.netloc == CDN and "#" not in url)
    require(parsed.path.startswith("/") and not parsed.path.startswith("//"))
    return parsed.path + ("?" + parsed.query if parsed.query else "")


def get(host, path, auth, accept, *, allow_blob_redirect=False, expected=None):
    # Explicit HTTPSConnection has no redirect, proxy, cookie or netrc handling.
    require(host in (API, REGISTRY, CDN) and path.startswith("/") and not path.startswith("//"))
    require((host == CDN and auth is None) or (host != CDN and auth))
    headers = {"User-Agent": "farm-manifest-check", "Accept": accept}
    if auth:
        headers["Authorization"] = auth
    conn = http.client.HTTPSConnection(host, timeout=12)
    try:
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        if response.status in (302, 307):
            require(allow_blob_redirect and host == REGISTRY and "/blobs/" in path)
            target = blob_path(response.getheader("Location"))
            # A single signed config link, never forward registry credentials.
            return get(CDN, target, None, "application/octet-stream")
        require(response.status == 200)
        if expected is not None:
            require(response.getheader("Docker-Content-Digest") == expected)
        data = response.read(LIMIT + 1)
        require(0 < len(data) <= LIMIT)
        return data
    finally:
        conn.close()


def github(path, pat):
    return decode(get(API, path, "Bearer " + pat, "application/vnd.github+json"))


def head(repo, pat):
    obj = github(f"/repos/{repo}/git/ref/heads/main", pat)
    require(obj["ref"] == "refs/heads/main" and obj["object"]["type"] == "commit")
    return obj["object"]["sha"]


def reviewed_digest(workflow):
    lines = [line.split(":", 1)[1].strip() for line in workflow.splitlines()
             if line.lstrip().startswith("REVIEWED_DIGEST:")]
    require(len(lines) == 1 and re.fullmatch("[0-9a-f]{64}", lines[0]))
    return lines[0]


def build_revision(config, kind, reviewed):
    require(config["Entrypoint"] == ["/" + kind])
    versions = [entry.partition("=")[2] for entry in config["Env"]
                if entry.partition("=")[0] == "SERVER_VERSION"]
    require(len(versions) == 1)
    check_revision(versions[0], reviewed)
    return versions[0]


def verify(kind, pin, basic, reviewed):
    require(kind in ("api", "worker"))
    repo = SOURCE.lower() + "/" + kind
    params = urlencode({"service": REGISTRY, "scope": f"repository:{repo}:pull"})
    token = decode(get(REGISTRY, "/token?" + params, basic, "application/json"))["token"]
    require(token and token.isascii() and not any(c.isspace() for c in token))
    auth = "Bearer " + token

    def manifest(desc):
        sha = digest(desc["digest"])
        data = get(REGISTRY, f"/v2/{repo}/manifests/{sha}", auth, INDEX + ", " + IMAGE, expected=sha)
        return checked(data, desc)

    root = manifest({"digest": pin})
    image = manifest(select_image(root)) if root["mediaType"] == INDEX else root
    cfg = config_descriptor(image)
    data = get(REGISTRY, f"/v2/{repo}/blobs/{cfg['digest']}", auth, "application/octet-stream",
               allow_blob_redirect=True)
    obj = checked(data, cfg)
    platform(obj)
    source = build_revision(obj["config"], kind, reviewed)
    # A tag alone is mutable. Verify its header and bytes against the exact pin.
    tagged = get(REGISTRY, f"/v2/{repo}/manifests/{source}", auth, INDEX + ", " + IMAGE,
                 expected=pin)
    checked(tagged, {"digest": pin})


def main():
    require(sys.argv[1:] in (["--guard"], ["--read"]))
    expected = guard(os.environ, decode(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()))
    pat = os.environ.pop("GH_TOKEN")
    require(pat and head(FARM, pat) == os.environ["GITHUB_SHA"])
    if sys.argv[1] == "--guard":
        return
    revision = head(SOURCE, pat)
    check_revision(revision, expected)
    release = github(f"/repos/{SOURCE}/contents/{RELEASE}?ref={revision}", pat)
    require(release["type"] == "file" and release["path"] == RELEASE and release["encoding"] == "base64")
    images = pins(base64.b64decode(release["content"].replace("\n", ""), validate=True))
    username = github("/user", pat)["login"]
    require(re.fullmatch("[a-zA-Z0-9-]+", username))
    basic = "Basic " + base64.b64encode(f"{username}:{pat}".encode()).decode("ascii")
    reviewed = reviewed_digest(Path(".github/workflows/luna.yml").read_text(encoding="utf8"))
    for kind, pin in images.items():
        verify(kind, pin, basic, reviewed)
    require(head(SOURCE, pat) == revision and head(FARM, pat) == os.environ["GITHUB_SHA"])
    print("Verified 2/2 suspended pins, linux/arm64 configurations, entrypoints and reviewed source tags.")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("::error::Registry readback could not verify both suspended images.")
        sys.exit(1)
