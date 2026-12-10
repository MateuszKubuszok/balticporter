#!/usr/bin/env bash
set -euo pipefail

wrapper=("$BASH" "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)/sbt-sdkman.sh")
fixture_root=$(mktemp -d "${TMPDIR:-/tmp}/sbt-sdkman-test.XXXXXX")
trap 'rm -rf "$fixture_root"' EXIT
export SDKMAN_DIR="$fixture_root/SDK manager"
export SDK_CALLS="$fixture_root/sdk-calls" SBT_CAPTURE="$fixture_root/sbt-capture"
export SDK_TEST_AMBIENT_BIN="$fixture_root/ambient-bin"
checkout="$fixture_root/checkout with spaces"
mkdir -p "$SDKMAN_DIR/bin" "$SDKMAN_DIR/etc" "$checkout" "$fixture_root/bin" "$SDK_TEST_AMBIENT_BIN"
printf '%s\n' 'unchanged SDKMAN configuration' > "$SDKMAN_DIR/etc/config"
for pin in 22.0.2-graalce 25.0.2-zulu; do
  mkdir -p "$SDKMAN_DIR/candidates/java/$pin/bin"
  printf '#!/usr/bin/env bash\nexit 99\n' > "$SDKMAN_DIR/candidates/java/$pin/bin/java"
  chmod +x "$SDKMAN_DIR/candidates/java/$pin/bin/java"
