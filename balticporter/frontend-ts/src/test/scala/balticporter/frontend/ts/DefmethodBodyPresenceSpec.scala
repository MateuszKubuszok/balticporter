package balticporter.frontend.ts

import balticporter.frontend.ts.dedicated.{ DefmethodBodyTranslator, DefmethodEntry }

/** An optional member read a guard proves present reads as its value, up to the first thing that could change it: under `if (this.f)`, and after `if (!this.f) { this.f = v }`. */
class DefmethodBodyPresenceSpec extends munit.FunSuite:

  private def node(kind:   String, children: RastNode*):             RastNode = RastNode(kind, 0, (0, 0), children = children.toList)
  private def ident(name:  String):                                  RastNode = RastNode("Identifier", 0, (0, 0), text = Some(name))
  private def str(s:       String):                                  RastNode = RastNode("StringLiteral", 0, (0, 0), value = Some(RastValue.Str(s)))
  private def ret(e:       RastNode):                                RastNode = node("ReturnStatement", e)
  private def block(stmts: RastNode*):                               RastNode = node("Block", stmts*)
  private def expr(e:      RastNode):                                RastNode = node("ExpressionStatement", e)
  private def prop(obj:    RastNode, p:      String):                RastNode = node("PropertyAccessExpression", obj, ident(p))
  private def call(callee: RastNode, args:   RastNode*):             RastNode = node("CallExpression", (callee :: args.toList)*)
  private def thisKw:                                                RastNode = RastNode("ThisKeyword", 0, (0, 0))
  private def nullKw:                                                RastNode = RastNode("NullKeyword", 0, (0, 0))
  private def bin(op:      String, l:        RastNode, r: RastNode): RastNode = RastNode("BinaryExpression", 0, (0, 0), children = List(l, r), operator = Some(op))
  private def not(e:       RastNode):                                RastNode = RastNode("PrefixUnaryExpression", 0, (0, 0), children = List(e), operator = Some("ExclamationToken"))
  private def assign(l:    RastNode, r:      RastNode):              RastNode = expr(bin("EqualsToken", l, r))
  private def ifThen(c:    RastNode, t:      RastNode):              RastNode = node("IfStatement", c, t)

  private val src =
    """package p
      |final class Parser(x: Int) {
      |  var next: Nullable[Token] = Nullable.Null
      |  var character: Nullable[String] = Nullable.Null
      |  var unknown: Nullable[Any] = Nullable.Null
      |  def fetchNew(): Token = ???
      |  def fetchUnknown(): Any = ???
      |  def touch(): Unit = ()
      |}
      |final class Token(val text: String)
      |final class Changing {
      |  def next: Nullable[Token] = ???
      |  def container: Holder = ???
      |  def fallback(): Token = ???
      |}
      |final class Holder {
      |  var next: Nullable[Token] = Nullable.Null
      |}
      |final class Stable(val container: Holder) {
      |  def fallback(): Token = ???
      |}
      |""".stripMargin
  private val (ci, mi, cs, _) = ReferenceSignatures.buildIndices(List("Parser" -> src))

  private def translate(body: RastNode, returnType: String, owner: String = "Parser", paramTypes: Map[String, String] = Map.empty) =
    DefmethodBodyTranslator.translateBody(
      DefmethodEntry(owner, "test", paramTypes.keys.toList, body),
      Nil,
      "    ",
      returnType = Some(returnType),
      paramTypes = paramTypes,
      calleeIndex = ci,
      memberIndex = mi,
      ctorSchema = cs
    )

  private val nextField = prop(thisKw, "next")
  private def fill      = ifThen(bin("EqualsEqualsToken", prop(thisKw, "next"), nullKw), block(assign(prop(thisKw, "next"), call(prop(thisKw, "fetchNew")))))

  test("after `if (this.f == null) { this.f = v }` the field reads present"):
    val r = translate(block(fill, ret(prop(thisKw, "next"))), "Token")
    assert(r.isComplete, r.refusalReasons.toString)
    assert(r.scalaBody.contains("this.next.get"), r.scalaBody)

  test("a strict null fill does not fill an undefined optional"):
    val strictFill = ifThen(
      bin("EqualsEqualsEqualsToken", prop(thisKw, "next"), nullKw),
      block(assign(prop(thisKw, "next"), call(prop(thisKw, "fetchNew"))))
    )
    val r = translate(block(strictFill, ret(prop(thisKw, "next"))), "Token")
    assert(r.refusalReasons.contains("optional-at-required-slot"), r.scalaBody)
    val comparison = translate(block(ret(bin("EqualsEqualsEqualsToken", prop(thisKw, "next"), nullKw))), "Boolean")
    assert(comparison.refusalReasons.contains("strict-null-optional"), comparison.scalaBody)

  test("a call between the fill and the read could change the field, so the read stays optional"):
    val r = translate(block(fill, expr(call(prop(thisKw, "touch"))), ret(prop(thisKw, "next"))), "Token")
    assert(r.refusalReasons.contains("optional-at-required-slot"), r.refusalReasons.toString)

  test("a getter can return a different optional on its next read"):
    val body = block(node("IfStatement", prop(thisKw, "next"), block(ret(prop(thisKw, "next"))), block(ret(call(prop(thisKw, "fallback"))))))
    val r    = translate(body, "Token", owner = "Changing")
    assert(r.refusalReasons.contains("optional-at-required-slot"), r.scalaBody)

  test("a getter in the receiver path can return a different field owner on its next read"):
    def field = prop(prop(thisKw, "container"), "next")
    val body  = block(node("IfStatement", field, block(ret(field))), ret(call(prop(thisKw, "fallback"))))
    val r     = translate(body, "Token", owner = "Changing")
    assert(r.refusalReasons.contains("optional-at-required-slot"), r.scalaBody)
    assert(!r.scalaBody.contains("this.container.next.get"), r.scalaBody)
    val stable = translate(body, "Token", owner = "Stable")
    assert(stable.isComplete, stable.refusalReasons.toString)
    assert(stable.scalaBody.contains("this.container.next.get"), stable.scalaBody)

  test("a fill from Any may itself be undefined"):
    val field = prop(thisKw, "unknown")
    val fill  = ifThen(bin("EqualsEqualsToken", field, nullKw), block(assign(prop(thisKw, "unknown"), call(prop(thisKw, "fetchUnknown")))))
    val body  = block(fill, ret(bin("EqualsEqualsEqualsToken", node("TypeOfExpression", prop(thisKw, "unknown")), str("string"))))
    val r     = translate(body, "Boolean")
    assert(r.isComplete, r.refusalReasons.toString)
    assert(!r.scalaBody.contains("this.unknown.get"), r.scalaBody)

  test("a parameter named undefined cannot prove a null fill"):
    val fill = ifThen(
      bin("EqualsEqualsToken", prop(thisKw, "next"), ident("undefined")),
      block(assign(prop(thisKw, "next"), call(prop(thisKw, "fetchNew"))))
    )
    val r = translate(block(fill, ret(prop(thisKw, "next"))), "Token", paramTypes = Map("undefined" -> "Int"))
    assert(r.refusalReasons.contains("optional-at-required-slot"), r.scalaBody)

  test("a read that is the receiver of the first call is still read before it"):
    val r = translate(block(fill, ret(prop(prop(thisKw, "next"), "text"))), "String")
    assert(r.isComplete, r.refusalReasons.toString)
    assert(r.scalaBody.contains("this.next.get.text"), r.scalaBody)

  test("under `if (this.f)` the field reads present, and not where the test fails"):
    val r = translate(
      block(node("IfStatement", prop(thisKw, "character"), block(ret(prop(thisKw, "character"))), block(ret(str(" "))))),
      "String"
    )
    assert(r.isComplete, r.refusalReasons.toString)
    assert(r.scalaBody.contains("return this.character.get") || r.scalaBody.contains("this.character.get"), r.scalaBody)
    val wrong = translate(block(ifThen(not(prop(thisKw, "character")), block(ret(prop(thisKw, "character")))), ret(str(" "))), "String")
    assert(wrong.refusalReasons.contains("optional-at-required-slot"), wrong.refusalReasons.toString)
