#!/usr/bin/env python3
"""Checkpointed landing of an explicit, repository-owned dependency graph."""

import argparse
import contextlib
import contextvars
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

COMMAND_LOG = contextvars.ContextVar("command_log", default=None)
RUN_LOCK_FD = contextvars.ContextVar("run_lock_fd", default=None)
CHECKPOINT_PROTOCOL = "pr-before-land-v1"

class Refused(Exception):
    pass


class IdentityChanged(Refused):
    pass


class Waiting(Exception):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def atomic_json(path, value):
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        json.dump(value, out, indent=2, sort_keys=True)
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
        temporary = out.name
    os.replace(temporary, path)


def command(argv, cwd, request=None):
    result = subprocess.run(argv, cwd=cwd, input=None if request is None else json.dumps(request),
                            text=True, capture_output=True,
                            pass_fds=() if RUN_LOCK_FD.get() is None else (RUN_LOCK_FD.get(),))
    if COMMAND_LOG.get():
        with Path(COMMAND_LOG.get()).open("a") as log:
            log.write(json.dumps({"argv": argv, "cwd": cwd, "exit_code": result.returncode,
                                  "stdout": result.stdout, "stderr": result.stderr}) + "\n")
    if result.returncode:
        raise Refused(f"command failed ({result.returncode}): {argv!r}\n{result.stdout}{result.stderr}")
    return result.stdout


def git(node, *args):
    return command(["git", *args], node["path"]).strip()


def clean(node):
    if git(node, "status", "--porcelain", "--untracked-files=normal"):
        raise Refused(f"{node['id']}: checkout has uncommitted source changes")
    directory = Path(git(node, "rev-parse", "--absolute-git-dir"))
    if any((directory / p).exists() for p in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")):
        raise Refused("finish the in-progress git operation first")


def remote_oid(node, branch, remote="origin"):
    rows = git(node, "ls-remote", "--refs", remote, f"refs/heads/{branch}").splitlines()
    return rows[0].split()[0] if rows else None


def ancestors(node, base, head):
    git(node, "merge-base", "--is-ancestor", base, head)


def signed_chain(node, base, head):
    ancestors(node, base, head)
    if git(node, "rev-list", "--merges", f"{base}..{head}"):
        raise Refused("landing range contains merge commits")
    for oid in git(node, "rev-list", f"{base}..{head}").splitlines():
        # OpenPGP, not a configurable SSH or unsigned fallback.
        git(node, "-c", "gpg.format=openpgp", "verify-commit", oid)
        signer = git(node, "-c", "gpg.format=openpgp", "log", "-1", "--format=%GP", oid)
        if signer not in node["allowed_signers"]:
            raise Refused(f"commit {oid} is signed by an unauthorized key: {signer}")


def inputs(node):
    paths = [".sdkmanrc", ".jvmopts"] + list(node.get("inputs", []))
    for key in ("adapter", "gate", "sdkman_launcher", "batch_proof", "version_argv"):
        argv = node.get(key, [])
        if argv:
            executable = shutil.which(argv[0]) or argv[0]
            paths.append(executable)
            # Arbitrary arguments are already in config_digest; they are not filenames.
            # Additional scripts/data with other suffixes belong in explicit inputs.
            paths += [p for p in argv[1:] if len(p) < 1024 and "\n" not in p and not p.startswith("-")
                      and (p.endswith(".py") or p.endswith(".sh"))]
    paths += [p for name in ("git", "gh") if (p := shutil.which(name))]
    hashes = {}
    for text in paths:
        path = Path(text)
        if not path.is_absolute():
            path = Path(node["path"]) / path
        try:
            if path.is_file():
                hashes[str(path.resolve())] = hashlib.sha256(path.read_bytes()).hexdigest()
            elif text in node.get("inputs", []):
                raise Refused(f"declared input does not exist: {path}")
        except OSError as error:
            raise Refused(f"cannot fingerprint declared command/input path: {path}: {error}") from error
    return hashes


def phases(node):
    if node["kind"] == "engine":
        return ["gate", "batch-proof", "push", "pr", "ci", "land", "publish", "snapshot"]
    return (["repin"] if node.get("depends_on") else []) + ["gate", "push", "pr", "ci", "land"] + (["publish", "snapshot"] if node.get("artifacts") else [])


def sequence(config):
    nodes = config["repositories"]
    local = [f"{n['id']}:gate" for n in nodes if n["kind"] == "engine"]
    providers = {d for n in nodes for d in n.get("depends_on", [])}
    for node in nodes:
        if node["kind"] == "consumer":
            if node.get("depends_on"):
                local.append(f"{node['id']}:repin")
            if node.get("version_argv"):
                local.append(f"{node['id']}:version")
            if node["id"] in providers:
                local.append(f"{node['id']}:local-publish")
    remote = [f"{n['id']}:{p}" for n in nodes for p in phases(n)
              if not (n["kind"] == "engine" and p == "gate") and p != "repin"]
    return local + remote


def version(node, head):
    if node.get("version_argv"):
        result = json.loads(command(node["version_argv"], node["path"], {
            "schema_version": 1, "checkout": node["path"], "head": head,
            **{k: node[k] for k in ("sdkman_launcher", "adapter_options", "ivy_home") if k in node}}))
        if result.get("head") != head or not isinstance(result.get("version"), str):
            raise Refused("version command must report the actual captured head and version")
        value = result["version"]
    else:
        value = node.get("version_template", "{head}-SNAPSHOT").format(head=head)
    if not value or "/" in value or ".." in value:
        raise Refused("invalid artifact version")
    return value


def read_config(path):
    config = json.loads(Path(path).read_text())
    if config.get("schema_version") != 1:
        raise Refused("configuration requires schema_version: 1")
    nodes = config.get("repositories", [])
    ids = [n["id"] for n in nodes]
    providers = {d for n in nodes for d in n.get("depends_on", [])}
    if len(set(ids)) != len(ids) or not nodes:
        raise Refused("repository IDs must be nonempty and unique")
    if sum(n.get("kind") == "engine" for n in nodes) > 1:
        raise Refused("one engine publication per run is supported; split multiple engines into separate runs")
    ordered = []
    pending = list(nodes)
    while pending:
        ready = [n for n in pending if set(n.get("depends_on", [])) <= {x["id"] for x in ordered}]
        if not ready:
            raise Refused("dependency cycle or missing repository")
        for node in ready:
            if node.get("kind") not in ("engine", "consumer"):
                raise Refused("repository kind must be engine or consumer")
            if not re.fullmatch(r"[A-Za-z0-9_-]+", node["id"]):
                raise Refused("repository ID must contain only letters, numbers, underscores or hyphens")
            node["path"] = str(Path(node["path"]).resolve())
            for key in ("ivy_home", "central_ivy_home"):
                if key in node:
                    if not Path(node[key]).is_absolute():
                        raise Refused(f"{key} must be an absolute private repository path")
                    node[key] = str(Path(node[key]).resolve())
            for key in ("base", "branch", "github", "origin", "allowed_signers", "ci_workflows", "required_checks", "required_platforms"):
                if not node.get(key):
                    raise Refused(f"{node['id']}: missing {key}")
            if node["branch"] == node["base"]:
                raise Refused("feature branch must differ from the landing base")
            if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", node["github"]):
                raise Refused("github must name an exact owner/repository")
            if ("source_github" in node) != ("source_origin" in node):
                raise Refused("source_github and source_origin must be configured together")
            if "source_github" in node:
                name = node["source_github"]
                urls = {f"https://github.com/{name}.git", f"https://github.com/{name}",
                        f"git@github.com:{name}.git", f"ssh://git@github.com/{name}.git"}
                if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name) or node["source_origin"] not in urls:
                    raise Refused("source_origin must match the exact configured GitHub source repository")
            if node["kind"] == "engine" and (not (node.get("gate") or node.get("adapter")) or not (node.get("artifacts") or node.get("snapshot_repository")) or not node.get("publish_workflow")):
                raise Refused("engine requires gate argv, snapshot coordinates/repository and publish_workflow")
            if node["kind"] == "engine" and not node.get("batch_proof"):
                raise Refused("engine push requires an explicit real batch_proof command")
            if node.get("snapshot_repository") and not node["snapshot_repository"].startswith("https://"):
                raise Refused("snapshot repository must use HTTPS")
            if node["kind"] == "consumer" and not node.get("adapter"):
                raise Refused("consumer requires repository-owned adapter argv")
            if node["kind"] == "consumer" and not (node.get("version_template") or node.get("version_argv")):
                raise Refused("consumer requires an explicit actual version contract")
            if node["kind"] == "consumer" and node["id"] in providers and not (node.get("artifacts") and node.get("publish_workflow")):
                raise Refused("upstream consumer requires remote publication workflow and artifact proof")
            for key in ("adapter", "gate", "batch_proof", "version_argv"):
                if key in node and (not isinstance(node[key], list) or not node[key] or not all(isinstance(a, str) for a in node[key])):
                    raise Refused(f"{key} must be a nonempty argument array")
            if node.get("artifacts") and not node.get("publish_workflow"):
                raise Refused("artifact proof requires an exact-head publish workflow")
            for artifact in node.get("artifacts", []):
                if not artifact.get("repository", "").startswith("https://"):
                    raise Refused("artifact repository must use HTTPS")
                for key in ("group", "artifact"):
                    if not artifact.get(key) or "/" in artifact[key] or ".." in artifact[key]:
                        raise Refused("invalid artifact coordinate")
            ordered.append(node)
            pending.remove(node)
    config["repositories"] = ordered
    return config


