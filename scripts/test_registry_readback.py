"""Offline controls using synthetic descriptor bytes. No credentials or I/O to GHCR."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import runpy
import sys
import unittest

import yaml


def wire(doc):
    return json.dumps(doc, separators=(",", ":")).encode()


def descriptor(body, media):
    return {"digest": "sha256:" + hashlib.sha256(body).hexdigest(),
            "size": len(body), "mediaType": media}


APP = "ghcr.io/mom-s-food/goodfood-main"
PINS = {kind: descriptor(kind.encode(), "test")["digest"] for kind in ("api", "worker")}
DOCS = [
    {"kind": "OCIRepository", "metadata": {"name": "goodfood-chart"}},
    {"kind": "HelmRelease", "metadata": {"name": "goodfood"}, "spec": {
        "suspend": True, "values": {"environment": "production", "images": {
            kind: {"repository": APP + "/" + kind, "digest": value}
            for kind, value in PINS.items()}}}},
]


class Readback(unittest.TestCase):
    def test_manual_only(self):
        workflow = yaml.load(Path(".github/workflows/test.yml").read_text(), Loader=yaml.BaseLoader)
        options = workflow["on"]["workflow_dispatch"]["inputs"]["suite"]["options"]
        self.assertEqual(options, ["regression", "unit", "manifests"])
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        job = workflow["jobs"]["regression"]
        self.assertEqual(job["if"], "github.ref == 'refs/heads/main'")
        steps = job["steps"]
        self.assertEqual(steps[0]["with"]["persist-credentials"], "false")
        self.assertEqual([s.get("if") for s in steps[1:]], [
            "inputs.suite == 'manifests'", "inputs.suite == 'manifests'",
            "inputs.suite != 'manifests'", "inputs.suite != 'manifests'",
            "inputs.suite == 'regression'", "inputs.suite == 'unit'", "inputs.suite == 'regression'"])
        self.assertEqual(steps[1]["run"], "/usr/bin/python3 -IB scripts/registry_readback.py --guard")
        self.assertEqual(steps[1]["env"], {"GH_TOKEN": "${{ github.token }}",
                                           "PRODUCTION_CUTOVER": "${{ vars.PRODUCTION_CUTOVER }}"})
        self.assertEqual(steps[2]["run"], "timeout 150 /usr/bin/python3 -IB scripts/registry_readback.py --read")
        self.assertEqual(steps[2]["env"], {"GH_TOKEN": "${{ secrets.PRIVATE_REPO_PAT }}",
                                           "PRODUCTION_CUTOVER": "${{ vars.PRODUCTION_CUTOVER }}"})
        self.assertNotIn("continue-on-error", str(steps[:3]))

    def setUp(self):
        self.f = runpy.run_path("scripts/registry_readback.py")

    def reject(self, fn, *args):
        with self.assertRaises(ValueError):
            self.f[fn](*args)

    def test_dispatch(self):
        sha = "e" * 40
        digest = hashlib.sha256(sha.encode()).hexdigest()
        event = {"inputs": {"source_digest": digest, "suite": "manifests"}}
        env = dict(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_RUN_ATTEMPT="1",
                   GITHUB_REPOSITORY="Mom-s-Food/goodfood-deploy-farm",
                   GITHUB_REF="refs/heads/main", GITHUB_SHA="d" * 40, PRODUCTION_CUTOVER="true",
                   GITHUB_WORKFLOW_REF="Mom-s-Food/goodfood-deploy-farm/.github/workflows/test.yml@refs/heads/main")
        self.assertEqual(self.f["guard"](env, event), digest)
        for key in env:
            self.reject("guard", {**env, key: "other"}, event)
        for invalid in ("", "0" * 64, sha, digest.upper(), digest + "\n"):
            self.reject("guard", env, {"inputs": {"source_digest": invalid, "suite": "manifests"}})
        self.f["check_revision"](sha, digest)
        self.reject("check_revision", "e" * 39 + "0", digest)

    def test_release(self):
        def read(docs):
            return yaml.safe_dump_all(docs).encode()
        self.assertEqual(self.f["pins"](read(DOCS)), PINS)
        for path, value in [(["suspend"], False), (["suspend"], "true"),
                            (["values", "environment"], "staging"),
                            (["values", "images", "api", "repository"], APP + "/worker"),
                            (["values", "images", "api", "digest"], PINS["worker"]),
                            (["values", "images", "worker", "digest"], "sha256:" + "0" * 64),
                            (["values", "images", "worker", "tag"], "latest")]:
            docs = deepcopy(DOCS)
            obj = docs[1]["spec"]
            for k in path[:-1]:
                obj = obj[k]
            obj[path[-1]] = value
            self.reject("pins", read(docs))
        self.reject("pins", read(DOCS + [{}]))
        self.reject("pins", read(DOCS).replace(b"suspend: true", b"suspend: false\n  suspend: true"))

    def test_provenance_and_architecture(self):
        index, image, config = (self.f[k] for k in ("INDEX", "IMAGE", "CONFIG"))
        platform = {"os": "linux", "architecture": "arm64"}
        cfg = descriptor(wire(platform), config)
        manifest = {"schemaVersion": 2, "mediaType": image, "config": cfg, "layers": [{}]}
        child = {**descriptor(wire(manifest), image), "platform": platform}
        note = {**descriptor(b"attestation", image),
                "platform": {"os": "unknown", "architecture": "unknown"},
                "annotations": {"vnd.docker.reference.type": "attestation-manifest",
                                "vnd.docker.reference.digest": child["digest"]}}
        root = {"schemaVersion": 2, "mediaType": index, "manifests": [note, child]}
        self.assertEqual(self.f["select_image"](root), child)
        self.assertEqual(self.f["config_descriptor"](manifest), cfg)
        self.f["platform"](platform)
        for wrong in ({"architecture": "amd64", "os": "linux"}, {**platform, "os": "windows"},
                      {**platform, "variant": "v7"}):
            self.reject("platform", wrong)
            self.reject("select_image", {**root, "manifests": [{**child, "platform": wrong}]})
        for items in ([note], [child, child], [child, {**note, "annotations": {}}],
                      [{**child, "digest": PINS["api"]}, note]):
            self.reject("select_image", {**root, "manifests": items})
        self.reject("config_descriptor", {**manifest, "config": {**cfg, "mediaType": image}})
        self.reject("config_descriptor", {**manifest, "layers": []})
        for d, doc in ((child, manifest), (cfg, platform)):
            self.assertEqual(self.f["checked"](wire(doc), d), doc)
            self.reject("checked", wire(doc) + b" ", d)
            self.reject("checked", wire(doc), {**d, "digest": PINS["worker"]})
        self.reject("decode", b'{"os":"windows","os":"linux"}')

    def test_reviewed_build(self):
        rev = "b" * 40
        reviewed = hashlib.sha256(rev.encode()).hexdigest()
        env = ["PATH=/usr/bin", "SERVER_VERSION=" + rev]
        for role in ("api", "worker"):
            config = {"Env": env, "Entrypoint": ["/" + role]}
            self.assertEqual(self.f["build_revision"](config, role, reviewed), rev)
            for overrides in ({"Env": []}, {"Env": env * 2},
                              {"Env": ["SERVER_VERSION=" + "c" * 40]},
                              {"Entrypoint": ["/other"]}, {"Entrypoint": ["/" + role, "extra"]}):
                self.reject("build_revision", {**config, **overrides}, role, reviewed)
        for unsafe in ("dev", "../other", rev + "\n", "f" * 41):
            self.reject("build_revision", {"Env": ["SERVER_VERSION=" + unsafe],
                        "Entrypoint": ["/api"]}, "api", hashlib.sha256(unsafe.encode()).hexdigest())

    def test_single_reviewed_source(self):
        key = "a" * 64
        line = "          REVIEWED_DIGEST: " + key + "\n"
        self.assertEqual(self.f["reviewed_digest"](line), key)
        for invalid in ("", line + line, line.upper(), line.replace(key, key[:-1])):
            self.reject("reviewed_digest", invalid)
        self.f["reviewed_digest"](Path(".github/workflows/luna.yml").read_text())

    def test_redirects(self):
        base = "https://pkg-containers.githubusercontent.com"
        self.assertEqual(self.f["blob_path"](base + "/path?a=b"), "/path?a=b")
        for bad in ("http://ghcr.io/a", base + ".example.test/a", base + "@example.test/a",
                    base + ":443/a", base + "//evil.invalid", base + "/a#f", base + "/a\r\nX:bad",
                    "https://evil.invalid/a", "/a"):
            self.reject("blob_path", bad)

    def test_invalid_destinations_rejected_before_connection(self):
        for host, path, auth in [("pkg-containers.githubusercontent.com", "/a", "forbidden"),
                                 ("ghcr.io", "//other", "forbidden"),
                                 ("ghcr.io", "/a", None), ("api.github.com", "/a", None),
                                 ("other.invalid", "/a", "forbidden")]:
            self.reject("get", host, path, auth, "application/json")


if __name__ == "__main__":
    def offline(event, args):
        if event.startswith("socket."):
            raise AssertionError("Network use during offline checks")
    sys.addaudithook(offline)
    unittest.main()
