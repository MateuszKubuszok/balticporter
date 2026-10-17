package balticporter.frontend.ts

import balticporter.frontend.ts.dedicated.{ DefmethodBodyTranslator, DefmethodEntry, JsConventions }

/** What a consumer's policy names: a member renamed for one class is read under the reference's name, a value of no single type is tested through the reference's own truthiness method, and an
  * enclosing function's binding flattened into the enclosing class reads that class's members. Each empty policy changes nothing.
  */
class DefmethodBodyConventionsSpec extends munit.FunSuite:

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
      |final class Token(val tokenType: String, val value: String)
      |trait Comp {
      |  def option(name: String): Any
      |  def optionBool(name: String): Boolean = ???
      |}
      |final class Tokenizer(val text: String) {
      |  var pos: Int = 0
      |}
      |""".stripMargin
  private val (_, mi, cs, _) = ReferenceSignatures.buildIndices(List("P" -> src))

  private def translate(
    body:        RastNode,
    paramTypes:  Map[String, String],
    returnType:  String,
    renames:     Map[String, String] = Map.empty,
    conventions: JsConventions = JsConventions.plain,
    outer:       Set[String] = Set.empty
  ) =
    DefmethodBodyTranslator.translateBody(
      DefmethodEntry("_free_", "test", paramTypes.keys.toList, body, outerScope = outer),
      Nil,
      "    ",
      returnType = Some(returnType),
      paramTypes = paramTypes,
      memberIndex = mi,
      ctorSchema = cs,
      memberRenames = renames,
      conventions = conventions,
      enclosingClass = Some("Tokenizer")
    )

  test("a member the consumer renamed for one class is read under the reference's name on that class only"):
    val r = translate(block(ret(prop(ident("t"), "type"))), Map("t" -> "Token"), "String", renames = Map("Token.type" -> "tokenType"))
    assert(r.isComplete, r.refusalReasons.toString)
    assertNoDiff(r.scalaBody.trim, "t.tokenType")
    val unrenamed = translate(block(ret(prop(ident("t"), "type"))), Map("t" -> "Token"), "String")
    assert(unrenamed.refusalReasons.contains("wrong-member-access"), unrenamed.refusalReasons.toString)

  test("the truthiness of a value of no single type is the reference's own truthiness method"):
    val body = block(node("IfStatement", call(prop(ident("c"), "option"), str("x")), block(ret(num(1)))), ret(num(0)))
    val r    = translate(body, Map("c" -> "Comp"), "Int", conventions = JsConventions(truthiness = Map("Comp.option" -> "optionBool")))
    assert(r.isComplete, r.refusalReasons.toString)
    assert(r.scalaBody.contains("c.optionBool(\"x\")"), r.scalaBody)
    val plain = translate(body, Map("c" -> "Comp"), "Int")
    assert(plain.refusalReasons.contains("truthiness-unknown-type"), plain.refusalReasons.toString)

  test("a field of an enclosing function's binding the consumer names as flattened reads the enclosing class's member"):
    def run(body: RastNode, flattened: Set[String]) = translate(body, Map.empty, "Int", conventions = JsConventions(flattenedBindings = flattened), outer = Set("S"))
    val r                                           = run(block(ret(prop(ident("S"), "pos"))), Set("S"))
    assert(r.isComplete, r.refusalReasons.toString)
    assertNoDiff(r.scalaBody.trim, "pos")
    assert(run(block(ret(prop(ident("S"), "pos"))), Set.empty).refusalReasons.contains("enclosing-function-binding"))
    assert(run(block(ret(prop(ident("S"), "line"))), Set("S")).refusalReasons.contains("wrong-member-access"))
