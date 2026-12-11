# Resuming a verified landing

`scripts/landing.py` handles an explicitly configured dependency graph without an LLM.
It records full commit identities and resumable evidence, then publishes exactly the
signed head that passed the gates. Build and policy decisions belong to repository-owned
adapters. The controller does not guess sibling checkouts, artifact pins or build aliases.

Python 3.9+, git, GPG and authenticated `gh` are required. Each checkout must be clean,
including nonignored untracked files, with no pending git operation. Configure its normal
OpenPGP signing key; unsigned fallback and automatic history rewriting are unsupported.

```sh
python3 -B scripts/landing.py plan /absolute/batch.json \
  --run-dir .balticporter/landing/batch --until framework:gate
python3 -B scripts/landing.py status .balticporter/landing/batch
python3 -B scripts/landing.py resume .balticporter/landing/batch
```

`--until` names an exact `node-id:phase` and records the maximum authorized action. The
default is the first engine gate. Resume may stop earlier, but cannot expand that boundary.
A pilot configured through its `gate` phase stops before any push. Create a new reviewed
plan to authorize a later boundary. Planning writes only ignored checkpoint files and
reads repository identities. Build-loaded consumer versions remain explicitly unresolved
until the ordered `version` phase after prerequisite private publication and signed repin.

The ordered phases are:

1. Engine `gate`: engine checks and private publication through its adapter.
2. Consumer `repin`, in dependency order: edit only declared pins, verify the adapter's
   postcondition and make one signed commit. Its `version` phase then captures the actual
   build-derived artifact version; unresolved versions cannot reach publication/proof. A
   provider consumer then runs `local-publish` before its dependent's repin/version probe,
   so the dependent meta-build can load the newly pinned policy artifact. This private
   bootstrap publication is not a source gate; the complete batch proof remains mandatory.
3. Engine `batch-proof`: a mandatory repository-owned command verifies the whole local
   chain against those captured commits. It must report every node's platform coverage
   and private publication for each upstream provider.
4. Engine `push`, `pr`, `ci`, `land`, `publish`, `snapshot`: push the captured head to a
   feature branch, create/reuse its upstream PR, prove exact-head PR CI, then fast-forward
   upstream base to the unchanged signed head. Only after landing may the upstream-base
   publish workflow and exact-version POM proof pass.
5. Consumers in dependency order: `gate` in Central mode, `push`, `pr`, `ci`, `land`;
   providers with configured artifacts also run `publish` and `snapshot` before their
   dependents proceed.

The engine adapter's own successful build is not a consumer batch proof. Missing commands,
adapters, platform coverage, publication metadata or version contracts fail closed.
`scripts/landing-batch.py` supplies the generic local-chain helper; each consumer still
needs its own implemented adapter. A configuration that names an absent adapter does not
constitute an executable production landing recipe.

## Explicit configuration

Configuration has `schema_version: 1` and a `repositories` list. IDs are arbitrary and
dependencies name those IDs. One engine is supported per run; multiple engine publications
require separate runs. Each repository entry requires:

| Field | Meaning |
|---|---|
| `id`, `kind` | Unique ID; `engine` or `consumer` |
| `path`, `origin`, `github` | Absolute isolated checkout, exact origin URL, GitHub owner/repository |
| `base`, `branch` | Destination base branch; engine or consumer PR feature branch |
| `allowed_signers` | Allowed OpenPGP primary-key fingerprints |
| `required_platforms` | Explicit platform coverage, e.g. `jvm`, `js`, `native` |
| `ci_workflows`, `required_checks` | Workflow IDs/filenames and nonempty required check/context names |
| `adapter` | Trusted executable argument array; a consumer requires this |
| `sdkman_launcher` | Trusted argument prefix for the checkout-aware SDKMAN launcher |
| `ivy_home`, `central_ivy_home` | Shared local proof repository; optional distinct final Central-mode home |
| `inputs` | Additional absolute or checkout-relative files that affect verification |

