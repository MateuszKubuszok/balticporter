package balticporter.corpus

import balticporter.testkit.PortSuite

import java.nio.file.{ Files, Path }

/** An inherited unbound reference takes its receiver contract from the target SAM, not the method's declaring class. */
class SamLambdaTargetParameterSpec extends PortSuite:

  test("an inherited unbound method reference keeps the target SAM receiver type") {
    val p = port(
      """package samtarget;
        |import java.util.function.Function;
        |class Base {
        |  public float weight() { return 1f; }
        |}
        |class Derived extends Base { }
        |class Uses {
        |  Function<Derived, Float> mapper() { return Base::weight; }
        |}
        |""".stripMargin
    )

    assertEmitsMatch(p, "(?:java\\.util\\.function\\.)?Function\\[(?:samtarget\\.)?Derived,")
    // Both an explicit Derived parameter and contextual SAM inference preserve the contract.
    // Annotating the receiver as Base instead produces the wrong apply signature on Scala.js.
    assertEmitsMatch(p, "\\(\\(`?self\\$`?(?:: (?:samtarget\\.)?Derived)?\\) => self\\$\\.weight\\(\\)\\)")
  }

  test("an inherited generic reference compiles in comparator fallback and direct SAM contexts") {
    val p = port(
      """package samcomparing;
        |import java.util.Comparator;
        |import java.util.function.Function;
        |class Base<V> {
        |  public float weight() { return 1f; }
        |}
        |class Derived<V> extends Base<V> { }
        |class Uses<V> {
        |  Comparator<Derived<V>> comparator() {
        |    return Comparator.comparing(Base<V>::weight);
        |  }
        |  Function<Derived<V>, Float> mapper() { return Base<V>::weight; }
        |}
        |""".stripMargin
    )

    assertEmitsMatch(p, "(?:java\\.util\\.)?Comparator\\[(?:samcomparing\\.)?Derived\\[V\\]\\]")
    assertEmitsMatch(
      p,
      "\\(\\(`?self\\$`?\\) => self\\$\\.weight\\(\\)\\): java\\.util\\.function\\.Function\\[samcomparing\\.Derived\\[V\\], java\\.lang\\.Float\\]\\)"
    )
    val dir   = Files.createTempDirectory("sam-target-generic-src")
    val files = p.after.units.map(p.emitter.emitUnit).zipWithIndex.map { (text, n) =>
      val file = dir.resolve(s"U$n.scala"); Files.writeString(file, text); file.toString
    }
    val out    = Files.createTempDirectory("sam-target-generic-out")
    val stdlib = List(classOf[scala.Option[?]], classOf[scala.deriving.Mirror]).map(c => Path.of(c.getProtectionDomain.getCodeSource.getLocation.toURI).toString).distinct
    val result = dotty.tools.dotc.Main.process(("-classpath" :: stdlib.mkString(java.io.File.pathSeparator) :: "-d" :: out.toString :: files).toArray)
    assert(
      !result.hasErrors,
      s"generic comparator emission does not compile:\n${result.allErrors.map(_.msg.message).mkString("\n")}\n${p.out}"
    )
  }

  test("unbound argument slots keep target narrowing and boxed result types") {
    val p = port(
      """package samarguments;
        |import java.util.function.BiFunction;
        |class Base {
        |  public float weight(Object value) { return 1f; }
        |}
        |class Derived extends Base { }
        |class Uses {
        |  BiFunction<Derived, String, Float> mapper() { return Base::weight; }
        |}
        |""".stripMargin
    )

    assertEmitsMatch(
      p,
      "(?:java\\.util\\.function\\.)?BiFunction\\[(?:samarguments\\.)?Derived, java\\.lang\\.String, java\\.lang\\.Float\\]"
    )
    assertEmitsMatch(
      p,
      "\\(\\(`?self\\$`?(?:: (?:samarguments\\.)?Derived)?, `?a0\\$`?(?:: java\\.lang\\.String)?\\) => self\\$\\.weight\\(a0\\$\\)\\)"
    )
  }

  test("explicit SAM typing keeps wildcards nested inside its parameter type") {
    val p = port(
      """package samnested;
        |import java.util.List;
        |import java.util.function.Function;
        |class Uses {
        |  Function<List<? extends Number>, Integer> sizes() { return List::size; }
        |}
        |""".stripMargin
    )

    assertEmits(p, "java.util.function.Function[java.util.List[? <: java.lang.Number], java.lang.Integer]")
    assertEmits(p, "self$.size()): java.util.function.Function[java.util.List[? <: java.lang.Number], java.lang.Integer])")
  }

  test("a narrowed SAM receiver does not rebind the resolved inherited overload") {
    val p = port(
      """package samoverload;
        |import java.util.function.BiFunction;
        |class Base {
        |  public String choose(Object value) { return "base"; }
        |}
        |class Derived extends Base {
        |  public String choose(String value) { return "derived"; }
        |}
        |public class Run {
        |  public static String run() {
        |    BiFunction<Derived, String, String> f = Base::choose;
        |    return f.apply(new Derived(), "value");
        |  }
        |}
        |""".stripMargin
    )

    val dir   = Files.createTempDirectory("sam-target-overload-src")
    val files = p.after.units.map(p.emitter.emitUnit).zipWithIndex.map { (text, n) =>
      val file = dir.resolve(s"U$n.scala"); Files.writeString(file, text); file.toString
    }
    val out    = Files.createTempDirectory("sam-target-overload-out")
    val stdlib = List(classOf[scala.Option[?]], classOf[scala.deriving.Mirror]).map(c => Path.of(c.getProtectionDomain.getCodeSource.getLocation.toURI).toString).distinct
    val result = dotty.tools.dotc.Main.process(("-classpath" :: stdlib.mkString(java.io.File.pathSeparator) :: "-d" :: out.toString :: files).toArray)
    assert(
      !result.hasErrors,
      s"overload emission does not compile:\n${result.allErrors.map(_.msg.message).mkString("\n")}\n${p.out}"
    )
    val loader = new java.net.URLClassLoader(Array(out.toUri.toURL), getClass.getClassLoader)
    try assertEquals(loader.loadClass("samoverload.Run").getMethod("run").invoke(null).asInstanceOf[String], "base")
    finally loader.close()
  }

  test("resolved qualifier and inherited overloads keep generic substitution and virtual dispatch") {
    val p = port(
      """package samdispatch;
        |import java.util.function.BiFunction;
        |class Base {
        |  public String choose(Object value) { return "object"; }
        |  public String choose(CharSequence value) { return "sequence"; }
        |}
        |class Middle extends Base { }
        |class Derived extends Middle {
        |  public String choose(String value) { return "derived"; }
        |}
        |class GenericBase<T> {
        |  public String choose(T value) { return "base"; }
        |}
        |class GenericDerived extends GenericBase<Number> {
        |  @Override public String choose(Number value) { return "override"; }
        |  public String choose(Integer value) { return "derived"; }
        |}
        |public class Run {
        |  public static String run() {
        |    BiFunction<Derived, String, String> own = Base::choose;
        |    BiFunction<Derived, String, String> inherited = Middle::choose;
        |    BiFunction<GenericDerived, Integer, String> virtual = GenericBase<Number>::choose;
        |    return own.apply(new Derived(), "value") + "," + inherited.apply(new Derived(), "value")
        |      + "," + virtual.apply(new GenericDerived(), 1);
        |  }
        |}
        |""".stripMargin
    )

    val dir   = Files.createTempDirectory("sam-target-dispatch-src")
    val files = p.after.units.map(p.emitter.emitUnit).zipWithIndex.map { (text, n) =>
      val file = dir.resolve(s"U$n.scala"); Files.writeString(file, text); file.toString
    }
    val out    = Files.createTempDirectory("sam-target-dispatch-out")
    val stdlib = List(classOf[scala.Option[?]], classOf[scala.deriving.Mirror]).map(c => Path.of(c.getProtectionDomain.getCodeSource.getLocation.toURI).toString).distinct
    val result = dotty.tools.dotc.Main.process(("-classpath" :: stdlib.mkString(java.io.File.pathSeparator) :: "-d" :: out.toString :: files).toArray)
    assert(
      !result.hasErrors,
      s"dispatch emission does not compile:\n${result.allErrors.map(_.msg.message).mkString("\n")}\n${p.out}"
    )
    val loader = new java.net.URLClassLoader(Array(out.toUri.toURL), getClass.getClassLoader)
    try assertEquals(loader.loadClass("samdispatch.Run").getMethod("run").invoke(null).asInstanceOf[String], "sequence,sequence,override")
    finally loader.close()
  }

  test("an Object method reference does not select a narrower owned overload") {
    val p = port(
      """package samobject;
        |import java.util.function.BiFunction;
        |class Derived {
        |  public boolean equals(String value) { return true; }
        |}
        |public class Run {
        |  public static boolean run() {
        |    BiFunction<Derived, String, Boolean> f = Object::equals;
        |    return f.apply(new Derived(), "value");
        |  }
        |}
        |""".stripMargin
    )

    val dir   = Files.createTempDirectory("sam-target-object-src")
    val files = p.after.units.map(p.emitter.emitUnit).zipWithIndex.map { (text, n) =>
      val file = dir.resolve(s"U$n.scala"); Files.writeString(file, text); file.toString
    }
    val out    = Files.createTempDirectory("sam-target-object-out")
    val stdlib = List(classOf[scala.Option[?]], classOf[scala.deriving.Mirror]).map(c => Path.of(c.getProtectionDomain.getCodeSource.getLocation.toURI).toString).distinct
    val result = dotty.tools.dotc.Main.process(("-classpath" :: stdlib.mkString(java.io.File.pathSeparator) :: "-d" :: out.toString :: files).toArray)
    assert(
      !result.hasErrors,
      s"Object reference emission does not compile:\n${result.allErrors.map(_.msg.message).mkString("\n")}\n${p.out}"
    )
    val loader = new java.net.URLClassLoader(Array(out.toUri.toURL), getClass.getClassLoader)
    try assertEquals(loader.loadClass("samobject.Run").getMethod("run").invoke(null).asInstanceOf[java.lang.Boolean].booleanValue(), false)
    finally loader.close()
  }

  test("a bounded wildcard SAM is not grounded to its written upper bound alone") {
    val p = port(
      """package sambounded;
        |interface F<T extends CharSequence> {
        |  int apply(T value);
        |}
        |class Uses {
        |  F<? extends java.io.Serializable> mapper() { return CharSequence::length; }
        |}
        |""".stripMargin
    )

    assertNotEmits(p, "): sambounded.F[java.io.Serializable])")
    assertEmits(p, "((`self$`: java.lang.CharSequence) => self$.length())")
    val dir   = Files.createTempDirectory("sam-target-bounded-src")
    val files = p.after.units.map(p.emitter.emitUnit).zipWithIndex.map { (text, n) =>
      val file = dir.resolve(s"U$n.scala"); Files.writeString(file, text); file.toString
    }
    val out    = Files.createTempDirectory("sam-target-bounded-out")
    val stdlib = List(classOf[scala.Option[?]], classOf[scala.deriving.Mirror]).map(c => Path.of(c.getProtectionDomain.getCodeSource.getLocation.toURI).toString).distinct
    val result = dotty.tools.dotc.Main.process(("-classpath" :: stdlib.mkString(java.io.File.pathSeparator) :: "-d" :: out.toString :: files).toArray)
    assert(
      !result.hasErrors,
      s"bounded SAM emission does not compile:\n${result.allErrors.map(_.msg.message).mkString("\n")}\n${p.out}"
    )
  }