done
ln -s 22.0.2-graalce "$SDKMAN_DIR/candidates/java/current"
printf '#!/usr/bin/env bash\nexit 98\n' > "$SDK_TEST_AMBIENT_BIN/java"
chmod +x "$SDK_TEST_AMBIENT_BIN/java"
cat > "$SDKMAN_DIR/bin/sdkman-init.sh" <<'SDK'
# Like SDKMAN, this sourced file reads optional unset shell variables.
sdkman_optional_value=$SDKMAN_TEST_OPTIONAL_UNSET
[[ "$SDKMAN_OFFLINE_MODE" == true ]] || return 90
[[ -z ${SDKMAN_ENV:-} && -z ${SDKMAN_OLD_PWD:-} ]] || return 91
printf 'init\n' >> "$SDK_CALLS"
[[ ${SDK_TEST_MODE:-ok} != init-failure ]] || return 92
export JAVA_HOME="$SDKMAN_DIR/candidates/java/current"
export PATH="$SDK_TEST_AMBIENT_BIN:$PATH:$JAVA_HOME/bin"
sdk() {
  [[ $# == 1 && "$1" == env ]] || return 93
  printf 'env\n' >> "$SDK_CALLS"
  case ${SDK_TEST_MODE:-ok} in
    failure) return 94 ;;
    no-selection) return 0 ;;
    no-home) unset JAVA_HOME; return 0 ;;
  esac
  local entry
  while IFS= read -r entry || [[ -n "$entry" ]]; do
    entry=${entry%%#*}
    entry=${entry//[[:space:]]/}
    [[ "$entry" == java=* ]] || continue
    export JAVA_HOME="$SDKMAN_DIR/candidates/java/${entry#java=}"
  done < .sdkmanrc
  # SDKMAN can preserve ambient Java ahead of its own late PATH entry.
  export PATH="$PATH:$JAVA_HOME/bin"
}
SDK
cat > "$fixture_root/bin/sbt" <<'SBT'
#!/usr/bin/env bash
printf '%s\0' "$PWD" "$JAVA_HOME" "$#" "$@" "$(command -v java)" "${JDK_JAVA_OPTIONS:-}" > "$SBT_CAPTURE"
exit "${SBT_TEST_EXIT:-0}"
SBT
chmod +x "$fixture_root/bin/sbt"
export PATH="$fixture_root/bin:$PATH"
export SDKMAN_ENV=another-checkout SDKMAN_OLD_PWD=another-checkout

fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
expect_failure() {
  local label=$1
  shift
  rm -f "$SBT_CAPTURE"
  if "${wrapper[@]}" "$@" > "$fixture_root/error.log" 2>&1; then fail "$label unexpectedly succeeded"; fi
  [[ ! -e "$SBT_CAPTURE" ]] || fail "$label launched sbt"
  printf 'PASS: %s\n' "$label"
}

tasks='testOnly "*Example Suite"; show javaHome'
printf '# Java selected for this checkout\n java = 25.0.2-zulu # installed\n' > "$checkout/.sdkmanrc"
"${wrapper[@]}" "$checkout" "$tasks"
observed=()
while IFS= read -r -d '' field; do observed+=("$field"); done < "$SBT_CAPTURE"
[[ ${observed[0]} == "$(cd "$checkout" && pwd -P)" ]] || fail 'checkout path changed'
[[ ${observed[1]} == "$SDKMAN_DIR/candidates/java/25.0.2-zulu" ]] || fail 'wrong JAVA_HOME'
[[ ${observed[2]} == 2 && ${observed[3]} == --client && ${observed[4]} == "$tasks" ]] || fail 'arguments were split or changed'
[[ ${observed[5]} -ef "$SDKMAN_DIR/candidates/java/25.0.2-zulu/bin/java" ]] || fail 'ambient Java remained first'
printf 'PASS: pinned Java, ambient PATH, spaces and quoted command forwarding\n'

printf 'java=22.0.2-graalce\n' > "$checkout/.sdkmanrc"
"${wrapper[@]}" "$checkout" shutdown
observed=()
while IFS= read -r -d '' field; do observed+=("$field"); done < "$SBT_CAPTURE"
[[ ${observed[4]} == shutdown && ${observed[1]} == "$SDKMAN_DIR/candidates/java/22.0.2-graalce" ]] || fail 'shutdown was not forwarded'
printf 'PASS: shutdown uses the same pinned wrapper\n'

export JDK_JAVA_OPTIONS=-Xss4m
private_ivy="$fixture_root/private-ivy"
"${wrapper[@]}" --ivy-home "$private_ivy" "$checkout" testFull
observed=()
while IFS= read -r -d '' field; do observed+=("$field"); done < "$SBT_CAPTURE"
[[ ${observed[6]} == "-Xss4m -Dsbt.ivy.home=$(cd "$private_ivy" && pwd -P)" ]] || fail 'private Ivy option was split or lost'
[[ $JDK_JAVA_OPTIONS == -Xss4m ]] || fail 'private Ivy option escaped wrapper process'
printf 'PASS: explicit private Ivy preserves ambient options and parent environment\n'
unset JDK_JAVA_OPTIONS
expect_failure 'missing Ivy directory' --ivy-home
expect_failure 'relative Ivy directory' --ivy-home relative "$checkout" testFull
expect_failure 'Ivy directory with whitespace' --ivy-home "$fixture_root/private Ivy" "$checkout" testFull
expect_failure 'quoted Ivy directory' --ivy-home '/tmp/invalid"directory' "$checkout" testFull
printf '%s\n' '-Dsbt.ivy.home=/other' > "$checkout/.jvmopts"
expect_failure 'conflicting JVM option' --ivy-home "$private_ivy" "$checkout" testFull
rm "$checkout/.jvmopts"
printf '%s\n' '-Dsbt.ivy.home=/other' > "$checkout/.sbtopts"
expect_failure 'conflicting sbt option' --ivy-home "$private_ivy" "$checkout" testFull
rm "$checkout/.sbtopts"
export JDK_JAVA_OPTIONS=-Dsbt.ivy.home=/other
expect_failure 'conflicting ambient Ivy option' --ivy-home "$private_ivy" "$checkout" testFull
unset JDK_JAVA_OPTIONS

expect_failure 'missing arguments'
expect_failure 'extra command arguments' "$checkout" test testFull
expect_failure 'empty command' "$checkout" '  '
rm "$checkout/.sdkmanrc"
expect_failure 'missing .sdkmanrc' "$checkout" testFull
printf '# only a comment\n' > "$checkout/.sdkmanrc"
expect_failure 'missing Java pin' "$checkout" testFull
printf 'scala=3.9.0\n' > "$checkout/.sdkmanrc"
expect_failure 'unsupported candidate' "$checkout" testFull
printf 'java=current\n' > "$checkout/.sdkmanrc"
expect_failure 'unpinned Java alias' "$checkout" testFull
printf '%s\n' 'java=$(touch SDKMAN_RC_WAS_EXECUTED)' > "$checkout/.sdkmanrc"
expect_failure 'configuration is not sourced as shell code' "$checkout" testFull
[[ ! -e "$checkout/SDKMAN_RC_WAS_EXECUTED" ]] || fail '.sdkmanrc executed shell code'
printf 'java=25.0.2-zulu\njava=22.0.2-graalce\n' > "$checkout/.sdkmanrc"
expect_failure 'duplicate Java pins' "$checkout" testFull
printf 'java=99.0.0-zulu\n' > "$checkout/.sdkmanrc"
expect_failure 'uninstalled Java' "$checkout" testFull
printf 'java=25.0.2-zulu\n' > "$checkout/.sdkmanrc"
for mode in init-failure failure no-selection no-home; do
  export SDK_TEST_MODE=$mode
  expect_failure "SDKMAN $mode" "$checkout" testFull
done
unset SDK_TEST_MODE
export SBT_TEST_EXIT=17
if "${wrapper[@]}" "$checkout" testFull; then fail 'sbt failure was hidden'; else code=$?; fi
[[ $code == 17 ]] || fail "sbt exit code changed to $code"
unset SBT_TEST_EXIT
printf 'PASS: sbt exit status is preserved\n'
[[ $(readlink "$SDKMAN_DIR/candidates/java/current") == 22.0.2-graalce ]] || fail 'global default changed'
[[ $(cat "$SDKMAN_DIR/etc/config") == 'unchanged SDKMAN configuration' ]] || fail 'global configuration changed'
rm "$SDKMAN_DIR/candidates/java/current"
expect_failure 'missing global default is not created' "$checkout" testFull
[[ ! -e "$SDKMAN_DIR/candidates/java/current" ]] || fail 'global default was created'
printf 'PASS: global SDKMAN configuration and defaults remain unchanged\n'
