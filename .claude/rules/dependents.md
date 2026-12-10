---
paths:
  - "balticporter/corpus/**"
  - "ported/**"
  - "**/PortMap*.scala"
  - "**/ManifestAgreement*.scala"
---

# Dependent modules, the corpus, and the reference port

Detail for `CLAUDE.md` §1.5, §2, §2.1 and §3.5.

## §1.5 — a dependent inherits the shared surface

- A port may also be a `.conf`; the config path CONSTRUCTS the same values
  through the same constructors, `base = "…"` IS `extendedBy`, and anything config cannot hold
  arrives only as `ServiceLoader`-discovered code, never a string that is secretly code.
- **`targets` is not-inherited with a ONE-DIRECTIONAL constraint.** Fewer platforms asks fewer
  questions; MORE is a port that cannot be built. Because a dependent's program contains its base,
  every per-site report and rewrite filters by structural ownership, so a widening that only the
  dependent asked for would otherwise be attributed to the base too.
  `ManifestAgreement.Kind.TargetWidening` is fatal; the escape hatch is to widen the BASE. The
  default (all three platforms) makes a widening BY OMISSION the shape the rule meets first. The
  all-platform default is the reference ports' stated intent: a module is
  JVM-only ONLY where its whole point is a JVM facility; native bindings go via `java.lang.foreign`
  beside Scala Native bindings, never JNI; narrowing carries its reason; a `Verdict.Depend` is
  answered by `PortManifest.dependencies` (`scala-java-time`, `scala-java-locales`) — one portability
  rule list cannot fit both Scala.js and Scala Native, so rules carry their own target set, and a
  declared dependency answers a missing API rather than a rewrite — and
  `accept-jvm-only` refusing with the targets-contradiction is the feature working: that remedy can
  never apply because no portability rule asks about the JVM.
- **`inject`**: the DROP binds every module that sees the type; the INJECTION is a build artefact
  exactly one module ships, or a dependent emits a second definition of the same FQN. Every "is this
  replaced?" check holds a module to its OWN drops.
- **A replacement whose ANSWER differs per platform is a `platformDirs` row, not a wider refusal.**
  Keep ONE call site in the shared `inject` row and let each row ship a small object at the same FQN:
  liqp's bean read (jackson's `Inspectable`/EAGER path) is java's own answer on the JVM and an
  `UnsupportedOperationException` on the two rows that cannot ask an object what members it has —
  33 declared failures to 0, with the refusal still there for the rows that own it. Two rows may name
  the same directory when their answer is the same. The `.conf` key takes ROW names (`jvm`, `js`,
  `native` — `PortManifest.PlatformRows`, spelled as the build spells a row DIRECTORY) and not target
  names, because a row nobody compiles is a tree nothing reads; an unknown key is refused at load.
  A type named in the SHARED row must exist on every platform — `java.util.Calendar` is not in the
  Scala.js javalib, and naming it there costs a `portability(injected)` row for a case the port's own
  service provider already answers.
