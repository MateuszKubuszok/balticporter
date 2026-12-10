#!/usr/bin/env python3
"""Prove a committed engine build and its private local publications."""

import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


class Refused(Exception):
    pass


def argv(value, name):
    if not isinstance(value, list) or not value or not all(isinstance(s, str) and s for s in value):
        raise Refused(f"{name} must be a nonempty argument array")
    return value


def absolute(value, name):
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise Refused(f"{name} must be an absolute path")
    return Path(value).resolve()


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Engine:
    def __init__(self, request):
        if not isinstance(request, dict) or request.get("schema_version") != 1:
            raise Refused("request requires schema_version: 1")
        self.request = request
        self.checkout = absolute(request.get("checkout"), "checkout")
        self.head = request.get("head", "")
        if not isinstance(self.head, str) or not re.fullmatch(r"[0-9a-f]{40}", self.head):
            raise Refused("head must be a full lowercase Git SHA")
        self.version = self.head + "-SNAPSHOT"
        if request.get("version") != self.version:
            raise Refused("version must be exactly the committed head plus -SNAPSHOT")
        if request.get("mode") not in ("local", "central"):
            raise Refused("mode must be local or central")
        if request.get("dependencies", {}):
            raise Refused("the engine adapter does not repin upstream repositories")
        self.options = request.get("adapter_options", {})
        if not isinstance(self.options, dict):
            raise Refused("adapter_options must be an object")
        self.artifacts_dir = absolute(request.get("artifacts_dir"), "artifacts_dir")
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.logs = Path(tempfile.mkdtemp(prefix="engine-", dir=self.artifacts_dir))
        self.command_number = 0

    def command(self, args, label, request=None):
        self.command_number += 1
        stem = self.logs / f"engine-{self.command_number:02d}-{label}"
        with stem.with_suffix(".stdout.log").open("w") as out, stem.with_suffix(".stderr.log").open("w") as err:
            result = subprocess.run(args, cwd=self.checkout, text=True,
                                    input=None if request is None else json.dumps(request), stdout=out, stderr=err)
        record = {"argv": args, "exit_code": result.returncode,
                  "stdout": str(stem.with_suffix(".stdout.log")), "stderr": str(stem.with_suffix(".stderr.log"))}
        with (self.logs / "engine-commands.jsonl").open("a") as out:
            out.write(json.dumps(record) + "\n")
        if result.returncode:
            raise Refused(f"{label} failed ({result.returncode}); see {record['stderr']} and {record['stdout']}")
        return stem.with_suffix(".stdout.log").read_text()

    def git(self, *args):
        return self.command(["git", *args], "git").strip()

    def committed(self):
        if self.git("rev-parse", "HEAD") != self.head:
            raise Refused("checkout HEAD differs from the requested committed head")
        if self.git("status", "--porcelain", "--untracked-files=normal"):
            raise Refused("engine checkout has uncommitted source changes")
        git_dir = Path(self.git("rev-parse", "--absolute-git-dir"))
        if any((git_dir / name).exists() for name in
               ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")):
            raise Refused("finish the in-progress Git operation before proof")
        self.git("-c", "gpg.format=openpgp", "verify-commit", self.head)

    def launcher(self):
        launcher = list(argv(self.request.get("sdkman_launcher"), "sdkman_launcher"))
        pin = (self.checkout / ".sdkmanrc").read_text()
        entries = [line.split("#", 1)[0].strip() for line in pin.splitlines()]
        if [line for line in entries if line] != ["java=22.0.2-graalce"]:
            raise Refused("engine .sdkmanrc must select java=22.0.2-graalce")
        if self.request.get("ivy_home") is not None:
            launcher += ["--ivy-home", str(self.private_ivy())]
        return launcher

    def private_ivy(self):
        ivy = absolute(self.request.get("ivy_home"), "ivy_home")
        if any(character.isspace() or character in "\"'\\" for character in str(ivy)):
            raise Refused("SDKMAN --ivy-home requires a path without whitespace, quotes or backslashes")
        if Path(self.request["ivy_home"]).is_symlink():
            raise Refused("private Ivy home must not be a symlink")
        default = (Path.home() / ".ivy2").resolve()
        if ivy == default or default in ivy.parents or ivy in default.parents:
            raise Refused("ivy_home must be private, outside the user's default Ivy home")
        options = self.checkout / ".jvmopts"
        tokens = shlex.split(options.read_text(), comments=True) if options.exists() else []
        configured = [token[len("-Dsbt.ivy.home="):] for token in tokens if token.startswith("-Dsbt.ivy.home=")]
        if configured:
            raise Refused("existing .jvmopts Ivy property conflicts with SDKMAN --ivy-home; remove the source override before proof")
        if any(token.startswith(("-Dsbt.repository.config=", "-Dsbt.override.build.repos=")) for token in tokens):
            raise Refused("repository overrides in .jvmopts are not supported by this proof")
        return ivy

    def prepare_publication(self, ivy):
        owner = {"schema_version": 1, "checkout": str(self.checkout),
                 "artifacts_dir": str(self.artifacts_dir), "ivy_home": str(ivy)}
        local = ivy / "local"
        marker = ivy / ".landing-engine-owner.json"
        archive_root = ivy / ".landing-engine-archive"
        if any(path.is_symlink() for path in (ivy, local, marker, archive_root)):
            raise Refused("private Ivy ownership, local repository and archive must not be symlinks")
        targets = []
        if local.exists():
            for group in local.iterdir():
                if group.is_symlink():
                    raise Refused("private Ivy group must not be a symlink")
                if not group.is_dir():
                    continue
                for artifact in group.iterdir():
                    if artifact.is_symlink():
                        raise Refused("private Ivy artifact must not be a symlink")
                    if not artifact.is_dir():
                        continue
                    target = artifact / self.version
                    if target.is_symlink():
                        raise Refused("private Ivy target version must not be a symlink")
                    if target.exists():
                        if not target.is_dir():
                            raise Refused("private Ivy target version must be a directory")
                        targets.append(target)
        if marker.exists():
            if json.loads(marker.read_text()) != owner:
                raise Refused("private Ivy belongs to another checkout or proof run")
        else:
            if targets:
                raise Refused("unmarked existing target snapshot is foreign; use a fresh private Ivy home")
            ivy.mkdir(parents=True, exist_ok=True)
            with marker.open("x") as out:
                json.dump(owner, out, sort_keys=True)
        if targets:
            archive_root.mkdir(exist_ok=True)
            archive = Path(tempfile.mkdtemp(prefix="attempt-", dir=archive_root))
            moved = []
            for target in targets:
                destination = archive / target.relative_to(local)
                destination.parent.mkdir(parents=True, exist_ok=True)
                target.rename(destination)
                moved.append({"original": str(target), "preserved": str(destination)})
            (self.logs / "archived-publications.json").write_text(json.dumps(moved, indent=2) + "\n")

    def session(self, work):
        launcher = self.launcher()
        attempted = False
        failure = None
        try:
            attempted = True
            self.command([*launcher, str(self.checkout), "shutdown"], "pre-start-shutdown")
            return work(launcher)
        except BaseException as error:
            failure = error
            raise
        finally:
            if attempted:
                try:
                    self.command([*launcher, str(self.checkout), "shutdown"], "shutdown")
                except BaseException as error:
                    if failure is None:
                        raise
                    print(f"engine adapter cleanup also failed: {error}", file=sys.stderr)

    def settings(self):
        # Build-scoped heap defaults preserve project-specific test JVM properties.
        return (f'set ThisBuild / version := "{self.version}"; '
                f'set every version := "{self.version}"; '
                'set Global / concurrentRestrictions += Tags.limit(Tags.ForkedTestGroup, 1); '
                'set ThisBuild / Test / javaOptions += "-Xmx2g"; ')

    def sbt(self, launcher, tasks, label):
        return self.command([*launcher, str(self.checkout), self.settings() + tasks], label)

    def publication_paths(self, ivy):
        return sorted((ivy / "local").glob(f"*/*/{self.version}/poms/*.pom"))

    def metadata_inventory(self, ivy, pattern="*/*/*/poms/*.pom"):
        result = {}
        for path in (ivy / "local").glob(pattern):
            resolved = path.resolve()
            if ivy not in resolved.parents or path.is_symlink():
                raise Refused("publication metadata must stay inside private Ivy without symlinks")
            stat = path.stat()
            result[path] = (stat.st_mtime_ns, stat.st_size, fingerprint(path))
        return result

    def publish(self, launcher, ivy):
        # A successful aggregate publishLocal in an empty namespace supplies the complete list.
        if list((ivy / "local").glob(f"*/*/{self.version}")):
            raise Refused("target snapshot appeared after preparation; private Ivy must be used exclusively")
        before = self.metadata_inventory(ivy)
        jars_before = self.metadata_inventory(ivy, "*/*/*/jars/*.jar")
        self.sbt(launcher, "root/publishLocal", "publish-local")
        after = self.metadata_inventory(ivy)
        changed = {path for path, state in after.items() if before.get(path) != state}
        expected = set(self.publication_paths(ivy))
        if changed != expected:
            raise Refused("aggregate publication wrote unexpected version metadata or did not produce fresh metadata")
        artifacts = []
        dependencies = set()
        ns = {"m": "http://maven.apache.org/POM/4.0.0"}
        for pom in sorted(expected):
            pom = pom.resolve()
            if ivy not in pom.parents:
                raise Refused("publication metadata escapes private Ivy")
            root = ET.parse(pom).getroot()
            def value(name):
                return root.findtext("m:" + name, namespaces=ns)
            group, artifact, version = value("groupId"), value("artifactId"), value("version")
            if not all(isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", v) and ".." not in v
                       for v in (group, artifact)) or version != self.version:
                raise Refused(f"invalid or wrong-version publication metadata: {pom}")
            expected = ivy / "local" / group / artifact / version / "poms" / (artifact + ".pom")
            jar_path = pom.parent.parent / "jars" / (artifact + ".jar")
            jar = jar_path.resolve()
            if (expected != pom or ivy not in jar.parents or jar_path.is_symlink() or jar_path.parent.is_symlink()
                    or not jar.is_file() or jar.stat().st_size == 0):
                raise Refused(f"publication missing its primary jar or has inconsistent coordinates: {pom}")
            if value("packaging") not in (None, "jar"):
                raise Refused(f"unsupported publication packaging: {pom}")
            artifacts.append({"group": group, "artifact": artifact, "version": version,
                              "pom": str(pom), "jar": str(jar),
                              "pom_sha256": fingerprint(pom), "jar_sha256": fingerprint(jar)})
            for dependency in root.findall("m:dependencies/m:dependency", ns):
                if dependency.findtext("m:version", namespaces=ns) == self.version:
                    dependencies.add((dependency.findtext("m:groupId", namespaces=ns),
                                      dependency.findtext("m:artifactId", namespaces=ns)))
        coordinates = {(a["group"], a["artifact"]) for a in artifacts}
        if not artifacts or len(coordinates) != len(artifacts) or not dependencies <= coordinates:
            raise Refused("publication is empty, duplicated, or missing same-version dependency artifacts")
        jars_after = self.metadata_inventory(ivy, "*/*/*/jars/*.jar")
        changed_jars = {path for path, state in jars_after.items() if jars_before.get(path) != state}
        if changed_jars != {Path(a["jar"]) for a in artifacts}:
            raise Refused("publication wrote primary jars without matching exact-version POM metadata")
        return {"schema_version": 1, "success": True, "head": self.head, "version": self.version,
                "ivy_home": str(ivy), "command_log": str(self.logs / "engine-commands.jsonl"), "artifacts": artifacts}

    def run(self, operation):
        if operation == "describe":
            return {"schema_version": 1, "pins": {}, "pin_paths": [],
                    "required_checks": ["testFull"],
                    "artifact_discovery": "successful root/publishLocal aggregate POMs and primary jars in fresh private Ivy",
                    "signed_chain": "controller verifies every allowed signer; adapter also verifies the OpenPGP head",
                    "consumer_batch": "required separate controller-owned batch_proof before engine push",
                    "supports": ["describe", "gate", "publish-local"]}
        if operation not in ("gate", "publish-local"):
            raise Refused("engine supports describe, gate and publish-local; it has no repin operation")
        self.committed()
        ivy = self.private_ivy() if operation == "publish-local" or self.request["mode"] == "local" else None
        if operation == "publish-local" and self.request["mode"] != "local":
            raise Refused("publish-local requires local mode")
        # Preflight configuration before stopping the server of this explicitly owned checkout.
        self.launcher()
        def work(launcher):
            if ivy is not None:
                self.prepare_publication(ivy)
            if operation == "publish-local":
                result = self.publish(launcher, ivy)
            else:
                self.sbt(launcher, "testFull", "test-full")
                evidence = {"engine_checks": ["testFull"], "head_signature": "OpenPGP verified",
                            "platforms": ["jvm"],
                            "command_log": str(self.logs / "engine-commands.jsonl")}
                if ivy is not None:
                    evidence["local_publication"] = self.publish(launcher, ivy)
                result = {"schema_version": 1, "success": True, "head": self.head,
                          "mode": self.request["mode"], "evidence": evidence}
            self.committed()
            return result
        return self.session(work)


def main():
    try:
        if len(sys.argv) != 2:
            raise Refused("usage: landing-engine-adapter.py <describe|gate|publish-local>")
        result = Engine(json.load(sys.stdin)).run(sys.argv[1])
        print(json.dumps(result, sort_keys=True))
        return 0
    except (Refused, OSError, ValueError, ET.ParseError) as error:
        print(str(error), file=sys.stderr)
        print(json.dumps({"schema_version": 1, "success": False, "error": str(error)}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
