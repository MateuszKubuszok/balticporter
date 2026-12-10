#!/usr/bin/env bash
# Select the checkout's installed Java pin in the shell that launches sbt.
# Stop an owned server with this wrapper before changing its .sdkmanrc pin;
# selecting a JDK does not change the JVM of an already-running sbt server.
set +u
set -eo pipefail

fail() { printf 'sbt-sdkman: %s\n' "$*" >&2; exit 1; }
ivy_home=
if [[ ${1:-} == --ivy-home ]]; then
  [[ $# -ge 4 ]] || fail "--ivy-home requires an absolute directory, a checkout and one command"
  ivy_home=$2
  shift 2
  [[ $ivy_home == /* && $ivy_home != *[[:space:]]* && $ivy_home != *\"* && $ivy_home != *\'* && $ivy_home != *\\* ]] ||
    fail "--ivy-home requires an absolute directory without whitespace, quotes or backslashes"
fi
if [[ $# -ne 2 || -z ${2//[[:space:]]/} ]]; then
  fail "usage: $0 [--ivy-home <absolute directory>] <checkout> '<one sbt command string>'"
fi
checkout=$(cd -- "$1" && pwd -P) || fail "cannot open checkout: $1"
sbt_tasks=$2
cd -- "$checkout"
[[ -f .sdkmanrc ]] || fail "missing .sdkmanrc in $checkout"

java_pin=
while IFS= read -r line || [[ -n "$line" ]]; do
  line=${line%%#*}
  line=${line//[[:space:]]/}
  [[ -n "$line" ]] || continue
  if [[ ! "$line" =~ ^java=([0-9][[:alnum:].+_-]*)$ ]]; then
    fail "unsupported toolchain entry: $line (expected one pinned java=<version>)"
  fi
  [[ -z "$java_pin" ]] || fail "duplicate Java pin in .sdkmanrc"
  java_pin=${BASH_REMATCH[1]}
done < .sdkmanrc
[[ -n "$java_pin" ]] || fail "missing Java pin in .sdkmanrc"

SDKMAN_DIR=${SDKMAN_DIR:-$HOME/.sdkman}
sdkman_init=$SDKMAN_DIR/bin/sdkman-init.sh
[[ -r "$sdkman_init" ]] || fail "SDKMAN initialization script not found: $sdkman_init"
java_install=$SDKMAN_DIR/candidates/java/$java_pin
[[ -x "$java_install/bin/java" ]] || fail "Java $java_pin is not installed in SDKMAN"
# sdk use creates a global default when none exists; this wrapper only selects.
[[ -d "$SDKMAN_DIR/candidates/java/current" ]] || fail "SDKMAN Java default is missing; configure it separately"
java_install=$(cd -- "$java_install" && pwd -P)
export SDKMAN_DIR
export SDKMAN_OFFLINE_MODE=true
unset SDKMAN_ENV SDKMAN_OLD_PWD

# SDKMAN reads optional unset variables, including during automatic sdk env.
if ! source "$sdkman_init" </dev/null >&2; then
  fail "SDKMAN initialization failed"
fi
if ! sdk env </dev/null >&2; then
  fail "SDKMAN could not select Java $java_pin"
fi
set -u
[[ -n ${JAVA_HOME:-} && -d "$JAVA_HOME" ]] || fail "SDKMAN did not set JAVA_HOME"
selected_home=$(cd -- "$JAVA_HOME" && pwd -P)
[[ "$selected_home" == "$java_install" ]] || fail "SDKMAN selected $selected_home instead of $java_install"
# sdk env can replace an existing late PATH entry without moving it first.
export PATH="$JAVA_HOME/bin:$PATH"
hash -r
selected_java=$(command -v java) || fail "selected Java is not on PATH"
[[ "$selected_java" -ef "$java_install/bin/java" ]] || fail "PATH does not select Java $java_pin"
if [[ -n "$ivy_home" ]]; then
  # Java reads these options in both the thin client and its new server. Keep
  # this explicit selection scoped to the wrapper process and its children.
  ambient_options="${JDK_JAVA_OPTIONS:-} ${JAVA_TOOL_OPTIONS:-} ${_JAVA_OPTIONS:-} ${JAVA_OPTS:-} ${SBT_OPTS:-}"
  [[ $ambient_options != *sbt.ivy.home* ]] || fail "ambient Java/sbt options already set sbt.ivy.home"
  for option_file in .jvmopts .sbtopts; do
    [[ -f $option_file ]] || continue
    while IFS= read -r option_line || [[ -n $option_line ]]; do
      [[ $option_line != *sbt.ivy.home* ]] || fail "$option_file already sets sbt.ivy.home"
    done < "$option_file"
  done
  mkdir -p -- "$ivy_home"
  ivy_home=$(cd -- "$ivy_home" && pwd -P)
  # sbt's thin client also forwards these options as argv, so quoted values
  # are not portable across the client and the Java launcher.
  export JDK_JAVA_OPTIONS="${JDK_JAVA_OPTIONS:+$JDK_JAVA_OPTIONS }-Dsbt.ivy.home=$ivy_home"
fi
exec sbt --client "$sbt_tasks"
