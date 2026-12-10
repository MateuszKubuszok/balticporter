#!/usr/bin/env python3
"""Disposable integration fixture: no builds or network, actual private POM/JAR receipts."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def publication(request):
    directory = Path(request["artifacts_dir"])
    directory.mkdir(parents=True, exist_ok=True)
    receipt = directory / "fixture-publication.json"
    if receipt.exists():
        value = json.loads(receipt.read_text())
        assert value["head"] == request["head"] and value["version"] == request["version"]
        for artifact in value["artifacts"]:
            assert sha(Path(artifact["pom"])) == artifact["pom_sha256"]
            assert sha(Path(artifact["jar"])) == artifact["jar_sha256"]
        return value
    module = request["adapter_options"]["module"]
    version = request["version"]
    base = Path(request["ivy_home"]) / "local" / "example" / module / version
    pom = base / "poms" / f"{module}.pom"
    jar = base / "jars" / f"{module}.jar"
    pom.parent.mkdir(parents=True, exist_ok=True)
    jar.parent.mkdir(parents=True, exist_ok=True)
    pom.write_text(f'<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>example</groupId>'
                   f'<artifactId>{module}</artifactId><version>{version}</version></project>')
    with zipfile.ZipFile(jar, "w") as archive:
        archive.writestr("META-INF/MANIFEST.MF", f"Manifest-Version: 1.0\nFixture-Head: {request['head']}\n")
    value = {"schema_version": 1, "success": True, "head": request["head"], "version": version,
             "ivy_home": request["ivy_home"], "artifacts": [
                 {"group": "example", "artifact": module, "version": version, "pom": str(pom), "jar": str(jar),
                  "pom_sha256": sha(pom), "jar_sha256": sha(jar)}]}
    receipt.write_text(json.dumps(value))
    return value


def main():
    operation = sys.argv[1]
    request = json.load(sys.stdin)
    checkout = Path(request["checkout"])
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    assert head == request["head"]
    pin = checkout / "version.txt"
    if operation == "version":
        if pin.read_text() != "old":
            available = Path(request["ivy_home"]).glob(f"local/example/*/{pin.read_text()}/poms/*.pom")
            assert list(available), "version probe cannot load unpublished upstream policy"
        return {"head": head, "version": f"0.1.0-{head}-SNAPSHOT"}
    options = request["adapter_options"]
    with Path(options["calls"]).open("a") as out:
        out.write(json.dumps({"operation": operation, "module": options["module"], "mode": request["mode"], "head": head}) + "\n")
    if operation == "describe":
        return {"schema_version": 1, "pins": {"api": pin.read_text()}, "pin_paths": ["version.txt"]}
    if operation == "repin":
        assert request["expected_pins"]["api"] == pin.read_text()
        pin.write_text(request["pins"]["api"])
        return {"schema_version": 1, "pins": {"api": pin.read_text()}, "changed_paths": ["version.txt"]}
    if operation == "publish-local":
        assert request["mode"] == "local"
        return publication(request)
    if operation == "gate":
        evidence = {"platforms": ["jvm"]}
        if options["role"] == "engine":
            evidence["local_publication"] = publication(request)
        else:
            for identity in request["dependencies"].values():
                assert identity["artifacts"]
                for artifact in identity["artifacts"]:
                    assert artifact["version"] == identity["version"]
                    assert sha(Path(artifact["pom"])) == artifact["pom_sha256"]
                    assert sha(Path(artifact["jar"])) == artifact["jar_sha256"]
        return {"schema_version": 1, "success": True, "head": head, "mode": request["mode"], "evidence": evidence}
    raise AssertionError(operation)


if __name__ == "__main__":
    print(json.dumps(main()))