`branch` must differ from `base`. Every repository, including the engine, uses feature
push → upstream PR → PR CI → signed fast-forward landing; a successful feature push
never authorizes moving the base. The PR phase may record a draft, but CI proof and
landing require explicit `isDraft: false`, consistent with the authoritative REST draft
flag. Mark a PR ready externally after its prerequisites pass; the controller never
promotes a draft. Both CI and landing recheck the PR's exact source
repository, owner, branch and head. CI workflow evidence must be a `pull_request` run
associated with that PR; publication evidence must be a `push` run on upstream `base`.
The authoritative REST PR response supplies source/base repository numeric IDs, which
are captured and rechecked with names, branches and SHA. CI runs must match those IDs
and names. GitHub sometimes returns an empty `pull_requests` list for fork runs; this
absence is accepted only for an explicitly configured fork whose other exact identities
match the rechecked PR. A nonempty association naming another PR cannot supply proof.
Any supplied association head/base SHA, branch, repository ID or full name must also
match the captured identities. Missing optional association fields are accepted;
GitHub's repository `id`/`url`/`name` shape does not require `full_name`.

Optional `source_github` and `source_origin` select a pre-existing, explicitly trusted
feature-source fork. Configure both or neither. `source_github` is the exact
`owner/repository`; `source_origin` must be its matching GitHub HTTPS or SSH URL.
With neither field the source is the upstream `github`/`origin`. For example:

```json
{
  "source_github": "personal/framework",
  "source_origin": "https://github.com/personal/framework.git"
}
```

Only feature refs are pushed to this source. PR creation targets upstream `github` and
uses `personal:branch` for a fork; only signed `land` pushes to upstream `origin`/`base`.
Arbitrary fork PRs, mismatched source names/URLs, moved source refs, and source-config
changes refuse. Fork creation and repository-rule administration remain external setup.
The controller never bypasses rules or rewrites history to create a branch. If a normal
feature push is rejected, it stops with evidence and leaves the upstream base unchanged.

An engine additionally requires `batch_proof` argv, `publish_workflow`, and an HTTPS
`snapshot_repository`. Its adapter discovers published coordinates from actual private
publication metadata. Its version must be the full committed engine SHA plus `-SNAPSHOT`.
An explicit `gate` argv with configured `artifacts` is also supported for a repository
that already owns equivalent gate/publication machinery; the mandatory batch proof still
applies and must supply verified publication receipts.

Consumers declare `depends_on`, and `pin_bindings` maps each dependency ID to the artifact
keys understood by that consumer's adapter. Bind every declared dependency explicitly.
Each consumer must provide `version_argv` or an explicit `version_template`; there is no
implicit engine version for a consumer. A normal dynver build should use its own actual
version probe. A version template is appropriate only when it is the real publication
contract; subsequent publication/POM evidence must agree. Consumer providers configure
their `publish_workflow` and `artifacts` coordinate list with HTTPS `repository` URLs.

Example fragments (paths and workflows must match the actual repositories):

```json
{
  "schema_version": 1,
  "repositories": [
    {
      "id": "framework", "kind": "engine",
      "path": "/work/framework", "origin": "git@example:team/framework.git",
      "github": "team/framework", "base": "master", "branch": "master",
      "allowed_signers": ["AUTHORIZED_PRIMARY_FINGERPRINT"],
      "adapter": ["python3", "scripts/landing-engine-adapter.py"],
      "batch_proof": ["python3", "scripts/landing-batch.py"],
      "sdkman_launcher": ["/work/framework/scripts/sbt-sdkman.sh"],
      "ivy_home": "/work/private-batch-ivy",
      "required_platforms": ["jvm"], "ci_workflows": ["ci.yml"],
      "required_checks": ["Test", "Scalafmt check"],
      "publish_workflow": "release.yml",
      "snapshot_repository": "https://central.sonatype.com/repository/maven-snapshots"
    },
    {
      "id": "application", "kind": "consumer",
      "path": "/work/application", "origin": "git@example:team/application.git",
      "github": "team/application", "base": "master", "branch": "adopt-framework",
      "allowed_signers": ["AUTHORIZED_PRIMARY_FINGERPRINT"],
      "depends_on": ["framework"],
      "pin_bindings": {"framework": ["framework-api", "framework-runtime"]},
      "adapter": ["python3", "scripts/landing-adapter.py"],
      "version_argv": ["python3", "scripts/landing-adapter.py", "version"],
      "sdkman_launcher": ["/work/framework/scripts/sbt-sdkman.sh"],
      "ivy_home": "/work/private-batch-ivy",
      "required_platforms": ["jvm", "js", "native"],
      "ci_workflows": ["ci.yml"], "required_checks": ["Build"]
    }
  ]
}
```