- **An upstream that ships TWO java sources for one class (core + a platform emulation) is a
  `rowSources` row, not two hand-written copies** (reusable mechanism, per-port policy): the row's
  file shadows the main one in a second translation of the same program with the same phases, the
  type goes to `src_managed/<row>/scala` for every targeted row and never to `main`, and the emitted
  surfaces must agree WHERE SHARED CODE CAN SEE THEM — a differing public/protected member, a
  package-private one a main file outside the shadowed set references, extends or overrides (read
  from the TIR's resolved references, the site named), a type the main file does not declare, or
  an undeclared row is a fatal `row-source` finding; a java-`private` member (even emitter-widened)
  and a package-private one only the shadowed files use may differ, and constructors compare as a
  SET, never by which is primary (a libGDX core/GWT async pair: 5 refusals -> 0). Tests, injected
  and hand-written code are not read for references (engine limit). It is NOT a licence to shadow a class whose emulation needs context the java class does
  not take (see the row-shadowing dead end in `phases.md`). Not inherited, like `platformDirs`.
- **Emission identity is (`portRoot`, `sourceSet`)**; `PortRun` opens with an unconditional
  `wipe(emitDir)`, so a second run at the same pair DELETES the first. N maven modules under one
  package root are ONE port with a glob list. A batch is a SCOPE edit (one glob, one denominator
  name), never a new port; a needed THIRD tree gets its own port root with DISJOINT packages,
  compiled beside the base. Measured: 29 extension modules as ONE dependent at 0 errors, `manifest`
  and `base-surface` 0 over 458 shared types.
- **A synthesising phase writes a minted unit only in the module that owns the declarations it was
  synthesised FOR** (`RunScope`); a unit a phase mints has no source origin, so without an explicit
  owner every module in the pipeline would emit it — a dependent's model contains its base's units,
  so otherwise every module in the chain writes the same FQN with no `Origin` to classify — 24 errors
  over six dependent lanes with six suites stopped while the base read 0.
- **`surface` composes only where the PHASE says how** (`MergeablePolicy`, `surfaceFold`, at the
  base's pipeline position): a `Map` of independent keys unions, an ordered list
  and a first-match table do not, a `RuleScope` composes one way for `Only` and the other for
  `Everywhere`. Undeclared keeps two instances and a fatal `SurfaceDivergence`. Same key, different
  value is reported with the phase's own sentence. A merged phase sits at the BASE's position; an
  unmerged dependent phase lands at the END, and a `runsBefore` written from there POSTPONES the
  phase it names past every unconstrained phase — `context-seam 42 -> 41` with zero bytes changed
  and the new phase SKIPPED, because `type-redirect` slid past `globals->implicits`. State the
  POSITION by an EMPTY base instance first; declare no edge the phase does not need. The fold runs on
  `policyChain` only, or the base's published map is `BaseMapStale`.
- **`SurfaceIntrusion`**: a subject inside a base's `governs` claim that the base neither drops nor
  declares is fatal; the allowed case is "nothing stands at that name" — a drop WITH an injection
  ships a file. Screen the WHOLE of a mergeable phase's `subjects`, not what a merge added. Whether a
  dependent's policy key edits the base is decided by what the base actually EMITS (its PUBLISHED
  PORT MAP), never by whether the name falls inside the base's claimed package (its `governs` claim)
  — a test source set lives in the same package, and 3 fatal findings hit one `dropMethods` entry
  naming the dependent's own test class. A parameterised phase configured in a base manifest composes
  with a dependent's instance through a declared merge; without one, two instances are a fatal
  surface divergence — measured on libGDX's first `TypeRedirectTransform`.
- **A dependent's phase RUNS OVER ITS BASE** and re-points types inside base signatures, with no
  diff and no compile error anywhere; only the base's PUBLISHED MAP compared against this run's
  derivation sees it. So the `RuleScope` goes on the ENTRY — because retyping inside base
  declarations changes what the run derives and makes it disagree with the base's published surface
  (one FATAL `base-surface` at 0 errors).
- **A replacement for an INHERITED drop is inherited with it, whatever its scope** (engine
  mechanism, (b)): a `retarget` or `type-redirect` entry whose source a BASE manifest drops
  (`RunScope.inheritedDrops`) also reaches every declaration THIS run emits — over that entry
  alone, the rest of the phase keeps the base's scope. Scoped to the base's package, a dependent's
  field of the dropped type was emitted under the dropped name, which nothing declares (over 100
  `E008` in one extension).
- **A DERIVED surface escapes the merge contract at an EQUAL fingerprint.** `BeanCollapse` nominates
  a pair and derives the shape from the run's descendants, override closure and writes; one subclass
  in the dependent flips `Refuse`, emitting `def getW()` where the base emitted `var w`. Publish the
  derived shape (`Surface.MemberShape.form`, STATED, never inferred from an absent row) and compare as
  a fatal `base-surface` finding, only where the base's map has a row for the OWNER TYPE.
- A merge is needed for an INSTANCE count, not a policy count: ask first *does any dependent
  CONSTRUCT this phase?* — one grep over the ports.
- **A dependent's reference the base cannot answer is a `port-map` row at the DEPENDENT's site, before
  scalac** (engine, (a)): `DroppedType`/`DroppedMember` for what the map records `Dropped`,
  `UnpublishedType` for a java type in a package the base publishes that its map never names (outside
  the base's source set: freetype's `SharedLibraryLoader`), `UnpublishedMember` for a member of a type
  the base emits that has no row. Sites are filtered to the units THIS run emits (`RunScope`): the
  dependent's model holds the base's java, and its own `Array(Class)` calls were reported as the
  dependent's (7 rows per extension). The fix is port policy: redirect, rewrite, or replace.
- `PortMapTransform.followMemberRenames` reads the base's `upstream`/`emitted` member rows and
  `form=parenless`, matches by upstream FQN through the package rename map, and applies the same
  rename via `MemberRenamer` — a dependent re-detects bean-property and nullary-method pairs over the
  whole program, base included, so it must follow the base's published renames rather than its own
  re-detection. A `MethodBodyTransform` body is verbatim text and uses the
  base's emitted accessor names; adapt it when the base's surface changes. Overloads share one
  `fullName`, so each symbol takes the row ITS OWN parameter list (else arity) selects
  (`PortMapTransform.rowOf`): renamed by bare name, `getEdges(V)` followed `getEdges()` to `edges`
  in a dependent's test tree while the base kept it (2 `does not take parameters`). A dependent's
  OVERRIDE of a renamed base member follows it through the PRE-rename override graph (after the
  rename the edge no longer matches by name): an implementor kept `cpy` beside the base's `copy`
  (`needs to be abstract`). Kind (a).
- **A dependent's derived policy is its bases' PUBLISHED rows PLUS its own** (engine mechanism,
  (b)): a frozen file or a reference derivation of its own ADDS to the bases' `derived-policy.tsv`,
  never replaces it — replaced, every base spelling vanished at the dependent's calls (`getWidth()`
  where the base emits `width`, `Int` where it emits an opaque). An own row naming a BASE member
  that the base did not publish identically is refused, the base's spelling binds, and it is a
  non-fatal `DerivedIntrusion` manifest finding (port policy: drop the row, or move it to the base).