def plan(config_path, run_dir, until):
    config = read_config(config_path)
    until = until or sequence(config)[0]
    if until not in sequence(config):
        raise Refused("unknown phase boundary")
    run = Path(run_dir).resolve()
    if run.exists():
        raise Refused("run directory already exists; use status/resume")
    state = {"schema_version": 1, "checkpoint_protocol": CHECKPOINT_PROTOCOL, "config_path": str(Path(config_path).resolve()),
             "config_digest": digest(config), "config": config, "authorized_until": until,
             "repositories": {}, "steps": {}}
    for node in config["repositories"]:
        clean(node)
        if git(node, "remote", "get-url", "origin") != node["origin"]:
            raise Refused("origin does not match configured repository")
        head = git(node, "rev-parse", "HEAD")
        base = git(node, "rev-parse", f"refs/remotes/origin/{node['base']}")
        ancestors(node, base, head)
        state["repositories"][node["id"]] = {
            "head": head, "base": base, "tree": git(node, "rev-parse", "HEAD^{tree}"),
            "inputs": inputs(node), "submodules": git(node, "submodule", "status", "--recursive"),
            "version": None if node["kind"] == "consumer" and node.get("version_argv") else version(node, head)}
    run.mkdir(parents=True)
    atomic_json(run / "state.json", state)
    return state


