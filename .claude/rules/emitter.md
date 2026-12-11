---
paths:
  - "balticporter/engine/**/emit/**"
  - "balticporter/engine/**/tir/**"
  - "balticporter/frontend-spoon/**"
  - "balticporter/frontend-ts/**"
  - "balticporter/frontend-dart/**"
---

# Emitter, TIR and frontend — renames, ownership, provenance, notes, trivia, debugging

Detail for `CLAUDE.md` §4.55, §4.56, §4.57, §4.575, §4.58, §4.59 and §4.6.

## §4.55 — renaming

- Read effective names, not originals: reading originals renamed `CheckBox.style` and
  `TextButton.style` to the same `style$shadow`. Scan parents before children.
- **The capture face has TWO rules.** (1) Unnameable capture: a parameter `filter` beside a nested
  class's `filter(a, b)`; Scala resolves innermost-first and cannot name a shadowed local. Rename the
  capture only where referenced inside the nested body AND the body declares or inherits the name — a
  PARAMETER rename moves surface, so no over-approximation; the nested class is usually anonymous, so
  it lives in a TERM. (2) Scala 3's AMBIGUITY: a name defined in an enclosing scope AND inherited is
  `E049`; java has no such rule (probed: an inherited field shadows an enclosing local through an
  anonymous body, a local class and a grandparent). The reference already points at the MEMBER, so
  the guard reads the enclosing SCOPE — Scala reports an ambiguous reference when a captured local
  clashes with an inherited method as well as an inherited field, so the capture-rename guard must
  read both off the enclosing scope. Three cells only a probe gives: it fires for an inherited
  METHOD too; a member the body DECLARES ITSELF is subtracted; an outer FIELD is QUALIFIED at the
  reference, not moved.
- **A name clash and an implementation pair look identical.** `resolveFieldShadowing` renamed a
  collapsed `var w` to `w$shadow` under the interface's abstract `def w`, leaving the class abstract
  until 0 typer errors. A scala `val`/`var` and a PARAMETERLESS `def` of one name across a subtype
  edge are an implementation pair; java cannot produce that shape.
- An abstract inherited accessor makes a same-named field its IMPLEMENTATION only while no ancestor
  already implements it concretely: under `Styleable#style` and `TextButton#style` both, a dependent's
  own field `style` was read as the implementation and kept its name, shadowing the concrete method
  (visui `VisTextButton`, `FileChooser`, 2 errors). Kind (a).
- **A map from an over-approximate key to a single value is a choice nobody made.** `Map[(name,
  arity), Sym]` kept whichever the builder saw LAST: a public `visit(Node)` beside a `protected
  visit(AnchorRefTarget)` emitted `has weaker access privileges`. Index to a `List`, the CALLER
  decides, and where it cannot take the reading whose error direction is known (the COMMON package,
  since an override may only widen). A `find` up the parent chain is the same map by SOURCE ORDER:
  both `convertToActor` overloads emitted at the first one's formal with an `asInstanceOf` the source
  never wrote, while the same pair in the INTERFACE emitted correctly. A head-constructor guard is
  not a key (both heads `scala.Array`); look for the SIBLING walks.
- **The repair is a deletion**: `OverrideGraph.overridden` answers on descriptor with the parent's
  type variables substituted; the local walk keeps only its SCOPE (filter the published edge) and its
  guard for the arity fallback where a DESCRIPTOR is missing. Nineteen of twenty lanes byte-identical,
  one declaration moved, citation total `27 -> 26` in `findings.tsv` alone.
- **`java.lang.Object`'s anchor is a name match FILTERED, never widened**: kept by name for
  `equals`'s retyped parameter, it froze a STATIC `toString(int)` rename. A static member hides and
  never overrides an instance method (JLS 8.4.8), and another arity is another method, so
  `ExternalSurface.javaLangObjectOverridden` filters the name set by both. Kind (a).
- **A promotion may drop something**: a promoted enum constructor parameter becomes a member and can
  collide with `Enum.name()` or a declared accessor; supersede a same-named body field only when it
  is the SAME member, not just the same name — self-assignment `this.f = f` only; `HtmlMatch(String
  open)` beside `final Pattern open` is two members. Decide from the emitted TYPE; a WIDENING is two
  members; the drop, the rename and the self-assignment elision read ONE derivation.
- Count what the constructor funnel PROMOTES — parameters and top-level locals — as members.
- **A promoted parameter is renamed only on a REAL clash**: the class's own widened names are what is
  being placed, and read as taken they renamed every promoted parameter `$p` — a parameter name is
  surface, so every named argument broke (`DefaultTimepiece(maxDeltaTime = …)`). Where the clash is
  the field java's constructor only fills (`this.x = x`, same type), the parameter IS that field
  (`class C(var x: T)`, `CtorSupersede`): scala fills a class parameter BEFORE the superclass
  constructor and the field initialisers run, so a pair is refused, keeping `x$p`, where anything
  in that window can read it — a `this` other than a field qualifier, an instance method, an owned
  superclass constructor or initialiser that dispatches, an unowned superclass, a non-literal field
  initialiser, a class-file annotation, a `val` a subclass replay writes. An INHERITED name is
  captured only through a reference (probed: `this.child` in a subclass whose parameter is `child`
  reads the parameter), so a parameter java hands to `super(...)` alone, in a class referencing no
  member so named, keeps its name (`Repeat(times, child) extends LoopDecorator(child)`). Kind (a).
- **A promotion moves a NAME, never a POSITION.** A local variable of a promoted constructor must
  keep its original position in the class body: hoisting it with the fields reorders Java's
  initialisation sequence and causes null reads at run time. A FIELD initialiser is JLS 12.5 step 4, hoisted
  above the promoted body; a constructor LOCAL is a step-5 statement emitted where java wrote it.
  Ownership is a symbol lookup (field under the CLASS, local under the EXECUTABLE). 409 of 414 test
  failures on one constructor at 0 errors came from getting this wrong. Step 4 is fields AND instance initialiser BLOCKS as
  ONE textual sequence (`{ b = 2; } int b = 5;` leaves 5); a body assembled as
  `fields ++ … ++ initBlocks` has already lost it — 16 digests over five ports.
- **It moves MUTABILITY**: a java constructor parameter may be reassigned (a record's COMPACT
  constructor exists for it, JLS 8.10.4); emit `private var` for the parameters really ASSIGNED,
  decided by SYMBOL over the lowered body (every write is a `Tree.Assign`).

## §4.56 — ownership and structural decisions

- Owned iff climbing owners reaches a `program.units` symbol — stronger than "has a definition",
  which anonymous-class symbols lack. `StandardTraversal.mapSymbols` skips unowned symbols: an
  unowned symbol's signature is a class-file fact no phase may move.
- Cut only at `.`, `$`, `#`; `com.foo` must not cover `com.foobar`; carry the rest verbatim or nested
  paths break at EMISSION. A namespace rename runs LAST: every other policy is written upstream.
- `dropped-types.tsv` holds `upstream` TAB `emitted` (`Correlate.Dropped`): with only the manifest
  FQN the derived expected-failure rule had never fired on a renaming port. Translate with
  `PackageRenameTransform.renamed`. A frame arrives as `p.Json`, `p.Json$`, `p.Json$Ref`,
  `p.Json$$anonfun$3`; `p.JsonTest` is none; a dropped type has no `srcmap` entry.
- `PortRun.converted` asked *under `sourceRoot`, or under no resolution root*; with nested roots it
  emitted 546 files against 90 in scope. `FrontendConfig.files` is the list.
- **A phase may only conclude something from what it did.** `CollectionsTransform` deleted a cast
  because the source type had a `java.` prefix — `java.lang.Object` has one.
- **Fast-path guards** derive from ALL targets and ask the ANCESTRY, a type parameter's BOUND
  included — 16 errors came from a guard that only checked the head type.
