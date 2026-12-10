# Baltic Porter

A deterministic engine for porting Java libraries to Scala 3.

Baltic Porter reads a Java code base, builds a typed model of it, applies a pipeline of translation
rules and writes Scala 3 sources that compile on the JVM, Scala.js and Scala Native. It is a
*framework for porting*, not a one-off converter: the same engine, configured per library, is rerun
whenever the upstream project or the rules change, and the generated code is a build product — never
edited, never committed.

It exists because hand ports rot. [SGE](https://github.com/kubuszok/sge) (libGDX),
[SSG](https://github.com/kubuszok/ssg) (flexmark, Liqp and friends) and
[lls](https://github.com/kubuszok/lls) were first ported by hand; they are now generated from the
upstream sources on every build.

> **Status:** pre-release. Snapshots are published for every commit on `master`; there is no
> stable release and the configuration format still moves.

## What it does

- **Translates semantics, not syntax.** Java constructs that compile to *different* Scala behaviour
  are handled deliberately: `==` on references, `x++` as a value, `break`/`continue` and labelled
  jumps, `switch` fall-through and fall-out, `try`-with-resources, class initialisers, varargs,
  compound assignment at side-effecting lvalues, records, reified casts over retyped collections.
  The full catalogue lives in `balticporter.catalog.Differences`.
- **Separates universal rules from library policy.** Facts about Java and Scala live in the engine.
  Reusable mechanisms (renames, collection retargeting, nullability, opaque types, bean properties,
  context threading, …) are phases that take their policy as a value. Knowledge about one library is
  that library's configuration — the engine never names a ported library.
- **Ports modules that depend on each other.** A dependent port inherits its base's published
  surface instead of restating it, and disagreements are reported as findings.
- **Explains itself.** Every decision is recorded per declaration (`decisions.tsv`) and written
  next to the generated member as a `/* porter: … */` note; errors in generated code are attributed
  back to the member and the rule that produced it.
- **Refuses loudly.** What it cannot translate faithfully is counted and reported, not guessed.
- **Keeps the licence trail.** Every generated file carries a header naming the upstream project,
  commit and licence, and the upstream notice files are copied next to the output.
- **Ports tests too.** JUnit suites are converted to MUnit, including per-test instance state,
  `@Before`, expected exceptions and rules.

Besides the Java frontend (built on [Spoon](https://spoon.gforge.inria.fr/)) there are experimental
TypeScript and Dart frontends.

## Quick start

Artifacts are published to Maven Central's snapshot repository under `com.kubuszok`, versioned by
commit: `<40-character commit hash>-SNAPSHOT`.

```scala
resolvers += "Central Portal Snapshots" at "https://central.sonatype.com/repository/maven-snapshots"
libraryDependencies += "com.kubuszok" %% "balticporter-engine" % "<commit>-SNAPSHOT"
```

Describe the port in a `.conf` file (paths resolve against the file itself):

```hocon
label = "mylib"

input {
  sourceRoot    = "upstream/src/main/java"
  classpathFile = "target/mylib-classpath.txt"   # the upstream library's own dependencies
}

output {
  portRoot  = "target/port"
  sourceSet = "main"
}

manifest {
  name    = "mylib"
  governs = ["com.example.mylib"]
  packageRenames { "com.example.mylib" = "mylib" }
}
```

and run it:

```scala
balticporter.runner.PortConfig.load(java.nio.file.Path.of("mylib.conf"), Nil).execute()
```

The Scala sources land in `target/port/src_managed/main/scala`, and a report directory next to them
holds what the run decided, what it refused and what it could not resolve. Wire the call into an sbt
`sourceGenerator` to regenerate on every build — that is how SGE, SSG and lls use it
(`project/BalticPorterGen.scala` in each).

## Modules

| module | what it is |
|---|---|
| `balticporter-api` | the typed intermediate representation, manifests, the catalogue of Java/Scala differences |
| `balticporter-frontend-spoon` | Java sources → the model |
| `balticporter-engine` | translation phases, checks, the Scala emitter, the run and its reports |
| `balticporter-runtime` | the small support library generated code may depend on (JVM, Scala.js, Scala Native) |
| `balticporter-testkit` | helpers for testing a translation rule against inline Java |
| `balticporter-corpus` | the porting programs this repository measures the engine against (libGDX's extensions, liqp, flexmark), with the files they inject; a consumer's own port lives in its own repository (sge's `sge-port/`, lls's `lls-port/`) and depends on the engine alone |
| `balticporter-frontend-ts`, `balticporter-frontend-dart` | experimental non-Java frontends |

## Working on a port with Claude Code

The `baltic-porter` plugin, published in the `kubuszok` marketplace
([kubuszok/agent-skills](https://github.com/kubuszok/agent-skills)), gives an agent working in a
*consuming* repository the procedures it needs (how generation is wired, tracing a generated defect
back to the rule that produced it, bumping the pinned engine version, the local gate before a push)
and guard hooks for the mistakes that cost the most time. Install it with
`/plugin marketplace add kubuszok/agent-skills` and `/plugin install baltic-porter@kubuszok`, or
enable it for everyone in the consumer's `.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": { "kubuszok": { "source": { "source": "github", "repo": "kubuszok/agent-skills" } } },
  "enabledPlugins": { "baltic-porter@kubuszok": true }
}
```

## Building

sbt 2, JDK 22. With SDKMAN and the Java version pinned in `.sdkmanrc` installed, run every module's
full suite with:

```bash
scripts/sbt-sdkman.sh . testFull
```

The wrapper reads the checkout's explicit Java pin and accepts one quoted sbt command string,
such as `'compile; testFull'`. Build options belong in `.jvmopts`. Existing sbt servers retain the
JDK used at startup: stop a server you own with `scripts/sbt-sdkman.sh . shutdown` before changing
that checkout's Java pin.

For isolated local publications, add `--ivy-home /absolute/private-ivy` before the checkout
argument. The Ivy directory must contain no whitespace, quotes or backslashes because sbt's thin
client reparses JVM options. Stop an owned server before changing its Ivy home.

## Licence

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE). Generated code is a derivative of
the sources it was generated from and keeps *their* licence.