Commands are trusted repository-owned argument arrays, never shell strings or `eval`.
`.sdkmanrc`, `.jvmopts`, resolved command executables and `.py`/`.sh` script arguments are
fingerprinted. List other relevant scripts/data in `inputs`. Configuration includes
opaque `adapter_options` for consumer policy; the controller passes them unchanged.
The consumer decides whether and how runtime pins and upstream-library versions align.

## Adapter and batch proof protocol

The controller appends one operation to `adapter` argv. JSON stdin carries
`schema_version: 1`, `checkout`, captured `head` and `version`, `dependencies`, `mode`,
`artifacts_dir`, and configured `sdkman_launcher`, `ivy_home`, `adapter_options`.
Each dependency includes its own captured `head`, actual `version` and publication
`artifacts`; versions need not equal the engine version.

Adapters write exactly one JSON object to stdout; diagnostics go to stderr or evidence
files. Nonzero exit blocks all dependent actions.

* `describe`: current `pins` map and repository-relative `pin_paths`.
* `repin`: request adds exact `pins` and `expected_pins`; adapter changes only declared
  files and reports actual pins. The controller commits and signs; adapters do not commit.
* `gate`: returns `success: true`, exact `head`, matching `mode`, and
  `evidence.platforms` covering all configured platforms. Other evidence remains opaque;
  case totals and suite totals must stay distinct.
* `publish-local`: returns exact `head`, actual `version`, and structured `artifacts`
  including group, artifact, version, POM/JAR paths and digests.

`version_argv` receives minimal JSON with schema, checkout, captured head and configured
SDKMAN/options/local Ivy home, and returns `{ "head": "...", "version": "actual-build-version" }`.
The controller does not derive a consumer dynver version by guessing.

The batch command receives `engine_id`, full passed `engine_gate`, and `repositories`
with every captured head/tree/version/dependency, adapter configuration and input hashes.
It returns `schema_version: 1`, `success: true` and exactly those repository IDs. Each
proof preserves captured `head`, `tree`, `version`, `dependencies`, adds `platforms`, and
provides `local_publication` for the engine and upstream consumer providers. Actual
adapter inputs enriched with earlier provider artifacts are recorded separately as
`adapter_dependencies` and checked against provider publication receipts.

The engine gate uses local mode. The local-chain helper runs consumer gates in local
mode and publishes provider consumers to the same explicit private repository. The
SDKMAN launcher accepts `--ivy-home ABS` before checkout/tasks, so adapters select a
declared repository without editing the committed `.jvmopts` or using caller environment
prefixes. After remote availability is established, consumer final gates use Central
mode and a distinct `central_ivy_home`, defaulting to a private per-run/node directory.
A refusal
because a local artifact shadows Central is a configuration failure, not permission to
fall back silently. Use clean appropriately configured proof checkouts/options; adapters
own that procedure and must shut down each sbt server they start, including failure paths.

## Proof and recovery rules

State, events and per-attempt logs live under the ignored run directory. Checkpoints
record the `pr-before-land-v1` protocol. Older direct-to-base checkpoints are rejected;
create a new plan rather than editing their state to replay them under this sequence. State writes
are atomic; an OS-held lock prevents concurrent resumes of that run. Interrupted actions
inherit that lock in child processes, so controller interruption cannot launch overlapping
work while an adapter remains alive. Interrupted actions
remain `running`, and resume checks their external postcondition before repeating a push,
PR create or signed repin. Provider publication adapters reconcile durable receipts after
checkpoint loss. Signing or conflict failures preserve the checkout. Transient transport
failure stops the action without discarding unrelated passed proofs; demonstrated identity
changes invalidate them.

A source branch deleted by GitHub after landing is accepted only while the controller's
landing is running or passed, its retained log proves its own successful normal base push,
the upstream base is still the exact captured head, and the configured PR is merged at
that head. Both PR APIs confirm the merged head; REST also
confirms the original source/base names and repository IDs. A source branch present at a
different head always invalidates proofs; a missing source branch before landing does too.
Landing reconciliation refreshes
the signed chain, merged PR identity and exact-head PR CI before recording success.
If otherwise exact PR APIs still show an open PR after the owned push, reconciliation
waits with the landing running. Pending post-landing checks also wait; failed checks stop.
GitHub may also remove a merged same-repository workflow run's PR association. Landing
reconciliation accepts an explicitly empty association only when the original passed CI
receipt binds that exact run ID, attempt, workflow ID/path, head, branch and repositories
to the captured PR through its complete original association. The receipt and fingerprint
must still match, the controller's own push must be logged, and merged PR identity is
checked freshly. Fresh workflow success and commit checks remain required. This exception
does not apply before landing or override a nonempty contradictory association.

