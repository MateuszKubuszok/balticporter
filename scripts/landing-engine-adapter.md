# Engine adapter

`landing-engine-adapter.py` implements the engine side of the landing controller's
version 1 adapter protocol. It runs no consumer-specific commands. The controller
owns allowed signer verification across the entire commit range, dependency repins,
the required consumer batch proof, remote CI, publication and branch updates.

Invoke it with one operation argument (`describe`, `gate` or `publish-local`), one
JSON request on standard input, and read exactly one JSON response on standard
output. Any nonzero exit blocks the landing. Diagnostics go to standard error;
command output and arguments are retained under the supplied `artifacts_dir` in a
unique attempt directory. `repin` is unsupported because this adapter owns no
consumer dependency pins.

The common request has these fields:

```json
{
  "schema_version": 1,
  "checkout": "/absolute/engine-checkout",
  "head": "0123456789abcdef0123456789abcdef01234567",
  "version": "0123456789abcdef0123456789abcdef01234567-SNAPSHOT",
  "dependencies": {},
  "mode": "local",
  "artifacts_dir": "/absolute/landing-run/engine-evidence",
  "ivy_home": "/absolute/private-engine-ivy",
  "sdkman_launcher": ["/absolute/engine-checkout/scripts/sbt-sdkman.sh"]
}
```

`sdkman_launcher` is a trusted executable argument prefix. For explicit Ivy homes,
the adapter appends `--ivy-home`, that absolute path, the checkout and one sbt
command string; the supplied launcher selects the installed
SDKMAN Java pin. The engine requires `.sdkmanrc` to select `22.0.2-graalce`.
In the configured owned isolated checkout it first shuts down any surviving sbt
server through the launcher, then starts its own server with the selected JDK and
Ivy home. It always attempts final `shutdown` through the same launcher, including when
tests or publication fail. A shutdown failure prevents a successful result.

`gate` verifies a clean exact committed HEAD and its OpenPGP signature, then runs
the aggregate `testFull`. Session settings select the exact full HEAD plus
`-SNAPSHOT` at build scope and for every project's `version`: the plugin's project-level
GitVersioning settings otherwise shadow a `ThisBuild / version` override. They also
limit forked test groups to one and cap test fork heaps at 2 GiB.
The heap option appends at `ThisBuild / Test / javaOptions`, preserving project-specific
test JVM properties such as the corpus fixture's `balticporter.root`.
The server heap remains the preconfigured `.jvmopts` value. Local mode then runs
explicit aggregate task `root/publishLocal`; central mode does not publish locally. This
names the actual root project and bypasses any same-name command alias. Both modes
recheck the committed source after building. Gate platform evidence is `jvm` for
the engine; consumer platform coverage belongs to the separate batch proof.
`publish-local` performs publication
and signature/source checks without claiming that tests ran, and requires local
mode.

Local operations require an explicit private Ivy home. The SDKMAN launcher passes
it to the fresh JVM through its documented `--ivy-home` option. This path cannot
contain whitespace, quotes or backslashes because the thin client forwards the
JVM property as arguments. Existing Ivy properties and repository overrides in
`.jvmopts` are refused; the wrapper also rejects ambient or `.sbtopts` Ivy
properties. The caller supplies no environment-variable prefix. The adapter never
edits source, `.jvmopts`, SDKMAN configuration, the user's Ivy home or a Maven
repository. No tracked configuration change is needed to select the private home.
Use this checkout and private
repository exclusively during proof. Never configure another owner's checkout:
pre-start shutdown intentionally stops the server of the configured isolated clone.

The required artifact list comes from the actual successful aggregate publication,
including resolved Scala and platform suffixes. Every newly published POM must
have the exact requested version and a nonempty primary JAR. Every changed primary
JAR must have its matching POM, and same-version POM dependencies must all appear
in the publication. Empty or partial publication, unexpected versions, unsupported
packaging and escaping paths fail closed. No downstream module names or guessed
cross-build suffixes appear in the adapter. This contract supports the engine's
Maven POM/primary-JAR publications; additional publication layouts would need an
explicit implementation and coverage.

`gate` returns `evidence.local_publication` in local mode. Its contents are the same
as the standalone publication response:

```json
{
  "schema_version": 1,
  "success": true,
  "head": "0123456789abcdef0123456789abcdef01234567",
  "version": "0123456789abcdef0123456789abcdef01234567-SNAPSHOT",
  "ivy_home": "/absolute/private-engine-ivy",
  "command_log": "/absolute/landing-run/engine-evidence/engine-attempt/engine-commands.jsonl",
  "artifacts": [
    {
      "group": "example.build",
      "artifact": "example-runtime_native0.5_3",
      "version": "0123456789abcdef0123456789abcdef01234567-SNAPSHOT",
      "pom": "/absolute/private-engine-ivy/local/example.build/example-runtime_native0.5_3/0123456789abcdef0123456789abcdef01234567-SNAPSHOT/poms/example-runtime_native0.5_3.pom",
      "jar": "/absolute/private-engine-ivy/local/example.build/example-runtime_native0.5_3/0123456789abcdef0123456789abcdef01234567-SNAPSHOT/jars/example-runtime_native0.5_3.jar",
      "pom_sha256": "content digest",
      "jar_sha256": "content digest"
    }
  ]
}
```

The private repository gets an ownership marker binding its canonical path, the
checkout and the stable `artifacts_dir`. Before any build on a retry, only exact
target-version directories from a previously owned attempt are renamed into a
unique archive within that private home. Other versions remain in place. Nothing
is deleted. Interrupted or failed publication remains available for inspection;
the next attempt publishes into an empty target namespace, so stale modules cannot
inflate the artifact list. Foreign unmarked target snapshots, changed ownership
and symlinked namespaces are refused. A cached passed controller gate should not
be rerun unless its proof was invalidated.

An engine gate result proves the engine only. It does not claim that consumers
were tested. The controller must require its separate trusted `batch_proof` after
all signed consumer repins and before pushing the engine. That proof must bind
every captured consumer and its required platforms to these exact publications.
The returned coordinates support later snapshot repository verification; a local
publication alone does not establish that a remote snapshot exists.

Run the mock checks with `python3 scripts/tests/landing-engine-adapter-test.py`.
They exercise protocol and failure boundaries without a JVM, network connection
or signing agent. A real SDKMAN/sbt publication run remains an integration check;
mock results cannot substitute for it.
