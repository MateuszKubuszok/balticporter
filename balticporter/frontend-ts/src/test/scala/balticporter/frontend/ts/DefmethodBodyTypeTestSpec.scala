package balticporter.frontend.ts

import balticporter.frontend.ts.dedicated.{ DefmethodBodyTranslator, DefmethodEntry }

/** `typeof` and `instanceof` answer what JS answers, or are refused: every number is a "number", and a tag or a class no Scala test tells apart is no test. */
class DefmethodBodyTypeTestSpec extends munit.FunSuite:

  private def node(kind:  String, children: RastNode*):  RastNode = RastNode(kind, 0, (0, 0), children = children.toList)
  private def ident(name: String):                       RastNode = RastNode("Identifier", 0, (0, 0), text = Some(name))
  private def str(s:      String):                       RastNode = RastNode("StringLiteral", 0, (0, 0), value = Some(RastValue.Str(s)))
  private def bin(op: String, l: RastNode, r: RastNode): RastNode =
    RastNode("BinaryExpression", 0, (0, 0), children = List(l, r), operator = Some(op))
  private def typeOf(e: RastNode): RastNode = node("TypeOfExpression", e)

  private def translate(e: RastNode, paramTypes: Map[String, String], memberIndex: ReferenceSignatures.MemberIndex = ReferenceSignatures.MemberIndex.empty) =
    DefmethodBodyTranslator.translateBody(
      DefmethodEntry("_free_", "test", paramTypes.keys.toList, node("Block", node("ReturnStatement", e))),
      Nil,
      "    ",
      returnType = Some("Boolean"),
      paramTypes = paramTypes,
      memberIndex = memberIndex
    )

  test("typeof x === \"number\" holds for a number of any width"):
    val r = translate(bin("EqualsEqualsEqualsToken", typeOf(ident("x")), str("number")), Map("x" -> "Any"))
    assert(r.isComplete, r.refusalReasons.toString)
    assertNoDiff(
      r.scalaBody.trim,
      "((x: Any) match { case _: Byte | _: Short | _: Int | _: Long | _: Float | _: Double => true; case _ => false })"
    )

  test("the tag may stand on the left, and !== negates the test"):
    val r = translate(bin("ExclamationEqualsEqualsToken", str("string"), typeOf(ident("x"))), Map("x" -> "Any"))
    assert(r.isComplete, r.refusalReasons.toString)
    assertNoDiff(r.scalaBody.trim, "!(x: Any).isInstanceOf[String]")

  test("a tag one Scala null or no single class answers is refused, and so is typeof as a value"):
    for tag <- List("undefined", "object", "function", "bigint") do
      val r = translate(bin("EqualsEqualsEqualsToken", typeOf(ident("x")), str(tag)), Map("x" -> "Any"))
      assert(r.refusalReasons.contains("typeof-tag"), s"$tag: ${r.refusalReasons}")
    val value = translate(bin("EqualsEqualsEqualsToken", typeOf(ident("x")), ident("t")), Map("x" -> "Any", "t" -> "String"))
    assert(value.refusalReasons.contains("typeof-tag"), value.refusalReasons.toString)

  test("typeof of an Option is refused: the wrapper carries no tag of its value"):
    val r = translate(bin("EqualsEqualsEqualsToken", typeOf(ident("x")), str("number")), Map("x" -> "Option[Double]"))
    assert(r.refusalReasons.contains("typeof-optional"), r.refusalReasons.toString)

  test("a constructor parameter named like a wrapper is not the global wrapper class"):
    val r = translate(bin("InstanceOfKeyword", ident("x"), ident("String")), Map("x" -> "Any", "String" -> "Any"))
    assert(r.refusalReasons.contains("instanceof-unknown-class"), r.scalaBody)

  test(
    "instanceof a JS built-in is refused, a wrapper class holds for no primitive, and a class the reference declares is tested"
  ):
    val builtin = translate(bin("InstanceOfKeyword", ident("x"), ident("Error")), Map("x" -> "Any"))
    assert(builtin.refusalReasons.contains("instanceof-unknown-class"), builtin.refusalReasons.toString)
    val wrapper = translate(bin("InstanceOfKeyword", ident("x"), ident("String")), Map("x" -> "Any"))
    assert(wrapper.isComplete, wrapper.refusalReasons.toString)
    assertNoDiff(wrapper.scalaBody.trim, "{ val _ = x; false }")
    val known = translate(
      bin("InstanceOfKeyword", ident("x"), ident("Span")),
      Map("x" -> "Any"),
      ReferenceSignatures.MemberIndex(Map("Span" -> Set("width")))
    )
    assert(known.isComplete, known.refusalReasons.toString)
    assert(known.scalaBody.contains("x.isInstanceOf[Span]"), known.scalaBody)