- **A `match` arm below a supertype arm is dead.** In Spoon a wildcard reference is a subtype of a
  type-parameter reference (`CtWildcardReference` EXTENDS
  `CtTypeParameterReference`), so thirteen `SpoonTir` matches never reached their wildcard arm (ten
  answer-changing; census by grep, and a `case r if !r.isInstanceOf[Sub]` greps as neither). Their old
  answers are kept on purpose: reordering cost `5 -> 8` because "nameable" is TWO questions (writable
  INSIDE an argument, not as a
  cast target). The repair is `SpoonTir.TypeShape` / `TypeShape.of` — one derivation, each site
  stating the answer it gave the shadowed kind, flat by construction.
- **A guard whose confirming artifact can be MISSING states the REFUTATION** (`!x.exists(isObject)`);
  its neighbour needs the opposite polarity because there the signature IS the evidence — a guard on
  evidence that can be missing must state what refutes it, since java's `?` is bounded by `Object`
  and Scala's by `Any`, so reading an element through a wildcard-typed collection shim needs a cast
  to `Object`.
- **A node-kind test owes every syntax java has for the fact.** Instantiation must be detected on the
  node itself for a generic `new G<...>()`, a field initialiser and a `Type::new` reference, or the
  context parameter never reaches those sites: `case n: Tree.New` missed `C::new`
  (232 sites); the shared index records that reference at the qualifier's `TypeTree`, so ask the
  CONSTRUCTOR's usage at the `MethodRef`.
- **An instrument's filter states the COMPLEMENT** (`catalog-coverage` matched `^(lowering|phase):`
  and missed the third surface's twenty rows). A documented blind spot is re-derived per corpus
  member (the `test("` counter missed 37 calls across 18 files on the next library).
- **A NAME substitution in a differential suite is applied per RECEIVER**: `.isEmpty` → `== null`
  inverted eight assertions on a `FloatArray`; scalac's own message names the receiver's class. A
  witness list is a measurement — the 727-vs-725 reconciliation was inheritance, not the counter.
- **The survivors are not the DECLARATION.** `sealOf` reconstructed `permits` from visible edges, so
  an excluded or refused subtype made the seal read exact and shipped `sealed`; nothing records a
  decision NOT taken. Carry the interned `permits` set; the unaccountable case takes the conservative arm.
- **The diamond forwarder ASKS which external parent is concrete, never guesses**: a class member
  that implements an external interface's default method is legal Java but a conflicting inheritance
  in Scala, so the disambiguating `override` forwarder must also see class-file default methods — an
  injected support type (`RuntimePlan.concreteMembers`) or an interface whose JLS 9.4.3 `default`
  methods the frontend read off the class file (`Program.internedDefaults`); an ABSTRACT interface
  method mints nothing, and minting at every class-plus-interface pair is forbidden.
- **A synthesised member carries the parent's scope.** Diamond forwarders, synthesised primaries and
  replayed constructor bodies copy a signature in the PARENT's scope, so the parent's type parameters
  are substituted through one shared substitution or they are not found in the subclass; the
  `extends` clause makes the substitution EXACT (a different case from a partially-nameable
  F-bounded class, which has no consistent way to fill its raw type arguments because filling one
  sibling formal breaks another — a genuine Scala expressiveness limit that is refused rather than
  substituted). A forwarded member's OWN type parameters come too; one
  `ParentSubst` complete over `TypeRepr`. 41 of 42 `Not found: type`, 243 -> 201.
- **The override QUESTION needs the same substitution**: whether a member overrides a parent member
  is asked with the parent's type parameters substituted along each `extends` edge, composing the
  frame one `extends` edge at a
  time, a RAW supertype contributes an empty one; a name-and-arity lookup returns all candidates so
  the caller decides. 3 errors and 48 moved digests came from getting this wrong. The third
  site is `OverrideGraph` (see `.claude/rules/collections.md`).
- **A refusal predicate reads a SHAPE** (`CtorFunnel.supersedes`): read the lane as
  a population; MAY-assign on the prologue side, MUST-assign on the replay side.
- A child whose constructors call different parent constructors is synthesised at the parent root
  every child chain REACHES, not only at a parent with ONE root: gltf's `ModelInstanceHack(model)` /
  `(model, ids…)` both reach `ModelInstance(model, transform, ids…)`, but the parent's other roots
  sent it to the replay, which a private base member refused, and both `super(args)` were dropped
  (the ids were ignored, 4 hand tests). Kind (a). gltf super(args) dropped 2 -> 0.
- A SYNTHESISED primary's slots are VALUES, never call-site `Spread`/`Repeated` syntax.
  Pack/unwrap that syntax with `CtorFunnel.argValue`; retain the selected Java super-constructor
  symbol so only its actually repeated parameter is spread on the outgoing call. Ask the same
  `varargElem` predicate as the declaration: an erasure-clashing overload keeps its array.
  Otherwise a common-root repair removes omissions but emits an array-to-repeated mismatch and
  spreads values into ordinary synthetic slots. Generic compiled/runtime coverage includes null,
  empty, single-null, aliasing, repeated literal tails and array-form overloads. Kind (a).
- **An UNOWNED symbol under the port's own prefix is renamed only where the FRONTEND RESOLVED no
  declaration for its TYPE, or the PORT SUPPLIES the name.** The phase moved every symbol under a
  prefix covering an owned symbol, for the replacements a port ships (8 errors without it) — and
  with them a RESOLVABLE third-party class in the same namespace: libGDX moved
  `SharedLibraryLoader` into `gdx-jnigen-loader` and the port renamed a class it neither declares
  nor replaces (6 errors). The rule is three structural facts, no name test: `Flags.isResolved`,
  set by `SpoonTirBuilder.typeSym` where Spoon FOUND a declaration; `Substitutions.dropTypes`
  (upstream) and `PortManifest.injectedFqns` (emitted), either of which says the port supplies the
  name. **Polarity is AFFIRMATIVE and the count is the proof of it**: a refuting `isUnresolved`
  read a PHASE-MINTED name (an `OpaqueSpec` type the base mints, seen from a dependent) as
  resolved and cost textra 2 errors, and a `dropTypes`-only supply test cost the full port 7 — a
  type upstream no longer declares is INJECTED with nothing to drop. Resolution is the TYPE's
  fact: a member climbs to its owner. The classpath is the other half — a port whose upstream moved
  a class to another artifact DECLARES the artifact and puts the jar on `FrontendConfig.classpath`.
- **A recursion that reads RIGHT**: twenty-eight `cd.body.foreach { case c: Tree.ClassDef => … }`
  walks were exact only while the frontend refused method-local classes; `Tree.ClassDef` is a
  `Statement`. State the walk once (`StandardTraversal.allClassDefs`, `TirEmitter.allDeclaredClasses`).

## §4.57 — provenance

Every generated file ships an attribution header; the TIR path regressed a feature the BIR path had.
Source path from the unit's `Origin`; where it cannot be relativised say so. Apache-2.0 met the
obligation by construction; an MIT library carries zero per-file headers, so the port declares
`Provenance.notices` (`notices = […]`): per-library POLICY with an empty default; destination
`src_managed/`; NOT gated on the artifact layer; a declared file that is absent is FATAL.

## §4.575 — porter notes

```
/* porter: <kind-slug> k=v … — <free text> */
/* porter: renamed-member reason=universal rule=member-rename(§4.55) clash=field-vs-method from=align to=align$field */
```

Classification first (`reason=`, then `rule=` or `phase=`+`key=`), detail sorted, `why` after an em
dash; whitespace values QUOTED. `grep -rn '/\* porter:' src_managed` is the inventory. Notes are
DERIVED — `TirEmitter` renders only decisions whose subject it emits; `NoteCoverageCheck` fails a
decision with no note and a note with no decision. Placement: `AtDeclaration`, `InBody` (a dropped
member's note heads the owner's body), `NotInTree` (a dropped TYPE's note is prepended to the
injected file). A note moves member digests; `SubstitutionCheck.dangling` reported 3 phantoms until
it stripped notes.

