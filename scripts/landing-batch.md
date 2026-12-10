# Private consumer batch proof

`landing-batch.py` is the real local batch command used before an engine push.
It verifies private publication receipts, calls repository-owned consumer adapters
in dependency order, and returns proof for every captured repository. It contains
no downstream repository names, module lists, platform defaults or build commands.
The adapters own SDKMAN selection, actual checks, publication and server shutdown.
The controller owns signed commit ranges, repins, remote CI and remote effects.
The helper never edits original source checkouts or supplies caller environment
prefixes. SDKMAN launchers select explicit private homes through `--ivy-home`;
those paths cannot contain whitespace, quotes or backslashes.

Configure the controller's engine `batch_proof` as an explicit executable argument
array, for example `["python3", "/absolute/repository/scripts/landing-batch.py"]`.
The helper takes no operation argument. It reads one version 1 JSON request from
standard input and writes one JSON response to standard output. Nonzero exit or
`success: false` blocks the landing. Central mode is unsupported and refused;
this local proof does not claim that remote snapshots or central-only gates pass.

The request extends the common engine adapter request with:

- `engine_id`: the ID of the one captured engine.
- `engine_gate`: the full already-passed local engine gate, including JVM platform
  evidence and `evidence.local_publication` from the engine adapter.
- `repositories`: an object keyed by every captured repository ID.

Each repository value supplies `kind`, `checkout`, full `head` and `tree`, exact
captured `version`, `dependencies`, `required_platforms`, `adapter` argument array,
`adapter_options`, `sdkman_launcher`, `ivy_home`, `artifacts_dir`, captured `inputs`
(absolute file paths mapped to SHA256 hashes), and captured `submodules` text.
The engine has no upstream dependencies. Each dependency entry includes that
node's captured `head` and `version`, and its captured `artifacts` list when
available. Consumer versions are build-derived captured values; the helper does
not replace them with engine-style HEAD snapshots.

A provider may also supply `local_publication` from the controller's bootstrap
publication phase. This allows its published build plugin to load a dependent's
meta-build before that dependent can be repinned or queried for its version.
The batch validates this receipt before invoking consumers, runs the provider's
actual local gate, then revalidates and reuses the publication. It does not
republish a verified bootstrap receipt. Without one, it runs `publish-local` after
that provider's local gate. Leaf consumers need no publication.

Before adapter calls, the helper verifies all captured checkouts are clean and
match their HEAD, tree, submodules and declared toolchain/adapter file hashes.
It refuses unfinished Git operations. It repeats these checks after adapter
calls and before reporting success, so a gate that edits committed source cannot
pass the batch. The controller must already have verified authorized OpenPGP
signatures across every captured commit range; a receipt is not a substitute for
that controller check.

Publication receipts require version 1, `success: true`, exact captured `head`
and `version`, a matching canonical private `ivy_home`, and nonempty structured
artifacts. Each artifact supplies `group`, `artifact`, `version`, canonical `pom`
and `jar` paths, plus `pom_sha256` and `jar_sha256`. Files must be nonempty,
unaliased, inside the expected private Ivy coordinate directory, match both
hashes, and have matching POM coordinates. Default user Ivy homes, foreign paths,
symlinks, duplicate coordinates, stale versions and missing files fail closed.
The passed engine publication list is returned unchanged.

For each consumer, the helper invokes `adapter + ["gate"]` with the common JSON
request and `mode: "local"`. Every direct dependency receives the actual verified
upstream publication artifacts. The selected consumer Ivy home must match its
upstream publication homes; this protocol does not claim support for multiple
private repository resolver overlays. Gate responses must confirm version 1,
success, the exact captured HEAD, local mode and all configured required platforms.
No dependent gate runs after a failed upstream gate or publication.

The response has this shape:

```json
{
  "schema_version": 1,
  "success": true,
  "repositories": {
    "captured-node-id": {
      "head": "captured full SHA",
      "tree": "captured full tree SHA",
      "version": "captured snapshot version",
      "dependencies": {},
      "adapter_dependencies": {},
      "platforms": ["explicit proven platform"],
      "local_publication": {"schema_version": 1, "success": true, "artifacts": []}
    }
  },
  "evidence": {"checkpoint": "absolute state path", "commands": "absolute log path"}
}
```

The abbreviated publication above represents the full nonempty verified receipt.
`dependencies` exactly preserves the captured request. `adapter_dependencies`
records the enriched dependencies actually sent to the adapter; the controller
binds these artifacts to the upstream proof. `local_publication` is present for
the engine and provider consumers. Platform coverage comes from actual gate
responses, not from copying the requested platform list into production proof.

Checkpoints live under `artifacts_dir/batch-proof`. A request digest binds the
entire graph, identities, configuration and engine receipt. Every attempt retains
separate command stdout, stderr and argv logs. Passed steps are reused only after
identity and publication hashes are checked again. A changed graph requires a
fresh plan; existing evidence is preserved. A file lock excludes concurrent
helpers and is inherited by adapter subprocesses, preventing an interrupted
parent from immediately starting another adapter while the previous child lives.

Interrupted or failed gate steps rerun. Publication adapters must reconcile their
own durable complete receipts after a response is lost, or preserve and recover
their own partially published attempts. The helper does not invent a receipt,
delete artifacts or bypass an adapter's refusal. Unknown partial publication stays
blocked if that adapter has no safe recovery path. Adapter-owned shutdown still
applies when a helper or gate fails.

Run `python3 scripts/tests/landing-batch-test.py` for isolated tests, including
real JSON subprocess boundaries. These fixtures use no JVM, network connection
or signing key. Actual prepared consumer checkouts must still run their full
configured gates before this command can produce production proof.
