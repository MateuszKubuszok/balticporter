package balticporter.frontend.ts

import balticporter.frontend.ts.dedicated.{ DefmethodBodyTranslator, DefmethodEntry }

/** Values JS computes where Scala needs a stated answer: a fresh array is copied into the slot's collection, a read past the end compared or used in arithmetic answers what JS's `undefined` does, and
  * a replacement chosen between literals is checked literal by literal.
  */
class DefmethodBodySlotsSpec extends munit.FunSuite:

  private def node(kind:   String, children: RastNode*): RastNode = RastNode(kind, 0, (0, 0), children = children.toList)
  private def ident(name:  String):                      RastNode = RastNode("Identifier", 0, (0, 0), text = Some(name))
  private def str(s:       String):                      RastNode = RastNode("StringLiteral", 0, (0, 0), value = Some(RastValue.Str(s)))
  private def num(n:       Double):                      RastNode = RastNode("NumericLiteral", 0, (0, 0), value = Some(RastValue.Num(n)))
  private def ret(e:       RastNode):                    RastNode = node("ReturnStatement", e)
  private def block(stmts: RastNode*):                   RastNode = node("Block", stmts*)
  private def prop(obj:    RastNode, p:      String):    RastNode = node("PropertyAccessExpression", obj, ident(p))
  private def call(callee: RastNode, args:   RastNode*): RastNode = node("CallExpression", (callee :: args.toList)*)

  private val src =
    """package p
      |object Obj {
      |  def makeSpan(classes: scala.collection.mutable.ArrayBuffer[String]): Span = ???
      |}
      |final class Span(val width: Double)
      |""".stripMargin
  private val (_, mi, cs, _) = ReferenceSignatures.buildIndices(List("Obj" -> src))
  private val callees        = ReferenceSignatures.CalleeIndex(List(ReferenceSignatures.MemberRef("Obj", "makeSpan", "Obj", isPrivate = false)), Set("Obj"))
  private val oracle         = ReferenceSignatures.TypeOracle.fromEntries(
    List(
      "Obj" -> ReferenceSignatures.MethodSig("makeSpan", List(ReferenceSignatures.ParamSig("classes", "scala.collection.mutable.ArrayBuffer[String]")), "Span")
    )
  )

  private def translate(body: RastNode, paramTypes: Map[String, String], returnType: String) =
    DefmethodBodyTranslator.translateBody(
      DefmethodEntry("_free_", "test", paramTypes.keys.toList, body),
      Nil,
      "    ",
      returnType = Some(returnType),
      paramTypes = paramTypes,
      calleeIndex = callees,
      memberIndex = mi,
      ctorSchema = cs,
      oracle = oracle,
      enclosingOwner = Some("Obj")
    )

  test("a fresh array is copied into a buffer slot, where an array held elsewhere is refused"):
    val arrays = Map("classes" -> "Array[String]", "more" -> "Array[String]")
    val fresh  = translate(block(ret(call(ident("makeSpan"), call(prop(ident("classes"), "concat"), ident("more"))))), arrays, "Span")
    assert(fresh.isComplete, fresh.refusalReasons.toString)
    assert(fresh.scalaBody.contains("(classes ++ more).to(scala.collection.mutable.ArrayBuffer)"), fresh.scalaBody)
    val held = translate(block(ret(call(ident("makeSpan"), ident("classes")))), arrays, "Span")
    assert(held.refusalReasons.exists(_.startsWith("argument-type-mismatch")), held.refusalReasons.toString)
    val element = translate(block(ret(call(ident("makeSpan"), call(prop(ident("classes"), "concat"), str("x"))))), arrays, "Span")
    assert(!element.isComplete, element.scalaBody)

  test("an equality against a read past the end of numbers answers false, and `== null` holds for the absent element"):
    def eq(op: String, l: RastNode, r: RastNode) = RastNode("BinaryExpression", 0, (0, 0), children = List(l, r), operator = Some(op))
    val read                                     = node("ElementAccessExpression", ident("xs"), ident("i"))
    val types                                    = Map("xs" -> "scala.collection.mutable.ArrayBuffer[Int]", "i" -> "Int")
    val r                                        = translate(block(ret(eq("EqualsEqualsEqualsToken", read, num(14)))), types, "Boolean")
    assert(r.isComplete, r.refusalReasons.toString)
    assert(r.scalaBody.contains("xs.lift(i)") && r.scalaBody.contains(".exists("), r.scalaBody)
    val absent = translate(block(ret(eq("ExclamationEqualsToken", read, RastNode("NullKeyword", 0, (0, 0))))), types, "Boolean")
    assert(absent.isComplete, absent.refusalReasons.toString)
    assertNoDiff(absent.scalaBody.trim, "xs.lift(i).isDefined")
    val bare = translate(block(ret(read)), types, "Int")
    assert(bare.refusalReasons.contains("read-past-end"), bare.refusalReasons.toString)

  test(
    "a read past the end of Doubles in arithmetic is NaN, as JS computes from undefined; read as a value it is still refused"
  ):
    def op(o: String, l: RastNode, r: RastNode) = RastNode("BinaryExpression", 0, (0, 0), children = List(l, r), operator = Some(o))
    val read                                    = node("ElementAccessExpression", ident("xs"), ident("i"))
    val types                                   = Map("xs" -> "scala.collection.mutable.ArrayBuffer[Double]", "i" -> "Int")
    val r                                       = translate(block(ret(op("AsteriskToken", read, num(2)))), types, "Double")
    assert(r.isComplete, r.refusalReasons.toString)
    assert(r.scalaBody.contains("xs.lift(i).getOrElse(Double.NaN) * 2"), r.scalaBody)
    val text = translate(block(ret(op("PlusToken", read, str("em")))), types, "String")
    assert(text.refusalReasons.contains("read-past-end"), text.refusalReasons.toString)

  test("a replacement chosen between literals is rendered when every literal reads alike"):
    def cond(a: String, b: String) = node("ConditionalExpression", ident("flag"), str(a), str(b))
    val regex                      = RastNode("RegularExpressionLiteral", 0, (0, 0), value = Some(RastValue.Str("/ /g")))
    val ok                         = translate(block(ret(call(prop(ident("s"), "replace"), regex, cond("a", "b")))), Map("s" -> "String", "flag" -> "Boolean"), "String")
    assert(ok.isComplete, ok.refusalReasons.toString)
    assert(ok.scalaBody.contains("replaceAllIn(s, (if (flag) \"a\" else \"b\"))"), ok.scalaBody)
    val dollar = translate(block(ret(call(prop(ident("s"), "replace"), regex, cond("a", "$&")))), Map("s" -> "String", "flag" -> "Boolean"), "String")
    assert(dollar.refusalReasons.contains("replace-replacement-pattern"), dollar.refusalReasons.toString)
