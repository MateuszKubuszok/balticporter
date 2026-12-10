#!/usr/bin/env python3
"""Prove captured consumers against verified private dependency publications."""

import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


class Refused(Exception):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def absolute(value, name):
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise Refused(f"{name} must be an absolute path")
    return Path(value).resolve()


def argv(value, name):
    if not isinstance(value, list) or not value or not all(isinstance(s, str) and s for s in value):
        raise Refused(f"{name} must be a nonempty argument array")
    return value


def strings(value, name):
    if not isinstance(value, list) or not value or not all(isinstance(s, str) and s for s in value):
        raise Refused(f"{name} must be a nonempty list of strings")
    return value


def atomic_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        json.dump(value, out, sort_keys=True, indent=2)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
        name = out.name
    os.replace(name, path)


class Batch:
    def __init__(self, request):
        if not isinstance(request, dict) or request.get("schema_version") != 1 or request.get("mode") != "local":
            raise Refused("batch proof requires schema_version: 1 and mode: local")
        self.request = copy.deepcopy(request)
        self.nodes = request.get("repositories")
        if not isinstance(self.nodes, dict) or not self.nodes:
            raise Refused("repositories must contain every captured node")
        self.engine_id = request.get("engine_id")
        if self.engine_id not in self.nodes:
            raise Refused("engine_id must identify a captured engine")
        self.directory = absolute(request.get("artifacts_dir"), "artifacts_dir") / "batch-proof"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.attempt = Path(tempfile.mkdtemp(prefix="attempt-", dir=self.directory))
        self.state_path = self.directory / "state.json"
        self.lock_file = None
        self.command_number = 0
        self.validate_nodes()
        self.order = self.topological()
        self.providers = {dependency for node in self.nodes.values() for dependency in node["dependencies"]}
        self.state = None

    def validate_nodes(self):
        engines = []
        for name, node in self.nodes.items():
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", name) or not isinstance(node, dict):
                raise Refused("repository IDs must be safe unique names with object values")
            if node.get("kind") not in ("engine", "consumer"):
                raise Refused(f"{name}: unsupported repository kind")
            if node["kind"] == "engine":
                engines.append(name)
            else:
                argv(node.get("adapter"), f"{name}.adapter")
            for key in ("head", "tree"):
                if not isinstance(node.get(key), str) or not re.fullmatch(r"[0-9a-f]{40}", node[key]):
                    raise Refused(f"{name}: {key} must be a full Git object ID")
            version = node.get("version")
            if not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*-SNAPSHOT", version) or ".." in version:
                raise Refused(f"{name}: version must be the captured snapshot version")
            absolute(node.get("checkout"), f"{name}.checkout")
            absolute(node.get("artifacts_dir"), f"{name}.artifacts_dir")
            strings(node.get("required_platforms"), f"{name}.required_platforms")
            if not isinstance(node.get("dependencies"), dict) or not isinstance(node.get("inputs"), dict):
                raise Refused(f"{name}: dependencies and captured inputs must be objects")
            if not isinstance(node.get("submodules"), str) or not isinstance(node.get("adapter_options", {}), dict):
                raise Refused(f"{name}: captured submodules and adapter_options are required")
        if engines != [self.engine_id]:
            raise Refused("this batch protocol requires exactly one captured engine receipt")
        engine = self.nodes[self.engine_id]
        if engine["version"] != engine["head"] + "-SNAPSHOT" or engine["dependencies"]:
            raise Refused("engine version must be exact head-SNAPSHOT with no upstream nodes")
        for key in ("head", "version", "checkout"):
            if self.request.get(key) != engine[key]:
                raise Refused(f"top-level {key} differs from captured engine")
        for name, node in self.nodes.items():
            for dependency, identity in node["dependencies"].items():
                if dependency not in self.nodes or not isinstance(identity, dict):
                    raise Refused(f"{name}: unknown dependency")
                if any(identity.get(key) != self.nodes[dependency][key] for key in ("head", "version")):
                    raise Refused(f"{name}: stale dependency identity: {dependency}")
                if "artifacts" in identity and not isinstance(identity["artifacts"], list):
                    raise Refused(f"{name}: dependency artifacts must be a list")

    def topological(self):
        result = []
        pending = list(self.nodes)
        while pending:
            ready = [name for name in pending if set(self.nodes[name]["dependencies"]) <= set(result)]
            if not ready:
                raise Refused("dependency cycle in captured graph")
            for name in ready:
                result.append(name)
                pending.remove(name)
        return result

    def command(self, args, checkout, label, request=None):
        self.command_number += 1
        stem = self.attempt / f"{self.command_number:03d}-{label}"
        with stem.with_suffix(".stdout.log").open("w") as out, stem.with_suffix(".stderr.log").open("w") as err:
            result = subprocess.run(args, cwd=checkout, text=True, stdout=out, stderr=err,
                                    input=None if request is None else json.dumps(request),
                                    pass_fds=() if self.lock_file is None else (self.lock_file.fileno(),))
        record = {"argv": args, "cwd": str(checkout), "exit_code": result.returncode,
                  "stdout": str(stem.with_suffix(".stdout.log")), "stderr": str(stem.with_suffix(".stderr.log"))}
        with (self.attempt / "commands.jsonl").open("a") as out:
            out.write(json.dumps(record) + "\n")
        if result.returncode:
            raise Refused(f"{label} failed ({result.returncode}); see {record['stderr']} and {record['stdout']}")
        return stem.with_suffix(".stdout.log").read_text()

    def git(self, name, *args):
        return self.command(["git", *args], self.nodes[name]["checkout"], name + "-git").strip()

    def identities(self):
        for name, node in self.nodes.items():
            if self.git(name, "status", "--porcelain", "--untracked-files=normal"):
                raise Refused(f"{name}: source changed or checkout is dirty")
            if self.git(name, "rev-parse", "HEAD") != node["head"] or self.git(name, "rev-parse", "HEAD^{tree}") != node["tree"]:
                raise Refused(f"{name}: captured head/tree changed")
            git_dir = Path(self.git(name, "rev-parse", "--absolute-git-dir"))
            if any((git_dir / part).exists() for part in
                   ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")):
                raise Refused(f"{name}: unfinished Git operation")
            if self.git(name, "submodule", "status", "--recursive") != node["submodules"]:
                raise Refused(f"{name}: captured submodules changed")
            for filename, expected in node["inputs"].items():
                path = absolute(filename, name + ".input")
                if not re.fullmatch(r"[0-9a-f]{64}", str(expected)) or not path.is_file() or file_digest(path) != expected:
                    raise Refused(f"{name}: captured adapter/toolchain input changed: {filename}")

    def publication(self, name, receipt):
        node = self.nodes[name]
        if (not isinstance(receipt, dict) or receipt.get("schema_version") != 1 or receipt.get("success") is not True
                or any(receipt.get(key) != node[key] for key in ("head", "version"))):
            raise Refused(f"{name}: missing or stale publication receipt")
        ivy = absolute(node.get("ivy_home"), name + ".ivy_home")
        default = (Path.home() / ".ivy2").resolve()
        if ivy == default or default in ivy.parents or ivy in default.parents or Path(node["ivy_home"]).is_symlink():
            raise Refused(f"{name}: publication must use a private non-symlink Ivy home")
        if receipt.get("ivy_home") != str(ivy):
            raise Refused(f"{name}: foreign private Ivy receipt")
        artifacts = receipt.get("artifacts")
        if not isinstance(artifacts, list) or not artifacts:
            raise Refused(f"{name}: publication receipt has no artifacts")
        coordinates = set()
        ns = {"m": "http://maven.apache.org/POM/4.0.0"}
        for artifact in artifacts:
            if not isinstance(artifact, dict) or artifact.get("version") != node["version"]:
                raise Refused(f"{name}: wrong artifact version")
            group, module = artifact.get("group"), artifact.get("artifact")
            if not all(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", value) and ".." not in value
                       for value in (group, module)) or (group, module) in coordinates:
                raise Refused(f"{name}: invalid or duplicate artifact coordinate")
            coordinates.add((group, module))
            base = ivy / "local" / group / module / node["version"]
            for kind, expected_path in (("pom", base / "poms" / (module + ".pom")), ("jar", base / "jars" / (module + ".jar"))):
                raw = artifact.get(kind)
                path = absolute(raw, name + "." + kind)
                if path != expected_path or Path(raw) != path or not path.is_file() or path.stat().st_size == 0:
                    raise Refused(f"{name}: missing, foreign or symlinked {kind} artifact")
                if artifact.get(kind + "_sha256") != file_digest(path):
                    raise Refused(f"{name}: stale {kind} artifact hash")
            pom = ET.parse(artifact["pom"]).getroot()
            if any(pom.findtext("m:" + field, namespaces=ns) != value
                   for field, value in (("groupId", group), ("artifactId", module), ("version", node["version"]))):
                raise Refused(f"{name}: POM metadata differs from publication receipt")
        return receipt

    def gate_result(self, name, result):
        node = self.nodes[name]
        if (not isinstance(result, dict) or result.get("schema_version") != 1 or result.get("success") is not True
                or result.get("head") != node["head"] or result.get("mode") != "local"):
            raise Refused(f"{name}: adapter gate did not prove the captured head in local mode")
        evidence = result.get("evidence")
        if not isinstance(evidence, dict) or not isinstance(evidence.get("platforms"), list):
            raise Refused(f"{name}: adapter gate omitted platform evidence")
        if not set(node["required_platforms"]) <= set(evidence["platforms"]):
            raise Refused(f"{name}: required platform gate is missing")
        return result

    def adapter_request(self, name, proofs):
        node = self.nodes[name]
        dependencies = copy.deepcopy(node["dependencies"])
        for dependency, value in dependencies.items():
            published = self.publication(dependency, proofs[dependency].get("local_publication"))
            if absolute(node.get("ivy_home"), name + ".ivy_home") != absolute(published["ivy_home"], dependency + ".ivy_home"):
                raise Refused(f"{name}: local gate must select the upstream publication's private Ivy home")
            if value.get("artifacts") and value["artifacts"] != published["artifacts"]:
                raise Refused(f"{name}: captured dependency artifacts differ from actual publication")
            value["artifacts"] = published["artifacts"]
        return {"schema_version": 1, "checkout": node["checkout"], "head": node["head"], "version": node["version"],
                "dependencies": dependencies, "mode": "local", "artifacts_dir": node["artifacts_dir"],
                "adapter_options": copy.deepcopy(node.get("adapter_options", {})),
                **{key: node[key] for key in ("ivy_home", "sdkman_launcher") if key in node}}

    def adapter(self, name, operation, request):
        node = self.nodes[name]
        Path(request["artifacts_dir"]).mkdir(parents=True, exist_ok=True)
        return json.loads(self.command([*node["adapter"], operation], node["checkout"], name + "-" + operation, request))

    def save(self):
        atomic_json(self.state_path, self.state)

    def step(self, name, operation, request):
        key = name + ":" + operation
        expected = digest(request)
        previous = self.state["steps"].get(key, {})
        if previous.get("request_digest") not in (None, expected):
            raise Refused(f"{name}: changed adapter request invalidates saved proof")
        if previous.get("status") == "passed":
            if not isinstance(previous.get("result"), dict):
                raise Refused(f"{name}: saved proof has no result")
            result = previous["result"]
            if operation == "gate":
                self.gate_result(name, result)
            else:
                self.publication(name, result)
            return result
        record = {"status": "running", "request_digest": expected}
        self.state["steps"][key] = record
        self.save()
        try:
            result = self.adapter(name, operation, request)
            self.identities()
            if operation == "gate":
                self.gate_result(name, result)
            else:
                self.publication(name, result)
            record.update(status="passed", result=result)
            self.save()
            return result
        except BaseException as error:
            record.update(status="failed", error=str(error))
            self.save()
            raise

    def execute(self):
        self.identities()
        engine_gate = self.gate_result(self.engine_id, self.request.get("engine_gate"))
        engine_publication = self.publication(self.engine_id, engine_gate["evidence"].get("local_publication"))
        for name, node in self.nodes.items():
            if "local_publication" in node:
                self.publication(name, node["local_publication"])
                if name == self.engine_id and node["local_publication"] != engine_publication:
                    raise Refused("captured engine publication differs from its passed gate receipt")
        fingerprint = digest(self.request)
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text())
            if not isinstance(self.state, dict) or self.state.get("schema_version") != 1 or self.state.get("request_digest") != fingerprint:
                raise Refused("captured graph or publication receipt changed; preserve this checkpoint and create a fresh plan")
            if not isinstance(self.state.get("steps"), dict):
                raise Refused("saved batch checkpoint has invalid steps")
        else:
            self.state = {"schema_version": 1, "request_digest": fingerprint, "steps": {}}
            self.save()
        proofs = {}
        for name in self.order:
            node = self.nodes[name]
            self.identities()
            if name == self.engine_id:
                result = engine_gate
                published = engine_publication
                adapter_dependencies = node["dependencies"]
            else:
                request = self.adapter_request(name, proofs)
                result = self.step(name, "gate", request)
                published = None
                if name in self.providers:
                    published = (self.publication(name, node["local_publication"]) if "local_publication" in node
                                 else self.step(name, "publish-local", request))
                adapter_dependencies = request["dependencies"]
            proof = {key: copy.deepcopy(node[key]) for key in ("head", "tree", "version", "dependencies")}
            proof.update(platforms=result["evidence"]["platforms"], adapter_dependencies=adapter_dependencies)
            if published is not None:
                proof["local_publication"] = published
            proofs[name] = proof
        self.identities()
        for name, proof in proofs.items():
            if "local_publication" in proof:
                self.publication(name, proof["local_publication"])
        result = {"schema_version": 1, "success": True, "repositories": proofs,
                  "evidence": {"checkpoint": str(self.state_path), "commands": str(self.attempt / "commands.jsonl")}}
        atomic_json(self.directory / "result.json", result)
        return result

    def run(self):
        with (self.directory / "lock").open("a+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise Refused("another batch proof or inherited adapter is still running") from error
            self.lock_file = lock
            try:
                return self.execute()
            finally:
                self.lock_file = None


def main():
    try:
        if len(sys.argv) != 1:
            raise Refused("usage: landing-batch.py < request.json")
        print(json.dumps(Batch(json.load(sys.stdin)).run(), sort_keys=True))
        return 0
    except (Refused, OSError, ValueError, TypeError, ET.ParseError) as error:
        print(str(error), file=sys.stderr)
        print(json.dumps({"schema_version": 1, "success": False, "error": str(error)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
