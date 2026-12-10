package balticporter.frontend.ts.dedicated

import balticporter.frontend.ts.RastNode
import BodySyntax.*

/** A JS array the body builds in a local and then hands to a slot the reference declares as an immutable collection. JS hands over the array itself; Scala must copy the buffer, and the copy is
  * unobservable only where the hand-over is the local's LAST use and nothing before it let the array escape.
  */
private[dedicated] trait BodyArrays extends BodyBounds with BodyStrings:

  // array methods that answer the receiver itself, so their result aliases the array
  private val aliasingMethods = Set("sort", "reverse", "fill", "copyWithin")

  // array methods that call their callback before they return and keep no reference to it
  private val synchronousCallbacks = Set("forEach", "map", "filter", "some", "every", "find", "findIndex", "reduce", "reduceRight", "flatMap")

  private val loopKinds     = Set("ForStatement", "ForInStatement", "ForOfStatement", "WhileStatement", "DoStatement")
  private val functionKinds = Set("ArrowFunction", "FunctionExpression", "FunctionDeclaration", "MethodDeclaration")

  /** `xs[i]` as JS reads it: a tuple record's field, a module object's `apply`, or an element or a map value, where JS answers `undefined` past the end or for an absent key and Scala throws, so a
    * read of references answers null there and any other read needs a length or key test on the same receiver around it.
    */
  protected def translateElementAccess(node: RastNode): String =
    val children = node.children
    val field    = if children.size >= 2 then tupleField(children.head, children(1)) else None
    if field.isDefined then s"${translateExpr(children.head)}.${field.get._2}"
    else if children.size < 2 then "??? /* bad element access */"
    else if objectApply(children.head).isDefined then
      // what the reference's `apply` answers for a key, absent ones included
      if isWriteTarget(node) then refuse("element-store-on-object")
      s"${translateExpr(children.head)}(${translateExpr(children(1))})"
    else
      // indexing reads a collection, a map or a string; on a declared class (a tuple the port reshaped) it reads nothing
      exprType(children.head).foreach { t =>
        if isSpecificClassType(t) || isOptionLike(t) then refuse("element-access-on-class")
      }
      // a JS index is a number; a Scala index must be an Int
      if exprType(children(1)).exists(t => t == "Double" || t == "Float") then refuse("fractional-index")
      // a JS string indexes to a one-character string, or `undefined` past its end; Scala's to a Char, or a throw
      if exprType(children.head).contains("String") then
        return if isWriteTarget(node) then
          refuse("js-string-index")
          s"${translateExpr(children.head)}(${translateExpr(children(1))})"
        else stringCharAt(children.head, children(1), "null")
      val obj      = translateExpr(children.head)
      val idx      = translateExpr(children(1))
      val recvType = exprType(children.head)
      val element  = recvType.flatMap(extractElementType)
      val value    = recvType.flatMap(mapValueType)
      // a key of the map's key type: an optional one is a key JS read after a guard Scala does not see
      for t <- recvType; k <- mapKeyType(t); have <- exprType(children(1)) do checkTypeCompatibility(have, k)
      if isWriteTarget(node) then
        // JS grows an array stored to at or past its end, where Scala throws: a length test on the same receiver must prove the index inside it
        if element.isDefined && !indexProven(node, children.head, children(1)) && !tupleProven(children.head, children(1)) then refuse("write-past-end")
        if recvType.exists(t => handOverConversions.contains(baseName(t))) then refuse("mutated-immutable-collection")
        s"$obj($idx)"
      else if element.exists(absentIsNull) then s"$obj.lift($idx).orNull"
      else if value.exists(absentIsNull) then s"$obj.getOrElse($idx, null)"
      else
        val proven =
          if value.isDefined then keyProven(node, children.head, children(1))
          else if element.isDefined then indexProven(node, children.head, children(1)) || tupleProven(children.head, children(1))
          else indexProven(node, children.head, children(1)) || tupleProven(children.head, children(1)) || keyProven(node, children.head, children(1))
        // an absent Double read only as an operand of arithmetic: JS computes NaN from `undefined`, as from NaN
        if !proven && element.orElse(value).contains("Double") && inArithmetic(node) then if value.isDefined then s"$obj.getOrElse($idx, Double.NaN)" else s"$obj.lift($idx).getOrElse(Double.NaN)"
        else
          if !proven then refuse("read-past-end")
          s"$obj($idx)"

  /** JS `xs.splice(start, count, ...items)` on a buffer: a negative start counts from the end, both bounds are clamped into the array, one argument removes to the end, the items are inserted where
    * the removed run was, and the removed elements are the answer. Every argument is evaluated, a spread copied, before the array changes. A bound must be a number; anything else is refused.
    */
  protected def translateSplice(node: RastNode, obj: RastNode, objExpr: String, args: List[RastNode], scalaArgs: List[String]): String =
    def bound(i: Int): String =
      val t = args.lift(i).flatMap(exprType)
      if !args.lift(i).exists(a => a.kind != "SpreadElement" && (intLiteral(a).isDefined || t.exists(Set("Int", "Double", "Float")))) then refuse("js-splice")
      // JS truncates toward zero and reads NaN as 0, as `toInt` does; an infinity saturates and is clamped alike
      if t.exists(x => x == "Double" || x == "Float") then s"(${scalaArgs.lift(i).getOrElse("0")}).toInt" else scalaArgs.lift(i).getOrElse("0")
    if !exprType(obj).exists(isMutableBuffer) || args.isEmpty then
      refuse("js-splice")
      s"$objExpr.remove(${scalaArgs.mkString(", ")})"
    else
      val (b, s0, d0, s, d, r, p) = (freshLabel("b"), freshLabel("s"), freshLabel("c"), freshLabel("i"), freshLabel("d"), freshLabel("r"), freshLabel("p"))
      val items                   = args.drop(2).zip(scalaArgs.drop(2)).map { (a, text) =>
        val n = freshLabel("a")
        if a.kind == "SpreadElement" then
          val from = a.children.headOption.flatMap(exprType).flatMap(extractElementType)
          if from.isEmpty then refuse("array-spread")
          for f <- from; e <- exprType(obj).flatMap(extractElementType) do checkTypeCompatibility(f, e)
          (n, s"val $n = ${text.stripSuffix("*")}.toList", true)
        else (n, s"val $n = $text", false)
      }
      val head =
        s"val $b = $objExpr; val $s0: Int = ${bound(0)}; ${if args.size >= 2 then s"val ${d0}: Int = ${bound(1)}; " else ""}${items.map(_._2).mkString("", "; ", if items.isEmpty then "" else "; ")}" +
          s"val $s = if ($s0 < 0) math.max($b.length + $s0, 0) else math.min($s0, $b.length); " +
          s"val $d = ${if args.size >= 2 then s"math.max(0, math.min($d0, $b.length - $s))" else s"$b.length - $s"}; "
      val used    = statementRoot ne node
      val removed = if used then s"val $r = $b.slice($s, $s + $d); " else ""
      val inserts =
        if items.isEmpty then ""
        else
          s"var $p = $s; " + items
            .map { (n, _, spread) =>
              if spread then s"$b.insertAll($p, $n); $p += $n.length" else s"$b.insert($p, $n); $p += 1"
            }
            .mkString("; ") + "; "
      s"{ $head$removed$b.remove($s, $d); $inserts${if used then r else "()"} }"

  /** The truthiness of a read `xs[i]` or `m[k]` of primitive elements that no guard proves present: JS reads an absent one as `undefined`, which is falsy, so the test asks for a present truthy
    * element (`xs.lift(i).exists(…)`). None for any other read, which renders as before.
    */
  protected def absentFalsyRead(node: RastNode): Option[() => String] =
    absentRead(node).map { (option, t) => () =>
      val e = freshLabel("e")
      s"${option()}.exists($e => ${truthinessTest(t, e)})"
    }

  /** A read `xs[i]` or `m[k]` of primitive elements no guard proves present, as the `Option` of the element it reads (`xs.lift(i)`, `m.get(k)`) and the element's type; none for any other read. Where
    * JS reads such an element only to test or compare it, `undefined` answers what an absent `Option` does.
    */
  protected def absentRead(node: RastNode): Option[(() => String, String)] =
    val children = node.children
    if node.kind != "ElementAccessExpression" || children.size < 2 || isWriteTarget(node) then None
    else
      val (recv, idx) = (children.head, children(1))
      val recvType    = exprType(recv)
      val plain       =
        tupleField(recv, idx).isDefined || objectApply(recv).isDefined || recvType.contains("String") ||
          recvType.exists(t => isSpecificClassType(t) || isOptionLike(t)) || exprType(idx).exists(t => t == "Double" || t == "Float")
      val element = recvType.flatMap(extractElementType)
      val value   = recvType.flatMap(mapValueType)
      val read    = element.map(("lift", _)).orElse(value.map(("get", _))).filterNot((_, t) => absentIsNull(t))
      val proven  =
        if value.isDefined then keyProven(node, recv, idx) else indexProven(node, recv, idx) || tupleProven(recv, idx)
      read.filter(_ => !plain && !proven).map { (how, t) =>
        val option = () =>
          for rt <- recvType; k <- mapKeyType(rt); have <- exprType(idx) do checkTypeCompatibility(have, k)
          s"${translateExpr(recv)}.$how(${translateExpr(idx)})"
        (option, t)
      }

  /** An element read whose reference representation cannot distinguish JS's null from an absent undefined. */
  protected def referenceElementRead(node: RastNode): Boolean =
    val n = unparenthesized(node)
    if Set("AsExpression", "TypeAssertionExpression", "NonNullExpression")(n.kind) && n.children.nonEmpty then referenceElementRead(n.children.head)
    else
      n.kind == "ElementAccessExpression" && n.children.size >= 2 && !isWriteTarget(n) &&
      tupleField(n.children.head, n.children(1)).isEmpty && objectApply(n.children.head).isEmpty && exprType(n).exists(absentIsNull)

  /** `a < b` (any of `<`, `<=`, `>`, `>=`) where an operand is a read past the end of numbers: JS compares `undefined` as NaN, false every way, which an absent `Option` answers; both operands are
    * evaluated, in order, whether the element is there or not. None where neither operand is such a read or the other is no number.
    */
  protected def comparedAbsentRead(lhs: RastNode, rhs: RastNode, op: String): Option[() => String] =
    val (l, r) = (absentRead(lhs).filter((_, t) => numericTypes(t)), absentRead(rhs).filter((_, t) => numericTypes(t)))
    if l.isDefined == r.isDefined then None
    else
      val other = if l.isDefined then rhs else lhs
      Option.when(exprType(other).exists(numericTypes)) { () =>
        val (o, v) = (freshLabel("o"), freshLabel("v"))
        l match
          case Some((option, _)) => s"{ val $o = ${option()}; val $v = ${translateExpr(rhs)}; $o.exists(_ $op $v) }"
          case None              => s"{ val $v = ${translateExpr(lhs)}; ${r.get._1()}.exists($v $op _) }"
      }

  // `n` is an operand of numeric arithmetic, whose result is NaN for an `undefined` operand as for a NaN one: `-`, `*`, `/`, `%`, `**`, a unary minus, and `+` beside a number
  private def inArithmetic(n: RastNode): Boolean =
    val arithmetic = Set("MinusToken", "AsteriskToken", "SlashToken", "PercentToken", "AsteriskAsteriskToken")
    var at         = n
    var up         = parentOf(n)
    while up.exists(_.kind == "ParenthesizedExpression") do
      at = up.get
      up = parentOf(at)
    up.exists { p =>
      p.kind == "BinaryExpression" && p.children.size == 2 && p.operator.exists { op =>
        arithmetic(op) || op == "PlusToken" && p.children.find(_ ne at).flatMap(exprType).exists(numericTypes)
      } || p.kind == "PrefixUnaryExpression" && p.operator.contains("MinusToken")
    }

  /** `a === b` (or `!==`, `==`, `!=`) where one operand is a read past the end of primitive elements: JS's `undefined` equals no number, string or boolean, which an absent `Option` answers, and
    * `== null` holds for the absent element alone. Both operands are evaluated, in order. None where neither operand is such a read, or the other is no value of the element's kind.
    */
  protected def equatedAbsentRead(lhs: RastNode, rhs: RastNode, negated: Boolean, strict: Boolean): Option[() => String] =
    def primitive(t: String) = numericTypes(t) || t == "Boolean" || t == "Char"
    val (l, r)               = (absentRead(lhs).filter((_, t) => primitive(t)), absentRead(rhs).filter((_, t) => primitive(t)))
    if l.isDefined == r.isDefined then None
    else
      val ((option, t), other) = if l.isDefined then (l.get, rhs) else (r.get, lhs)
      val nullish              = other.kind == "NullKeyword" || isUndefinedLiteral(other)
      val comparable           = exprType(other).exists(o => numericTypes(o) && numericTypes(t) || o == t && (o == "Boolean" || o == "String"))
      val shadowedUndefined    = other.kind == "Identifier" && other.text.contains("undefined") && isBoundIdentifier("undefined")
      if shadowedUndefined then None
      else
        Option.when(nullish || comparable) { () =>
          if strict && other.kind == "NullKeyword" then s"{ val _ = ${option()}; ${if negated then "true" else "false"} }"
          else if nullish then s"${option()}.${if negated then "isDefined" else "isEmpty"}"
          else
            val (o, v, e) = (freshLabel("o"), freshLabel("v"), freshLabel("e"))
            val test      =
              if l.isDefined then s"{ val $o = ${option()}; val $v = ${translateExpr(other)}; $o.exists($e => $e == $v) }"
              else s"{ val $v = ${translateExpr(other)}; ${option()}.exists($e => $e == $v) }"
            if negated then s"!($test)" else test
        }

  /** The buffer type of `const xs = []` whose last read is the body's own `return xs`, read off the declared result: JS returns the array itself, and a buffer of the result's element type holds every
    * element the result admits. None where the local or that return sits in a nested function, or the result names no element type the body can write.
    */
  protected def returnedBufferType(decl: RastNode, name: String): Option[String] =
    val uses                     = allNodes.filter(n => n.kind == "Identifier" && n.text.contains(name) && !decl.children.headOption.exists(_ eq n) && isRead(n)).toList
    def atBodyLevel(n: RastNode) = !ancestors(n).exists(a => functionKinds(a.kind))
    for
      last <- uses.lastOption
      if atBodyLevel(decl) && atBodyLevel(last) && parentOf(last).exists(_.kind == "ReturnStatement")
      rt <- declaredReturnType
      if handOverCopies.contains(baseName(rt)) || baseName(rt) == "ArrayBuffer"
      e <- extractElementType(rt)
      if writableType(e)
    yield s"scala.collection.mutable.ArrayBuffer[$e]"

  /** The conversion copying a FRESH array into the collection `slot` declares, where the two differ: `xs.concat(ys)`, `xs.slice(…)` and `xs.filter(…)` answer an array nothing else holds, so the copy
    * is unobservable. None for any other value.
    */
  protected def freshCopy(node: RastNode, slot0: String): Option[String] =
    val slot = memberIndex.dealias(slot0)
    val n    = unparenthesized(node)
    val call = Option.when(n.kind == "CallExpression")(n.children).flatMap(_.headOption).filter(c => c.kind == "PropertyAccessExpression" && c.children.size == 2)
    val ok   = call.exists { c =>
      exprType(c.children.head).exists(t => extractElementType(t).isDefined && !memberIndex.knowsType(baseName(t))) &&
      c.children(1).text.exists(Set("concat", "slice", "filter")) &&
      // `concat` appends a non-array argument as ONE element, which no Scala `concat` does
      (!c.children(1).text.contains("concat") || n.children.drop(1).forall(a => exprType(a).flatMap(extractElementType).isDefined))
    }
    for
      have <- exprType(n) if ok
      if extractElementType(have).isDefined && extractElementType(slot).isDefined && baseName(have) != baseName(slot)
      conv <- if isMutableBuffer(slot) then Some("to(scala.collection.mutable.ArrayBuffer)") else handOverCopies.get(baseName(slot))
    yield conv

  /** Checks a value at a slot as an argument or a returned value is checked; a fresh array copied there ([[freshCopy]]) is checked by its elements. */
  protected def checkAtSlot(node: RastNode, slot: String): Unit =
    if freshCopy(node, slot).isDefined then
      for have <- exprType(node); he <- extractElementType(have); we <- extractElementType(memberIndex.dealias(slot)) do
        val (from, to) = (baseName(memberIndex.dealias(he)), baseName(memberIndex.dealias(we)))
        if from != to && numericTypes(from) && numericTypes(to) then refuse("array-element-conversion")
        checkTypeCompatibility(he, we, subtypes = handOverConversions.contains(baseName(memberIndex.dealias(slot))))
    else exprType(node).foreach(checkTypeCompatibility(_, slot))

  /** The local `id` reads, copied into the immutable collection `slot` declares; refused unless the copy is unobservable. */
  protected def handOver(id: RastNode, rendered: String, slot: String): String =
    if !isLastUseOfFreshLocal(id) then refuse("array-hand-over-not-last-use")
    s"$rendered.${handOverCopies(baseName(slot))}"

  private def ancestors(n: RastNode): List[RastNode] =
    Iterator.iterate(parentOf(n))(p => p.flatMap(parentOf)).takeWhile(_.isDefined).flatten.toList

  private def encloses(outer: RastNode, inner: RastNode): Boolean = ancestors(inner).exists(_ eq outer)

  private def allNodes: Iterator[RastNode] =
    def walk(n: RastNode): Iterator[RastNode] = Iterator.single(n) ++ n.children.iterator.flatMap(walk)
    walk(entry.bodyNode)

  /** True when `id` is the last read of a local the body declares exactly once, initialised with a fresh array literal, and every earlier read is a member read, an element access or a `for … of`,
    * with no loop or function around `id` that the declaration is outside of, and any closure holding an earlier read run by an array method before it returns.
    */
  private def isLastUseOfFreshLocal(id: RastNode): Boolean =
    id.text.exists { name =>
      val binders = allNodes
        .filter(n => Set("VariableDeclaration", "Parameter", "BindingElement", "FunctionDeclaration")(n.kind) && n.children.headOption.exists(c => c.kind == "Identifier" && c.text.contains(name)))
        .toList
      binders match
        case List(decl) if decl.kind == "VariableDeclaration" && decl.children.lastOption.exists(_.kind == "ArrayLiteralExpression") =>
          // in source order, which a pre-order walk of the tree keeps
          val uses = allNodes.filter(n => n.kind == "Identifier" && n.text.contains(name) && !(n eq decl.children.head) && isRead(n)).toList
          uses.lastOption.exists(_ eq id) &&
          ancestors(id).filter(a => loopKinds(a.kind) || functionKinds(a.kind)).forall(a => encloses(a, decl)) &&
          uses.filterNot(_ eq id).forall(u => staysLocal(u) && closuresRunInPlace(u, decl))
        case _ => false
    }

  // an identifier in a property name's or an object key's place names no binding
  private def isRead(n: RastNode): Boolean =
    parentOf(n) match
      case Some(p) if p.kind == "PropertyAccessExpression" => p.children.headOption.exists(_ eq n)
      case Some(p) if p.kind == "PropertyAssignment"       => !p.children.headOption.exists(_ eq n)
      case _                                               => true

  // a read that uses the array without handing it anywhere: a member read, an element access, the iterable of a `for … of`
  private def staysLocal(u: RastNode): Boolean =
    parentOf(u) match
      case Some(p) if p.kind == "PropertyAccessExpression" => !p.children.lastOption.flatMap(_.text).exists(aliasingMethods)
      case Some(p) if p.kind == "ElementAccessExpression"  => p.children.headOption.exists(_ eq u)
      case Some(p) if p.kind == "ForOfStatement"           => p.children.lift(1).exists(_ eq u)
      case _                                               => false

  // every function around `u` that the declaration is outside of is a callback an array method runs before it returns
  private def closuresRunInPlace(u: RastNode, decl: RastNode): Boolean =
    ancestors(u).filter(a => functionKinds(a.kind) && !encloses(a, decl)).forall { f =>
      parentOf(f).exists { call =>
        call.kind == "CallExpression" && !call.children.headOption.exists(_ eq f) && call.children.headOption.exists { callee =>
          callee.kind == "PropertyAccessExpression" && callee.children.size >= 2 && callee.children.last.text.exists(synchronousCallbacks) &&
          exprType(callee.children.head).exists(t => extractElementType(t).isDefined)
        }
      }
    }