- The follow renames a SYMBOL, so it reaches every call of it: a call on a receiver a dependent's
  SCOPED `type-redirect` moved must hold a TWIN under the target type (the redirect mints it), or the
  base's `isEmpty -> empty` lands on a `BitSet` (engine mechanism, (b)). The target's arity is the
  port's `externalParenless`. A SCOPED redirect's `memberRenames` rename only declarations the
  scope admits — renaming the whole component reached the base's own `Bits.get` and every call on a
  receiver the scope left on `Bits`, which then named a member the base does not have; a held-back
  member keeps java's name, its TWIN takes the new one, an in-scope override of it is refused and
  counted, and a receiver whose declaration returns a type variable (`masks.get(k)`) moves exactly
  when the declaration it reads through does (sge-ecs: 0 lines moved). Kind (b), the scope is policy.
  A dependent's `call-site-substitution` keyed on a base member needs a
  `scoped` entry outside the base's claim, or it is a fatal intrusion (policy, (b)). Outside means
  outside what the base's PUBLISHED MAP emits, not its `governs` claim: gdx-tools sits inside
  libGDX core's `com.badlogic.gdx` claim, and its entry scoped to `com.badlogic.gdx.tools`, where core
  emits nothing, was fatal (1 intrusion -> 0; without a map the screen still refuses). Kind (a).