## §4.57 — the resource half of the deliverable

- A port ships TWO outputs: the emitted Scala and `src_managed/<set>/resources`. A consuming build
  that collects only the sources compiles green and throws at the first lookup — flexmark's
  `Html5Entities` reads its entity table in a static initialiser, so nine ssg suites failed with
  `Could not initialize class …Html5Entities$` while the port shipped the file correctly. The
  directory is wired through a resource GENERATOR that runs after the port
  (`SbtGen.resourceFiles`), never a directory test evaluated while the build LOADS: on a fresh
  checkout the port has not run, the test reads false, and the fallback is silently empty.
- A classpath lookup is a STRING LITERAL, so a renaming port ships the resource at the UPSTREAM
  path while a hand port moved it into its own namespace; both trees can sit on one classpath with
  the file reachable at neither name the code uses.

## §4.58 — trivia

- `SpoonTir.triviaOf` slices by source position; a `VirtualFile` has no buffer, so the convenience
  parse path is handed the text. `SpoonTir.columnOf` guards `getColumn`'s NPE on a bufferless unit
  (`isValidPosition` answers TRUE there); a missing column costs decoration.
- Claimed identity set; coarse harvest after children; the FILE header is decided positionally (no
  code precedes it) and claims the OFFSET first — because the parser attaches only one of several
  consecutive file-leading comment blocks, so a comment belongs to the file header only when no code
  precedes it: of two leading blocks Spoon gives the unit the first
  and the PACKAGE the second, and the Apache notice fell down that gap. The file header is the
  one comment deliberately emitted twice (two top-level types, two derived works).
- Homes: `leading` on the surviving node, `Tree.Block.trailing`, else
  `/* trivia: recovered from <path>:<line> */` counted apart from placed ones.
- Nesting `/*` → `//` lines; `TirEmitter.firstCode` skips comments in the `{` separator test (0 -> 2
  errors the first time trivia was emitted). Indent re-derived to the node; text never re-wrapped.
- `TriviaCheck` re-lexes with `CommentScanner` and looks for each normalised body in the emitted
  text, by Java file. Normalisation strips what the emitter may WRAP first (the `//` before a javadoc
  opener), or every such comment is reported lost while present.

## §4.59 — parser synthesis

Records out of one parser: canonical constructor parameters in FIELD order (transposed `new`),
compact-constructor assignments absent (accessors answered defaults), a nested record's constructor
absent and its accessor calling ITSELF. The parser synthesises an anonymous class's constructor, so
call-site rules such as vararg packing must resolve it against the superclass constructor Java
actually wrote: an anonymous class's constructor is materialised with one
untyped parameter and `isVarArgs = false`; JLS 15.9.5.1 says it takes the SUPERCLASS constructor's
parameters, the erased signature selects it, and the fix is at the SHARED LOOKUP (auto-tupled
`Tuple2` where java passed an array). `SpoonKinds.Absence.AbsorbedSilently` is a suspicion about a
KIND; this is one about a MEMBER — a `Lowered` kind can translate three fabricated facts.

## §4.6 — kill switches and flags

- Three edits to `uncheckedGeneric` measured nothing before a kill switch showed the cast came from
  the emitter. Return the input unchanged at the top, print on entry, re-emit; then tag every
  construction site and grep the trace (`balticporter.traceNode`).
- `SpoonTir.formalArity` computed arity inside `catch { case _: Throwable => 0 }` at five sites; ZERO
  is *this type takes no type arguments*, and a generic was emitted un-applied at a green compile.
  Ask what the default MEANS to the caller and how many callers share the catch.
- `DebugFlags.get`: `System.getProperty` first, then `<root>/.balticporter/debug.properties`, then
  `run.properties`. A `-D` on the caller's command line does not reach the forked migration (sbt
  forks with `javaOptions`). A key without the `balticporter.` prefix and a misspelt one (`skipPhase`)
  are read by nothing; `just debug-flags` marks both.
- `baseReports` belongs to the PORT (`PortManifest.baseReports`); `PortMap.searchPath` CHOOSES rather
  than merges, extends the run's own report root, first wins per module; both readers use
  `PortMap.discoverIn`.
- `just debug-emit ROOT FQN [PHASES] [FLAGS…]` prints the pipeline's view of one type (`TirPrinter`
  `canonical` style leaks no `SymId`), never a port's emitted file — no substitution, injection,
  rename or header; giving it a `.conf` would be a second assembly path.
- `balticporter.reportPathRoot` set by the lanes falls back silently when run directly and every
  finding diffs as removed-and-re-added at identical counts; derive it from the port's configuration.

## More rules (one line each)

- Scala 3 forbids a subclass field, even a `private` one, of the same name as ANY non-private
  parent field, `private[pkg]` from another package included ("cannot override variable"); java
  hides it. Probed on 3.8.2. So narrowing a parent's access never frees the name; only a rename
  on the subclass side does. Kind (a).
- A java identifier ending in `_` is backticked by `TirEmitter.esc` (scala lexes `other_:` as ONE
  operator identifier: `val other_: Pair = …` is a parse error); a PATTERN binder takes a space
  instead (`escBinder`), since a backticked name in a pattern is a stable identifier, not a binding.
  Kind (a).
- Scala 3.9 warns (`E230`, fatal under `-Werror`) on a DEFINITION spelling `$` bare, and the engine
  mints `$` names everywhere (`x$field`, `x$p`, `x$arr`, `brk$1`, `$lv1`, `that$rec`, `a0$`). A
  definition goes through `TirEmitter.escDef` (backticked; a use stays bare), a pattern binder
  through `patBinder` (`` `a$` @ (_: T) ``, since a backticked bare pattern is a stable identifier),
  and a phase's raw template backticks its own temporaries; `frontend-ts`'s `freshLabel` answers a
  backticked name (bound with `@ _` in a pattern). 81 -> 0 warnings over the engine suite's compiled
  emissions; ssg graphs-commons' translated bodies 6 -> 0. Not done: the legacy `ScalaPrinter`. Kind (a).
- Java's `==` is a reference test only where BOTH operands are references AFTER the source's casts
  (`castType`): `boxed == (int) other` is numeric (JLS 15.21.1). Read off the declared type it was
  emitted `eq`, right only inside the `Integer` cache, and scala 3.9 no longer boxes an `Int` for
  `eq` (flexmark `TocLevelsOptionParser`, 1 E007). Kind (a).