For a checkpoint produced by an older controller that invalidated passed proofs after a
successful base push followed by automatic source-branch deletion, use the fixed executor:

```sh
python3 -B /path/to/fixed/scripts/landing.py recover-deleted-branch RUN_DIR
python3 -B /path/to/fixed/scripts/landing.py resume RUN_DIR --once
```

Recovery requires the original feature-head failure, an ordered log of the original
base/source heads, successful normal base push, landed base and missing source ref, and
the complete original phase prefix. It checks retained passed receipts against their
events and fingerprints, unchanged configuration/source/toolchain/submodules, authorized
OpenPGP chains, and private POM/JAR hashes. Each landed repository needs an exact merged
PR and fresh PR CI; previously passed publication and snapshot phases are refreshed too.
It archives the original state, events, receipts and logs in `RUN_DIR/recovery-*` before
validation. Validation failure leaves the checkpoint unchanged. Success restores only
previously passed invalidated steps and leaves the failed landing running for ordinary
reconciliation. The validation proof records the fixed executor's SHA-256.
It never changes configuration, authorization, commits, refs, repository settings or remote
actions. The fixed executor may live outside the frozen source checkout; adapters and their
fingerprinted inputs stay at the originally captured revisions.

The configuration, head/tree, captured base, adapter/toolchain inputs, submodules and
dependency versions/artifacts bind the evidence. The batch proof binds the whole graph.
Identity checks run around gates, after waits and immediately before mutation. A moved
base/head or changed input invalidates saved proofs; create a fresh plan after resolving
and revalidating the change. There is no automatic rebase, re-sign, force-push, stash,
branch deletion or worktree cleanup.

CI evidence must match the full head and expected workflows. Missing or pending checks
wait; failed/cancelled/stale checks stop. Same-name check runs and commit statuses remain
separate signals. Skipped/neutral is accepted only through explicit `conditional_checks`.
Publication also requires an exact-head successful workflow and HTTP 200 on literal POM
URLs with matching group/artifact/version. Only a literal POM 404 enables conventional
timestamped-snapshot lookup: metadata must match the full captured version, advertise a
matching primary POM/JAR pair, and lead to an available POM with the original snapshot
coordinates and an available JAR. Metadata/POM URLs, hashes and resolved timestamp value
are retained. Metadata 404 is irrelevant when the literal POM succeeds. Ivy-local
availability or an old green run does not satisfy remote proof.

Engine and consumer landing refresh PR and CI state, verify every new commit's authorized
OpenPGP signature and linear ancestry, and perform a normal push of that unchanged head.
They never invoke a
merge helper that can replay an already-tested commit. A divergent concurrent remote
advance rejects the push; there is no forced update. Closing/commenting on PRs and rebasing
other branches are deliberately separate operations. Only the `land` phase may advance
the captured upstream base; push/PR/CI failures leave it unchanged.

`resume --once` returns exit 3 while awaiting remote results. Otherwise the controller
polls every five minutes, with persisted next-poll/deadline state. Failure exits 1 with
the reason and retained evidence. Run the tests without live GitHub access:

```sh
python3 -B -m unittest discover -s scripts/tests -p test_landing.py -v
```

The tests create disposable local repositories and a disposable OpenPGP key, mock only
remote CI/HTTP and adapter boundaries, and verify real signed pushes to temporary bare
repositories. They require a runtime that permits GPG agent sockets; they never use the
user's signing key or production remotes. The three-repository integration case executes
the actual batch helper through JSON subprocesses, validates real temporary POM/JAR
receipts, and resumes after both provider publication and fork feature-push checkpoint loss.
Additional cases prove engine CI failure cannot move upstream, fork/source mismatch and
moved-head refusal, legacy-checkpoint rejection, and interrupted signed landing recovery.
