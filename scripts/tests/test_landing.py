"""Synthetic repositories and service responses; never use the user's remote or signing key."""

import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("landing", Path(__file__).parents[1] / "landing.py")
landing = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(landing)


class Remote(landing.Controller):
    """Explicit fake GitHub/HTTP boundary; all git and signature operations remain real."""

    workflow_head = None
    workflow_conclusion = "success"
    checks_conclusion = "success"
    pr_head = None
    created = 1
    interrupted_create = False
    pr_source = None
    pr_branch = None
    pr_draft = False
    rest_draft = None
    workflow_event = None
    workflow_associations = None
    workflow_source = None
    workflow_source_id = None
    omit_fork_associations = True
    omit_merged_associations = False
    workflow_run_id = None
    workflow_run_attempt = 1
    workflow_id_override = None
    workflow_path_override = None
    merged_sha = None
    merged_source_id = None
    merged_base_id = None
    merged_closed_unmerged = False
    merged_base_sha = None
    merged_pending = False
    post_land_checks_pending = False

    def api(self, node, path):
        head = self.state["repositories"][node["id"]]["head"]
        if "actions/workflows/" in path:
            name = path.split("actions/workflows/", 1)[1].split("/runs?", 1)[0]
            run_id, workflow_id = {"ci.yml": (12, 101), "quality.yml": (14, 102), "release.yml": (16, 103)}[name]
            source = node.get("source_github", node["github"])
            source_id = 2 if source != node["github"] else 1
            associations = [{"number": 1,
                             "head": {"sha": head, "ref": node["branch"], "repo": {"id": source_id}},
                             "base": {"sha": self.state["repositories"][node["id"]]["base"],
                                      "ref": node["base"], "repo": {"id": 1}}}]
            if (self.omit_fork_associations and source != node["github"]
                    or self.omit_merged_associations and landing.remote_oid(node, node["base"]) == head):
                associations = []
            return [{"workflow_runs": [{"id": self.workflow_run_id or run_id, "run_attempt": self.workflow_run_attempt,
                "workflow_id": self.workflow_id_override or workflow_id,
                "path": self.workflow_path_override or ".github/workflows/" + name,
                "head_sha": self.workflow_head or head, "status": "completed",
                "conclusion": self.workflow_conclusion,
                "event": self.workflow_event or ("push" if node["publish_workflow"] in path else "pull_request"),
                "head_branch": node["base"] if node["publish_workflow"] in path else node["branch"],
                "pull_requests": associations if self.workflow_associations is None else self.workflow_associations,
                "head_repository": {"full_name": self.workflow_source or node.get("source_github", node["github"]),
                                    "id": self.workflow_source_id or (2 if node.get("source_github", node["github"]) != node["github"] else 1)},
                "repository": {"full_name": node["github"], "id": 1}}]}]
        if "check-runs" in path:
            conclusion = self.checks_conclusion
            if self.post_land_checks_pending and landing.remote_oid(node, node["base"]) == head:
                conclusion = None
            return [{"check_runs": [{"id": 13, "name": "Test", "head_sha": head,
                                     "status": "completed", "conclusion": conclusion}]}]
        return [{"statuses": []}]

    def gh(self, node, *args):
        head = self.pr_head or self.state["repositories"][node["id"]]["head"]
        source = self.pr_source or node.get("source_github", node["github"])
        merged = landing.remote_oid(node, node["base"]) == self.state["repositories"][node["id"]]["head"]
        visible_merge = merged and not self.merged_pending
        value = {"number": 1, "headRefOid": head, "state": "OPEN", "url": "fixture:pr/1",
                 "baseRefName": node["base"], "headRefName": self.pr_branch or node["branch"],
                 "headRepository": {"nameWithOwner": source}, "headRepositoryOwner": {"login": source.split('/')[0]},
                 "reviewDecision": "APPROVED", "isCrossRepository": source != node["github"], "isDraft": self.pr_draft}
        if visible_merge:
            value.update(state="CLOSED" if self.merged_closed_unmerged else "MERGED",
                         mergeCommit={"oid": self.merged_sha or head})
        if args == ("api", f"repos/{node['github']}/pulls/1"):
            return {"number": 1, "state": "closed" if visible_merge else "open", "merged": visible_merge and not self.merged_closed_unmerged,
                    "merge_commit_sha": self.merged_sha or head if visible_merge else None,
                    "draft": self.pr_draft if self.rest_draft is None else self.rest_draft,
                    "head": {"sha": head, "ref": self.pr_branch or node["branch"],
                             "repo": {"full_name": source, "id": self.merged_source_id if merged and self.merged_source_id else (2 if source != node["github"] else 1)}},
                    "base": {"ref": node["base"], "sha": self.merged_base_sha if merged and self.merged_base_sha else self.state["repositories"][node["id"]]["base"],
                             "repo": {"full_name": node["github"], "id": self.merged_base_id if merged and self.merged_base_id else 1}}}
        if args[:2] == ("api", "--method"):
            assert f"repos/{node['github']}/pulls" in args
            assert f"head={node.get('source_github', node['github']).split('/')[0]}:{node['branch']}" in args
            return [[{"number": 1}]] if self.created else [[]]
        if args[:2] == ("pr", "view"):
            return value
        raise AssertionError(args)


class LandingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("gpg"):
            raise unittest.SkipTest("gpg is required for genuine signature fixtures")
        cls.keys = tempfile.TemporaryDirectory(prefix="landing-keys-")
        cls.home = str(Path(cls.keys.name) / "gpg")
        Path(cls.home).mkdir(mode=0o700)
        cls.environment = patch.dict(os.environ, {"GNUPGHOME": cls.home})
        cls.environment.start()
        result = subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "",
                        "--quick-generate-key", "Landing fixture <fixture@example.invalid>", "ed25519", "sign", "0"],
                       text=True, capture_output=True)
        if result.returncode:
            cls.environment.stop()
            cls.keys.cleanup()
            raise RuntimeError(f"Genuine fixture key generation failed: {result.stderr}")
        keys = subprocess.check_output(["gpg", "--batch", "--with-colons", "--list-secret-keys"], text=True)
        cls.fingerprint = next(line.split(":")[9] for line in keys.splitlines() if line.startswith("fpr:"))

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["gpgconf", "--homedir", cls.home, "--kill", "gpg-agent"], capture_output=True)
        cls.environment.stop()
        cls.keys.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="landing-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bare = self.root / "remote.git"
        self.repo = self.root / "work"
        self.shell(["git", "init", "--bare", str(self.bare)])
        self.shell(["git", "clone", str(self.bare), str(self.repo)])
        self.shell(["git", "checkout", "-b", "master"], self.repo)
        for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid"),
                           ("user.signingkey", self.fingerprint), ("commit.gpgsign", "true"), ("gpg.format", "openpgp")):
            self.shell(["git", "config", key, value], self.repo)
        self.commit("base", "base")
        self.shell(["git", "push", "origin", "master"], self.repo)
        self.base = self.oid()
        self.commit("change", "feature")
        self.head = self.oid()
        self.node = {"id": "framework", "kind": "engine", "path": str(self.repo),
                     "origin": str(self.bare), "github": "fixture/project", "base": "master", "branch": "topic",
                     "allowed_signers": [self.fingerprint], "gate": [sys.executable, "-c", "print('real gate')"],
                     "required_platforms": ["jvm"],
                     "batch_proof": [sys.executable, "-c", "import json,sys; q=json.load(sys.stdin); p={k:{**v,'platforms':v['required_platforms'],'local_publication':{'success':True,'head':v['head'],'version':v['version'],'artifacts':[{'group':'example','artifact':'fixture','version':v['version']}]}} for k,v in q['repositories'].items()}; [v.update(adapter_dependencies={d:{**x,'artifacts':p[d]['local_publication']['artifacts']} for d,x in v['dependencies'].items()}) for v in p.values()]; print(json.dumps({'schema_version':1,'success':True,'repositories':p}))"],
                     "ci_workflows": ["ci.yml"], "publish_workflow": "release.yml", "required_checks": ["Test"],
                     "artifacts": [{"repository": "https://example.invalid/snapshots", "group": "example", "artifact": "framework_3"}]}
        self.config = self.root / "config.json"
        self.directory = self.root / "run"

    def shell(self, args, cwd=None):
        return subprocess.check_output(args, cwd=cwd or self.root, stderr=subprocess.STDOUT, text=True).strip()

    def commit(self, name, content, signed=True):
        (self.repo / name).write_text(content)
        self.shell(["git", "add", name], self.repo)
        self.shell(["git", "-c", f"commit.gpgsign={'true' if signed else 'false'}", "commit", "-m", name], self.repo)

    def oid(self):
        return self.shell(["git", "rev-parse", "HEAD"], self.repo)

    def controller(self, boundary="framework:snapshot", nodes=None):
        self.config.write_text(json.dumps({"schema_version": 1, "repositories": nodes or [self.node]}))
        landing.plan(self.config, self.directory, boundary)
        return Remote(self.directory)

    def pom(self, controller, wrong=False):
        version = controller.state["repositories"]["framework"]["version"]
        content = (f'<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>example</groupId>'
                   f'<artifactId>framework_3</artifactId><version>{"wrong" if wrong else version}</version></project>').encode()
        response = io.BytesIO(content)
        response.status = 200
        return response

    def consumer(self, name="application", dependency="framework"):
        bare = self.root / f"{name}.git"
        checkout = self.root / name
        self.shell(["git", "init", "--bare", str(bare)])
        self.shell(["git", "clone", str(self.bare), str(checkout)])
        self.shell(["git", "remote", "set-url", "origin", str(bare)], checkout)
        for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid"),
                           ("user.signingkey", self.fingerprint), ("commit.gpgsign", "true"), ("gpg.format", "openpgp")):
            self.shell(["git", "config", key, value], checkout)
        self.shell(["git", "push", "origin", "HEAD:master"], checkout)
        pin = checkout / "version.txt"
        pin.write_text("old")
        self.shell(["git", "add", "version.txt"], checkout)
        self.shell(["git", "commit", "-S", "-m", "pin fixture"], checkout)
        node = {**self.node, "id": name, "kind": "consumer", "path": str(checkout),
                "origin": str(bare), "depends_on": [dependency], "adapter": [sys.executable], "artifacts": [],
                "inputs": ["version.txt"], "pin_bindings": {dependency: ["api"]},
                "version_template": "0.1.0-{head}-SNAPSHOT"}
        node.pop("source_github", None)
        node.pop("source_origin", None)
        return node

    def fixture_adapter(self, controller):
        def adapter(node, operation, **extra):
            pin = Path(node["path"]) / "version.txt"
            if operation == "repin":
                pin.write_text(extra["pins"]["api"])
            if operation in ("describe", "repin"):
                return {"schema_version": 1, "pins": {"api": pin.read_text()}, "pin_paths": ["version.txt"]}
            if operation == "gate":
                return {"schema_version": 1, "success": True, "head": controller.state["repositories"][node["id"]]["head"],
                        "mode": "central", "evidence": {"platforms": ["jvm"]}}
            if operation == "publish-local":
                receipt = self.root / f"{node['id']}-receipt.json"
                if receipt.exists():
                    return json.loads(receipt.read_text())
                saved = controller.state["repositories"][node["id"]]
                publication = {"schema_version": 1, "success": True, "head": saved["head"], "version": saved["version"],
                               "artifacts": [{"group": "example", "artifact": "fixture", "version": saved["version"]}]}
                receipt.write_text(json.dumps(publication))
                return publication
            raise AssertionError(operation)
        return adapter

    def configure_fork(self):
        fork = self.root / "personal-fork.git"
        self.shell(["git", "clone", "--bare", str(self.bare), str(fork)])
        url = "https://github.com/personal/project.git"
        self.shell(["git", "config", f"url.{fork}.insteadOf", url], self.repo)
        self.node.update(source_github="personal/project", source_origin=url)
        return fork

    def deleting_feature_after_land(self):
        original = landing.git
        def git(node, *args):
            result = original(node, *args)
            if args[:2] == ("push", "origin") and args[-1].endswith(":refs/heads/" + node["base"]):
                original(node, "push", node.get("source_origin", "origin"), ":refs/heads/" + node["branch"])
            return result
        return patch.object(landing, "git", side_effect=git)

    def legacy_deletion_failure(self):
        # Real immutable files model the original private publication receipts.
        artifact = {"group": "example", "artifact": "fixture"}
        for kind in ("pom", "jar"):
            path = self.root / ("private." + kind)
            path.write_bytes(("fixture " + kind).encode())
            artifact.update({kind: str(path), kind + "_sha256": landing.hashlib.sha256(path.read_bytes()).hexdigest()})
        self.node["batch_proof"][-1] = self.node["batch_proof"][-1].replace(
            "{'group':'example','artifact':'fixture','version':v['version']}",
            "{**" + repr(artifact) + ",'version':v['version']}")
        controller = self.controller("framework:land")
        reason = "feature source head moved; old proof invalid"
        with self.deleting_feature_after_land(), patch.object(controller, "check_merged_pr", side_effect=landing.IdentityChanged(reason)):
            with self.assertRaisesRegex(landing.Refused, "feature source head moved"):
                controller.resume()
        self.assertEqual(controller.state["steps"]["framework:land"]["status"], "failed")
        self.assertEqual(controller.state["steps"]["framework:gate"]["status"], "invalidated")
        return controller

    def test_auto_deleted_feature_after_own_land_preserves_all_proofs(self):
        controller = self.controller("framework:land")
        with self.deleting_feature_after_land():
            controller.resume()
        self.assertIsNone(landing.remote_oid(self.node, "topic"))
        self.assertTrue(all(step["status"] == "passed" for step in controller.state["steps"].values()))
        controller.check_all()
        controller.resume()
        controller.merged_base_sha = self.head
        controller.check_all()

    def test_auto_deleted_consumer_feature_preserves_provider_proofs(self):
        consumer = self.consumer()
        controller = self.controller("application:land", [self.node, consumer])
        with self.deleting_feature_after_land(), patch.object(controller, "adapter", side_effect=self.fixture_adapter(controller)), \
                patch.object(landing.urllib.request, "urlopen", return_value=self.pom(controller)):
            controller.resume()
        self.assertTrue(all(step["status"] == "passed" for step in controller.state["steps"].values()))
        self.assertIsNone(landing.remote_oid(self.node, "topic"))
        self.assertIsNone(landing.remote_oid(consumer, "topic"))
        controller.check_all()

    def test_landed_association_uses_original_receipt_for_each_workflow(self):
        self.node["ci_workflows"] = ["ci.yml", "quality.yml"]
        controller = self.controller("framework:land")
        land = controller.land
        def interrupted(node):
            land(node)
            raise KeyboardInterrupt()
        with self.deleting_feature_after_land(), patch.object(controller, "land", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                controller.resume()
        original = json.loads(json.dumps(controller.state["steps"]["framework:ci"]["evidence"]))
        self.assertTrue(all(run["pull_requests"] for run in original["runs"]))
        resumed = Remote(self.directory)
        resumed.omit_merged_associations = True
        with patch.object(landing, "git", wraps=landing.git) as commands:
            resumed.resume()
        self.assertFalse(any(call.args[1] == "push" for call in commands.call_args_list if len(call.args) > 1))
        self.assertEqual(resumed.state["steps"]["framework:ci"]["evidence"], original)
        fresh = resumed.state["steps"]["framework:land"]["evidence"]["ci"]["runs"]
        self.assertEqual([run["path"] for run in fresh], [".github/workflows/ci.yml", ".github/workflows/quality.yml"])
        self.assertTrue(all(run["pull_requests"] == [] for run in fresh))
        self.assertTrue(resumed.passed(self.node, "land"))

    def test_landed_association_refuses_preland_empty_signals(self):
        controller = self.controller("framework:land")
        controller.resume("framework:ci")
        controller.workflow_associations = []
        for landed in (False, True):
            with self.subTest(landed=landed), self.assertRaisesRegex(landing.Waiting, "missing workflow"):
                controller.workflow(self.node, "ci.yml", landed=landed)
        with self.assertRaisesRegex(landing.Waiting, "missing workflow"):
            controller.ci(self.node)
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)
        self.assertNotIn("framework:land", controller.state["steps"])

    def test_landed_association_requires_original_exact_run_and_receipt(self):
        controller = self.controller("framework:land")
        with self.deleting_feature_after_land():
            controller.resume()
        controller.workflow_associations = []
        self.assertEqual(controller.ci(self.node, landed=True)["runs"][0]["pull_requests"], [])
        for field, value, reset in (("workflow_run_id", 99, None), ("workflow_run_attempt", 2, 1),
                                    ("workflow_id_override", 999, None),
                                    ("workflow_path_override", ".github/workflows/other.yml", None),
                                    ("workflow_event", "push", None), ("workflow_source", "stranger/project", None),
                                    ("workflow_source_id", 999, None)):
            with self.subTest(field=field):
                setattr(controller, field, value)
                with self.assertRaisesRegex(landing.Waiting, "missing workflow"):
                    controller.ci(self.node, landed=True)
                setattr(controller, field, reset)
        step = controller.state["steps"]["framework:ci"]
        receipt = self.directory / f"framework-ci-{step['attempt']}.json"
        content = receipt.read_bytes()
        receipt.write_text('{}')
        with self.assertRaisesRegex(landing.Waiting, "missing workflow"):
            controller.ci(self.node, landed=True)
        receipt.write_bytes(content)
        for field, value in (("status", "invalidated"), ("fingerprint", "changed")):
            original = step[field]
            step[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(landing.Waiting, "missing workflow"):
                controller.ci(self.node, landed=True)
            step[field] = original
        changes = [lambda run: run.update(pull_requests=[{"number": 999}]),
                   lambda run: run.update(pull_requests=[{"number": 1}]),
                   lambda run: run.update(conclusion="failure"),
                   lambda run: run.update(path=".github/workflows/other.yml")]
        original = step["evidence"]
        for change in changes:
            changed = json.loads(content)
            change(changed["runs"][0])
            step["evidence"] = changed
            landing.atomic_json(receipt, changed)
            with self.subTest(change=change), self.assertRaisesRegex(landing.Waiting, "missing workflow"):
                controller.ci(self.node, landed=True)
            step["evidence"] = original
            receipt.write_bytes(content)

    def test_landed_association_checks_fresh_pr_workflow_and_checks(self):
        controller = self.controller("framework:land")
        with self.deleting_feature_after_land():
            controller.resume()
        self.shell(["git", "push", "origin", self.head + ":refs/heads/topic"], self.repo)
        controller.workflow_associations = []
        controller.merged_source_id = 999
        with self.assertRaisesRegex(landing.Refused, "configured PR"):
            controller.workflow(self.node, "ci.yml", landed=True)
        controller.merged_source_id = None
        controller.workflow_associations = [{"number": 999}]
        with patch.object(controller, "retained_pr_association", wraps=controller.retained_pr_association) as fallback:
            with self.assertRaisesRegex(landing.Waiting, "missing workflow"):
                controller.ci(self.node, landed=True)
            fallback.assert_not_called()
        controller.workflow_associations = []
        controller.workflow_conclusion = "failure"
        with self.assertRaisesRegex(landing.Refused, "workflow.*failure"):
            controller.ci(self.node, landed=True)
        controller.workflow_conclusion = "success"
        controller.checks_conclusion = "failure"
        with self.assertRaisesRegex(landing.Refused, "required check.*failure"):
            controller.ci(self.node, landed=True)
        controller.checks_conclusion = "success"
        self.shell(["git", "--git-dir", str(self.bare), "update-ref", "refs/heads/topic", self.base])
        with self.assertRaisesRegex(landing.IdentityChanged, "feature source head moved"):
            controller.workflow(self.node, "ci.yml", landed=True)

    def test_landed_association_recovery_preserves_original_ci_receipt(self):
        controller = self.legacy_deletion_failure()
        receipt = self.directory / "framework-ci-1.json"
        original = receipt.read_bytes()
        controller.workflow_associations = []
        proof = controller.recover_deleted_branch()
        self.assertEqual(controller.state["steps"]["framework:land"]["status"], "running")
        self.assertEqual(proof["remote"]["framework"]["ci"]["runs"][0]["pull_requests"], [])
        self.assertEqual(receipt.read_bytes(), original)
        self.assertTrue(controller.state["steps"]["framework:ci"]["evidence"]["runs"][0]["pull_requests"])
        controller.resume()
        self.assertTrue(controller.passed(self.node, "land"))

    def test_external_exact_merge_and_deletion_cannot_claim_owned_landing(self):
        controller = self.controller("framework:land")
        controller.resume("framework:ci")
        check_all = controller.check_all
        moved = False
        def external_merge():
            nonlocal moved
            if controller.state["steps"].get("framework:land", {}).get("status") == "running" and not moved:
                moved = True
                self.shell(["git", "push", "origin", self.head + ":refs/heads/master"], self.repo)
                self.shell(["git", "push", "origin", ":refs/heads/topic"], self.repo)
            check_all()
        with patch.object(controller, "check_all", side_effect=external_merge):
            with self.assertRaisesRegex(landing.Refused, "feature source head moved"):
                controller.resume()
        self.assertFalse(controller.has_own_land_push(self.node))

    def test_merged_api_lag_and_pending_landed_check_resume_without_invalidating(self):
        controller = self.controller("framework:land")
        controller.merged_pending = True
        now = [time.time()]
        with patch.object(landing.time, "time", side_effect=lambda: now[0]), self.deleting_feature_after_land():
            with self.assertRaisesRegex(landing.Waiting, "merged PR evidence"):
                controller.resume(once=True)
            self.assertEqual(controller.state["steps"]["framework:land"]["status"], "running")
            self.assertTrue(controller.passed(self.node, "ci"))
            controller.merged_pending = False
            controller.post_land_checks_pending = True
            now[0] += 301
            with self.assertRaisesRegex(landing.Waiting, "required check"):
                controller.resume(once=True)
            self.assertEqual(controller.state["steps"]["framework:land"]["status"], "running")
            self.assertTrue(controller.passed(self.node, "gate"))
            controller.post_land_checks_pending = False
            now[0] += 301
            controller.resume(once=True)
        self.assertTrue(controller.passed(self.node, "land"))
        self.assertTrue(controller.state["steps"]["framework:land"]["evidence"]["reconciled"])

    def test_auto_deleted_fork_feature_after_own_land_requires_exact_merged_pr(self):
        self.configure_fork()
        controller = self.controller("framework:land")
        with self.deleting_feature_after_land():
            controller.resume()
        alias = self.root / "checkout-alias"
        alias.symlink_to(self.repo, target_is_directory=True)
        aliased_node = {**self.node, "path": str(alias)}
        self.assertTrue(controller.has_own_land_push(self.node))
        self.assertTrue(controller.has_own_land_push(aliased_node))
        controller.check_identity(self.node)
        controller.check_identity(aliased_node)
        for field, value in (("merged_sha", self.base), ("merged_source_id", 99),
                             ("merged_base_id", 99), ("merged_closed_unmerged", True),
                             ("pr_source", "stranger/project"), ("pr_draft", True)):
            with self.subTest(field=field):
                setattr(controller, field, value)
                with patch.object(controller, "check_merged_pr", wraps=controller.check_merged_pr) as merged:
                    with self.assertRaisesRegex(landing.Refused, "configured PR"):
                        controller.check_identity(aliased_node)
                    merged.assert_called_once()
                setattr(controller, field, None if field != "pr_draft" else False)

    def test_missing_feature_before_land_invalidates_proofs(self):
        controller = self.controller("framework:land")
        controller.resume("framework:ci")
        self.shell(["git", "push", "origin", ":refs/heads/topic"], self.repo)
        with self.assertRaisesRegex(landing.Refused, "feature source head moved"):
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)

    def test_moved_feature_after_land_still_invalidates_proofs(self):
        controller = self.controller("framework:land")
        controller.resume()
        self.shell(["git", "--git-dir", str(self.bare), "update-ref", "refs/heads/topic", self.base])
        with self.assertRaisesRegex(landing.Refused, "feature source head moved"):
            controller.check_all()
        self.assertFalse(controller.passed(self.node, "gate"))

    def test_external_base_advance_after_auto_deletion_is_rejected(self):
        controller = self.controller("framework:land")
        with self.deleting_feature_after_land():
            controller.resume()
        self.commit("concurrent", "other writer")
        self.shell(["git", "push", "origin", "HEAD:master"], self.repo)
        self.shell(["git", "checkout", "--detach", self.head], self.repo)
        with self.assertRaisesRegex(landing.IdentityChanged, "base moved"):
            controller.check_all()

    def test_legacy_deletion_recovery_preserves_archive_and_reconciles_land(self):
        controller = self.legacy_deletion_failure()
        original = (self.directory / "state.json").read_bytes()
        proof = controller.recover_deleted_branch()
        self.assertEqual(proof["running"], "framework:land")
        self.assertEqual(controller.state["steps"]["framework:land"]["status"], "running")
        archive = Path(controller.state["recoveries"][-1]["archive"])
        self.assertEqual((archive / "state.json").read_bytes(), original)
        self.assertEqual(json.loads((archive / "proof.json").read_text()), proof)
        with patch.object(landing, "git", wraps=landing.git) as commands:
            controller.resume()
        self.assertFalse(any(call.args[1] == "push" for call in commands.call_args_list if len(call.args) > 1))
        self.assertTrue(controller.state["steps"]["framework:land"]["evidence"]["reconciled"])

    def test_recovery_accepts_restored_exact_owned_feature(self):
        controller = self.legacy_deletion_failure()
        self.shell(["git", "push", "origin", self.head + ":refs/heads/topic"], self.repo)
        controller.recover_deleted_branch()
        controller.resume()
        self.assertTrue(controller.passed(self.node, "land"))

    def test_recovery_rejects_changed_receipts_events_fingerprints_and_push_log(self):
        controller = self.legacy_deletion_failure()
        files = [self.directory / "framework-gate-1.json", self.directory / "events.jsonl",
                 self.directory / "framework-land-1.log"]
        def change_deletion_evidence():
            rows = []
            for line in files[2].read_text().splitlines():
                try:
                    row = json.loads(line)
                    if row.get('argv') == ['git', 'ls-remote', '--refs', 'origin', 'refs/heads/topic'] and not row['stdout'].strip():
                        row['stdout'] = self.base + '\trefs/heads/topic\n'
                    rows.append(json.dumps(row))
                except ValueError:
                    rows.append(line)
            files[2].write_text('\n'.join(rows))
        def change_fingerprint():
            controller.state['steps']['framework:gate']['fingerprint'] = 'tampered'
            controller.save()
        mutations = [lambda: files[0].write_text('{}'),
                     lambda: files[1].write_text('\n'.join(line for line in files[1].read_text().splitlines()
                                                          if '"status": "passed"' not in line)),
                     lambda: files[2].write_text(''),
                     change_deletion_evidence,
                     change_fingerprint]
        original_state = json.loads(json.dumps(controller.state))
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                original_files = [path.read_bytes() for path in files]
                mutate()
                disk = (self.directory / "state.json").read_bytes()
                with self.assertRaises(landing.Refused):
                    controller.recover_deleted_branch()
                self.assertEqual((self.directory / "state.json").read_bytes(), disk)
                for path, content in zip(files, original_files):
                    path.write_bytes(content)
                controller.state = json.loads(json.dumps(original_state))
                controller.save()

    def test_recovery_rejects_stale_loaded_checkpoint(self):
        controller = self.legacy_deletion_failure()
        newer = json.loads((self.directory / "state.json").read_text())
        newer['operator_note'] = 'another controller saved a newer checkpoint'
        landing.atomic_json(self.directory / "state.json", newer)
        with self.assertRaisesRegex(landing.Refused, "checkpoint changed since loading"):
            controller.recover_deleted_branch()
        self.assertEqual(json.loads((self.directory / "state.json").read_text()), newer)

    def test_recovery_rejects_pass_event_after_failed_land_started(self):
        controller = self.legacy_deletion_failure()
        events = self.directory / "events.jsonl"
        rows = [json.loads(line) for line in events.read_text().splitlines()]
        for row in rows:
            if row.get('step') == 'framework:gate' and row.get('status') == 'passed':
                row['time'] = controller.state['steps']['framework:land']['started'] + 1
        events.write_text('\n'.join(json.dumps(row) for row in rows))
        original = (self.directory / "state.json").read_bytes()
        with self.assertRaisesRegex(landing.Refused, "passed after the failed landing started"):
            controller.recover_deleted_branch()
        self.assertEqual((self.directory / "state.json").read_bytes(), original)

    def test_recovery_rejects_changed_private_artifact_and_fresh_failed_ci(self):
        controller = self.legacy_deletion_failure()
        path = self.root / "private.jar"
        content = path.read_bytes()
        path.write_bytes(b'changed')
        original = (self.directory / "state.json").read_bytes()
        with self.assertRaisesRegex(landing.Refused, "private artifact"):
            controller.recover_deleted_branch()
        path.write_bytes(content)
        controller.checks_conclusion = "failure"
        with self.assertRaisesRegex(landing.Refused, "required check"):
            controller.recover_deleted_branch()
        self.assertEqual((self.directory / "state.json").read_bytes(), original)

    def test_recovery_rejects_moved_feature_unmerged_pr_and_changed_config(self):
        controller = self.legacy_deletion_failure()
        original = (self.directory / "state.json").read_bytes()
        self.shell(["git", "push", "origin", self.base + ":refs/heads/topic"], self.repo)
        with self.assertRaisesRegex(landing.Refused, "feature source head moved"):
            controller.recover_deleted_branch()
        self.shell(["git", "push", "origin", ":refs/heads/topic"], self.repo)
        controller.merged_closed_unmerged = True
        with self.assertRaisesRegex(landing.Refused, "configured PR"):
            controller.recover_deleted_branch()
        controller.merged_closed_unmerged = False
        config = json.loads(self.config.read_text())
        config['timeout_seconds'] = 1
        self.config.write_text(json.dumps(config))
        with self.assertRaisesRegex(landing.Refused, "unchanged captured configuration"):
            controller.recover_deleted_branch()
        self.assertEqual((self.directory / "state.json").read_bytes(), original)

    def test_engine_ci_failure_never_moves_upstream_base(self):
        controller = self.controller()
        controller.checks_conclusion = "failure"
        with self.assertRaisesRegex(landing.Refused, "required check.*failure"):
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)
        self.assertEqual(landing.remote_oid(self.node, "topic"), self.head)
        self.assertTrue(controller.passed(self.node, "pr"))
        self.assertNotIn("framework:land", controller.state["steps"])
        self.assertNotIn("framework:publish", controller.state["steps"])

    def test_explicit_fork_push_and_pr_leave_upstream_unchanged_until_land(self):
        fork = self.configure_fork()
        controller = self.controller("framework:land")
        controller.resume("framework:ci")
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)
        self.assertIsNone(landing.remote_oid(self.node, "topic"))
        self.assertEqual(landing.remote_oid(self.node, "topic", str(fork)), self.head)
        self.assertEqual(controller.pr_source_ref(self.node), "personal:topic")
        controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.head)
        self.assertEqual(self.oid(), self.head)

    def test_engine_pr_source_branch_and_head_rechecked_before_land(self):
        self.configure_fork()
        controller = self.controller("framework:land")
        controller.resume("framework:ci")
        for field, wrong in (("pr_source", "stranger/project"), ("pr_branch", "other"), ("pr_head", self.base)):
            with self.subTest(field=field):
                setattr(controller, field, wrong)
                with self.assertRaisesRegex(landing.Refused, "PR head"):
                    controller.resume()
                self.assertEqual(landing.remote_oid(self.node, "master"), self.base)
                setattr(controller, field, None)

    def test_moved_fork_feature_invalidates_gate(self):
        fork = self.configure_fork()
        controller = self.controller("framework:land")
        controller.resume("framework:ci")
        self.shell(["git", "--git-dir", str(fork), "update-ref", "refs/heads/topic", self.base])
        with self.assertRaisesRegex(landing.Refused, "feature source head moved"):
            controller.resume()
        self.assertEqual(controller.state["steps"]["framework:gate"]["status"], "invalidated")
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)

    def test_changed_fork_config_and_legacy_checkpoint_refuse(self):
        self.configure_fork()
        controller = self.controller("framework:push")
        controller.resume()
        config = json.loads(self.config.read_text())
        config["repositories"][0].update(source_github="stranger/project", source_origin="https://github.com/stranger/project.git")
        self.config.write_text(json.dumps(config))
        with self.assertRaisesRegex(landing.Refused, "configuration changed"):
            controller.resume()
        saved = json.loads((self.directory / "state.json").read_text())
        del saved["checkpoint_protocol"]
        (self.directory / "state.json").write_text(json.dumps(saved))
        with self.assertRaisesRegex(landing.Refused, "old checkpoint"):
            Remote(self.directory)
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)

    def test_fork_url_name_mismatch_and_base_feature_alias_refuse(self):
        self.node.update(source_github="personal/project", source_origin="https://github.com/other/project.git")
        with self.assertRaisesRegex(landing.Refused, "exact configured"):
            self.controller()
        self.node.pop("source_origin")
        with self.assertRaisesRegex(landing.Refused, "configured together"):
            self.controller()
        self.node.pop("source_github")
        self.node["branch"] = "master"
        with self.assertRaisesRegex(landing.Refused, "feature branch must differ"):
            self.controller()

    def test_push_workflow_cannot_substitute_for_pr_ci(self):
        controller = self.controller("framework:ci")
        controller.workflow_event = "push"
        with self.assertRaises(landing.Waiting):
            controller.resume(once=True)
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)
        self.assertFalse(controller.passed(self.node, "ci"))

    def test_empty_fork_run_association_requires_exact_proven_repository(self):
        self.configure_fork()
        controller = self.controller("framework:ci")
        controller.workflow_associations = []
        for field, wrong in (("workflow_source", "stranger/project"), ("workflow_source_id", 999)):
            with self.subTest(field=field):
                setattr(controller, field, wrong)
                with self.assertRaises(landing.Waiting):
                    controller.resume(once=True)
                self.assertEqual(landing.remote_oid(self.node, "master"), self.base)
                setattr(controller, field, None)
                controller.state["steps"]["framework:ci"]["next_poll"] = 0
        controller.resume()
        self.assertTrue(controller.passed(self.node, "ci"))

    def test_nonempty_wrong_pr_association_cannot_prove_fork_ci(self):
        self.configure_fork()
        controller = self.controller("framework:ci")
        controller.workflow_associations = [{"number": 999}]
        with self.assertRaises(landing.Waiting):
            controller.resume(once=True)
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)
        self.assertFalse(controller.passed(self.node, "ci"))

    def test_supplied_pr_association_identity_must_not_contradict_captured_source_or_base(self):
        self.configure_fork()
        controller = self.controller("framework:ci")
        controller.resume("framework:pr")
        # Actual Actions association payloads can supply id/url/name without full_name.
        association = {"number": 1,
            "head": {"sha": self.head, "ref": "topic", "repo": {
                "id": 2, "url": "https://api.github.com/repos/personal/project", "name": "project"}},
            "base": {"sha": self.base, "ref": "master", "repo": {
                "id": 1, "url": "https://api.github.com/repos/fixture/project", "name": "project"}}}
        controller.workflow_associations = [association]
        self.assertEqual(controller.workflow(self.node, "ci.yml")["id"], 12)
        for side in ("head", "base"):
            for field, wrong in (("sha", "f" * 40), ("ref", "other"), ("id", 999), ("full_name", "stranger/project")):
                with self.subTest(side=side, field=field):
                    contradictory = json.loads(json.dumps(association))
                    target = contradictory[side] if field in ("sha", "ref") else contradictory[side]["repo"]
                    target[field] = wrong
                    controller.workflow_associations = [contradictory]
                    with self.assertRaises(landing.Waiting):
                        controller.workflow(self.node, "ci.yml")
        controller.workflow_associations = [association]
        controller.resume()
        self.assertTrue(controller.passed(self.node, "ci"))
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)

    def test_draft_pr_never_advances_base_or_promotes_itself(self):
        self.configure_fork()
        controller = self.controller("framework:land")
        controller.pr_draft = True
        controller.resume("framework:pr")
        self.assertTrue(controller.state["steps"]["framework:pr"]["evidence"]["isDraft"])
        with self.assertRaisesRegex(landing.Refused, "PR is draft"):
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)
        self.assertFalse(controller.passed(self.node, "ci"))
        self.assertNotIn("framework:land", controller.state["steps"])
        # External readiness alone permits retry; the controller never toggles draft state.
        controller.pr_draft = False
        controller.rest_draft = True
        with self.assertRaisesRegex(landing.Refused, "authoritative PR"):
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)
        controller.rest_draft = False
        controller.resume("framework:ci")
        controller.pr_draft = True
        with self.assertRaisesRegex(landing.Refused, "PR is draft"):
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)
        controller.pr_draft = False
        controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.head)

    def test_interrupted_engine_landing_reconciles_without_rewriting(self):
        controller = self.controller("framework:land")
        land = controller.land
        def interrupted(node):
            result = land(node)
            raise KeyboardInterrupt()
        with patch.object(controller, "land", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.head)
        resumed = Remote(self.directory)
        resumed.resume()
        self.assertTrue(resumed.state["steps"]["framework:land"]["evidence"]["reconciled"])
        self.assertEqual(self.oid(), self.head)

    def test_stop_boundary_runs_gate_without_push_and_cannot_expand(self):
        controller = self.controller("framework:gate")
        controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)
        self.assertTrue(controller.passed(self.node, "gate"))
        with self.assertRaisesRegex(landing.Refused, "expand"):
            controller.resume("framework:push")

    def test_full_signed_engine_flow_and_snapshot(self):
        controller = self.controller()
        with patch.object(landing.urllib.request, "urlopen", return_value=self.pom(controller)) as http:
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.head)
        self.assertTrue(controller.passed(self.node, "snapshot"))
        self.assertTrue(controller.passed(self.node, "pr"))
        self.assertTrue(controller.passed(self.node, "land"))
        self.assertTrue(http.call_args.args[0].endswith(f"framework_3-{self.head}-SNAPSHOT.pom"))
        self.assertNotIn("maven-metadata", http.call_args.args[0])

    def test_crash_after_push_reconciles_remote_postcondition(self):
        controller = self.controller("framework:push")
        real_push = controller.push
        def interrupted(node):
            real_push(node)
            raise KeyboardInterrupt()
        with patch.object(controller, "push", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            controller.resume()
        resumed = Remote(self.directory)
        self.assertEqual(resumed.state["steps"]["framework:push"]["status"], "running")
        resumed.resume()
        self.assertTrue(resumed.state["steps"]["framework:push"]["evidence"]["reconciled"])
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)

    def test_moved_head_invalidates_previously_passed_gate(self):
        controller = self.controller("framework:gate")
        controller.resume()
        self.commit("later", "later")
        with self.assertRaisesRegex(landing.Refused, "head/tree moved"):
            controller.resume()
        self.assertEqual(controller.state["steps"]["framework:gate"]["status"], "invalidated")

    def test_moved_base_invalidates_gate_and_preserves_feature(self):
        controller = self.controller("framework:push")
        controller.resume("framework:gate")
        # Advance remote to the captured head without invoking the controller's push.
        self.shell(["git", "push", "origin", "HEAD:master"], self.repo)
        with self.assertRaisesRegex(landing.Refused, "base moved"):
            controller.resume()
        self.assertEqual(self.oid(), self.head)
        self.assertTrue(self.repo.exists())
        self.assertEqual(controller.state["steps"]["framework:gate"]["status"], "invalidated")

    def test_wrong_head_ci_waits_without_advancing_to_publish(self):
        controller = self.controller()
        controller.workflow_head = self.base
        with self.assertRaises(landing.Waiting):
            controller.resume(once=True)
        self.assertNotIn("framework:publish", controller.state["steps"])

    def test_failed_ci_blocks_dependent_without_running_adapter(self):
        consumer = self.consumer()
        controller = self.controller("application:land", [self.node, consumer])
        controller.checks_conclusion = "failure"
        with patch.object(controller, "adapter", side_effect=self.fixture_adapter(controller)), self.assertRaisesRegex(landing.Refused, "required check.*failure"):
            controller.resume()
        self.assertFalse(controller.passed(consumer, "gate"))
        self.assertNotIn("application:push", controller.state["steps"])

    def test_wrong_pom_coordinates_refuse(self):
        controller = self.controller()
        with patch.object(landing.urllib.request, "urlopen", return_value=self.pom(controller, wrong=True)):
            with self.assertRaisesRegex(landing.Refused, "POM coordinates"):
                controller.resume()

    def test_literal_404_resolves_only_exact_timestamped_snapshot_metadata(self):
        controller = self.controller()
        version = self.head + "-SNAPSHOT"
        resolved = self.head + "-20261210.123456-1"
        selected = {"version": version}
        def metadata():
            return (f"<metadata><groupId>example</groupId><artifactId>framework_3</artifactId>"
                    f"<version>{selected['version']}</version><versioning><snapshotVersions>"
                    f"<snapshotVersion><extension>pom</extension><value>{resolved}</value><updated>20261210123456</updated></snapshotVersion>"
                    f"<snapshotVersion><extension>jar</extension><value>{resolved}</value><updated>20261210123456</updated></snapshotVersion>"
                    "</snapshotVersions></versioning></metadata>").encode()
        def response(request, timeout):
            url = request.full_url if isinstance(request, landing.urllib.request.Request) else request
            if url.endswith(f"framework_3-{version}.pom"):
                raise landing.urllib.error.HTTPError(url, 404, "literal snapshot absent", None, None)
            if url.endswith("maven-metadata.xml"):
                value = io.BytesIO(metadata())
            elif url.endswith(resolved + ".pom"):
                return self.pom(controller)
            elif url.endswith(resolved + ".jar"):
                self.assertEqual(request.get_method(), "HEAD")
                value = io.BytesIO(b"")
            else:
                raise AssertionError(url)
            value.status = 200
            return value
        with patch.object(landing.urllib.request, "urlopen", side_effect=response):
            controller.resume()
            proof = controller.state["steps"]["framework:snapshot"]["evidence"][0]
            self.assertEqual(proof["snapshot_value"], resolved)
            self.assertTrue(proof["metadata_url"].endswith("maven-metadata.xml"))
            self.assertEqual(proof["metadata_sha256"], landing.hashlib.sha256(metadata()).hexdigest())
            selected["version"] = "wrong-head-SNAPSHOT"
            with self.assertRaisesRegex(landing.Refused, "metadata coordinates/version"):
                controller.snapshot(self.node)

    def test_unsigned_chain_cannot_push(self):
        self.commit("unsigned", "unsigned", signed=False)
        controller = self.controller("framework:push")
        with self.assertRaises(landing.Refused):
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)

    def test_signed_consumer_landing_keeps_tested_head_unchanged(self):
        self.node.update(kind="consumer", adapter=[sys.executable], artifacts=[], version_template="0.1.0-{head}-SNAPSHOT")
        controller = self.controller("framework:land")
        controller.created = 1
        evidence = {"schema_version": 1, "success": True, "head": self.head, "mode": "central", "evidence": {"platforms": ["jvm"]}}
        with patch.object(controller, "adapter", return_value=evidence):
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.head)
        self.assertEqual(self.oid(), self.head)
        self.assertEqual(self.shell(["git", "rev-list", "--count", f"{self.base}..{self.head}"], self.repo), "1")

    def test_moved_pr_head_cannot_land(self):
        self.node.update(kind="consumer", adapter=[sys.executable], artifacts=[], version_template="0.1.0-{head}-SNAPSHOT")
        controller = self.controller("framework:land")
        controller.created = 1
        evidence = {"schema_version": 1, "success": True, "head": self.head, "mode": "central", "evidence": {"platforms": ["jvm"]}}
        with patch.object(controller, "adapter", return_value=evidence):
            controller.resume("framework:ci")
        controller.pr_head = self.base
        with self.assertRaisesRegex(landing.Refused, "PR head"):
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)

    def test_interrupted_pr_creation_reuses_existing_pr(self):
        self.configure_fork()
        controller = self.controller("framework:pr")
        controller.created = 0
        original_command = landing.command
        def create(argv, cwd, request=None):
            if argv[:3] == ["gh", "pr", "create"]:
                self.assertEqual(argv[argv.index("--head") + 1], "personal:topic")
                self.assertEqual(argv[argv.index("--repo") + 1], "fixture/project")
                controller.created = 1
                raise KeyboardInterrupt()
            return original_command(argv, cwd, request)
        evidence = {"schema_version": 1, "success": True, "head": self.head, "mode": "central", "evidence": {"platforms": ["jvm"]}}
        with patch.object(controller, "adapter", return_value=evidence), patch.object(landing, "command", side_effect=create):
            with self.assertRaises(KeyboardInterrupt):
                controller.resume()
        with patch.object(controller, "adapter", return_value=evidence):
            controller.resume()
        self.assertTrue(controller.passed(self.node, "pr"))
        self.assertEqual(controller.created, 1)

    def test_missing_batch_proof_is_a_configuration_error(self):
        del self.node["batch_proof"]
        with self.assertRaisesRegex(landing.Refused, "real batch_proof"):
            self.controller()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)

    def test_planning_defers_build_loaded_consumer_version(self):
        consumer = self.consumer()
        consumer["version_argv"] = [sys.executable, "-B", "-c", "raise RuntimeError('must not load old builder API during plan')"]
        controller = self.controller("application:land", [self.node, consumer])
        self.assertIsNone(controller.state["repositories"]["application"]["version"])
        controller.resume("framework:gate")
        self.assertIsNone(controller.state["repositories"]["application"]["version"])
        self.assertNotIn("application:version", controller.state["steps"])

    def test_incomplete_batch_proof_never_pushes(self):
        self.node["batch_proof"] = [sys.executable, "-c", "print('{\"schema_version\":1,\"success\":true,\"repositories\":{}}')"]
        controller = self.controller()
        with self.assertRaisesRegex(landing.Refused, "every captured repository"):
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)

    def test_same_name_success_status_cannot_hide_failed_check(self):
        controller = self.controller()
        controller.checks_conclusion = "failure"
        original_api = controller.api
        def colliding(node, path):
            if "/status?" in path:
                return [{"statuses": [{"id": 99, "context": "Test", "state": "success"}]}]
            return original_api(node, path)
        with patch.object(controller, "api", side_effect=colliding), self.assertRaisesRegex(landing.Refused, "required check.*failure"):
            controller.resume()
        self.assertFalse(controller.passed(self.node, "ci"))

    def test_changed_input_after_wait_blocks_further_actions(self):
        extra = self.root / "adapter-input"
        extra.write_text("first")
        self.node["inputs"] = [str(extra)]
        controller = self.controller()
        controller.workflow_head = self.base
        with self.assertRaises(landing.Waiting):
            controller.resume(once=True)
        extra.write_text("changed")
        with self.assertRaisesRegex(landing.Refused, "inputs.*changed"):
            controller.resume(once=True)
        self.assertNotIn("framework:publish", controller.state["steps"])

    def test_run_lock_prevents_concurrent_resume(self):
        controller = self.controller()
        with controller.lock(), self.assertRaisesRegex(landing.Refused, "active controller"):
            Remote(self.directory).resume()

    def test_adapter_subprocess_inherits_run_lock(self):
        controller = self.controller()
        with controller.lock():
            fd = landing.RUN_LOCK_FD.get()
            program = f"import os; print(os.fstat({fd}).st_ino)"
            observed = landing.command([sys.executable, "-B", "-c", program], self.repo)
            self.assertEqual(int(observed), os.fstat(fd).st_ino)

    def test_merge_commit_cannot_be_landed(self):
        self.shell(["git", "checkout", "-b", "side", self.base], self.repo)
        self.commit("side", "side")
        self.shell(["git", "checkout", "master"], self.repo)
        self.shell(["git", "merge", "--no-ff", "-S", "side", "-m", "merge fixture"], self.repo)
        controller = self.controller("framework:push")
        with self.assertRaisesRegex(landing.Refused, "merge commits"):
            controller.resume()
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)

    def test_signed_repin_crash_recovers_and_refreshes_declared_inputs(self):
        consumer = self.consumer()
        pin = Path(consumer["path"]) / "version.txt"
        controller = self.controller("application:repin", [self.node, consumer])
        def adapter(node, operation, **extra):
            if operation == "repin":
                pin.write_text(extra["pins"]["api"])
            return {"schema_version": 1, "pins": {"api": pin.read_text()}, "pin_paths": ["version.txt"]}
        with patch.object(controller, "adapter", side_effect=adapter), patch.object(controller, "capture", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                controller.resume()
        resumed = Remote(self.directory)
        with patch.object(resumed, "adapter", side_effect=adapter):
            resumed.resume()
        self.assertTrue(resumed.passed(consumer, "repin"))
        self.assertEqual(resumed.state["repositories"]["application"]["inputs"], landing.inputs(consumer))
        self.assertEqual(pin.read_text(), self.head + "-SNAPSHOT")

    def test_multi_repository_chain_resumes_after_engine_push(self):
        consumer = self.consumer()
        controller = self.controller("application:land", [self.node, consumer])
        controller.created = 1
        original_push = controller.push
        def interrupted(node):
            result = original_push(node)
            if node["kind"] == "engine":
                raise KeyboardInterrupt()
            return result
        with patch.object(controller, "adapter", side_effect=self.fixture_adapter(controller)), patch.object(controller, "push", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                controller.resume()
        before = controller.state["repositories"]["application"]["head"]
        self.assertNotEqual(before, self.head)
        self.assertEqual(landing.remote_oid(consumer, "master"), self.base)
        resumed = Remote(self.directory)
        resumed.created = 1
        with patch.object(resumed, "adapter", side_effect=self.fixture_adapter(resumed)), patch.object(landing.urllib.request, "urlopen", return_value=self.pom(resumed)):
            resumed.resume()
        self.assertEqual(landing.remote_oid(consumer, "master"), before)
        self.assertEqual(resumed.state["repositories"]["application"]["head"], before)
        events = [json.loads(row) for row in (self.directory / "events.jsonl").read_text().splitlines()]
        passed = [event["step"] for event in events if event["status"] == "passed"]
        self.assertLess(passed.index("application:repin"), passed.index("framework:batch-proof"))
        self.assertLess(passed.index("framework:batch-proof"), passed.index("framework:push"))
        self.assertLess(passed.index("framework:snapshot"), passed.index("application:gate"))

    def test_upstream_publication_bootstraps_version_probe_and_recovers_lost_checkpoint(self):
        provider = self.consumer("base")
        provider["artifacts"] = list(self.node["artifacts"])
        downstream = self.consumer("downstream", "base")
        receipt = self.root / "base-receipt.json"
        downstream["version_argv"] = [sys.executable, "-c",
            "import json,sys,pathlib; q=json.load(sys.stdin); pin=(pathlib.Path(q['checkout'])/'version.txt').read_text(); "
            f"assert pin=='old' or pathlib.Path({str(receipt)!r}).exists(), 'provider publication missing'; "
            "print(json.dumps({'head':q['head'],'version':'0.2.0-'+q['head']+'-SNAPSHOT'}))"]
        controller = self.controller("downstream:repin", [self.node, provider, downstream])
        publish = controller.local_publish
        def interrupted(node):
            publish(node)
            raise KeyboardInterrupt()
        with patch.object(controller, "adapter", side_effect=self.fixture_adapter(controller)), patch.object(controller, "local_publish", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                controller.resume()
        original_receipt = receipt.read_bytes()
        resumed = Remote(self.directory)
        with patch.object(resumed, "adapter", side_effect=self.fixture_adapter(resumed)):
            resumed.resume()
        self.assertEqual(receipt.read_bytes(), original_receipt)
        self.assertTrue(resumed.passed(provider, "local-publish"))
        self.assertTrue(resumed.passed(downstream, "repin"))
        self.assertEqual((Path(downstream["path"]) / "version.txt").read_text(), resumed.state["repositories"]["base"]["version"])
        self.assertEqual(landing.remote_oid(self.node, "master"), self.base)

    def test_transport_failure_can_resume_without_discarding_push_proof(self):
        controller = self.controller()
        ci = controller.ci
        def disconnected(node):
            with patch.object(landing, "remote_oid", side_effect=landing.Refused("temporary transport failure")):
                return ci(node)
        with patch.object(controller, "ci", side_effect=disconnected), self.assertRaisesRegex(landing.Refused, "transport"):
            controller.resume()
        self.assertTrue(controller.passed(self.node, "push"))
        resumed = Remote(self.directory)
        with patch.object(landing.urllib.request, "urlopen", return_value=self.pom(resumed)):
            resumed.resume()
        self.assertTrue(resumed.passed(self.node, "snapshot"))

    def test_real_batch_helper_three_repositories_with_two_interruption_boundaries(self):
        self.configure_fork()
        provider = self.consumer("base")
        downstream = self.consumer("downstream", "base")
        fixture = str(Path(__file__).parent / "fixtures" / "landing_adapter.py")
        helper = str(Path(__file__).parents[1] / "landing-batch.py")
        ivy = self.root / "private-ivy"
        calls = self.root / "adapter-calls.jsonl"
        self.node["snapshot_repository"] = "https://example.invalid/snapshots"
        self.node["batch_proof"] = [sys.executable, "-B", helper]
        for node, module in ((self.node, "framework_3"), (provider, "base_3"), (downstream, "downstream_3")):
            node["adapter"] = [sys.executable, "-B", fixture]
            node["ivy_home"] = str(ivy)
            node["adapter_options"] = {"role": node["kind"], "module": module, "calls": str(calls)}
            if node["kind"] == "consumer":
                node["version_argv"] = [sys.executable, "-B", fixture, "version"]
        provider["artifacts"] = [{"repository": "https://example.invalid/snapshots", "group": "example", "artifact": "base_3"}]
        controller = self.controller("downstream:land", [self.node, provider, downstream])
        controller.created = 1
        publish = controller.local_publish
        def publication_checkpoint_lost(node):
            publish(node)
            raise KeyboardInterrupt()
        with patch.object(controller, "local_publish", side_effect=publication_checkpoint_lost), self.assertRaises(KeyboardInterrupt):
            controller.resume()
        receipt_path = self.directory / "base" / "fixture-publication.json"
        receipt = receipt_path.read_bytes()
        second = Remote(self.directory)
        second.created = 1
        push = second.push
        def engine_push_checkpoint_lost(node):
            result = push(node)
            if node["kind"] == "engine":
                raise KeyboardInterrupt()
            return result
        with patch.object(second, "push", side_effect=engine_push_checkpoint_lost), self.assertRaises(KeyboardInterrupt):
            second.resume()
        self.assertEqual(receipt_path.read_bytes(), receipt)
        batch_result = self.directory / "framework" / "batch-proof" / "result.json"
        self.assertTrue(batch_result.is_file(), "the actual helper subprocess must create its evidence")
        proven = json.loads(batch_result.read_text())
        self.assertEqual(set(proven["repositories"]), {"framework", "base", "downstream"})
        third = Remote(self.directory)
        third.created = 1
        def pom_response(url, timeout):
            parts = urllib.parse.urlsplit(url).path.split("/")
            module, version = parts[-3:-1]
            response = io.BytesIO((ivy / "local" / "example" / module / version / "poms" / f"{module}.pom").read_bytes())
            response.status = 200
            return response
        with patch.object(landing.urllib.request, "urlopen", side_effect=pom_response):
            third.resume()
        for node in (self.node, provider, downstream):
            self.assertEqual(landing.remote_oid(node, "master"), third.state["repositories"][node["id"]]["head"])
        operations = [json.loads(row) for row in calls.read_text().splitlines()]
        for module in ("base_3", "downstream_3"):
            self.assertEqual(sum(r["operation"] == "gate" and r["mode"] == "local" and r["module"] == module for r in operations), 1)
            self.assertEqual(sum(r["operation"] == "gate" and r["mode"] == "central" and r["module"] == module for r in operations), 1)
        self.assertEqual(receipt_path.read_bytes(), receipt)


if __name__ == "__main__":
    unittest.main()