- A java `T...` the port DECLARES is emitted `T*` (hand-port parity: the reference spells every
  vararg repeated, and a consumer hand-added `addRoomTypes(RoomType*)` beside the `Array` one). Every
  call passes a REPEATED tail or SPREADS java's array (`SpoonTir.varargPack`, one path for owned and
  external callees); a method body binds `x$arr` once from `ArraySeq.unsafeArray` (the caller's
  array, so a write through it is seen, as in java) and a constructor reads it in place. A parameter
  that is a MEMBER (a superseded enum field) keeps `Array[T]`, and so does a member beside an
  overload differing ONLY in the vararg's element (`C(String...)`/`C(FileHandle...)`: both `T*`
  erase to one `Seq`, E120) and a member of a DROPPED type (its hand-written replacement states the
  slot, where the call still binds at that type's own name) — their calls, a `this(...)` and an
  anonymous class's superclass call pass java's array (`arrayVarargArgs`). A constructor REPLAY
  substitutes an argument as the VALUE the parameter holds (`CtorFunnel.argValue`: a spread is its
  array, a repeated tail the array java built), or `super(ms)` replays `new X(ms*)`; an anonymous class implementing a
  `T...` method stays a class (`sam-anon->lambda` guard `RepeatedParam`: a function literal cannot
  declare `T*`); an owned override of an external NON-vararg `T[]` member, and a java LAMBDA at an
  owned `T...` SAM, are loud untested edges. Kind (a).
- The element-only overload test reads the overloads the class INHERITS as well as its own, and an
  OVERRIDE takes the form of the member it overrides: an enum declaring `m(Actor...)` beside its
  interface's `m(CellWidget...)` emitted `Actor*` there and `CellWidget*` in each constant body,
  which then overrode nothing (visui `TableLayout`, 3 errors). Kind (a).
- The `x$arr` binding's fallback COPIES a caller's `Seq` that is not an `ArraySeq` — every literal
  vararg on Scala.js arrives as a JS-array-backed `Seq`. At an element whose `Object` bound the
  witness phase dropped, `toArray[Any]` builds boxes, and `System.arraycopy` into the `int[]`
  backing store throws (lls `DynamicArray` "addAll from plain array" on JS; on the JVM only a
  non-array `Seq` spread reaches it). The phase that knows the representation tags the parameter
  (`VarargArrayFactory`, the witness's `create`) and the copy goes through it; no witness in scope is
  `witness` lane `VarargCopy`. Kind (a).
- **An `ArraySeq`'s backing array is taken only at the RUNTIME class the element needs** (the
  component against the element's `ClassTag`, or the witness's own array's class), a copy otherwise:
  an empty `ArraySeq`'s backing array is `Object[]`/`Nothing$[]`, and the unchecked cast threw on JS
  (ashley `Family.all(...)` over `Class[? <: Component]*`, 17 sge-ecs failures). A GENERIC element
  nothing builds an array of is built by the java CALLER at its static type and spread
  (`new Anim[String](0.1f, Array[String]("a", "b")*)`, as javac passes `String[]`); a hand-written
  scala caller passing plain elements still gets an erased `Object[]` — `heap-pollution` lane
  `UnreifiedCopy`, one row per declaration. A java `f(null)` at such a slot is already a null
  ARRAY (`null*`, `varargHoldsArray`). Kind (a).

- A method reference's lowered call reads the member's DECLARATION for its arity (`parenlessDecl`:
  a `def` with no clause, or a collapsed field), never the symbol's java `MethodType`; a BOUND
  reference to a parenless member binds the receiver once and wraps it in a lambda. So a method
  reference is no reason for the bean phase to refuse a pair: simple-graphs' `Edge::getWeight`
  rendered `self$.getWeight()` on a parenless getter and froze the `weight` rename. Kind (a).

- (a) An unbound method reference at a functional interface with proper type arguments takes
  its lambda parameter types from that target, including an inherited receiver narrower than
  the declaring class. Its inner call still preserves Java's selected receiver/member signature
  and virtual dispatch. A top-level wildcard keeps the existing typed-parameter fallback;
  choosing its written upper bound alone loses the interface declaration's bounds.

- An enum constructor parameter is a MEMBER only where it stands for a field it supersedes or the
  body reassigns it (`EnumShape.memberParams`); any other is emitted plain, as java's is no member.
  Emitted `var`, a parameter named `name` pushed anim8's `DitherAlgorithm` into the sealed shape
  (no `java.lang.Enum`, `name()` answering the parameter) and `values` kept its parens; `values` is
  now parenless on BOTH shapes, one surface whichever shape an enum took. Kind (a).

- A check over EMITTED code is scoped to the units the run WRITES, not to the whole model: a dropped
  type's body stays in the program (the drop removes the declaration from emission, not the tree),
  so the signature check reported 5 orphaned calls inside a dropped visitor — calls whose text is
  never written. `RewriteTrace.check` takes the written-unit set; an unknown enclosing position
  answers "written", because not knowing where a use is is no evidence that nothing is emitted.
- A raw Java generic type is rendered with wildcard arguments (`[?]`) everywhere it appears, and the
  wildcard form must stay consistent between a member and its overrides, not just at the declaration.
- A callee's own type variables mean nothing at the call site: coerce an argument using the call's
  explicit type arguments or its inherited instantiation, never the callee's own declared variables.
- Converting an anonymous class to a lambda needs the lambda's result type to be nameable, so a
  `return` inside it can be emitted as a nested method; without a nameable result type the emitter
  must refuse visibly rather than silently drop the `return`. A raw-typed single-method target
  compiles cleanly as a lambda at a wildcard type, so that case needs no extra guard.
- A `Tree.Block`'s `expr` is a STATEMENT position: every body rebuild keeps it in `stats`, or the
  last statement vanishes at 0 errors. When super-call arguments are stripped from a constructor
  body the block's final expression must be preserved the same way, otherwise a field assignment
  vanishes and the field reads null at run time (`this.effect = effect` under class-to-trait).
- An emitter decision is recorded at CONSTRUCTION, never while rendering: `PortRun` records
  `ownDecisions` before emission so porter notes can be derived (the constructor `@nowarn` set).
- One scan owns "deprecated use": `DeprecatedUseScan` (class-file `@Deprecated` interned by the
  frontend, the port's OWN `@Deprecated`, lls `orNull`, a `new` of a deprecated class, anon bodies
  belong to their own members); the phase annotates members, the emitter annotates what it renders
  (secondaries, promoted bodies, super args), neither inside a deprecated declaration, where scalac
  reports no use and the `@nowarn` would be unused.
- An owned java `@Deprecated` is emitted as scala's `@deprecated`: `@java.lang.Deprecated` on a
  scala definition warns no caller, where java warns every one (sge textra's hand suites suppressed
  warnings the generated `Font.extractScale` no longer raised, 4 unused `@nowarn` under `-Werror`).
  Kind (a).
- A rewrite that keeps a list's SIZE is still a change: compare lists, never sizes
  (`UnusedSymbolTransform`'s discard was a no-op for 15 locals while its decision was recorded).
- scalac's `-Wunused` texts: a write-only `var` (local or private) is "not read", an unreferenced
  private is "unused"; a compound assignment READS; `@nowarn` on the definition suppresses both.
- A recorded decision the rewrite never applied hides a misclassification: the moment the
  unused-symbol rewrite reached anonymous bodies, 16 liqp tests failed — an anonymous class's
  private field is state a reflective reader (a bean serialiser, a third-party framework) reads back,
  so it is suppressed, never deleted.

## Jumps

- A NAMED loop boundary (`break L`, or an unlabelled `break` beside a `continue`/an interposed
  boundary) is a `ControlThrowable` SENTINEL thrown and caught at the loop, never a named
  `boundary.break`: Scala.js lowers the latter across nested `while`s to a JS `break` of the
  INNERMOST loop (TimSort's merge read index -1 on every merging input). `continue L` keeps the
  BODY boundary. The broad-catch guard (§4.4) rethrows BOTH shapes — `boundary.Break[?]` and, at a
  `Throwable` catch, `ControlThrowable` — since `NonFatal` spares the sentinel but `case t:
  Throwable` does not. A spec that asserts the spelling of a jump asserts THIS one.

- A java `return` in a SECONDARY constructor leaves a named boundary around the constructor's own
  statements (`boundary[Unit] { ctorRet$ ?=> … break(())(using ctorRet$) }`), never scala's
  `return`: the JVM accepts it, but the Scala.js optimizer crashes on it (`key not found:
  LabelName<_return>`, textra `Font.FontFamily`, the whole test link). The returns are matched by
  identity, so a lambda's own `return` stays its own, and a broad catch they cross gets the re-throw
  arm. Kind (a).

- **A colon switch case falls through exactly when its statements CAN COMPLETE NORMALLY (JLS
  14.22)**, decided by `SpoonCompletion` for both frontends: a trailing `continue`, labelled
  `break`, an if/else whose branches both leave, an infinite loop with no break out, a `try` whose
  `finally` cannot complete. Reading only the last statement's node kind duplicated the following
  cases into arms java never runs them from (RegExodus `Matcher#search` duplicate declarations).
  Where a rule is not modelled the answer is "can": a wrong "cannot" deletes code java runs, a wrong
  "can" only duplicates unreachable code. Kind (a).

- A member reached through a CAST `this` (`((Sub) this).f`, `((Sub) this).m()`) is an ordinary
  receiver: the bare and `this.`-qualified shortcuts for an own `this` dropped the cast, and the
  subclass member was looked up on the superclass (RegExodus `Term#toString`, 1 E008). Kind (a).

- An INNER class's companion is emitted inside the enclosing class's body, so its class-initialisation
  trigger names it by simple name from the innermost inner level down, never by the package path
  (`val _ = p.Outer.Inner` is not found; regexodus' 18 upstream tests did not compile). A SUBCLASS
  trigger whose companion is outside that body has no path at all: declined and counted
  (`class-init-trigger` `SubclassInitPathless`). Kind (a).

## Construction and generic arrays

- `outer.new Inner()` names the enclosing instance; scala names it in the PATH, `new outer.Inner()`.
  The frontend carries a local/parameter qualifier as the inner type's term prefix and `ctorTpe`
  renders it; dropped, gdx-tools' `mask.new MaskIterator()` read `new MaskIterator()` outside `Mask`
  (1 error). Any other qualifier (a field, emitted a `var`; a call) is no stable path: it is bound
  once, first, to a local `outer$q` the path names (visui `chooser.new FileItem(…)` rendered the
  projection `new FileChooser#FileItem`, 1 E083). Kind (a).
- An external callee's formal that is an array of the METHOD's own type variable
  (`<T> T[] Arrays.copyOf(T[], int)`) takes the argument's own array type: its erasure reads
  `Object[]`, and the covariance cast to `Array[Object]` bound `T` to `Object` and broke the result's
  `String[]` slot (gdx-tools, 2 errors). A real `Object[]` formal still takes the cast. Kind (a).
- A body a port SUBSTITUTES is text the write set cannot see into: a private field of its class the
  text assigns stays a `var` (`BeanCollapse.writtenSymbols`), or the emitter's never-assigned `val`
  idiom read java's own writes, re-spelled, as absent (screenmanager `currentProcessors`, 2 E052).
  Conservative by construction: a local of the same name also counts. Kind (a).

## Non-Java body translator

- (a) The non-Java body translator (frontend-ts) must refuse a value it cannot TYPE rather than render
  it: an untyped `[]`/`{}`, a Double or an unknown value in string concatenation (JS prints `2`,
  Scala `2.0`), `str.replace` with a non-literal pattern (JS replaces the FIRST occurrence of a
  string), and a JS built-in static with no Scala namesake each compiled before they were refused,
  and with them KaTeX went 3 -> 27 translated bodies with no test failing.
- (a) A type a callee's signature names may be spelled through the CALLEE file's imports: the body
  translator writes out only primitives and `String` as type arguments and ascriptions, and leaves
  every other type to inference from the slot (`HtmlDomNode` not found in KaTeX's BuildTree).
- (b) One library's JS naming conventions (class prefix, type-tag field, node factories, methods
  moved into helpers) are a `JsConventions` value the consumer passes; the empty value reads plain JS.
- (a) The body translator checks a member read against its receiver's declared type for EVERY
  receiver whose type it knows, a member read included: checking identifiers only let
  `context.parser.settings` (the reference holds `parser: AnyRef`) reach scalac once the identifier
  became typed. The checker's type answers only where it is unambiguous (a boolean; a LOCAL of a
  class the reference declares) — at a member read it was wider in the reference, a compile error.
- (a) JS `splice` clamps its bounds, removes to the end on one argument, inserts the rest and
  returns the removed array: no single `Buffer.remove` call is faithful (one KaTeX body was emitted
  as `remove(i, 1, xs*)`). On a buffer it is written out inline: every argument evaluated first (a
  spread copied with `toList`), a negative start counted from the end, both bounds clamped, `remove`
  then `insert`/`insertAll` at the same place, the removed run (`slice`) answered only where the
  value is read; a bound that is not a number is refused. Checked against node. KaTeX 87 -> 89,
  terser 38 -> 39.
- (b) A consumer's deliberate divergences from upstream are `NonJavaBodies.Library.recordedDivergences`,
  matched by file, member and overload: they keep the reference body ahead of every other reason,
  and an unmatched record is reported; a faithful translation would otherwise silently undo them.
- (a) JS semantics the translator spelled wrong are spelled faithfully or refused, each found
  reading a translated body against its source: a `finally` runs (it was dropped); a JS `catch`
  never sees a jump, so `case b: boundary.Break[?] => throw b` precedes it; a last `if` with no
  `else` returns the result type's absent value; `===` on two reference types is `eq`, parenthesised
  since a letter operator binds looser than `&&`; a local nothing writes is a `val` whatever its JS
  keyword; `new Set(xs)` and `new Map(xs)` take the elements (`Set.from`), never the iterable; JS
  reads past an array's end as `undefined` where Scala throws, so a read of reference elements is
  `xs.lift(i).orNull` (a compressor reading its parent off a one-deep stack threw 1444 times). Refused:
  in-place `sort`/`reverse` (Scala returns a copy, the statement was a no-op), a negative or
  non-literal `slice` bound, `substring`/`charAt`/`charCodeAt` (JS clamps and answers "" or NaN
  where Java throws, and `charAt` is a String), `match`/`exec`, `parseInt`/`parseFloat`, a coercing
  global (`isNaN`, `Number`) on a non-number, `join` of non-strings (and `join()` joins with ","),
  `Object.create`, a `RegExp` constructor.
- (a) The reference index reads ANCESTRY: a member read is checked against the receiver's class and
  every class and trait it extends, nearest first, and a class declaring nothing of its own is still
  a known type. Keyed by the declaring class only, `thing.body` on a block statement whose trait
  declares `body` was refused as `wrong-member-access`.
- (a) A call on a receiver of unknown type reads as `Boolean` only when every class declaring the
  method returns `Boolean` (any other type then fails to compile rather than reading differently);
  a `.length` condition is `!= 0`. No other agreed result is read this way: an `Int` read as a
  truthiness `!= 0` would compile against an `Option` and always hold.
- (a) A name a JS function's ENCLOSING function binds shadows every module-level name: it resolves
  only to a member of the class the reference made of that function (`enclosingClass`, which the
  consumer names), and is refused (`enclosing-function-binding`) where nothing holds it. Resolved
  through the callee index, a nested parser's `is(...)` was refused as `wrong-function-ref`, and a
  shadowed module-level namesake would have been called instead.
- (b) A JS fixed-length array the reference reshaped into a record is `JsConventions.tupleRecords`
  (class -> field per position, its constructor taking exactly those fields): `p[0]` reads the
  field, `[a, b]` at its slot builds it, `const [a, b] = p` binds its fields. Every other array
  destructuring is refused, since JS reads past an array's end as `undefined` (an unread pattern
  was emitted `val _ = center`); a destructuring source is evaluated once, and the exporter flags a
  binding's `rest`, `renamed` and `default` forms, which its children alone cannot show.
- (a) A JS type tag is compared as the string it is (`x.nodeType == "Call"`), never as a type test:
  a subclass carries its own tag, so `isInstanceOf[Call]` held for a `New` where JS said no. The
  test narrows `x` only to the ONE class the reference declares with that string constant, and a
  `{ <tag>: "Y", ... }` literal builds that class where the slot admits it.
- (b) One object literal passed where the reference spells the options bag as named parameters
  (`extend({ color })` against `extend(color = …, size = …)`) becomes named arguments, each at its
  parameter's type; a key naming no parameter, or an omitted parameter with no default, keeps the
  `js-map-construction` refusal.
- (a) No translated body may throw where JS would not. JS reads past an array's end, an absent map
  key and `pop`/`shift` of an empty array as `undefined`: a read of references answers null
  (`lift(i).orNull`, `getOrElse(k, null)`, an emptiness test before `remove`), a `pop` nothing reads
  removes only when there is something to remove, and any other read is refused (`read-past-end`)
  unless a length or `has` test on the SAME receiver encloses it (an `if`/loop/`?:` condition or the
  left of an `&&`). KaTeX's `scriptFromCodepoint` read `block[0]` of a numeric pair: 46 -> 45.
- (a) A JS array local is a mutable buffer only where its annotation names an element type the
  TARGET reference file writes itself (`ReferenceDeclarations.typeNamesIn`, passed as
  `nameableTypes`), since `[]` must name it. Handing the buffer to a slot the reference declares
  immutable copies it, which is unobservable only at the local's LAST use: declared once from an
  array literal, every earlier read a member read, an element access or a `for … of`, no loop or
  function around the hand-over that the declaration is outside of, and any closure holding an
  earlier read run in place by an array method. graphs-commons 36 -> 41.
- (a) JS grows an array stored to at or past its end, where Scala throws: an element store is
  refused unless a length test on the same receiver guards it (points-on-curve's `b[0] = …` on an
  empty array compiled and would have thrown on every curve of four points or more). `push` of two
  or more arguments evaluates them all before appending any, and answers a length no append does.
- (a) A lambda's parameters are locals that shadow every module-level name (rotateLines' `line`
  was emitted as a module function of that name), typed by the array a method's callback walks;
  a function that can run off its end answers `undefined`, refused unless the caller discards the
  result (`forEach`).
- (a) A JS `switch` runs on from a clause control does not leave into the next one and tries
  `default` after every label wherever it stands: each arm is its clause's statements plus those
  it falls into, `default` is the last arm, a non-literal label is a guard (`eq` for a reference),
  and a `break` before a clause's end is refused (`switch-break-in-middle`), since a `match` arm
  cannot be left early — an empty `case "hachure":` above `default:` had been emitted as an arm
  doing nothing. A string label at a selector of unknown type is refused (`switch-label-type`).
- (a) An object literal's values are evaluated in the LITERAL's order, so the named arguments are
  written in that order (rough.js reads `random()` inside them); a field the reference names with a
  keyword is matched by its key and written backticked. An array JS changes in place (`push`,
  `pop`, an element store) where the reference holds an immutable collection is refused
  (`mutated-immutable-collection`). graphs-commons 41 -> 44, KaTeX 46 -> 48.
- (a) A present `""`, `0`, `NaN` or `false` held in an optional is as falsy as an absent one: the
  truthiness of `Nullable[String]` is `isDefined && get.nonEmpty`, never `isDefined` alone. Under
  `if (x)` on an optional local or parameter the body never reassigns, `x` reads as its value. A
  present value at an optional slot is wrapped, so it is checked against the slot's INNER type
  (KaTeX's `Options -> Nullable[Options]` had refused 20 sites); an optional stored where a value is
  required is refused, an assignment included. KaTeX 48 -> 51.
- (b) A JS module object indexed as a map (`symbols[mode]`) that the reference made an object
  declaring `apply` is read through that `apply`, whose answer for an absent key is the
  reference's; the consumer names the object through `apiLookup`. A map key is checked against
  the map's key type.
- (a) A local declared with no initialiser is `undefined` until assigned, which no Scala value of its
  type says; where every path through the statements after it assigns it before any read (an `if`
  with both branches assigning, a path that returns or throws first), no read sees that value and
  the `var` starts from any value of its type, typed by its annotation or by what every
  assignment stores. Any other first use keeps `uninitialised-local`. KaTeX 51 -> 53.
- (b) What the TARGET reference file names itself is one value, `ReferenceDeclarations.namesIn`
  (`FileNames`), which the consumer passes per file: the type names it writes and the values it
  declares at package level. Such a value is read bare (rough.js's `NOS`) only where no binding,
  no member of the enclosing object or class and no object member of that name could be what the
  bare name reaches instead. graphs-commons 44 -> 46.
- (a) `const xs = []` whose last read is the body's own `return xs` is a buffer of the declared
  result's element type: JS returns the array itself. A truthiness test compares its operand
  WHOLE, parenthesised: `flags & f != 0` reads `flags & (f != 0)` in Scala. terser 34 -> 35.
- (a) A JS parameter is a variable the body may assign, a Scala parameter is not: each parameter
  the body itself writes is copied into a local `var` (`x$1`) that every read and write uses,
  nested functions included; one a nested function writes stays refused (`reassigned-immutable`).
  A local starting from an integer literal that a store makes fractional is declared `Double`, as
  every JS number is. graphs-commons 46 -> 47, KaTeX 53 -> 54, terser 35 -> 36.
- (a) A value fits a slot of a class the reference declares as one of its ancestors (a covariant
  `Vector`/`Option` element too, never a buffer's, an array's or a `Nullable`'s), and a constructor
  argument is checked as a call's: more arguments than the constructor takes, or one left out
  with no default, is refused, and a class where a scalar is required (or the reverse) is
  refused, a string at an enumeration's slot excepted. An object literal used as a map keys each
  entry by the string JS makes of it and parenthesises its value: a quoted key had been emitted
  as `"?"` and `"k" -> a + b` reads `("k" -> a) + b`. KaTeX 54 -> 58.
- (a) A RAST string may hold a lone surrogate (a JS string can; KaTeX's Lexer matches surrogate
  ranges), which the strict JSON reader refused for the whole file: the reader decodes `\uXXXX`
  as JS does, and a literal writes every surrogate and control character as its `\uXXXX` escape,
  since a lone surrogate has no UTF-8 spelling in the emitted file.
- (a) JS evaluates the left of `x || y` once: a test and a yield of it bind it first unless it is
  a plain path. `xs || []` builds the array at the left operand's collection type, `x || 0` on a
  fractional `x` writes `0.0`, and the right of `||` is rendered once (the unwrapped rendering
  `&&` needs had leaked a typed local's entry). Both branches of a `?:` at a typed slot read what
  the condition proves, and an array literal's element is checked against the slot's element type
  (an optional element had been emitted where a value was required). A buffer a call answers is
  refused at an immutable slot (`buffer-at-immutable-slot`): only a local's last use is copied
  unobservably.
- (a) A type alias the reference declares is the type it names (`DomSpan` reads
  `Span[HtmlDomNode]`, `MathNodeType` reads `String`) wherever a type is read or compared; an
  alias to a union or a function is replaced only where it is the whole type. `{ ...src, k: v }`
  and `Object.assign({}, src, { k: v })` at a case class `src` is of are `src.copy(k = v)`; a plain
  class keeps `js-object-assign`.
- (b) A JS parameter the reference renamed (`val` -> `value`, `distance` -> `distanceTolerance`)
  is read under the reference's name by POSITION, given the reference's names in order
  (`paramNames`, empty = no-op): only where both lists are equally long and every name both spell
  alike sits at one index, so a reordered list renames nothing. graphs-commons 47 -> 54, KaTeX
  58 -> 63, terser 36 -> 38.
- (a) A local starting from an integer is widened to `Double` by what it stores, a body local the
  translation has not reached yet read off its one initialiser (`maxDistSq = distSq`). A parameter
  the reference spells as JS does is read under that spelling, backticked (`end`, a soft keyword
  the translator's own escape spelled `end_`). graphs-commons 54 -> 55.
- (a) The truthiness of a top type (`Any`, `AnyRef`) or of a union holding a string, a number or a
  boolean is refused: a presence test reads a held JS `false`, `0` or `""` as truthy, and it had
  been emitted as `!= null`. No translated body read one yet; terser 72 -> 75 refusing bodies.
- (a) Definite assignment does not depend on knowing a store's type: an annotated local is typed
  by its annotation and each store rendered at it, an unannotated one only by stores whose type
  is known and agrees. KaTeX bodies refusing uninitialised-local 24 -> 23.
- (a) A callback of several statements renders in a context that knows everything the body's does
  (the reference's indices, the enclosing class, the locals in scope and their types, its own
  parameters typed by the array it walks); only the result type and the guards' narrowings stay
  behind, since the function may run where no guard holds. Rendered in a bare context, a
  `forEach((line) => { … line[0] … })` read its tuple record as an array. `this` under a nested
  `function` (not an arrow) is its caller's, refused (`function-own-this`). graphs-commons 55 -> 57.
- (a) A guard PROVES a read inside its receiver only by bounding that very index: a condition
  holding where the read runs (the taken branch, a loop's body, the right of `&&`/`||`, the rest of
  a block after `if (c) <leave>`) states `len > index` on the same receiver, read as integer sums
  (`i < xs.length`, `xs.length > 2`, `xs.length !== 0`); the index is a constant or a `let` counter
  that starts non-negative and only counts up; and nothing run between the test and the read writes
  the index, the receiver or a path it is read through, or calls anything but a pure collection or
  string method. A `has`/`in` test proves a key the same way. A test merely MENTIONING the length
  had passed `allBlocks[i + 1]` under `i < allBlocks.length`, a parameter index that may be
  negative, and the else branch. Translated unchanged; bodies refusing a read past the end KaTeX
  46 -> 50, terser 16 -> 17.
- (a) The reference signature reader drops a `//` comment before joining a multi-line parameter
  list: `endToken: Token, // …, inclusive` ran into the next parameter, read as `inclusive text`,
  and its commas split it further (KaTeX `Token.range` emitted `new Token(inclusive text, …)`).
- (a) A class the body writes (a tag narrowing's cast, a tagged literal's constructor) is spelled
  bare only where the target file writes or imports that name or sees its package (its own, or
  one it imports whole); otherwise it is qualified by the ONE package the reference declares it in,
  and refused (`class-not-nameable`) where none or two do. Bare, `asInstanceOf[ParseNodeOrdgroup]`
  did not compile in a file importing only `AnyParseNode`. KaTeX 72 -> 75.
- (a) A Double converted to text (`+ ""`, a template, `String(x)`, `x.toString()`) is written out as
  JS's `Number.prototype.toString`: `BigDecimal.valueOf(d).stripTrailingZeros` gives the shortest
  digits on all three platforms (checked against node on JVM, Scala.js and Native), plain for a
  leading-digit exponent in `[-6, 21)` and `1.5e-7`/`1e+21` beyond; a SUBNORMAL is searched for by
  rounding the exact value, since the JVM prints `4.9E-324` where JS prints `5e-324`. A Float is
  still refused. `toFixed` answers JS's text for a non-finite value or one of `1e21` and more
  (`new BigDecimal(NaN)` threw) and keeps the sign of a negative rounding to zero; `toString(radix)`
  is translated only on an integer (it had truncated a fraction); unary `+` of a string is refused
  (`numeric-coercion`: it had been rendered as a STRING). KaTeX 75 -> 82.
- (a) `HashMap`, `LinkedHashMap` and `TreeMap` written bare are standard collections, not classes
  of the reference: an element read or store on one had been refused as `element-access-on-class`.
  A constant index below the length of a TypeScript tuple of plain elements (the checker's
  `[?, ?]` target, no optional or rest element) is in range as TypeScript itself proves it. KaTeX
  82 -> 86.
- (a) `padStart`/`padEnd` repeat a fill of several characters and cut it to the missing length (a
  `""` fill pads nothing); `padTo` with a string counted the whole fill as ONE element. Only a
  literal fill is read, since a null string stands for JS's `undefined` (a space) or its `null`
  (the text "null"). `repeat` throws for a negative count as JS's RangeError does, where Scala's
  `*` answered "". Each takes an `Int` or integer-literal count on a `String` receiver, or is
  refused (`js-string-pad`); checked against node.
- (a) An object literal is never absent: at an optional slot it builds the inner class and is
  wrapped present (`Nullable(C(…))`). At a `LinkedHashMap` slot it is a `mutable.LinkedHashMap` of
  its entries in the literal's order, as JS iterates an object's keys, refused where a key is
  integer-like (JS iterates those first, ascending). KaTeX 86 -> 87, bodies refusing
  `js-map-construction` 34 -> 25.
- (a) A read past the end is falsy where JS reads `undefined`: an unproven read of primitive
  elements tested for truthiness (`if (xs[i])`, `!m[k]`) asks for a present truthy element
  (`xs.lift(i).exists(…)`); as a value it still needs its guard. `xs[xs.length - k]` (k >= 1) is
  below the length by construction and needs only a guard proving `xs.length >= k`. Measured on
  ssg's three ports, the guard was rarely what refused a read: of the reads refused under a guard,
  3 had a call between the test and the read, and every other refused read had no guard on its
  receiver at all (most on an untyped receiver), so an aliasing analysis to admit intervening calls
  would move at most 3 bodies. Read-past-end refusal sites 359 -> 355.
- (a) A bare call several objects declare resolves to the body's own object where that object
  declares the name, as a bare identifier already did: a module's own function shadows every
  other. A consumer's name-wide `apiLookup` must leave out the names a file declares itself, or
  `buildExpression` in a MathML builder resolves to the HTML builder's (refused only because the
  types differed). KaTeX 89 -> 90 with the consumer's per-file lookup.
- (a) A return anywhere in the body's last LOOP leaves early (a boundary), and so does any return
  of a last `try` unless its block and its catch each end in a `return` or `throw` and its
  `finally` returns nothing, when the try's value is the function's. After a last loop a
  non-`Unit` function answers the absent value its result spells (it runs off its end), except
  after `while (true)` / `for (;;)` with no `break` at all, which never ends: an `unreachable`
  throw types the tail. KaTeX 90 -> 92.
- (a) A method called on a receiver whose class the reference declares takes that class's
  signature: its arguments are checked and rendered at the parameters' types. Without it a call
  on a member path (`this.gullet.macros.set(k, "x")`) passed arguments unchecked, and KaTeX's
  `parse` compiled a String into `Nullable[MacroDefinition]` only after an earlier riser let the
  body through. A parameter typed by the receiver class's own type parameter
  (`Namespace[V]#set(v: Nullable[V])`) is refused (`generic-receiver-parameter`): the slot names
  no type the body can check. KaTeX 92 -> 91, compile errors in emitted bodies 1 -> 0.
- (a) `x++`/`x--` as a value answers the value before the step (`{ val p = x; x -= 1; p }`, so
  `while (i--)` reads), on a numeric path only; a step whose lvalue holds a call or anything but
  names, member reads and literal indices is refused in any position, since `xs(f()) += 1` and the
  prefix form's re-read evaluate it twice. Terser 39 -> 40.
- (a) A JS array local handed to an `Array` slot at its last use is copied there (`toArray`), as
  at an immutable one: nothing else holds the buffer, and a Scala array cannot grow. Writes to an
  `Array`-typed receiver stay allowed; only the hand-over copies. KaTeX 91 -> 93.
- (a) An object literal's value is checked at the field or parameter it fills, as a call's
  argument is (an optional where a value is required is refused; it had been rendered bare and
  failed to compile), and after `if (!x) <leave>` an optional local or parameter the body never
  reassigns reads as its value for the rest of the block. KaTeX 93 -> 94.
- (a) A local's TS annotation is no run-time fact: one no Scala name spells (`ParseNode<"atom">`)
  is ignored where the local is never written after an initialiser that types itself (a typed
  value, or an object literal, which builds its tag's class or is refused); an empty array still
  needs the annotation to name its elements. KaTeX 94 -> 96.
- (a) A JS string's character is written out with JS's answer past either end: `s[i]` is a
  one-character string or `null` (standing for `undefined`), `charAt` answers `""`, `charCodeAt`
  answers `NaN` and is therefore a `Double` (refused at an `Int` slot, as terser's
  `getFullChar` is), `substring` clamps both bounds and swaps them; each takes an `Int` index (`substring`
  also a truncated `Double`), `substr` stays refused. Checked against node. String methods live in
  `BodyStrings`. Bodies refusing `js-string-index` 16 -> 6.
- (a) `String.fromCharCode(c, …)` of `Int` codes cuts each to its low 16 bits (JS's ToUint16) and
  joins the UTF-16 units; a fractional code is refused (`js-builtin`). Terser 40 -> 41.
- (a) A `T | null | undefined` annotation on a local is an optional `T` (`Nullable` where the
  target file writes that name, `Option` elsewhere), absent until assigned, so such a local needs
  no definite assignment. Under `if (x)`, a ternary's test or after `if (!x) <leave>`, an optional
  local reads as its value even where the body reassigns it elsewhere, provided nothing in the
  guarded part writes it and no nested function does. graphs-commons 57 -> 58.
- (a) An optional chain (`x?.p`, `x?.[i]`, `x?.m()`) is refused: the `?.` is a child token the
  renderings never read, so it was emitted as the plain read, which throws on an absent `x` where
  JS answers `undefined`. No body ssg's ports translate held one (translated unchanged); bodies
  that did were refused for other reasons only by luck.
- (a) A switch whose string labels name every member of an enumeration selector (the enum index's
  values) falls out — or runs `default` — only for an absent selector, so that arm is `case null`:
  a `case _` there is Scala's unreachable-case warning, an error under `-Werror` (graphs-commons'
  `toPaths` over `OpSetType`). Emitted-body compile errors 1 -> 0.
- (a) Every operand of a holding `&&` proves its optional present, as a bare `if (x)` does
  (`if (accept && replace) symbols[replace] = …` reads `replace.get`). KaTeX 96 -> 97.
- (a) `c ? a : b` is typed where its branches agree, each read as the test leaves it (narrowed,
  present), and `null` beside a reference type is that type; numbers of two types are left
  untyped, since Scala widens only literals and infers `AnyVal` for an `Int` beside a `Double`.
  KaTeX 97 -> 98.
- (a) A regex `test` reads alike only on a string argument: JS tests the text it makes of any
  value (`true` is "true"), and `findFirstIn` of an `Any` did not compile. With it the translator
  refuses every body terser's consumer had guarded with a text pattern (75 bodies, 0 of them
  translated once the patterns are gone).
- (a) A relational test (`<`, `<=`, `>`, `>=`) of a number against an unproven read of numeric
  elements answers false where the element is absent, as JS's comparison with `undefined` (NaN)
  does: `{ val v = x; xs.lift(i).exists(v <= _) }`, both operands evaluated in order. KaTeX 98 -> 100.
- (a) Unary `+` of `x.toFixed(k)` parses the decimal text back (`Double.parseDouble`, as JS reads
  it: a decimal, NaN or an infinity), so `+n.toFixed(4) + "em"` writes JS's text; unary `+` of
  any operand neither a number nor such a call is refused (`numeric-coercion`: a Boolean or an
  unknown value had been rendered `.toDouble`). KaTeX 100 -> 101.
- (a) Parity derive drops a single-name import the reference reads unqualified outside its
  imports and the derived file no longer does: translated bodies write every name fully
  qualified, so once they replace every user of `import scala.util.boundary` the import is unused,
  an error under `-Wunused:imports -Werror` (KaTeX's `UnicodeScripts`). An import read only
  implicitly is read in neither text and stays. Emitted-file compile errors 1 -> 0.
- (a) An optional compared with a present string, number or boolean compares the value it holds
  (`!(a.isDefined && a.get == b)` for `!==`), both operands evaluated once in order: Scala's `==`
  compared the wrapper, so rough.js's `o.fill !== NOS` had been emitted always true (in bodies
  declined for other reasons). Any other optional-against-value comparison is refused
  (`optional-comparison`).
- (a) `typeof x === "number"` holds for a number of ANY Scala width (`Byte` to `Double`, tested on
  `(x: Any)`; it had been `isInstanceOf[Double]`, false for an `Int`), either side and `!==`
  alike; `"undefined"`, `"object"`, `"function"` and every other tag, and `typeof` as a value, are
  refused, since one Scala null stands for JS's null and undefined and no single class is a
  function. `x instanceof String|Number|Boolean` is false (the port holds no wrapper objects);
  any other class must be one the reference declares (`Error` and `Map` had been tested as
  Scala's namesakes, an unknown right side as `isInstanceOf[Any]`). `Number.MAX_SAFE_INTEGER` is
  2^53 - 1 (it had been `Long.MaxValue`); `Number.isInteger` is refused. A call answering `Unit`
  fills no value slot and a tuple slot takes only that tuple (terser's `handleSlash` returned a
  skip's `Unit` and an `AstToken` where `(AstToken, Boolean)` was declared). Translated unchanged.
- (a) An optional MEMBER read (`this.f`, `x.f`) reads as its value where a guard proves it present:
  under `if (this.f)`, a ternary's test or after `if (!this.f) <leave>`, and after `if (!this.f) {
  …; this.f = v }` or `if (this.f == null) …` with `v` present and no else, for the reads that run
  in evaluation order before any call, construction, store or step, none inside a nested function
  (it may run later) or a loop holding one (a later turn runs after it). A local or parameter
  filled that way reads present for the rest of the block. KaTeX's `fetch`, `toText`, rough.js's
  `random`. A FRESH array (`xs.concat(ys)` of arrays, `slice`, `filter`) at a slot of another
  collection is copied there (`.to(ArrayBuffer)`, `toVector`, `toArray`): nothing else holds it
  (KaTeX `styleWrap`). A replacement chosen between literals (`c ? "a" : "b"`) is checked literal
  by literal (KaTeX `makeVerb`). An unproven read of primitive elements compared with `===`/`!==`
  answers `lift(i).exists(_ == v)` (JS's undefined equals no value) and `== null` its absence; an
  unproven Double read as an operand of `-`, `*`, `/`, `%`, `**`, a unary minus or `+` beside a
  number is `NaN`, which JS computes from undefined. KaTeX 101 -> 105, graphs-commons 58 -> 59.
- (b) Three consumer policies, each empty by default: `memberRenames` keyed by class
  (`AstToken.type` -> `tokenType`), read along the receiver's ancestry, since a global `type`
  rename broke the classes spelling it `` `type` ``; `JsConventions.truthiness`, the reference's
  method answering the JS truthiness of a value of no single type (`CompressorLike.option` ->
  `optionBool`); `JsConventions.flattenedBindings`, an enclosing function's object-literal binding
  the reference spread into the enclosing class (terser's tokenizer and parser state `S`), whose
  `S.f` reads the class's member, refused where a local shadows it or the class declares none.
  graphs-commons 59 -> 60, terser 41 -> 52; enclosing-function-binding refusal sites 340 -> 147.
- (a) A missing primitive element is `undefined`, never `null`: strict equality with null is
  always false, with the read still evaluated; loose equality with null tests absence. An unknown
  or optional element may itself hold null and keeps `read-past-end`. Strict comparisons of an
  optional with null or undefined are refused (`strict-null-optional`), since its one empty value
  cannot distinguish them. Reference element reads that represent both absence and stored null as
  null likewise refuse strict nullish comparisons (`strict-null-element`). A shadowing `undefined`
  binding is no missing-value literal.
- (a) A presence proof stops at a parameterless getter as at a call: its next read may be absent.
  Every receiver segment is visited before its final field; a getter in the middle may return a
  different field owner on the next read, so caching it would change JS's evaluation too.
  A fill proves presence only under a truthiness or loose-null check and from a value whose type
  excludes absence; `Any`, `AnyRef`, `Object`, `Matchable` and `Unit` prove nothing. A constructor
  operand shadowed by a local, parameter or enclosing binding is no global wrapper class.
- (a) Freshness follows a collection receiver's built-in `concat`/`slice`/`filter`, never a user
  class's method with the same name. Copying a collection changes its representation, not its
  numeric element type; a copy needing numeric conversion is refused (`array-element-conversion`).