- The follow picks a row's symbol by its ARITY, never by falling back to an overload of another
  known arity: a dependent's own getter detection may already have renamed the base's `getRegion()`,
  and the `getRegion(int)` still under the old name was taken for it and then refused by its own
  signature (textra `Font`, 2 E008). Kind (a).
- A SUBSTITUTED type's member rows are followed like any other, because the base publishes them at
  the names its REPLACEMENT file declares (`PortMap.withReplacementNames`): a planned rename the file
  did not make is published at the upstream name. Skipping them all left `Skin.dispose()` and
  `Pixmap.dispose()` in visui where the base ships `close()` (2 E008). Kind (a).
- A published member's UPSTREAM name comes from the renamed member's own kind and arity: keyed by the
  new name alone, `getAlign() -> align` relabelled the setter `align(int)` as `getAlign(Align)`, and a
  dependent could not find the base's opaque formal (visui `Alignment#apply`, 1 E007). Kind (a).
- Primary-constructor decisions are whole-program, and a dependent's program differs from its base's
  (it contains more), so for a base class the dependent must adopt the base's PUBLISHED constructor
  decision rather than re-deriving its own.
- A dependent's locally derived primary constructor can differ from the base's published one where
  the base minted opaque types; the dependent follows the base's published one, and the difference by
  itself is not fatal.

## §2 — adding a library to the corpus

1. Make it compile — this is where the engine's gaps surface.
2. Test-compile it, then port and run its tests. Compiling is not passing (§3).
3. Run the Auditor (§4), by the user, over the new specialisations and the shared code.

Each library moves rules (c) → (b) → (a). A rule surviving three libraries unchanged is probably
universal; one needing a new parameter per library is a (b); one that cannot be shared is a (c) and
is named as such. Add the library's identifying strings, and its DEPENDENCIES', to the §1 grep
(`PlatformLint` carried `liquid.parser.`, `ua.co.k.` and jackson; `SpoonFrontend` hard-coded
`com.fasterxml.jackson.`).

## §2.1 — a port is named for its destination

`ported/<id>` takes the reference port's own module id (`../sge/build.sbt`, `../ssg/build.sbt`):
libGDX core is `ported/sge`, Ashley `ported/sge-ecs`, liqp `ported/ssg-liquid`. `label` is written as
`module=` into `port-map.tsv`, `PortManifest.name` is what `baseChain` matches, and
`PortMapTransform.forBases(…)` names it a third time; all three agree or a dependent finds no base
map and says so quietly. The `port-report/<main class>/` directory is the MEASUREMENT identity
(`LibgdxCoreMigrate` stays); `packageRenames` is the namespace axis (`sge-screens` declares
`sge.screen`); the upstream tree keeps its name.

## §3.5 — the reference port

- Record what they EMITTED (every raw generic is `[?]` — parent, overrides and fields alike;
  `AssetLoader.getDependencies` returns `DynamicArray[AssetDescriptor[?]]`) and whether they SOLVED
  or SKIPPED it (sge renamed `AsyncTask` to `() => Unit` and did not port several classes).
- **The reference SUITE is a differential gate.** Take a CENSUS before claiming a number; adapt only
  by NAME or SHIM substitution from an enumerated table, applied to CODE never a comment; count a file
  whose assertions cannot survive as incompatible. On the first library 95 of 194 ran at 93 passing
  and every one of the 99 left out was the HAND PORT's doing (added API, reshaped accessors,
  redesigned reflection). The census is taken TWICE — a per-file typer attribution is a FLOOR, and
  compiling the candidate set ALONE moved four files and 16 tests — and FIXTURES are split out of
  incompatible files, because the classification is not closed under dependency.
- **A blocker is measured at the EMITTED SITE.** One census scoped 75 of 79 tests behind a fixture
  on a reading of the java the port no longer performed — a Java no-argument constructor that
  delegates with arguments cannot be emitted when the Scala primary is already the no-argument one,
  so it is dropped and the call it made is gone — and the java could not
  have run headless either; built, it unlocked 5. Ask: does the EMITTED code still make the call?
  would the JAVA have run under this harness? has this exact limit already been recorded and named
  somewhere the engine ships (a rule file, a skill, an agent definition)?
