#!/usr/bin/env bash
# GitHub-hosted Linux build only. Runtime copying/validation belongs to the caller.
set -euo pipefail

fail() { printf 'error: %s\n' "$*" >&2; exit 1; }
usage() {
  printf '%s\n' 'Usage: bash tool/build_go_toolchain_driver.sh --ndk <directory> --output-dir <new-directory>'
}

ndk_dir=''
output_dir=''
while (($#)); do
  case "$1" in
    --ndk)
      [[ $# -ge 2 && -n "$2" && -z "$ndk_dir" ]] || { usage >&2; exit 2; }
      ndk_dir="$2"; shift 2 ;;
    --output-dir)
      [[ $# -ge 2 && -n "$2" && -z "$output_dir" ]] || { usage >&2; exit 2; }
      output_dir="$2"; shift 2 ;;
    --help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done
[[ -n "$ndk_dir" && -n "$output_dir" ]] || { usage >&2; exit 2; }
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] ||
  fail 'Run this build only on a GitHub-hosted Actions runner.'
[[ "$(uname -s)" == Linux && "$(uname -m)" == x86_64 ]] ||
  fail 'The driver recipe requires a Linux x86_64 host.'
[[ -d "$ndk_dir" ]] || fail 'The explicit NDK directory does not exist.'
ndk_dir="$(realpath -e -- "$ndk_dir")"
[[ -f "$ndk_dir/source.properties" ]] || fail 'NDK source.properties is missing.'
revision="$(sed -nE 's/^[[:space:]]*Pkg\.Revision[[:space:]]*=[[:space:]]*([^[:space:]]+)[[:space:]]*$/\1/p' "$ndk_dir/source.properties")"
[[ "$revision" == 28.2.13676358 ]] || fail 'Expected Android NDK 28.2.13676358.'

toolchain="$ndk_dir/toolchains/llvm/prebuilt/linux-x86_64"
sysroot="$toolchain/sysroot"
[[ -d "$sysroot" && -f "$toolchain/AndroidVersion.txt" ]] ||
  fail 'The Linux NDK sysroot or compiler version record is missing.'
case "$(realpath -e -- "$sysroot")/" in
  "$ndk_dir/"*) ;;
  *) fail 'NDK sysroot resolves outside the selected installation.' ;;
esac
compiler="$toolchain/bin/clang++"
stripper="$toolchain/bin/llvm-strip"
for executable in "$compiler" "$stripper"; do
  [[ -f "$executable" && -x "$executable" ]] || fail "Missing NDK executable: $executable"
  case "$(realpath -e -- "$executable")" in
    "$ndk_dir/"*) ;;
    *) fail 'NDK executable resolves outside the selected installation.' ;;
  esac
done
compiler_version="$("$compiler" --version)"
stripper_version="$("$stripper" --version)"
recorded_version="$(sed -n '1{s/\r$//;p;}' "$toolchain/AndroidVersion.txt")"
[[ "$recorded_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] ||
  fail 'NDK compiler version record is invalid.'
compiler_semver="$(printf '%s\n' "$compiler_version" | sed -nE 's/^.*clang version ([^[:space:]]+).*$/\1/p')"
stripper_semver="$(printf '%s\n' "$stripper_version" | sed -nE 's/^.*LLVM version ([^[:space:]]+).*$/\1/p')"
[[ "$compiler_version" == *Android* && "$compiler_semver" == "$recorded_version" ]] ||
  fail 'Compiler version does not match the selected Android NDK.'
[[ "$stripper_semver" == "$recorded_version" ]] ||
  fail 'Strip tool version does not match the selected Android NDK.'
printf '%s\n%s\n' "$compiler_version" "$stripper_version"

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
sources=(
  "$project_root/native/toolchain/driver.cpp"
  "$project_root/native/toolchain/request.cpp"
  "$project_root/native/toolchain/event_stream.cpp"
  "$project_root/native/toolchain/process_supervisor.cpp"
)
for source in "${sources[@]}"; do
  [[ -f "$source" && ! -L "$source" ]] || fail "Missing regular production source: $source"
done
[[ ! -e "$output_dir" && ! -L "$output_dir" ]] || fail 'Output directory must be new.'
output_dir="$(realpath -m -- "$output_dir")"
mkdir -p -- "$(dirname -- "$output_dir")"
mkdir -- "$output_dir"

# Never let inherited include/library search variables select a host C++ runtime.
unset CPATH CPLUS_INCLUDE_PATH C_INCLUDE_PATH OBJC_INCLUDE_PATH LIBRARY_PATH
abis=(arm64-v8a x86_64)
targets=(aarch64-linux-android29 x86_64-linux-android29)
for index in 0 1; do
  abi="${abis[$index]}"
  target="${targets[$index]}"
  mkdir -- "$output_dir/$abi"
  binary="$output_dir/$abi/libqfli_toolchain.so"
  "$compiler" --target="$target" --sysroot="$sysroot" \
    -std=c++17 -O2 -Wall -Wextra -Werror -pedantic \
    -fPIE -pie -stdlib=libc++ -static-libstdc++ \
    -Wl,-z,max-page-size=16384 -Wl,-z,common-page-size=16384 \
    "${sources[@]}" -ldl -o "$binary"
  [[ -s "$binary" && ! -L "$binary" ]] || fail "Compiler did not produce a regular $abi driver."
  "$stripper" --strip-unneeded "$binary"
  [[ -s "$binary" && ! -L "$binary" ]] || fail "Strip did not retain the $abi driver."
done
# This completion inventory hashes final stripped bytes; it proves no runtime
# provenance, ELF properties, installed execution or same-run producer identity.
checksums="$(
  cd -- "$output_dir"
  sha256sum arm64-v8a/libqfli_toolchain.so x86_64/libqfli_toolchain.so
)"
printf '%s\n' "$checksums" > "$output_dir/SHA256SUMS"
printf 'Built both API 29 PIE drivers: %s\n' "$output_dir"
