package balticporter.frontend.ts.dedicated

import balticporter.frontend.ts.{ RastNode, RastValue }

import BodySyntax.*

/** JS's `typeof x === "<tag>"` written as a run-time test answering what JS answers: every number is a "number", whatever its Scala width. A tag no Scala test tells apart is refused: one null stands
  * for JS's null ("object") and undefined ("undefined"), and a function or an object has no single Scala class.
  */
private[dedicated] trait BodyTypeTests extends BodyScope:

  /** The test `typeof operand === tag` holds, evaluating the operand once. */
  protected def typeofTest(operand: RastNode, tag: RastNode): String =
    val tpe = exprType(operand)
    // TS narrows a union by the test; Scala does not, so a later use of the narrowed operand would not typecheck
    if tpe.exists(_.contains("|")) then refuse("typeof-narrowing")
    // an Option wraps its value, so no test on the wrapper reads the value's tag
    if tpe.exists(t => isOptionLike(t) && !isNullableType(t)) then refuse("typeof-optional")
    // a Scala Char is a JS one-character string, which no class test of it says
    if tpe.contains("Char") then refuse("typeof-tag")
    val v = s"(${translateExpr(operand)}: Any)"
    tag.value match
      case Some(RastValue.Str("string"))  => s"$v.isInstanceOf[String]"
      case Some(RastValue.Str("boolean")) => s"$v.isInstanceOf[Boolean]"
      case Some(RastValue.Str("number"))  =>
        s"($v match { case _: Byte | _: Short | _: Int | _: Long | _: Float | _: Double => true; case _ => false })"
      case _ =>
        refuse("typeof-tag")
        "???"