class Controller:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.state = json.loads((self.directory / "state.json").read_text())
        if self.state.get("checkpoint_protocol") != CHECKPOINT_PROTOCOL:
            raise Refused("old checkpoint protocol cannot prove PR-before-land; create a new plan")
        self.config = self.state["config"]

    def save(self):
        atomic_json(self.directory / "state.json", self.state)

    def invalidate(self, reason):
        for step in self.state["steps"].values():
            if step.get("status") == "passed":
                step.update(status="invalidated", invalidation=reason)
        self.save()

    def event(self, **value):
        with (self.directory / "events.jsonl").open("a") as out:
            out.write(json.dumps({"time": time.time(), **value}, sort_keys=True) + "\n")
            out.flush()
            os.fsync(out.fileno())

    @contextlib.contextmanager
    def lock(self):
        # flock is released by the OS after interruption; no stale PID/lock deletion.
        import fcntl
        with (self.directory / "lock").open("a") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise Refused("this run already has an active controller") from error
            token = RUN_LOCK_FD.set(file.fileno())
            try:
                yield
            finally:
                RUN_LOCK_FD.reset(token)

    def key(self, node, phase):
        return f"{node['id']}:{phase}"

    def passed(self, node, phase):
        return self.state["steps"].get(self.key(node, phase), {}).get("status") == "passed"

    def dependencies(self, node):
        return {key: {**{k: self.state["repositories"][key][k] for k in ("head", "version")},
                      "artifacts": self.state["repositories"][key].get("artifacts", [])}
                for key in node.get("depends_on", [])}

    def fingerprint(self, node, phase=None):
        identities = {name: {k: v for k, v in saved.items() if k != "artifacts"}
                      for name, saved in self.state["repositories"].items()}
        dependencies = self.dependencies(node)
        if phase == "repin":
            dependencies = {name: {k: v for k, v in dep.items() if k != "artifacts"}
                            for name, dep in dependencies.items()}
            identities[node["id"]].pop("version", None)
        return digest({"repository": self.state["repositories"] if phase == "batch-proof" else identities[node["id"]],
                       "dependencies": dependencies, "config": self.state["config_digest"]})

    def land_records(self, node, attempt):
        path = self.directory / f"{node['id']}-land-{attempt}.log"
        records = []
        if path.is_file():
            for line in path.read_text().splitlines():
                try:
                    value = json.loads(line)
                    if isinstance(value, dict):
                        records.append(value)
                except ValueError:
                    pass  # Failure messages follow the JSON command records.
        return records

    def command_checkout(self, node, record):
        cwd = record.get("cwd")
        return isinstance(cwd, str) and bool(cwd) and Path(cwd).resolve() == Path(node["path"]).resolve()

    def own_land_push(self, node, record):
        head = self.state["repositories"][node["id"]]["head"]
        return (record.get("argv") == ["git", "push", "origin", f"{head}:refs/heads/{node['base']}"]
                and self.command_checkout(node, record) and record.get("exit_code") == 0)

    def has_own_land_push(self, node):
        attempt = self.state["steps"].get(self.key(node, "land"), {}).get("attempt", 0)
        return any(self.own_land_push(node, row) for number in range(1, attempt + 1)
                   for row in self.land_records(node, number))

    def check_identity(self, node):
        saved = self.state["repositories"][node["id"]]
        repin_step = self.state["steps"].get(self.key(node, "repin"), {})
        repin_running = repin_step.get("status") == "running"
        if git(node, "remote", "get-url", "origin") != node["origin"]:
            raise IdentityChanged("origin changed")
        if not repin_running:
            try:
                clean(node)
            except Refused as error:
                raise IdentityChanged(str(error)) from error
            if git(node, "rev-parse", "HEAD") != saved["head"] or git(node, "rev-parse", "HEAD^{tree}") != saved["tree"]:
                raise IdentityChanged("head/tree moved; old proof invalid, create a new plan")
        exempt = {str((Path(node["path"]) / p).resolve()) for p in repin_step.get("allowed_paths", [])} if repin_running else set()
        stable_inputs = lambda values: {k: v for k, v in values.items() if k not in exempt}
        if stable_inputs(inputs(node)) != stable_inputs(saved["inputs"]) or git(node, "submodule", "status", "--recursive") != saved["submodules"]:
            raise IdentityChanged("adapter/toolchain inputs or submodules changed; old proof invalid")
        actual = remote_oid(node, node["base"])
        own_step = self.state["steps"].get(self.key(node, "land"), {})
        permitted = {saved["base"]}
        if own_step.get("status") in ("running", "passed"):
            permitted.add(saved["head"])
        if actual not in permitted or own_step.get("status") == "passed" and actual != saved["head"]:
            raise IdentityChanged("base moved; old proof invalid, refresh and rerun gates")
        pushed = self.state["steps"].get(self.key(node, "push"), {})
        if pushed.get("status") == "passed":
            feature = remote_oid(node, node["branch"], node.get("source_origin", "origin"))
            if feature != saved["head"]:
                if (feature is None and actual == saved["head"] and own_step.get("status") in ("running", "passed")
                        and self.has_own_land_push(node)):
                    # GitHub may delete an owned branch immediately after the base push.
                    # A missing ref alone is never evidence of a successful landing.
                    self.check_merged_pr(node)
                else:
                    raise IdentityChanged("feature source head moved; old proof invalid")

    def request(self, node):
        saved = self.state["repositories"][node["id"]]
        request = {"schema_version": 1, "checkout": node["path"], "head": saved["head"],
                "version": saved["version"], "dependencies": self.dependencies(node),
                "mode": "local" if node["kind"] == "engine" else "central", "artifacts_dir": str(self.directory / node["id"]),
                **{k: node[k] for k in ("sdkman_launcher", "ivy_home", "adapter_options") if k in node}}
        if node["kind"] == "consumer":
            request["ivy_home"] = node.get("central_ivy_home", str(self.directory / node["id"] / "central-ivy"))
        return request

    def adapter(self, node, operation, **extra):
        request = {**self.request(node), **extra}
        Path(request["artifacts_dir"]).mkdir(exist_ok=True)
        raw = command([*node["adapter"], operation], node["path"], request)
        result = json.loads(raw)
        if result.get("schema_version") != 1:
            raise Refused("adapter response requires schema_version: 1")
        return result

    def capture(self, node):
        saved = self.state["repositories"][node["id"]]
        saved["head"] = git(node, "rev-parse", "HEAD")
        saved["tree"] = git(node, "rev-parse", "HEAD^{tree}")
        saved["version"] = None if node.get("version_argv") else version(node, saved["head"])
        saved["inputs"] = inputs(node)
        saved["submodules"] = git(node, "submodule", "status", "--recursive")

    def repin(self, node):
        saved = self.state["repositories"][node["id"]]
        old_head = saved["head"]
        targets = {pin: self.state["repositories"][dep]["version"]
                   for dep, pins in node.get("pin_bindings", {}).items() for pin in pins}
        if not targets or set(node.get("pin_bindings", {})) != set(node.get("depends_on", [])):
            raise Refused("repin requires explicit pin bindings for every dependency")
        described = self.adapter(node, "describe")
        owned = set(described.get("pin_paths", []))
        if not owned or any(Path(p).is_absolute() or ".." in Path(p).parts for p in owned):
            raise Refused("adapter must declare repository-relative pin_paths")
        self.state["steps"][self.key(node, "repin")]["allowed_paths"] = sorted(owned)
        self.save()
        current = described.get("pins", {})
        if set(targets) - set(current):
            raise Refused("adapter does not describe every configured pin")
        if any(current[p] != v for p, v in targets.items()):
            if git(node, "rev-parse", "HEAD") != old_head:
                raise Refused("interrupted repin changed head without satisfying pin postcondition")
            self.adapter(node, "repin", pins=targets, expected_pins={p: current[p] for p in targets})
        actual = self.adapter(node, "describe").get("pins", {})
        if any(actual.get(p) != v for p, v in targets.items()):
            raise Refused("repin postcondition does not match requested versions")
        changed = set(git(node, "diff", "--name-only", old_head).splitlines())
        untracked = git(node, "ls-files", "--others", "--exclude-standard")
        if untracked or not changed <= owned:
            raise Refused("repin changed undeclared paths")
        if git(node, "status", "--porcelain", "--untracked-files=normal"):
            git(node, "add", "--", *sorted(changed))
            git(node, "-c", "gpg.format=openpgp", "commit", "-S", "-m", node.get("repin_message", "Adopt verified dependency snapshots"))
        clean(node)
        new_head = git(node, "rev-parse", "HEAD")
        if new_head != old_head:
            signed_chain(node, old_head, new_head)
            if git(node, "rev-list", "--count", f"{old_head}..{new_head}") != "1":
                raise Refused("repin recovery requires exactly one signed commit")
        self.capture(node)
        return {"pins": targets, "head": new_head}

    def gate(self, node):
        clean(node)
        saved = self.state["repositories"][node["id"]]
        signed_chain(node, saved["base"], saved["head"])
        if node.get("adapter"):
            result = self.adapter(node, "gate")
            if result.get("success") is not True or result.get("head") != self.state["repositories"][node["id"]]["head"]:
                raise Refused("adapter did not verify the captured head")
            if result.get("mode") != self.request(node)["mode"]:
                raise Refused("gate evidence does not match required local/central mode")
            covered = set(result.get("evidence", {}).get("platforms", []))
            if not set(node.get("required_platforms", [])) <= covered:
                raise Refused("adapter evidence is missing required platform coverage")
            if node["kind"] == "engine":
                publication = result.get("evidence", {}).get("local_publication", {})
                self.record_publication(node["id"], publication)
        else:
            result = {"output": command(node["gate"], node["path"])}
        clean(node)
        if git(node, "rev-parse", "HEAD") != self.state["repositories"][node["id"]]["head"]:
            raise Refused("gate moved the captured head")
        self.check_identity(node)
        return result

    def local_publish(self, node):
        self.check_all()
        saved = self.state["repositories"][node["id"]]
        if not saved["version"]:
            raise Refused("publication requires a resolved actual consumer version")
        signed_chain(node, saved["base"], saved["head"])
        result = self.adapter(node, "publish-local", mode="local", ivy_home=node.get("ivy_home"))
        self.record_publication(node["id"], result)
        self.check_all()
        return result

    def version(self, node):
        self.check_all()
        saved = self.state["repositories"][node["id"]]
        saved["version"] = version(node, saved["head"])
        self.check_all()
        return {"head": saved["head"], "version": saved["version"]}

    def check_all(self):
        try:
            for node in self.config["repositories"]:
                self.check_identity(node)
        except IdentityChanged as error:
            self.invalidate(str(error))
            raise

    def record_publication(self, name, publication):
        saved = self.state["repositories"][name]
        artifacts = publication.get("artifacts", [])
        if publication.get("success") is not True or publication.get("head") != saved["head"] or publication.get("version") != saved["version"] or not artifacts:
            raise Refused(f"missing exact local publication: {name}")
        if any(not isinstance(a, dict) or a.get("version") != saved["version"] or not a.get("group") or not a.get("artifact") for a in artifacts):
            raise Refused(f"local publication has invalid coordinates/versions: {name}")
        if saved.get("artifacts") and saved["artifacts"] != artifacts:
            raise Refused(f"immutable local publication metadata changed: {name}")
        saved["artifacts"] = artifacts

    def batch_proof(self, node):
        self.check_all()
        expected = {}
        for other in self.config["repositories"]:
            saved = self.state["repositories"][other["id"]]
            if not saved["version"]:
                raise Refused(f"batch proof requires a resolved actual version: {other['id']}")
            expected[other["id"]] = {k: saved[k] for k in ("head", "tree", "version")}
            expected[other["id"]].update(dependencies=self.dependencies(other),
                                          required_platforms=other["required_platforms"],
                                          checkout=other["path"], adapter=other.get("adapter"),
                                          kind=other["kind"], inputs=saved["inputs"], submodules=saved["submodules"],
                                          artifacts_dir=str(self.directory / other["id"]),
                                          adapter_options=other.get("adapter_options", {}),
                                          **{k: other[k] for k in ("sdkman_launcher", "ivy_home") if k in other})
            local_step = self.state["steps"].get(self.key(other, "local-publish"), {})
            if local_step.get("status") == "passed":
                expected[other["id"]]["local_publication"] = local_step["evidence"]
        result = json.loads(command(node["batch_proof"], node["path"], {
            **self.request(node), "mode": "local", "repositories": expected,
            "engine_id": node["id"], "engine_gate": self.state["steps"][self.key(node, "gate")]["evidence"]}))
        if result.get("schema_version") != 1 or result.get("success") is not True or set(result.get("repositories", {})) != set(expected):
            raise Refused("batch proof must cover every captured repository")
        providers = {d for n in self.config["repositories"] for d in n.get("depends_on", [])}
        for name, want in expected.items():
            proof = result["repositories"][name]
            if any(proof.get(k) != want[k] for k in ("head", "tree", "version", "dependencies")):
                raise Refused(f"batch proof identity mismatch: {name}")
            if not set(want["required_platforms"]) <= set(proof.get("platforms", [])):
                raise Refused(f"batch proof platform coverage missing: {name}")
            if name in providers or name == node["id"]:
                self.record_publication(name, proof.get("local_publication", {}))
        for name, want in expected.items():
            enriched = {dep: {**values, "artifacts": self.state["repositories"][dep].get("artifacts", [])}
                        for dep, values in want["dependencies"].items()}
            proof = result["repositories"][name]
            if proof.get("adapter_dependencies", want["dependencies"]) != enriched:
                raise Refused(f"batch proof adapter dependency artifacts mismatch: {name}")
        self.check_all()
        return result

    def push(self, node):
        self.check_all()
        saved = self.state["repositories"][node["id"]]
        target = node["branch"]
        source = node.get("source_origin", "origin")
        actual = remote_oid(node, target, source)
        signed_chain(node, saved["base"], saved["head"])
        if actual == saved["head"]:
            return {"remote_head": actual, "reconciled": True}
        if actual is not None:
            raise Refused("feature branch already exists at another head; choose a fresh branch")
        git(node, "push", source, f"{saved['head']}:refs/heads/{target}")
        if remote_oid(node, target, source) != saved["head"]:
            raise Refused("push postcondition does not match captured head")
        return {"remote_head": saved["head"]}

    def gh(self, node, *args):
        return json.loads(command(["gh", *args], node["path"]))

    def api(self, node, path):
        pages = self.gh(node, "api", "--paginate", "--slurp", f"repos/{node['github']}/{path}")
        return pages

    def pr_source_ref(self, node):
        source = node.get("source_github", node["github"])
        return f"{source.split('/')[0]}:{node['branch']}" if source != node["github"] else node["branch"]

    def validate_pr(self, node, actual, reviews=False):
        source = node.get("source_github", node["github"])
        if (actual.get("state") != "OPEN"
                or actual.get("headRefOid") != self.state["repositories"][node["id"]]["head"]
                or actual.get("baseRefName") != node["base"]
                or actual.get("headRefName") != node["branch"]
                or actual.get("headRepository", {}).get("nameWithOwner") != source
                or actual.get("headRepositoryOwner", {}).get("login") != source.split('/')[0]
                or actual.get("isCrossRepository") is not (source != node["github"])):
            raise Refused("PR head/base/state or exact configured source repository changed")
        if reviews and actual.get("isDraft") is not False:
            raise Refused("PR is draft or readiness is unknown; mark it ready before CI proof or landing")
        if reviews and actual.get("reviewDecision") in ("CHANGES_REQUESTED", "REVIEW_REQUIRED"):
            raise Refused("PR review requirements are not satisfied")
        return actual

    def pr_repositories(self, node, number, expected=None, is_draft=None):
        actual = self.gh(node, "api", f"repos/{node['github']}/pulls/{number}")
        head, base = actual.get("head", {}), actual.get("base", {})
        source = node.get("source_github", node["github"])
        source_repo, base_repo = head.get("repo") or {}, base.get("repo") or {}
        ids = {"source_repository_id": source_repo.get("id"), "base_repository_id": base_repo.get("id")}
        if (actual.get("number") != number or actual.get("state") != "open"
                or type(is_draft) is not bool or actual.get("draft") is not is_draft
                or head.get("sha") != self.state["repositories"][node["id"]]["head"]
                or head.get("ref") != node["branch"] or base.get("ref") != node["base"]
                or base.get("sha") != self.state["repositories"][node["id"]]["base"]
                or source_repo.get("full_name") != source or base_repo.get("full_name") != node["github"]
                or any(type(value) is not int or value <= 0 for value in ids.values())
                or expected is not None and any(expected.get(key) != value for key, value in ids.items())):
            raise Refused("authoritative PR source/base identity or draft state changed")
        return ids

    def find_prs(self, node):
        # gh pr list --head does not support owner:branch. REST does, and paginates.
        source = node.get("source_github", node["github"])
        pages = self.gh(node, "api", "--method", "GET", "--paginate", "--slurp",
                        f"repos/{node['github']}/pulls", "-f", f"head={source.split('/')[0]}:{node['branch']}",
                        "-f", f"base={node['base']}", "-f", "state=all", "-f", "per_page=100")
        fields = "number,headRefOid,state,url,baseRefName,headRefName,headRepository,headRepositoryOwner,isCrossRepository,isDraft"
        return [self.gh(node, "pr", "view", str(row["number"]), "--repo", node["github"], "--json", fields)
                for page in pages for row in page]

    def pr(self, node):
        rows = self.find_prs(node)
        if len(rows) > 1:
            raise Refused("ambiguous existing PR; reconcile manually")
        if not rows:
            body = self.directory / f"{node['id']}-pr-body.md"
            body.write_text(node.get("pr_body", "Adopt the verified dependency chain.\n"))
            command(["gh", "pr", "create", "--repo", node["github"], "--head", self.pr_source_ref(node), "--base", node["base"],
                     "--title", node.get("pr_title", "Adopt verified dependencies"), "--body-file", str(body)], node["path"])
            rows = self.find_prs(node)
            if len(rows) != 1:
                raise Refused("PR creation postcondition uncertain; resume to reconcile")
        actual = self.validate_pr(node, rows[0])
        return {**actual, **self.pr_repositories(node, actual["number"], is_draft=actual.get("isDraft"))}

    def check_pr(self, node):
        expected = self.state["steps"][self.key(node, "pr")]["evidence"]
        actual = self.gh(node, "pr", "view", str(expected["number"]), "--repo", node["github"],
                         "--json", "number,headRefOid,state,baseRefName,headRefName,headRepository,headRepositoryOwner,reviewDecision,isCrossRepository,isDraft")
        if actual.get("number") != expected["number"]:
            raise Refused("PR identity changed")
        self.validate_pr(node, actual, reviews=True)
        return {**actual, **self.pr_repositories(node, expected["number"], expected, is_draft=actual.get("isDraft"))}

    def check_merged_pr(self, node):
        expected = self.state["steps"][self.key(node, "pr")]["evidence"]
        saved = self.state["repositories"][node["id"]]
        source = node.get("source_github", node["github"])
        actual = self.gh(node, "pr", "view", str(expected["number"]), "--repo", node["github"],
                         "--json", "number,state,headRefOid,headRefName,baseRefName,isDraft,mergeCommit")
        rest = self.gh(node, "api", f"repos/{node['github']}/pulls/{expected['number']}")
        head, base = rest.get("head", {}), rest.get("base", {})
        if (actual.get("number") != expected["number"]
                or actual.get("headRefOid") != saved["head"]
                or actual.get("headRefName") != node["branch"] or actual.get("baseRefName") != node["base"]
                or actual.get("isDraft") is not False
                or rest.get("number") != expected["number"] or rest.get("draft") is not False
                or head.get("sha") != saved["head"] or head.get("ref") != node["branch"]
                or base.get("ref") != node["base"] or base.get("sha") not in (saved["base"], saved["head"])
                or any((side.get("repo") or {}).get("full_name") != name
                       or type(expected.get(key)) is not int or expected[key] <= 0
                       or type((side.get("repo") or {}).get("id")) is not int
                       or (side.get("repo") or {}).get("id") != expected[key]
                       for side, name, key in ((head, source, "source_repository_id"),
                                               (base, node["github"], "base_repository_id")))
                or remote_oid(node, node["base"]) != saved["head"]):
            raise Refused("exact configured PR does not prove the captured head was merged")
        merged_head = (actual.get("mergeCommit") or {}).get("oid")
        if (actual.get("state") == "MERGED" and merged_head == saved["head"]
                and rest.get("state") == "closed" and rest.get("merged") is True
                and rest.get("merge_commit_sha") == saved["head"]):
            return {"pr": actual, "repositories": rest}
        # Ref deletion and PR API updates need not become visible together.
        if (self.state["steps"].get(self.key(node, "land"), {}).get("status") == "running"
                and self.has_own_land_push(node)
                and actual.get("state") in ("OPEN", "MERGED") and rest.get("state") in ("open", "closed")
                and (actual.get("state") == "OPEN" or rest.get("state") == "open")
                and (actual.get("state") != "MERGED" or merged_head == saved["head"])
                and (rest.get("merged") is not True or rest.get("merge_commit_sha") == saved["head"])
                and (rest.get("state") != "closed" or rest.get("merged") is True)):
            raise Waiting("waiting for exact merged PR evidence after the controller's base push")
        raise Refused("exact configured PR does not prove the captured head was merged")

    def association_matches(self, node, association, pr):
        if association.get("number") != pr["number"]:
            return False
        saved = self.state["repositories"][node["id"]]
        expected = {
            "head": {"sha": saved["head"], "ref": node["branch"],
                     "repo": {"id": pr["source_repository_id"],
                              "full_name": node.get("source_github", node["github"])}},
            "base": {"sha": saved["base"], "ref": node["base"],
                     "repo": {"id": pr["base_repository_id"], "full_name": node["github"]}},
        }
        for side, want in expected.items():
            actual = association.get(side)
            if actual is None:
                continue
            if not isinstance(actual, dict) or any(key in actual and actual[key] != want[key] for key in ("sha", "ref")):
                return False
            repo = actual.get("repo")
            if repo is not None and (not isinstance(repo, dict)
                    or any(key in repo and repo[key] != want["repo"][key] for key in ("id", "full_name"))):
                return False
        return True

    def retained_pr_association(self, node, name, run):
        step = self.state["steps"].get(self.key(node, "ci"), {})
        landing = self.state["steps"].get(self.key(node, "land"), {})
        saved = self.state["repositories"][node["id"]]
        evidence = step.get("evidence", {})
        configured = node["ci_workflows"]
        originals = evidence.get("runs", [])
        if (step.get("status") != "passed" or landing.get("status") not in ("running", "passed")
                or not self.has_own_land_push(node) or step.get("fingerprint") != self.fingerprint(node, "ci")
                or evidence.get("head") != saved["head"] or name not in configured
                or len(originals) != len(configured) or type(step.get("attempt")) is not int):
            return False
        receipt = self.directory / f"{node['id']}-ci-{step['attempt']}.json"
        try:
            if json.loads(receipt.read_text()) != evidence:
                return False
        except (OSError, ValueError):
            return False
        original = originals[configured.index(name)]
        identity = ("id", "run_attempt", "workflow_id", "path", "head_sha", "event", "head_branch")
        if (not isinstance(original, dict)
                or original.get("status") != "completed" or original.get("conclusion") != "success"
                or any(type(original.get(key)) is not int or original[key] <= 0
                       or type(run.get(key)) is not int for key in ("id", "run_attempt", "workflow_id"))
                or any(original.get(key) != run.get(key) for key in identity)):
            return False
        workflow = str(name)
        if workflow.isdigit():
            if original["workflow_id"] != int(workflow) or not str(original.get("path", "")).startswith(".github/workflows/"):
                return False
        elif original.get("path") != (workflow if workflow.startswith(".github/workflows/") else ".github/workflows/" + workflow):
            return False
        source = node.get("source_github", node["github"])
        pr = self.state["steps"][self.key(node, "pr")]["evidence"]
        for side, repository, key in (("head_repository", source, "source_repository_id"),
                                      ("repository", node["github"], "base_repository_id")):
            if ((original.get(side) or {}).get("full_name") != repository
                    or (original.get(side) or {}).get("id") != pr[key]):
                return False
        associations = original.get("pull_requests", [])
        if not associations or not all(self.association_matches(node, item, pr) for item in associations):
            return False
        for item in associations:
            for side, sha, ref, key in (("head", saved["head"], node["branch"], "source_repository_id"),
                                        ("base", saved["base"], node["base"], "base_repository_id")):
                actual = item.get(side) or {}
                if (actual.get("sha") != sha or actual.get("ref") != ref
                        or (actual.get("repo") or {}).get("id") != pr[key]):
                    return False
        self.check_identity(node)
        self.check_merged_pr(node)
        return True

    def workflow(self, node, name, publishing=False, landed=False):
        head = self.state["repositories"][node["id"]]["head"]
        pages = self.api(node, f"actions/workflows/{name}/runs?head_sha={head}&per_page=100")
        runs = []
        for page in pages:
            for run in page.get("workflow_runs", []):
                if run.get("head_sha") != head:
                    continue
                if publishing:
                    if run.get("event") == "push" and run.get("head_branch") == node["base"]:
                        runs.append(run)
                    continue
                pr = self.state["steps"][self.key(node, "pr")]["evidence"]
                source = node.get("source_github", node["github"])
                if (run.get("event") != "pull_request" or run.get("head_branch") != node["branch"]
                        or (run.get("head_repository") or {}).get("full_name") != source
                        or (run.get("head_repository") or {}).get("id") != pr["source_repository_id"]
                        or (run.get("repository") or {}).get("full_name") != node["github"]
                        or (run.get("repository") or {}).get("id") != pr["base_repository_id"]):
                    continue
                associations = run.get("pull_requests", [])
                if associations:
                    if not all(self.association_matches(node, item, pr) for item in associations):
                        continue
                elif not ("source_github" in node and source != node["github"]):
                    if not landed or run.get("pull_requests") != [] or not self.retained_pr_association(node, name, run):
                        continue
                # GitHub can omit pull_requests for fork runs; REST PR identity is
                # rechecked before/after CI. Merged same-repo runs additionally need
                # their original exact successful run and complete PR association.
                runs.append(run)
        if not runs:
            raise Waiting(f"missing workflow {name} for {head}")
        run = max(runs, key=lambda r: (r["id"], r.get("run_attempt", 1)))
        if run["status"] != "completed":
            raise Waiting(f"workflow {name} is {run['status']}")
        if run.get("conclusion") != "success":
            raise Refused(f"workflow {name} concluded {run.get('conclusion')}")
        return run

    def ci(self, node, landed=False):
        check_all = (lambda: [self.check_identity(n) for n in self.config["repositories"]]) if landed else self.check_all
        check_pr = self.check_merged_pr if landed else self.check_pr
        check_all()
        check_pr(node)
        head = self.state["repositories"][node["id"]]["head"]
        runs = [self.workflow(node, name, landed=landed) for name in node["ci_workflows"]]
        checks = [r for page in self.api(node, f"commits/{head}/check-runs?per_page=100") for r in page.get("check_runs", []) if r.get("head_sha") == head]
        statuses = [r for page in self.api(node, f"commits/{head}/status?per_page=100") for r in page.get("statuses", [])]
        observed = {}
        for check in sorted(checks, key=lambda r: r["id"]):
            observed[f"check:{check['name']}"] = "pending" if check["status"] != "completed" else check.get("conclusion")
        for status in sorted(statuses, key=lambda r: r["id"]):
            observed[f"status:{status['context']}"] = status["state"]
        for name in node["required_checks"]:
            results = [observed[k] for k in (f"check:{name}", f"status:{name}") if k in observed]
            if not results or any(r in ("pending", "queued", "in_progress") or landed and r is None for r in results):
                raise Waiting(f"required check {name} is missing or pending")
            if any(r != "success" and not (r in ("neutral", "skipped") and name in node.get("conditional_checks", [])) for r in results):
                raise Refused(f"required check {name} concluded {results}")
        if any(value in ("failure", "error", "cancelled", "timed_out", "action_required", "stale") for value in observed.values()):
            raise Refused("an exact-head check failed")
        check_pr(node)
        check_all()
        return {"head": head, "runs": runs, "checks": observed}

    def publish(self, node):
        self.check_all()
        if not self.passed(node, "land"):
            raise Refused("publication requires verified landing on upstream base")
        result = self.workflow(node, node["publish_workflow"], publishing=True)
        self.check_all()
        return result

    def fetch(self, url):
        with urllib.request.urlopen(url, timeout=30) as response:
            if response.status != 200:
                raise Waiting(f"artifact not available: {url}")
            return response.read()

    def timestamped_snapshot(self, directory, artifact, version):
        metadata_url = directory + "/maven-metadata.xml"
        metadata = self.fetch(metadata_url)
        root = ET.fromstring(metadata)
        def child(element, name):
            return next((e for e in element if e.tag.rsplit("}", 1)[-1] == name), None)
        def text(element, name):
            found = child(element, name)
            return found.text if found is not None else None
        if (text(root, "groupId"), text(root, "artifactId"), text(root, "version")) != (artifact["group"], artifact["artifact"], version):
            raise Refused("snapshot metadata coordinates/version do not match captured publication")
        versioning = child(root, "versioning")
        versions = child(versioning, "snapshotVersions") if versioning is not None else None
        if versions is None:
            raise Waiting("snapshot metadata has no timestamped primary artifacts yet")
        entries = {}
        pattern = re.compile(re.escape(version[:-9]) + r"-\d{8}\.\d{6}-\d+")
        for entry in versions:
            extension, value = text(entry, "extension"), text(entry, "value")
            if extension in ("pom", "jar") and not text(entry, "classifier") and value and pattern.fullmatch(value):
                entries.setdefault(value, {})[extension] = text(entry, "updated") or ""
        complete = {value: entries[value] for value in entries if set(entries[value]) == {"pom", "jar"}}
        if not complete:
            raise Waiting("snapshot metadata has no matching timestamped POM/JAR pair")
        resolved = max(complete, key=lambda value: (complete[value]["pom"], complete[value]["jar"], value))
        stem = f"{directory}/{artifact['artifact']}-{resolved}"
        content = self.fetch(stem + ".pom")
        with urllib.request.urlopen(urllib.request.Request(stem + ".jar", method="HEAD"), timeout=30) as response:
            if response.status != 200:
                raise Waiting("timestamped primary JAR is not available")
        return content, {"url": stem + ".pom", "jar_url": stem + ".jar", "snapshot_value": resolved,
                         "metadata_url": metadata_url, "metadata_sha256": hashlib.sha256(metadata).hexdigest()}

    def snapshot(self, node):
        version = self.state["repositories"][node["id"]]["version"]
        head = self.state["repositories"][node["id"]]["head"]
        if node["kind"] == "engine" and version != head + "-SNAPSHOT":
            raise Refused("engine version must be its exact full head-SNAPSHOT")
        proofs = []
        artifacts = node.get("artifacts")
        if node["kind"] == "engine" and node.get("adapter"):
            gate = self.state["steps"][self.key(node, "gate")]["evidence"]
            published = gate.get("evidence", {}).get("local_publication", {})
            if published.get("success") is not True or published.get("head") != head or published.get("version") != version:
                raise Refused("missing exact-head private publication metadata")
            artifacts = [{**artifact, "repository": node["snapshot_repository"]} for artifact in published.get("artifacts", [])]
        if not artifacts:
            raise Refused("no artifact coordinates to prove")
        for artifact in artifacts:
            if artifact.get("version", version) != version:
                raise Refused("publication metadata contains a different artifact version")
            directory = (f"{artifact['repository'].rstrip('/')}/{artifact['group'].replace('.', '/')}/"
                         f"{artifact['artifact']}/{version}")
            url = f"{directory}/{artifact['artifact']}-{version}.pom"
            location = {"url": url}
            try:
                try:
                    content = self.fetch(url)
                except urllib.error.HTTPError as error:
                    if error.code != 404 or not version.endswith("-SNAPSHOT"):
                        raise
                    content, location = self.timestamped_snapshot(directory, artifact, version)
            except (OSError, ValueError) as error:
                raise Waiting(f"POM not available: {url}: {error}") from error
            root = ET.fromstring(content)
            ns = {"m": "http://maven.apache.org/POM/4.0.0"}
            def value(name):
                return root.findtext(f"m:{name}", namespaces=ns) or root.findtext(f"m:parent/m:{name}", namespaces=ns)
            if (value("groupId"), value("artifactId"), value("version")) != (artifact["group"], artifact["artifact"], version):
                raise Refused("POM coordinates do not match exact requested artifact/version")
            proofs.append({**location, "sha256": hashlib.sha256(content).hexdigest(), "version": version})
        return proofs

    def land(self, node):
        self.check_all()
        saved = self.state["repositories"][node["id"]]
        actual = remote_oid(node, node["base"])
        if actual == saved["head"]:
            signed_chain(node, saved["base"], saved["head"])
            return {"remote_head": actual, "reconciled": True, "merged_pr": self.check_merged_pr(node),
                    "ci": self.ci(node, landed=True)}
        if actual != saved["base"]:
            raise Refused("base moved; landing requires new proof")
        self.check_pr(node)
        self.ci(node)  # refresh remote proof immediately before the mutation
        self.check_all()
        clean(node)
        signed_chain(node, saved["base"], saved["head"])
        git(node, "push", "origin", f"{saved['head']}:refs/heads/{node['base']}")
        if remote_oid(node, node["base"]) != saved["head"]:
            raise Refused("landing postcondition does not match tested head")
        return {"remote_head": saved["head"]}

    def run_step(self, node, phase, once):
        key = self.key(node, phase)
        old = self.state["steps"].get(key, {})
        if old.get("status") == "passed":
            if old["fingerprint"] != self.fingerprint(node, phase):
                self.invalidate(f"{key}: inputs changed")
                raise Refused(f"{key}: inputs changed; proof invalid")
            return
        next_poll = old.get("next_poll", 0)
        if next_poll > time.time():
            if once:
                raise Waiting(f"{key}: next poll at {next_poll}")
            time.sleep(next_poll - time.time())
        step = {"status": "running", "started": old.get("started", time.time()),
                "attempt": old.get("attempt", 0) + 1, "fingerprint": self.fingerprint(node, phase)}
        if phase == "repin" and old.get("status") == "running":
            step["allowed_paths"] = old.get("allowed_paths", [])
        self.state["steps"][key] = step
        self.save()
        self.event(step=key, status="running", attempt=step["attempt"])
        log_token = COMMAND_LOG.set(str(self.directory / f"{node['id']}-{phase}-{step['attempt']}.log"))
        try:
            self.check_all()
            result = getattr(self, phase.replace("-", "_"))(node)
            self.check_all()
        except Waiting as error:
            step.update(error=str(error), next_poll=time.time() + 300)
            if time.time() - step["started"] > self.config.get("timeout_seconds", 7200):
                step["status"] = "failed"
                self.save()
                raise Refused(f"{key}: timed out: {error}") from error
            self.save()
            if once:
                raise
            return self.run_step(node, phase, once)
        except Exception as error:
            step.update(status="failed", error=str(error), ended=time.time())
            log_path = self.directory / f"{node['id']}-{phase}-{step['attempt']}.log"
            with log_path.open("a") as log:
                log.write(str(error) + "\n")
            self.save()
            self.event(step=key, status="failed", error=str(error))
            raise Refused(f"{key}: {error}\nlog: {log_path}") from error
        finally:
            COMMAND_LOG.reset(log_token)
        step.update(status="passed", ended=time.time(), fingerprint=self.fingerprint(node, phase), evidence=result)
        atomic_json(self.directory / f"{node['id']}-{phase}-{step['attempt']}.json", result)
        self.save()
        self.event(step=key, status="passed")

    def resume(self, until=None, once=False):
        with self.lock():
            if digest(read_config(self.state["config_path"])) != self.state["config_digest"]:
                self.invalidate("configuration changed")
                raise Refused("configuration changed; create a new plan")
            boundary = until or self.state["authorized_until"]
            order = sequence(self.config)
            if boundary not in order or order.index(boundary) > order.index(self.state["authorized_until"]):
                raise Refused("resume cannot expand the recorded phase authorization")
            for key in order[:order.index(boundary) + 1]:
                name, phase = key.split(":")
                node = next(n for n in self.config["repositories"] if n["id"] == name)
                if phase not in ("repin", "version", "local-publish", "batch-proof") and node["kind"] == "consumer":
                    for dependency in node.get("depends_on", []):
                        other = next(n for n in self.config["repositories"] if n["id"] == dependency)
                        if not all(self.passed(other, p) for p in phases(other)):
                            raise Refused(f"dependency {dependency} is not fully proven")
                try:
                    self.check_identity(node)
                except IdentityChanged as error:
                    self.invalidate(str(error))
                    raise
                self.run_step(node, phase, once)

    def recover_deleted_branch(self):
        """Restore original receipts only after proving the legacy post-push failure."""
        with self.lock():
            if json.loads((self.directory / "state.json").read_text()) != self.state:
                raise Refused("checkpoint changed since loading; reload before recovery")
            original = copy.deepcopy(self.state)
            archive = self.directory / f"recovery-{time.time_ns()}"
            archive.mkdir()
            for path in self.directory.iterdir():
                if path.is_file() and (path.suffix in (".json", ".jsonl", ".log")):
                    shutil.copy2(path, archive / path.name)
            token = COMMAND_LOG.set(str(archive / "validation.log"))
            try:
                proof = self.validate_deleted_branch_recovery()
                # All validation is read-only. Commit the restored statuses together.
                self.state["recoveries"] = [*self.state.get("recoveries", []),
                                            {"archive": str(archive), "proof": proof}]
                atomic_json(archive / "proof.json", proof)
                self.save()
                self.event(operation="recover-deleted-branch", archive=str(archive), restored=proof["restored"])
                return proof
            except BaseException:
                self.state = original
                raise
            finally:
                COMMAND_LOG.reset(token)

    def validate_deleted_branch_recovery(self):
        reason = "feature source head moved; old proof invalid"
        if (digest(read_config(self.state["config_path"])) != self.state["config_digest"]
                or digest(self.config) != self.state["config_digest"]):
            raise Refused("recovery requires the unchanged captured configuration")
        order = sequence(self.config)
        steps = self.state["steps"]
        failures = [key for key, step in steps.items() if step.get("status") == "failed"]
        if len(failures) != 1 or not failures[0].endswith(":land"):
            raise Refused("recovery requires exactly one failed landing")
        failed = failures[0]
        if (failed not in order or set(steps) != set(order[:order.index(failed) + 1])
                or steps[failed].get("error") != reason
                or order.index(failed) > order.index(self.state["authorized_until"])):
            raise Refused("recovery requires the original post-push feature-deletion failure")
        events = [json.loads(line) for line in (self.directory / "events.jsonl").read_text().splitlines()]
        restored = []
        for key in order[:order.index(failed) + 1]:
            step = steps[key]
            name, phase = key.split(":")
            node = next(n for n in self.config["repositories"] if n["id"] == name)
            history = [event for event in events if event.get("step") == key]
            want = "failed" if key == failed else "passed"
            running = [i for i, event in enumerate(history) if event.get("status") == "running"]
            if (not running or len(history) != running[-1] + 2
                    or history[-1].get("status") != want
                    or history[running[-1]].get("attempt") != step.get("attempt")
                    or not step.get("started", float("inf")) <= history[running[-1]].get("time", -1) <= step.get("ended", -1) <= history[-1].get("time", -1)
                    or step.get("fingerprint") != self.fingerprint(node, phase)):
                raise Refused(f"original phase events/fingerprint do not prove {key}")
            if key == failed:
                if history[-1].get("error") != reason:
                    raise Refused("original failed landing event changed")
                continue
            if history[-1]["time"] > steps[failed].get("started", -1):
                raise Refused(f"original phase passed after the failed landing started: {key}")
            receipt = self.directory / f"{name}-{phase}-{step['attempt']}.json"
            if (step.get("status") != "invalidated" or step.get("invalidation") != reason
                    or "evidence" not in step or json.loads(receipt.read_text()) != step["evidence"]):
                raise Refused(f"original passed receipt does not prove {key}")
            restored.append(key)
        node = next(n for n in self.config["repositories"] if self.key(n, "land") == failed)
        saved = self.state["repositories"][node["id"]]
        records = self.land_records(node, steps[failed]["attempt"])
        def observations(branch, remote):
            argv = ["git", "ls-remote", "--refs", remote, f"refs/heads/{branch}"]
            return [(index, row.get("stdout", "").strip()) for index, row in enumerate(records)
                    if row.get("argv") == argv and self.command_checkout(node, row) and row.get("exit_code") == 0]
        bases = observations(node["base"], "origin")
        features = observations(node["branch"], node.get("source_origin", "origin"))
        own_pushes = [index for index, row in enumerate(records) if self.own_land_push(node, row)]
        def ordered_push(index):
            before_base = [row for i, row in bases if i < index]
            before_feature = [row for i, row in features if i < index]
            after_feature = [(i, row) for i, row in features if i > index]
            return (before_base and before_base[-1] == f"{saved['base']}\trefs/heads/{node['base']}"
                    and before_feature and before_feature[-1] == f"{saved['head']}\trefs/heads/{node['branch']}"
                    and after_feature and all(not row for i, row in after_feature)
                    and any(index < i < after_feature[-1][0] and row == f"{saved['head']}\trefs/heads/{node['base']}"
                            for i, row in bases))
        if not any(ordered_push(index) for index in own_pushes):
            raise Refused("original log does not prove the ordered own base push and source deletion")
        for key in restored:
            steps[key]["status"] = "passed"
        steps[failed]["status"] = "running"
        artifacts = []
        def verify_artifacts(value):
            if isinstance(value, dict):
                for kind in ("pom", "jar"):
                    if kind in value or kind + "_sha256" in value:
                        path = Path(value.get(kind, ""))
                        expected = value.get(kind + "_sha256")
                        if not path.is_absolute() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                            raise Refused(f"private artifact changed or lacks its original hash: {path}")
                        artifacts.append({"path": str(path), "sha256": expected})
                for child in value.values():
                    verify_artifacts(child)
            elif isinstance(value, list):
                for child in value:
                    verify_artifacts(child)
        for other in self.config["repositories"]:
            identity = self.state["repositories"][other["id"]]
            self.check_identity(other)
            signed_chain(other, identity["base"], identity["head"])
            for artifact in identity.get("artifacts", []):
                if any(key not in artifact for key in ("pom", "pom_sha256", "jar", "jar_sha256")):
                    raise Refused("recovery requires original private POM/JAR hashes")
        verify_artifacts(self.state)
        remote = {}
        for other in self.config["repositories"]:
            if self.passed(other, "land") or other == node:
                evidence = {"merged_pr": self.check_merged_pr(other), "ci": self.ci(other, landed=True)}
                if self.passed(other, "publish"):
                    evidence["publish"] = self.workflow(other, other["publish_workflow"], publishing=True)
                if self.passed(other, "snapshot"):
                    evidence["snapshot"] = self.snapshot(other)
                remote[other["id"]] = evidence
        for other in self.config["repositories"]:
            self.check_identity(other)
        # Failed land deliberately remains running: resume performs the normal reconcile.
        return {"restored": restored, "running": failed, "remote": remote, "artifacts": artifacts,
                "executor_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    init = sub.add_parser("plan")
    init.add_argument("config")
    init.add_argument("--run-dir", required=True)
    init.add_argument("--until", help="maximum authorized node-id:phase (default: first node's first phase)")
    for name in ("status", "resume", "recover-deleted-branch"):
        part = sub.add_parser(name)
        part.add_argument("run_dir")
        if name == "resume":
            part.add_argument("--until")
            part.add_argument("--once", action="store_true", help="return 3 while awaiting the next 5-minute poll")
    args = parser.parse_args(argv)
    try:
        if args.operation == "plan":
            state = plan(args.config, args.run_dir, args.until)
            print(json.dumps({"run_dir": args.run_dir, "authorized_until": state["authorized_until"]}))
        elif args.operation == "status":
            print((Path(args.run_dir) / "state.json").read_text())
        elif args.operation == "recover-deleted-branch":
            print(json.dumps(Controller(args.run_dir).recover_deleted_branch()))
        else:
            Controller(args.run_dir).resume(args.until, args.once)
        return 0
    except Waiting as error:
        print(str(error), file=sys.stderr)
        return 3
    except (Refused, OSError, ValueError, KeyError) as error:
        print(f"landing refused: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
