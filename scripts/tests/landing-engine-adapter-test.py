#!/usr/bin/env python3
"""Exercise engine proof boundaries without a JVM, network, or signing agent."""

import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("engine_adapter", Path(__file__).resolve().parents[1] / "landing-engine-adapter.py")
ADAPTER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ADAPTER)
HEAD = "a" * 40
VERSION = HEAD + "-SNAPSHOT"


class FakeEngine(ADAPTER.Engine):
    def __init__(self, request):
        super().__init__(request)
        self.calls = []
        self.fail = None
        self.dirty = False
        self.current_head = HEAD
        self.missing_jar = False
        self.missing_dependency = False
        self.dirty_after_build = False
        self.invalid_signature = False

    def command(self, args, label, request=None):
        self.calls.append((label, args))
        if label == self.fail:
            if label == "publish-local":
                self.write_module("fixture.partial_3")
            raise ADAPTER.Refused(f"mock {label} failed")
        if label in ("pre-start-shutdown", "shutdown"):
            active = self.checkout / "project/target/active.json"
            if active.exists():
                active.unlink()
        if label == "git":
            if "verify-commit" in args and self.invalid_signature:
                raise ADAPTER.Refused("mock invalid OpenPGP signature")
            if args[1:] == ["rev-parse", "HEAD"]:
                return self.current_head
            if args[1] == "status":
                return " M build.sbt" if self.dirty else ""
            if args[1:] == ["rev-parse", "--absolute-git-dir"]:
                return str(self.checkout / ".git")
            return ""
        if label == "publish-local":
            self.write_module("fixture.frontend_3", dependency="fixture.runtime_native0.5_3")
            if not self.missing_dependency:
                self.write_module("fixture.runtime_native0.5_3")
        if label == "test-full" and self.dirty_after_build:
            self.dirty = True
        return ""

    def write_module(self, artifact, dependency=None):
        directory = Path(self.request["ivy_home"]) / "local" / "example.build" / artifact / VERSION
        (directory / "poms").mkdir(parents=True, exist_ok=True)
        dependency_xml = (f"<dependencies><dependency><groupId>example.build</groupId>"
                          f"<artifactId>{dependency}</artifactId><version>{VERSION}</version>"
                          "</dependency></dependencies>") if dependency else ""
        (directory / "poms" / (artifact + ".pom")).write_text(
            '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
            f"<groupId>example.build</groupId><artifactId>{artifact}</artifactId>"
            f"<version>{VERSION}</version>{dependency_xml}</project>")
        if not self.missing_jar:
            (directory / "jars").mkdir(exist_ok=True)
            (directory / "jars" / (artifact + ".jar")).write_bytes(b"mock compiled jar")


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        (self.checkout / ".git").mkdir()
        (self.checkout / ".sdkmanrc").write_text("# engine\njava=22.0.2-graalce\n")
        self.ivy = self.root / "private-ivy"
        (self.checkout / ".jvmopts").write_text('-Xmx3g\n')
        self.request = {"schema_version": 1, "checkout": str(self.checkout), "head": HEAD,
                        "version": VERSION, "dependencies": {}, "mode": "local",
                        "artifacts_dir": str(self.root / "evidence"), "ivy_home": str(self.ivy),
                        "sdkman_launcher": ["/trusted/sdkman-launcher"]}

    def engine(self):
        return FakeEngine(copy.deepcopy(self.request))

    def labels(self, engine):
        return [label for label, args in engine.calls if label not in ("git", "pre-start-shutdown")]

    def test_local_gate_publishes_all_actual_coordinates_after_full_tests(self):
        engine = self.engine()
        result = engine.run("gate")
        self.assertEqual(self.labels(engine), ["test-full", "publish-local", "shutdown"])
        self.assertEqual(result["mode"], "local")
        self.assertEqual(result["evidence"]["platforms"], ["jvm"])
        self.assertNotIn("consumer_batch", result["evidence"])
        artifacts = result["evidence"]["local_publication"]["artifacts"]
        self.assertEqual({a["artifact"] for a in artifacts}, {"fixture.frontend_3", "fixture.runtime_native0.5_3"})
        for artifact in artifacts:
            self.assertEqual(artifact["version"], VERSION)
            self.assertEqual(artifact["jar_sha256"], ADAPTER.fingerprint(Path(artifact["jar"])))
            self.assertEqual(artifact["pom_sha256"], ADAPTER.fingerprint(Path(artifact["pom"])))
        tasks = [args[-1] for label, args in engine.calls if label in ("test-full", "publish-local")]
        self.assertTrue(all(f'set ThisBuild / version := "{VERSION}"' in t for t in tasks))
        self.assertTrue(all(f'set every version := "{VERSION}"' in t for t in tasks))
        self.assertTrue(any(t.endswith("root/publishLocal") for t in tasks))
        self.assertTrue(all('Tags.limit(Tags.ForkedTestGroup, 1)' in t for t in tasks))
        self.assertTrue(all('set ThisBuild / Test / javaOptions += "-Xmx2g"' in t for t in tasks))
        for label, args in engine.calls:
            if label != "git":
                self.assertEqual(args[:4], ["/trusted/sdkman-launcher", "--ivy-home", str(self.ivy), str(self.checkout)])
        self.assertEqual((self.checkout / ".jvmopts").read_text(), '-Xmx3g\n')

    def test_central_gate_does_not_publish_or_require_local_ivy(self):
        self.request["mode"] = "central"
        del self.request["ivy_home"]
        engine = self.engine()
        result = engine.run("gate")
        self.assertEqual(self.labels(engine), ["test-full", "shutdown"])
        self.assertNotIn("local_publication", result["evidence"])

    def test_test_failure_stops_publication_and_shuts_down(self):
        engine = self.engine()
        engine.fail = "test-full"
        with self.assertRaisesRegex(ADAPTER.Refused, "test-full"):
            engine.run("gate")
        self.assertEqual(self.labels(engine), ["test-full", "shutdown"])

    def test_partial_publication_failure_shuts_down(self):
        engine = self.engine()
        engine.fail = "publish-local"
        with self.assertRaisesRegex(ADAPTER.Refused, "publish-local"):
            engine.run("gate")
        self.assertEqual(self.labels(engine), ["test-full", "publish-local", "shutdown"])
        self.assertTrue(list(self.ivy.glob(f"local/*/*/{VERSION}/poms/*.pom")))

    def test_interrupted_publication_is_preserved_and_retry_discovers_only_fresh_artifacts(self):
        interrupted = self.engine()
        interrupted.fail = "publish-local"
        with self.assertRaises(ADAPTER.Refused):
            interrupted.run("gate")
        retry = self.engine()
        result = retry.run("gate")
        artifacts = result["evidence"]["local_publication"]["artifacts"]
        self.assertNotIn("fixture.partial_3", {a["artifact"] for a in artifacts})
        preserved = list(self.ivy.glob(f".landing-engine-archive/*/example.build/fixture.partial_3/{VERSION}/poms/*.pom"))
        self.assertEqual(len(preserved), 1)
        self.assertTrue((retry.logs / "archived-publications.json").is_file())
        self.assertEqual(self.labels(retry), ["test-full", "publish-local", "shutdown"])

    def test_completed_publication_can_be_reproved_after_controller_checkpoint_loss(self):
        first = self.engine().run("gate")
        second = self.engine().run("gate")
        self.assertEqual(first["evidence"]["local_publication"]["artifacts"],
                         second["evidence"]["local_publication"]["artifacts"])
        self.assertEqual(len(list(self.ivy.glob(".landing-engine-archive/attempt-*"))), 1)

    def test_foreign_unmarked_target_is_preserved_and_never_used(self):
        engine = self.engine()
        engine.write_module("foreign_3")
        with self.assertRaisesRegex(ADAPTER.Refused, "foreign"):
            engine.run("gate")
        self.assertEqual(self.labels(engine), ["shutdown"])
        self.assertTrue(list(self.ivy.glob(f"local/*/foreign_3/{VERSION}/poms/*.pom")))
        self.assertFalse((self.ivy / ".landing-engine-owner.json").exists())

    def test_owner_marker_binds_checkout_evidence_directory_and_private_home(self):
        self.engine().run("gate")
        self.request["artifacts_dir"] = str(self.root / "other-run")
        engine = self.engine()
        with self.assertRaisesRegex(ADAPTER.Refused, "another checkout or proof run"):
            engine.run("gate")
        self.assertEqual(self.labels(engine), ["shutdown"])

    def test_retry_does_not_move_other_versions(self):
        self.engine().run("gate")
        unrelated = self.ivy / "local/example.build/other_3/another-SNAPSHOT"
        unrelated.mkdir(parents=True)
        sentinel = unrelated / "keep.txt"
        sentinel.write_text("preserved in place")
        self.engine().run("gate")
        self.assertEqual(sentinel.read_text(), "preserved in place")

    def test_symlink_private_repository_and_target_are_rejected(self):
        for component in ("local", f"local/example.build/fixture_3/{VERSION}"):
            with self.subTest(component=component):
                ivy = self.root / ("ivy-" + str(len(component)))
                self.request["ivy_home"] = str(ivy)
                (self.checkout / ".jvmopts").write_text("-Xmx3g\n")
                target = ivy / component
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(self.root, target_is_directory=True)
                engine = self.engine()
                with self.assertRaisesRegex(ADAPTER.Refused, "symlink"):
                    engine.run("gate")
                self.assertEqual(self.labels(engine), ["shutdown"])

    def test_unexpected_published_version_is_not_silently_omitted(self):
        engine = self.engine()
        original = engine.write_module
        def extra_publication(artifact, dependency=None):
            original(artifact, dependency)
            unexpected = self.ivy / "local/example.build/old-version_3/old-SNAPSHOT/poms"
            unexpected.mkdir(parents=True, exist_ok=True)
            (unexpected / "old-version_3.pom").write_text("<project/>")
        engine.write_module = extra_publication
        with self.assertRaisesRegex(ADAPTER.Refused, "unexpected version"):
            engine.run("gate")
        self.assertEqual(self.labels(engine)[-1], "shutdown")

    def test_shutdown_failure_blocks_success(self):
        engine = self.engine()
        engine.fail = "shutdown"
        with self.assertRaisesRegex(ADAPTER.Refused, "shutdown"):
            engine.run("gate")

    def test_standalone_publication_does_not_claim_full_tests(self):
        engine = self.engine()
        result = engine.run("publish-local")
        self.assertEqual(self.labels(engine), ["publish-local", "shutdown"])
        self.assertTrue(result["success"])
        self.assertNotIn("engine_checks", result)

    def test_missing_jar_blocks_success_and_shuts_down(self):
        engine = self.engine()
        engine.missing_jar = True
        with self.assertRaisesRegex(ADAPTER.Refused, "primary jar"):
            engine.run("gate")
        self.assertEqual(self.labels(engine)[-1], "shutdown")

    def test_missing_same_version_dependency_blocks_success(self):
        engine = self.engine()
        engine.missing_dependency = True
        with self.assertRaisesRegex(ADAPTER.Refused, "dependency artifacts"):
            engine.run("gate")

    def test_primary_jar_without_pom_is_not_silently_omitted(self):
        engine = self.engine()
        original = engine.write_module
        def extra_publication(artifact, dependency=None):
            original(artifact, dependency)
            jars = self.ivy / f"local/example.build/unindexed_3/{VERSION}/jars"
            jars.mkdir(parents=True, exist_ok=True)
            (jars / "unindexed_3.jar").write_bytes(b"not in manifest")
        engine.write_module = extra_publication
        with self.assertRaisesRegex(ADAPTER.Refused, "without matching"):
            engine.run("gate")

    def test_symlinked_primary_jar_is_not_accepted(self):
        engine = self.engine()
        original = engine.write_module
        external = self.root / "foreign.jar"
        external.write_bytes(b"foreign")
        def linked_publication(artifact, dependency=None):
            original(artifact, dependency)
            jar = self.ivy / f"local/example.build/{artifact}/{VERSION}/jars/{artifact}.jar"
            jar.unlink()
            jar.symlink_to(external)
        engine.write_module = linked_publication
        with self.assertRaisesRegex(ADAPTER.Refused, "primary jar"):
            engine.run("gate")

    def test_build_source_mutation_invalidates_proof(self):
        engine = self.engine()
        engine.dirty_after_build = True
        with self.assertRaisesRegex(ADAPTER.Refused, "uncommitted"):
            engine.run("gate")
        self.assertEqual(self.labels(engine)[-1], "shutdown")

    def test_different_head_does_not_start_a_server(self):
        engine = self.engine()
        engine.current_head = "b" * 40
        with self.assertRaisesRegex(ADAPTER.Refused, "HEAD differs"):
            engine.run("gate")
        self.assertEqual(self.labels(engine), [])

    def test_dirty_source_does_not_start_a_server(self):
        engine = self.engine()
        engine.dirty = True
        with self.assertRaisesRegex(ADAPTER.Refused, "uncommitted"):
            engine.run("gate")
        self.assertEqual(self.labels(engine), [])

    def test_verify_commit_is_openpgp_and_precedes_sbt(self):
        engine = self.engine()
        engine.run("gate")
        verify = ("git", ["git", "-c", "gpg.format=openpgp", "verify-commit", HEAD])
        self.assertIn(verify, engine.calls)
        self.assertLess(engine.calls.index(verify), next(i for i, c in enumerate(engine.calls) if c[0] == "test-full"))

    def test_invalid_signature_does_not_start_a_server(self):
        engine = self.engine()
        engine.invalid_signature = True
        with self.assertRaisesRegex(ADAPTER.Refused, "signature"):
            engine.run("gate")
        self.assertEqual(self.labels(engine), [])

    def test_preexisting_owned_server_with_wrong_ivy_is_stopped_before_build(self):
        active = self.checkout / "project/target/active.json"
        active.parent.mkdir(parents=True)
        active.write_text('{"ivy_home": "/wrong/old-ivy"}')
        engine = self.engine()
        engine.run("gate")
        build = [label for label, args in engine.calls if label != "git"]
        self.assertEqual(build, ["pre-start-shutdown", "test-full", "publish-local", "shutdown"])
        self.assertFalse(active.exists())

    def test_failed_pre_start_shutdown_prevents_build(self):
        engine = self.engine()
        engine.fail = "pre-start-shutdown"
        with self.assertRaisesRegex(ADAPTER.Refused, "pre-start-shutdown"):
            engine.run("gate")
        self.assertEqual(self.labels(engine), ["shutdown"])

    def test_wrong_jdk_pin_refuses_to_launch(self):
        (self.checkout / ".sdkmanrc").write_text("java=25.0.3-graalce\n")
        engine = self.engine()
        with self.assertRaisesRegex(ADAPTER.Refused, "22.0.2"):
            engine.run("gate")
        self.assertEqual(self.labels(engine), [])

    def test_conflicting_private_ivy_source_property_is_refused(self):
        (self.checkout / ".jvmopts").write_text(f"-Dsbt.ivy.home={self.ivy}\n")
        engine = self.engine()
        with self.assertRaisesRegex(ADAPTER.Refused, "conflicts"):
            engine.run("gate")
        self.assertEqual(self.labels(engine), [])

    def test_private_ivy_path_must_be_supported_by_wrapper(self):
        self.request["ivy_home"] = str(self.root / "private ivy")
        with self.assertRaisesRegex(ADAPTER.Refused, "without whitespace"):
            self.engine().run("gate")

    def test_private_ivy_uses_launcher_without_source_property(self):
        (self.checkout / ".jvmopts").write_text("-Xmx3g\n")
        engine = self.engine()
        engine.run("gate")
        self.assertEqual((self.checkout / ".jvmopts").read_text(), "-Xmx3g\n")
        self.assertTrue(all("--ivy-home" in args for label, args in engine.calls if label != "git"))

    def test_repository_override_is_refused(self):
        (self.checkout / ".jvmopts").write_text("-Dsbt.repository.config=/foreign/repositories\n")
        with self.assertRaisesRegex(ADAPTER.Refused, "repository overrides"):
            self.engine().run("gate")

    def test_default_user_ivy_is_forbidden(self):
        self.request["ivy_home"] = str(Path.home() / ".ivy2")
        with self.assertRaisesRegex(ADAPTER.Refused, "user's default"):
            self.engine().run("gate")

    def test_invalid_identity_is_rejected(self):
        for key, value in (("head", "HEAD"), ("version", "other-SNAPSHOT"), ("mode", "unknown"), ("schema_version", 2)):
            with self.subTest(key=key):
                request = copy.deepcopy(self.request)
                request[key] = value
                with self.assertRaises(ADAPTER.Refused):
                    FakeEngine(request)

    def test_describe_has_no_consumer_defaults_or_build_side_effect(self):
        engine = self.engine()
        result = engine.run("describe")
        self.assertEqual(result["required_checks"], ["testFull"])
        self.assertEqual(engine.calls, [])
        self.assertEqual(result["pins"], {})

    def test_repin_is_not_supported(self):
        with self.assertRaisesRegex(ADAPTER.Refused, "no repin"):
            self.engine().run("repin")

    def test_cli_failure_is_one_json_object_and_nonzero(self):
        result = subprocess.run([sys.executable, str(SPEC.origin), "gate"], input="{}", text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(json.loads(result.stdout)["success"])
        self.assertNotIn("Traceback", result.stderr)

    def test_cli_describe_is_exactly_one_json_object(self):
        result = subprocess.run([sys.executable, str(SPEC.origin), "describe"],
                                input=json.dumps(self.request), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["schema_version"], 1)
        self.assertEqual(result.stderr, "")

    def test_subprocess_diagnostics_are_saved_separately_from_protocol_stdout(self):
        engine = ADAPTER.Engine(self.request)
        out = engine.command([sys.executable, "-c", 'import sys; print("evidence"); print("diagnostic", file=sys.stderr)'], "probe")
        self.assertEqual(out, "evidence\n")
        entry = json.loads((engine.logs / "engine-commands.jsonl").read_text())
        self.assertEqual(Path(entry["stderr"]).read_text(), "diagnostic\n")
        self.assertEqual(entry["exit_code"], 0)


if __name__ == "__main__":
    unittest.main()
