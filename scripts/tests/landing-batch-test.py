#!/usr/bin/env python3
"""Prove orchestration and receipt boundaries with synthetic adapter processes."""

import copy
import fcntl
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("landing_batch", Path(__file__).resolve().parents[1] / "landing-batch.py")
BATCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BATCH)


def publication(node, module):
    base = Path(node["ivy_home"]) / "local/example.build" / module / node["version"]
    pom = base / "poms" / (module + ".pom")
    jar = base / "jars" / (module + ".jar")
    pom.parent.mkdir(parents=True, exist_ok=True)
    jar.parent.mkdir(parents=True, exist_ok=True)
    pom.write_text('<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>example.build</groupId>'
                   f'<artifactId>{module}</artifactId><version>{node["version"]}</version></project>')
    jar.write_bytes(b"compiled fixture")
    return {"schema_version": 1, "success": True, "head": node["head"], "version": node["version"],
            "ivy_home": node["ivy_home"], "artifacts": [
                {"group": "example.build", "artifact": module, "version": node["version"],
                 "pom": str(pom), "jar": str(jar), "pom_sha256": BATCH.file_digest(pom), "jar_sha256": BATCH.file_digest(jar)}]}


class FakeBatch(BATCH.Batch):
    def __init__(self, request):
        super().__init__(request)
        self.calls = []
        self.dirty = set()
        self.fail = None
        self.interrupt = None
        self.interrupt_after_publication = False
        self.mutate_after_gate = False
        self.wrong_gate_mode = False
        self.missing_platform = False
        self.partial_publication = False

    def command(self, args, checkout, label, request=None):
        name = next(name for name, node in self.nodes.items() if node["checkout"] == str(checkout))
        node = self.nodes[name]
        if args[0] != "git":
            raise AssertionError(args)
        if args[1] == "status":
            return " M source.scala" if name in self.dirty else ""
        if args[1:] == ["rev-parse", "HEAD"]:
            return node["head"]
        if args[1:] == ["rev-parse", "HEAD^{tree}"]:
            return node["tree"]
        if args[1:] == ["rev-parse", "--absolute-git-dir"]:
            return str(Path(checkout) / ".git")
        if args[1:] == ["submodule", "status", "--recursive"]:
            return node["submodules"]
        raise AssertionError(args)

    def adapter(self, name, operation, request):
        self.calls.append((name, operation, copy.deepcopy(request)))
        if self.interrupt == (name, operation):
            raise KeyboardInterrupt("fixture interruption")
        if self.fail == (name, operation):
            raise BATCH.Refused("fixture failed " + operation)
        if operation == "gate":
            if self.mutate_after_gate:
                self.dirty.add(name)
            return {"schema_version": 1, "success": True, "head": request["head"],
                    "mode": "central" if self.wrong_gate_mode else "local",
                    "evidence": {"platforms": ["jvm"] if self.missing_platform else self.nodes[name]["required_platforms"]}}
        directory = Path(request["artifacts_dir"])
        directory.mkdir(parents=True, exist_ok=True)
        durable = directory / "fixture-publication-receipt.json"
        if durable.exists():
            return json.loads(durable.read_text())
        if self.partial_publication:
            partial = directory / "partial-publication.txt"
            partial.write_text("preserved, no complete receipt")
            raise BATCH.Refused("fixture partial publication requires adapter reconciliation")
        result = publication(self.nodes[name], "fixture.provider_native0.5_3")
        BATCH.atomic_json(durable, result)
        if self.interrupt_after_publication:
            raise KeyboardInterrupt("lost response after durable publication")
        return result


class ProcessBatch(FakeBatch):
    def command(self, args, checkout, label, request=None):
        if args[0] == "git":
            return super().command(args, checkout, label, request)
        return BATCH.Batch.command(self, args, checkout, label, request)

    adapter = BATCH.Batch.adapter


class BatchTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.nodes = {}
        for i, name in enumerate(("framework", "provider", "application"), 1):
            checkout = self.root / name
            (checkout / ".git").mkdir(parents=True)
            toolchain = checkout / ".sdkmanrc"
            toolchain.write_text("java=example-fixture\n")
            head = str(i) * 40
            self.nodes[name] = {"kind": "engine" if i == 1 else "consumer", "head": head,
                                "tree": str(i + 3) * 40, "version": head + "-SNAPSHOT" if i == 1 else "0.1.0-" + head + "-SNAPSHOT",
                                "checkout": str(checkout), "dependencies": {}, "adapter": ["/fixture/adapter", name],
                                "required_platforms": ["jvm"] if i == 1 else ["jvm", "js", "native"],
                                "ivy_home": str(self.root / "private-ivy"), "artifacts_dir": str(self.root / "evidence" / name),
                                "inputs": {str(toolchain): BATCH.file_digest(toolchain)}, "submodules": "",
                                "sdkman_launcher": ["/fixture/sdkman"], "adapter_options": {"example": "preserved"}}
        self.nodes["provider"]["dependencies"] = {"framework": self.dependency("framework")}
        self.nodes["application"]["dependencies"] = {"framework": self.dependency("framework"), "provider": self.dependency("provider")}
        self.engine_publication = publication(self.nodes["framework"], "fixture.engine_3")
        self.nodes["provider"]["dependencies"]["framework"]["artifacts"] = self.engine_publication["artifacts"]
        self.nodes["application"]["dependencies"]["framework"]["artifacts"] = self.engine_publication["artifacts"]
        self.request = {"schema_version": 1, "engine_id": "framework", "mode": "local",
                        "checkout": self.nodes["framework"]["checkout"], "head": self.nodes["framework"]["head"],
                        "version": self.nodes["framework"]["version"], "artifacts_dir": str(self.root / "run"),
                        "repositories": self.nodes, "engine_gate": {
                            "schema_version": 1, "success": True, "head": self.nodes["framework"]["head"], "mode": "local",
                            "evidence": {"platforms": ["jvm"], "local_publication": self.engine_publication}}}

    def dependency(self, name):
        return {key: self.nodes[name][key] for key in ("head", "version")} | {"artifacts": []}

    def batch(self):
        return FakeBatch(copy.deepcopy(self.request))

    def operations(self, batch):
        return [(name, operation) for name, operation, request in batch.calls]

    def test_real_gate_and_provider_publication_precede_dependent_gate(self):
        batch = self.batch()
        result = batch.run()
        self.assertEqual(self.operations(batch), [("provider", "gate"), ("provider", "publish-local"), ("application", "gate")])
        self.assertEqual(set(result["repositories"]), set(self.nodes))
        self.assertEqual(result["repositories"]["framework"]["local_publication"], self.engine_publication)
        self.assertNotIn("local_publication", result["repositories"]["application"])
        for name, operation, request in batch.calls:
            self.assertEqual(request["head"], self.nodes[name]["head"])
            self.assertEqual(request["version"], self.nodes[name]["version"])
            self.assertEqual(request["mode"], "local")
            self.assertEqual(request["ivy_home"], self.nodes[name]["ivy_home"])
            self.assertEqual(request["adapter_options"], self.nodes[name]["adapter_options"])
        proof = result["repositories"]["application"]
        self.assertEqual(proof["dependencies"], self.nodes["application"]["dependencies"])
        self.assertEqual(proof["adapter_dependencies"]["provider"]["artifacts"],
                         result["repositories"]["provider"]["local_publication"]["artifacts"])

    def test_failed_base_gate_stops_publication_and_dependents(self):
        batch = self.batch()
        batch.fail = ("provider", "gate")
        with self.assertRaisesRegex(BATCH.Refused, "failed gate"):
            batch.run()
        self.assertEqual(self.operations(batch), [("provider", "gate")])

    def test_controller_bootstrap_publication_is_verified_after_gate_and_reused(self):
        receipt = publication(self.nodes["provider"], "fixture.provider_native0.5_3")
        self.nodes["provider"]["local_publication"] = receipt
        self.nodes["application"]["dependencies"]["provider"]["artifacts"] = receipt["artifacts"]
        batch = self.batch()
        result = batch.run()
        self.assertEqual(self.operations(batch), [("provider", "gate"), ("application", "gate")])
        self.assertEqual(result["repositories"]["provider"]["local_publication"], receipt)

    def test_stale_bootstrap_provider_publication_stops_all_adapters(self):
        receipt = publication(self.nodes["provider"], "fixture.provider_native0.5_3")
        receipt["version"] = "foreign-SNAPSHOT"
        self.nodes["provider"]["local_publication"] = receipt
        batch = self.batch()
        with self.assertRaisesRegex(BATCH.Refused, "stale publication"):
            batch.run()
        self.assertEqual(batch.calls, [])

    def test_failed_provider_publication_stops_dependent_gate(self):
        batch = self.batch()
        batch.fail = ("provider", "publish-local")
        with self.assertRaisesRegex(BATCH.Refused, "failed publish-local"):
            batch.run()
        self.assertEqual(self.operations(batch), [("provider", "gate"), ("provider", "publish-local")])

    def test_missing_engine_receipt_blocks_all_adapters(self):
        del self.request["engine_gate"]["evidence"]["local_publication"]
        batch = self.batch()
        with self.assertRaisesRegex(BATCH.Refused, "missing or stale"):
            batch.run()
        self.assertEqual(batch.calls, [])

    def test_stale_engine_receipt_blocks_all_adapters(self):
        self.request["engine_gate"]["evidence"]["local_publication"]["head"] = "f" * 40
        batch = self.batch()
        with self.assertRaisesRegex(BATCH.Refused, "stale"):
            batch.run()
        self.assertEqual(batch.calls, [])

    def test_foreign_private_home_blocks_all_adapters(self):
        self.request["engine_gate"]["evidence"]["local_publication"]["ivy_home"] = str(self.root / "foreign")
        batch = self.batch()
        with self.assertRaisesRegex(BATCH.Refused, "foreign private"):
            batch.run()
        self.assertEqual(batch.calls, [])

    def test_consumer_cannot_prove_local_resolution_using_a_different_private_home(self):
        self.nodes["provider"]["ivy_home"] = str(self.root / "another-private-home")
        batch = self.batch()
        with self.assertRaisesRegex(BATCH.Refused, "upstream publication's private Ivy home"):
            batch.run()
        self.assertEqual(batch.calls, [])

    def test_changed_engine_jar_hash_blocks_all_adapters(self):
        Path(self.engine_publication["artifacts"][0]["jar"]).write_bytes(b"replaced")
        batch = self.batch()
        with self.assertRaisesRegex(BATCH.Refused, "stale jar"):
            batch.run()
        self.assertEqual(batch.calls, [])

    def test_missing_engine_pom_blocks_all_adapters(self):
        Path(self.engine_publication["artifacts"][0]["pom"]).unlink()
        batch = self.batch()
        with self.assertRaisesRegex(BATCH.Refused, "pom artifact"):
            batch.run()
        self.assertEqual(batch.calls, [])

    def test_wrong_pom_metadata_is_rejected_even_with_matching_hash(self):
        artifact = self.engine_publication["artifacts"][0]
        pom = Path(artifact["pom"])
        pom.write_text(pom.read_text().replace("fixture.engine_3", "foreign_3"))
        artifact["pom_sha256"] = BATCH.file_digest(pom)
        with self.assertRaisesRegex(BATCH.Refused, "POM metadata"):
            self.batch().run()

    def test_symlinked_artifact_is_rejected_even_with_matching_hash(self):
        artifact = self.engine_publication["artifacts"][0]
        jar = Path(artifact["jar"])
        foreign = self.root / "foreign.jar"
        jar.rename(foreign)
        jar.symlink_to(foreign)
        with self.assertRaisesRegex(BATCH.Refused, "symlinked jar"):
            self.batch().run()

    def test_source_mutation_after_gate_blocks_publication_and_dependent(self):
        batch = self.batch()
        batch.mutate_after_gate = True
        with self.assertRaisesRegex(BATCH.Refused, "source changed"):
            batch.run()
        self.assertEqual(self.operations(batch), [("provider", "gate")])

    def test_changed_captured_input_blocks_all_adapters(self):
        Path(next(iter(self.nodes["application"]["inputs"]))).write_text("changed SDK pin")
        batch = self.batch()
        with self.assertRaisesRegex(BATCH.Refused, "input changed"):
            batch.run()
        self.assertEqual(batch.calls, [])

    def test_wrong_mode_is_not_accepted_as_local_proof(self):
        batch = self.batch()
        batch.wrong_gate_mode = True
        with self.assertRaisesRegex(BATCH.Refused, "local mode"):
            batch.run()
        self.assertEqual(self.operations(batch), [("provider", "gate")])

    def test_missing_required_platform_stops_dependents(self):
        batch = self.batch()
        batch.missing_platform = True
        with self.assertRaisesRegex(BATCH.Refused, "platform gate"):
            batch.run()
        self.assertEqual(self.operations(batch), [("provider", "gate")])

    def test_successful_checkpoint_reuse_verifies_receipts_without_rerunning_adapters(self):
        first = self.batch().run()
        retry = self.batch()
        second = retry.run()
        self.assertEqual(retry.calls, [])
        self.assertEqual(first["repositories"], second["repositories"])

    def test_changed_provider_artifact_invalidates_cached_proof(self):
        result = self.batch().run()
        Path(result["repositories"]["provider"]["local_publication"]["artifacts"][0]["jar"]).write_bytes(b"changed")
        retry = self.batch()
        with self.assertRaisesRegex(BATCH.Refused, "stale jar"):
            retry.run()
        self.assertEqual(retry.calls, [])

    def test_interrupted_gate_is_rerun_with_failed_work_preserved(self):
        interrupted = self.batch()
        interrupted.interrupt = ("provider", "gate")
        with self.assertRaises(KeyboardInterrupt):
            interrupted.run()
        state = json.loads(interrupted.state_path.read_text())
        self.assertEqual(state["steps"]["provider:gate"]["status"], "failed")
        retry = self.batch()
        self.assertTrue(retry.run()["success"])
        self.assertEqual(self.operations(retry)[0], ("provider", "gate"))
        self.assertTrue(interrupted.attempt.is_dir())

    def test_completed_publication_lost_response_reconciles_using_adapter_durable_receipt(self):
        interrupted = self.batch()
        interrupted.interrupt_after_publication = True
        with self.assertRaises(KeyboardInterrupt):
            interrupted.run()
        durable = Path(self.nodes["provider"]["artifacts_dir"]) / "fixture-publication-receipt.json"
        receipt = json.loads(durable.read_text())
        before = Path(receipt["artifacts"][0]["jar"]).stat().st_mtime_ns
        retry = self.batch()
        self.assertTrue(retry.run()["success"])
        self.assertEqual(self.operations(retry), [("provider", "publish-local"), ("application", "gate")])
        self.assertEqual(Path(receipt["artifacts"][0]["jar"]).stat().st_mtime_ns, before)

    def test_unknown_partial_publication_stays_blocked_and_is_preserved(self):
        for attempt in range(2):
            batch = self.batch()
            batch.partial_publication = True
            with self.assertRaisesRegex(BATCH.Refused, "partial publication"):
                batch.run()
            self.assertNotIn(("application", "gate"), self.operations(batch))
        partial = Path(self.nodes["provider"]["artifacts_dir"]) / "partial-publication.txt"
        self.assertTrue(partial.is_file())

    def test_changed_graph_cannot_reuse_checkpoint(self):
        self.batch().run()
        self.request["repositories"]["application"]["adapter_options"]["example"] = "changed"
        batch = self.batch()
        with self.assertRaisesRegex(BATCH.Refused, "captured graph"):
            batch.run()
        self.assertEqual(batch.calls, [])

    def test_cycle_is_rejected_without_invoking_an_adapter(self):
        self.nodes["provider"]["dependencies"]["application"] = self.dependency("application")
        with self.assertRaisesRegex(BATCH.Refused, "cycle"):
            self.batch()

    def test_stale_dependency_version_is_rejected(self):
        self.nodes["application"]["dependencies"]["provider"]["version"] = "old-SNAPSHOT"
        with self.assertRaisesRegex(BATCH.Refused, "stale dependency"):
            self.batch()

    def test_cli_refuses_unimplemented_central_mode_with_one_json_failure(self):
        result = subprocess.run([sys.executable, SPEC.origin], input=json.dumps({"schema_version": 1, "mode": "central"}),
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(json.loads(result.stdout)["success"])
        self.assertNotIn("Traceback", result.stderr)

    def process_fixture(self):
        script = self.root / "adapter.py"
        trace = self.root / "adapter-requests.jsonl"
        script.write_text('''import json, sys
q = json.load(sys.stdin)
with open(q["adapter_options"]["trace"], "a") as out:
    out.write(json.dumps({"operation": sys.argv[1], "request": q}) + "\\n")
if q["adapter_options"].get("fail") == sys.argv[1]:
    print("fixture diagnostic", file=sys.stderr)
    sys.exit(9)
if sys.argv[1] == "gate":
    result = {"schema_version": 1, "success": True, "head": q["head"], "mode": q["mode"],
              "evidence": {"platforms": ["jvm", "js", "native"]}}
else:
    result = q["adapter_options"]["publication"]
print(json.dumps(result))
''')
        receipt = publication(self.nodes["provider"], "fixture.provider_native0.5_3")
        for name in ("provider", "application"):
            self.nodes[name]["adapter"] = [sys.executable, str(script)]
            self.nodes[name]["inputs"][str(script)] = BATCH.file_digest(script)
            self.nodes[name]["adapter_options"] = {"trace": str(trace), "publication": receipt}
        return trace

    def test_real_json_subprocess_protocol_and_command_receipts(self):
        trace = self.process_fixture()
        batch = ProcessBatch(copy.deepcopy(self.request))
        self.assertTrue(batch.run()["success"])
        requests = [json.loads(row) for row in trace.read_text().splitlines()]
        self.assertEqual([row["operation"] for row in requests], ["gate", "publish-local", "gate"])
        self.assertTrue(all(row["request"]["mode"] == "local" for row in requests))
        self.assertEqual(requests[-1]["request"]["dependencies"]["provider"]["artifacts"][0]["version"], self.nodes["provider"]["version"])
        records = [json.loads(row) for row in (batch.attempt / "commands.jsonl").read_text().splitlines()]
        self.assertEqual(len(records), 3)
        self.assertTrue(all(record["exit_code"] == 0 for record in records))

    def test_nonzero_adapter_process_stops_graph_and_preserves_diagnostics(self):
        trace = self.process_fixture()
        self.nodes["provider"]["adapter_options"]["fail"] = "gate"
        batch = ProcessBatch(copy.deepcopy(self.request))
        with self.assertRaisesRegex(BATCH.Refused, "failed \\(9\\)"):
            batch.run()
        self.assertEqual(len(trace.read_text().splitlines()), 1)
        record = json.loads((batch.attempt / "commands.jsonl").read_text())
        self.assertEqual(Path(record["stderr"]).read_text(), "fixture diagnostic\n")

    def test_concurrent_batch_is_refused_before_any_adapter(self):
        batch = self.batch()
        with (batch.directory / "lock").open("a+") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(BATCH.Refused, "still running"):
                batch.run()
        self.assertEqual(batch.calls, [])


if __name__ == "__main__":
    unittest.main()