- **A port not at zero scopes its compile**: the TRANSITIVE CLOSURE over the emitted tree of what the
  suites name, failing the lane when it reaches a file in the run's own `errors.tsv`; a suite really
  floor-blocked is (c)-by-the-floor with rows cited. Of 8 blocked files exactly 2 were floor-blocked.
- **Compile the candidates UNEDITED first** and let the errors enumerate the mapping table: `C()` →
  `new C()` and a setter route were NO-OPS (universal apply; a phase had widened the fields). Two of
  four candidates changed zero lines.
- A census's own greps mask comments before counting; a reference suite's HEADER is documentation
  (one claimed a directory did not exist that held 22 files).
- **Does the JAVA compile against the dependency this run supplies?** `build.gradle` declared gdx
  1.14.0, the vendored tree is 1.14.1, three `E007`s on `OnscreenKeyboard.show(true)`: a counted
  residue naming both versions, never a migration only the maintainer may make.
- **What the reference port emitted is evidence; what it implies mechanically is a hypothesis
  measured before it is policy** — scoping the collections phase out of ssg's own seams because it
  kept `java.util` in 32 of its 130 files cost `27 -> 47` errors, then `27 -> 51` turned off, because
  a hand port keeps a JDK type consistent by editing every caller and a mechanical port that exempts
  some declarations just splits the call graph.
- (a) **One reference overload spells ONE java overload.** The reference records no plain-`private`
  member, so a java `private` overload sharing a public sibling's name and arity was paired with
  the sibling's reference declaration and took its spelling (a `load(Animation, …)` parameter
  derived the sibling's `Nullable[ArrayBuffer[…]]`); the two overloads then clashed in erasure and
  NEITHER was retyped. A java sibling whose parameters match the candidate better, or as well and
  with the candidate's own access, claims it first. Static and instance methods read different
  reference owners; only Java siblings on the same side may claim a candidate (cross-owner matching
  withheld one instance nullability row). gltf hand-suite errors 20 -> 19.
- **Divergences**: `divergence-investigator` (`.claude/agents/divergence-investigator.md`), one row
  per invocation, reads the reference repo's git history, `docs/` and `.rescale/data/*.tsv`.
  `justified` names the rule or injection to carry. `unjustified` splits by KIND: BEHAVIOUR or
  OMISSION — java wins, the hand-added test is adapted or dropped with the finding recorded; API
  divergence (name, arity, property, slot type) — EXACT parity with the hand port, carried as a rule
  marked `unjustified` with a porter note. `not-a-divergence` is a defect of `api-parity`'s
  precision — four are closed by construction: a hand-port FILE whose header names no upstream
  (`ParityRef.upstreamMarkers`; empty = every file a party) is listed as
  `api-parity(hand-original)` and compared against nothing, only a DIRECT member of a
  template body, a top-level scope or an extension group is surface at all, a type parameter's
  NAME is not API — the parameters in scope canonicalise to `$0…` by POSITION (the owner's first,
  then the declaration's own) on both sides, so an alpha-renaming (`[T]` vs `[A]`) is no
  divergence while BOUNDS and ARITY still are — and a divergence whose WHOLE difference the ENGINE
  makes by a CATALOG rule is `api-parity(rule)` with the `JS-…` id in the row, never `signature`
  (`JS-C08`: `inline val` at a java constant variable; `JS-C53`: `final` carried onto a val the port
  map calls a java FIELD. WHOLE is the whole PAIR — a kind or type row beside it makes the modifier
  row a `signature` question about that other thing).
  `ported/<module>/divergence-verdicts.tsv` is joined into `divergence.tsv` and promoted by
  `just baseline-accept`.
