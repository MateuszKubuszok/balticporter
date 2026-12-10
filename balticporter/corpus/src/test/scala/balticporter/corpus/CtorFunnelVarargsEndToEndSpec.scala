package balticporter.corpus

import balticporter.testkit.PortSuite
import balticporter.tir.{ CtorFunnel, OmissionCheck, StandardTraversal, Tree }

import java.nio.file.{ Files, Path }

/** A synthesised primary stores Java arrays as values; only its call to a repeated parent constructor spreads them. */
class CtorFunnelVarargsEndToEndSpec extends PortSuite:

  private val src =
    """package forwarding;
      |public class Base<T> {
      |  public T tag;
      |  public Object context;
      |  public String[] ids;
      |  public Base(T tag, Object context, String... ids) { this.tag = tag; this.context = context; this.ids = ids; }
      |  public Base(T tag) { this(tag, null, (String[]) null); }
      |  public Base(T tag, String... ids) { this(tag, null, ids); }
      |  public Base(int other) { this.ids = new String[] { "other" }; }
      |}
      |public class Child<T> extends Base<T> {
      |  public Child(T tag) { super(tag); }
      |  public Child(T tag, String... ids) { super(tag, ids); }
      |}
      |public class ClashBase {
      |  public int size;
      |  public ClashBase(int n, String... ids) { size = ids == null ? -1 : ids.length; }
      |  public ClashBase(int n, Integer... ids) { size = 100 + ids.length; }
      |  public ClashBase(int n) { this(n, (String[]) null); }
      |}
      |public class ClashChild extends ClashBase {
      |  public ClashChild(int n) { super(n); }
      |  public ClashChild(int n, String... ids) { super(n, ids); }
      |}
      |public class UniformBase {
      |  public int size;
      |  public UniformBase(String... ids) { size = ids.length; }
      |}
      |public class UniformChild extends UniformBase {
      |  public UniformChild(boolean flag) { super("left", "right"); }
      |  public UniformChild(int flag) { super(); }
      |}
      |public class Run {
      |  public static String run() {
      |    String[] ids = { "first", "second" };
      |    Child<String> child = new Child<String>("tag", ids);
      |    ids[0] = "changed";
      |    child.ids[1] = "tail";
      |    Child<String> absent = new Child<String>("none");
      |    Child<String> empty = new Child<String>("empty", new String[0]);
      |    Child<String> oneNull = new Child<String>("null", (String) null);
      |    return child.tag + ":" + child.ids[0] + ":" + ids[1] + ":" + (child.context == null) + ":" +
      |      (absent.ids == null) + ":" + empty.ids.length + ":" + oneNull.ids.length + ":" + (oneNull.ids[0] == null) + ":" +
      |      new ClashChild(1).size + ":" + new ClashChild(1, "a", "b").size + ":" +
      |      new UniformChild(true).size + ":" + new UniformChild(1).size;
      |  }
      |}
      |""".stripMargin

  private lazy val ported = port(src)

  test("a synthesized array slot is spread only at the repeated parent call") {
    val header = ported.out.linesIterator.find(_.contains("class Child[")).getOrElse("")
    assert(clue(header).contains("extends forwarding.Base[T](sup$0, sup$1, sup$2*)"), ported.out)
    val child = ported.after.units.flatMap(u => StandardTraversal.allClassDefs(u)(using ported.after)).find(cd => ported.after.symbolOf(cd.symbol).exists(_.fullName == "forwarding.Child")).get
    val plan  = new CtorFunnel.Plans(ported.after).apply(child)
    assert(plan.isSynthesised)
    assert(plan.delegations.nonEmpty)
    plan.delegations.values.foreach { args =>
      assert(
        !args.exists {
          case _: Tree.Spread | _: Tree.Repeated => true
          case _                                 => false
        },
        "the child's synthetic array slots receive array values, not repeated call syntax"
      )
    }
  }

  test("all child constructor arguments are expressed") {
    assertEquals(OmissionCheck.droppedSuperArgs(ported.after).count(_.owner.startsWith("forwarding.Child")), 0)
    assertEquals(OmissionCheck.droppedSuperArgs(ported.after).count(_.owner.startsWith("forwarding.ClashChild")), 0)
    assertEquals(OmissionCheck.droppedSuperArgs(ported.after).count(_.owner.startsWith("forwarding.UniformChild")), 0)
  }

  test("emitted forwarding compiles and preserves generic arguments, null, empty, single-null, and array aliasing") {
    val dir   = Files.createTempDirectory("ctor-varargs-src")
    val files = ported.after.units.map(ported.emitter.emitUnit).zipWithIndex.map { (text, n) =>
      val file = dir.resolve(s"U$n.scala")
      Files.writeString(file, text)
      file.toString
    }
    val out      = Files.createTempDirectory("ctor-varargs-out")
    val stdlib   = List(classOf[scala.Option[?]], classOf[scala.deriving.Mirror]).map(c => Path.of(c.getProtectionDomain.getCodeSource.getLocation.toURI).toString).distinct
    val reporter = dotty.tools.dotc.Main.process(("-classpath" :: stdlib.mkString(java.io.File.pathSeparator) :: "-d" :: out.toString :: files).toArray)
    assert(
      !reporter.hasErrors,
      s"the emission does not compile:\n${reporter.allErrors.map(_.msg.message).mkString("\n")}\n${ported.out}"
    )
    val loader = new java.net.URLClassLoader(Array(out.toUri.toURL), getClass.getClassLoader)
    try
      assertEquals(
        loader.loadClass("forwarding.Run").getMethod("run").invoke(null).asInstanceOf[String],
        "tag:changed:tail:true:true:0:1:true:-1:2:2:0"
      )
    finally loader.close()
  }
