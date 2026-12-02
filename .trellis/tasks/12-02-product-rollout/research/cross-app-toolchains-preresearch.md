# Go cross-app toolchains: pre-research

Date: 2026-12-02. Status: research ready, implementation blocked on the next
coordinator's contract freeze. This report does not define the shared contract.

## 1. Conclusions for the contract freeze

1. Current Android and OHOS Go execution is interpreted execution through Yaegi.
   The repository does not ship an Android-hosted Go compiler or a `go` command
   executable. Declare `run` with interpreter semantics, not native `compile`,
   for the existing mobile backend.
2. Existing `libqfli_go_runtime.so` is a cgo shared library with nine C exports.
   Its Go `main()` is empty. Renaming that library to `libgo.so` does not create
   a command-line entry point or a compiler.
3. A pure Android extension can reuse the same patched interpreter sources and
   ABI-specific runtime. It still needs a real executable adapter and a defined
   command/I/O contract. No adapter or extension module exists in this checkout.
4. A native compiler is separate work: Android-hosted compiler tools, target
   runtime/source data, executable lookup, cache policy and compiler-output
   execution all need a design and hosted proof. The Windows build-time Go SDK
   and OHOS cross-compiler are not on-device toolchains.
5. Android's documented API-29 execution restriction is a contract blocker for
   ordinary native `go run`: placing the compiler in nativeLibraryDir does not
   establish permission to execute newly generated project/cache binaries.
   The coordinator must resolve compile-only versus runnable-output semantics.
6. Go has no qfli-interop/1 receiver today. OHOS can later adapt the shared core
   receiver to GoProgramRunner, using imported receiver-local source paths.
   Do not pass a caller's private filesystem path directly to the Go FFI.
7. Cross-app execution access is unverified. Package visibility, a readable
   nativeLibraryDir string and a matching signer are not a device execution
   result. Test the exact caller UID, installed package and SELinux behavior.

## 2. Authority, baseline and preservation

Assignment: research only under the existing product-rollout task. Sole output:
`.trellis/tasks/12-02-product-rollout/research/cross-app-toolchains-preresearch.md`.
The coordinator owns staging, commit, push and task lifecycle.

Read: repository AGENTS.md, implement.jsonl/check.jsonl and their runtime,
cloud-execution and fixture specs, product PRD/design/implementation plan, and
`../qflistudio-next/.trellis/tasks/12-02-cross-app-toolchains/prd.md` sections
1, 3, 4 and 5. The master permits pre-research, not implementation before
w6D:p1 freezes design.md and notifies language coordinators.

Initial inspected HEAD: `a898d8bc5c432adde47a167dd3e75ab531b9808e` on
`feat/product-rollout-20261202`. Other writers committed their files during
research. Last inspected HEAD before drafting:
`17efb0cfa52ed41d48ed0cc9c7957c728fba9af6`.
The implementation files cited below were read directly. Reconfirm their line
numbers after future changes. Existing `.trellis/.template-hashes.json` and
untracked `icon/` were left untouched. The README worktree remains frozen.

No local build, test, lint, analyze, dependency installation, SDK setup,
code generation, artifact inspection/download or task lifecycle command ran.
Research used text/Git inspection and primary-source HTTP reads only.
No new hosted check was requested or completed for this research.

## 3. Current capability: interpreter is not compiler

| Capability | Current Android/OHOS implementation | Source evidence |
| --- | --- | --- |
| Program run | Mobile maps to embeddedInterpreter; desktop maps to officialSdk | `lib/go_platform.dart:13-17` |
| Run dispatch | Mobile calls runNativeGo rather than spawning an SDK | `lib/go_runner.dart:338-369` |
| Actual evaluation | New Yaegi interpreter, compiled-in stdlib.Symbols, project source filesystem, EvalPathWithContext | `native/go_runtime/runtime.go:239-259` |
| Native compilation | Desktop GoToolchain owns the build action; platform guard rejects non-desktop default execution | `lib/go_runner.dart:16-46,91-100` |
| Selected file | Go parser checks main; competing mains are hidden only in the selected directory | `native/go_runtime/runtime.go:119-173,180-217,230-247` |
| Embedded tests | Selected _test.go routes to a bounded interpreter test engine | `native/go_runtime/runtime.go:203-205`; `native/go_runtime/embedded_testing.go:510-564` |
| Terminal | Mobile supports constrained run and embedded tests, not a general SDK CLI | `lib/go_terminal_delegate.dart:24-30,86-100,138-175,236-284` |
| Source tools | Parser/formatter return diagnostics and formatted text, not machine code | `native/go_runtime/code_analysis.go:1-4,106,206`; `native/go_runtime/ide_bridge.go:50-57` |
| CLI entry | Empty main, no native/go_runtime/cmd directory | `native/go_runtime/main.go:1-3`; runtime root inventory |

The native module pins Go language minimum 1.24 and Yaegi
`v0.16.2-0.20260209085605-fcb76d1ece0c` (`native/go_runtime/go.mod:1-5`).
Host producer workflows pin Go 1.27.1. Those are different version concepts.
Neither is automatically the extension's public toolchain version.

Recommended capability discussion, not a frozen schema:

- Existing Android backend: interpreted run. Native compile: unsupported.
- Existing OHOS backend: interpreted run. Native compile: unsupported.
- Analyze, format, debug and bounded testing are separate existing capabilities.
  Do not map syntax analysis or Yaegi's internal compilation to native compile.
- The master PRD's Go `compile, run` row is a reference, while section 3 requires
  actual capabilities. Resolve the row against these source facts explicitly.

## 4. C ABI, lifecycle and runtime data

### 4.1 Existing library boundary

- QfliGoRun(uint64 ID, UTF-8 project path, UTF-8 entry path) returns allocated JSON.
  Result fields are stdout, stderr, exitCode and optional testExecution.
  See `native/go_runtime/bridge.go:23-44` and `runtime.go:23-27`.
- QfliGoCancel records cancellation before or during registration.
  QfliGoFree releases the returned C allocation (`bridge.go:47-61`).
- Source operations are QfliGoAnalyze and QfliGoFormat (`ide_bridge.go:50-57`).
- Debug operations are Start, Poll, Command and Close
  (`native/go_runtime/debug_bridge.go:20-44`).
- Android/OHOS Dart loads libqfli_go_runtime.so by name
  (`lib/native_go_analysis_ffi.dart:19-26`). Run executes in an isolate and frees
  the JSON once (`lib/native_go_bridge_ffi.dart:24-45,76-94`).

The C ABI is usable by a non-Flutter native caller, subject to packaging and
loader validation. It is not a stdin/stdout command ABI. There is no JNI entry
adapter in MainActivity: its full implementation extends FlutterActivity
(`android/app/src/main/kotlin/com/example/qflistudio/c/MainActivity.kt:1-5`).

### 4.2 I/O differences to resolve

Ordinary execution captures stdout/stderr in mutex-protected outputBuffer and
returns them when evaluation completes (`runtime.go:32-47,219-227,239-249`).
The Dart streams unwrap the single completed response
(`lib/native_go_bridge_ffi.dart:65-71`), so they are not live process pipes.
Runtime Args contains only the selected entry and does not accept user argv.
Runtime setup does not supply a Stdin option. The vendored interpreter defaults
an omitted Stdin to os.Stdin
(`native/go_runtime/vendor/github.com/traefik/yaegi/interp/interp.go:300-310,345-346`).
That default is not evidence of a working interactive Flutter terminal.

A subprocess adapter could expose real pipes or adapt the buffered result.
These are different behaviors and require an explicit frozen decision.
Preserve ID ownership, panic conversion and actual worker/callback drain.
Cancellation of the current in-process interpreter is not process-tree cleanup.
The runtime spec notes that blocking compiled calls can delay cancellation.

### 4.3 Data and path boundary

The interpreter includes its standard-library bindings in the compiled library.
Its project source filesystem reads caller-supplied project files. Its data does
not include a shipped GOROOT/bin/go or compiler tool directory. Pubspec lists
app icon, Go/Yaegi licenses and curriculum (`pubspec.yaml:37-41`).
Native artifacts contain runtime, generated header, licenses and provenance,
not a Go SDK (`tool/ci/collect_native.py:118-145`).

`useProjectEnvironment` starts source execution in the selected entry directory
and puts temporary data below project/.qfli/tmp
(`native/go_runtime/project_environment.go:14-30`). These are path adapters,
not an OS security sandbox. Absolute paths retain app-process permissions.
`runGoWithContext` performs project-relative entry containment, but this is not
an interop import validator or a complete symlink/security boundary
(`runtime.go:180-195`). Use the frozen shared receiver's validated local root.

## 5. Android extension packaging and reuse

### 5.1 Identity and Gradle boundary

The master PRD derives the extension name from OHOS bundle suffix `go`:
`com.azurekiln.qfli.go.toolchain`. Existing Android app ID is different:
`com.azurekiln.qfli.goshift` (`android/app/build.gradle.kts:22-28`).
Preserve the language app ID and its launcher.

Today android/settings.gradle.kts loads Flutter from local.properties,
applies the Flutter loader and includes only :app (`:1-11,20-26`).
android/app/build.gradle.kts applies the Flutter app plugin (`:1-5`).
A new pure-Android module therefore needs an intentional build boundary.
Merely adding a module does not make settings evaluation independent of Flutter.
Consider a standalone extension Gradle root or conditional shared settings,
then choose after the next coordinator freezes layout and CI contracts.

The new manifest must not inherit the language application's MAIN/LAUNCHER
activity (`android/app/src/main/AndroidManifest.xml:7-27`). Verify merged
permissions, not just authored permissions. The master requires no permission,
no launcher and legacy JNI extraction. AGP documents useLegacyPackaging [P4].

### 5.2 Existing producer is reusable, inventory must stay explicit

`tool/build_go_runtime.ps1:71-94` sets CGO_ENABLED=1, GOOS=android and the NDK
cross-compiler, then builds a c-shared interpreter with vendor mode and
`-Wl,-z,max-page-size=16384`.

| Extension ABI required by master | Go target | Existing build compiler triple |
| --- | --- | --- |
| arm64-v8a | android/arm64 | aarch64-linux-android21 |
| x86_64 | android/amd64 | x86_64-linux-android21 |

The current language app/producer additionally supports armeabi-v7a.
Its contract is exactly three Android ABIs
(`tool/ci/collect_native.py:118-132`; `tool/ci/app_build.py:49`).
Do not weaken that app validator to admit the extension's two-ABI inventory.
Create a distinct extension inventory while sharing validated source inputs.

Existing producers already verify ELF machine/class, all runtime exports and
LOAD alignment >= 16384 (`tool/ci/collect_native.py:58-87,160-172`).
The native workflow uses NDK 28.2.13676358
(`.github/workflows/native-runtime.yml:122-157`).
App Gradle declares NDK 27.0.12077973 (`android/app/build.gradle.kts:11`).
Reuse the source-matched producer rather than assuming those two settings imply
identical native output. Both required ABIs need actual hosted validation.

### 5.3 Candidate adapter, not an implementation decision

The smallest reuse path for current capabilities is a real Android executable
adapter around the same runtime and vendored patches. It would be packaged as
lib<command>.so under jniLibs and executed as a child, not loaded as Flutter.
It could link against the runtime or use a common Go runtime package.
The package-main layout currently prevents ordinary import from a separate Go
command package. Refactoring to an importable engine or adding a scoped native
launcher requires later review. Preserve existing exported symbols and library
behavior rather than replacing them with a fake compiler command.

The language app must consume the same engine/tooling revision. If the shared
contract requires a `go` command name, advertise supported subcommands and
engine identity. Never silently present an interpreter as the official SDK.

A true compiler path instead needs Android-hosted go, compile, asm, link and
required auxiliary tools plus matching GOROOT data. Executable assets cannot
simply be extracted into writable private storage under API-29 rules [P1].
The compiler's subprocess path resolution must match packaged lib*.so names.
A wrapper for bin/go alone does not fix Go's internal tool lookup. Cgo support
adds an Android-hosted C compiler, headers and libraries, not the existing
Windows NDK executables. Official cgo documentation requires an explicit C
cross-compiler when cross-compiling [P6]. No such on-device SDK exists here.

## 6. Android execution/access constraints: evidence versus open proof

- [P1] explicitly restricts direct execve of files in writable app home for
  apps targeting API 29+. This includes the ordinary compiler-output location.
  Packaging the installed compiler does not resolve generated-output execution.
  Do not propose chmod, a project .so suffix or target-SDK downgrade as proof.
- [P2] requires native ELF alignment and device/emulator testing for 16 KB pages.
  Existing LOAD checks are useful, but validate the executable adapter, every
  dependency and the final installed package too.
- [P3] defines nativeLibraryDir as the JNI library directory. It does not state
  that another app can execute arbitrary files there. [P5] documents separate
  app UIDs and kernel isolation. These sources do not settle cross-package
  exec access for this exact installation. Keep that claim unverified until
  a hosted main-app-UID test succeeds.
- The master expects extraction of non-executable assets to the main app's
  private directory. Freeze assets checksums, versioning, limits, safe archive
  paths, replacement/rollback and environment before implementation.
- A PATH entry containing libgo.so does not create a command literally named
  `go`. Shared command resolution must map names to immutable installed paths.
  A writable script/symlink shim needs its own Android execution proof.

## 7. Current OHOS integration points

Go bundle identity is com.azurekiln.qfli.go
(`ohos/AppScope/app.json5:3`). EntryAbility is exported, but its skill is only
system home (`ohos/entry/src/main/module.json5:14-33`).

EntryAbility creates qflistudio/platform for startup progress, local picker
and sharing (`ohos/entry/src/main/ets/entryability/EntryAbility.ets:16,35-83`).
It has no onNewWant, interop request handler or qfli-interop/1 channel.
A targeted tracked search for qfli.interop, onNewWant, startAbility and interop
under lib/android/ohos/.github returned no matches. The master PRD identifies
Java and next's 11-01-ohos-app-interop task as the protocol baseline.
This research did not copy or edit their implementation.

Later attachment points:

1. Shared core owns the receiver, capability model and Dart API, as assigned
   by the master. Wait for its frozen exported integration API.
2. Go's EntryAbility/module manifest attaches the frozen Want lifecycle hooks.
   Preserve startup progress, picker, sharing and existing permissions.
3. lib/main.dart's goProfile already registers GoProgramRunner
   (`lib/main.dart:34-41`). Adapt imported local project/entry paths to that
   runner or the frozen shared receiver callback.
4. Receiver output maps existing stdout/stderr/exitCode. Preserve nonzero
   interpreter errors and unavailable results. Buffer limits and cancellation
   must follow the frozen protocol, not an invented extension.
5. Advertise the same current run-only/interpreter capability on Android/OHOS.
   A later Android-only compiler would conflict with the master's capability
   parity requirement and needs a coordinator decision.

## 8. Later file map: no implementation in this assignment

| Later owner/change area | Files or proposed boundary | Required decision |
| --- | --- | --- |
| Shared contract | next task design.md/implement.md; core receiver/capability API | Freeze first |
| Go capability registration | lib/go_platform.dart, lib/main.dart, lib/go_runner.dart | Actual run versus native compile semantics |
| Go CLI adapter | native/go_runtime/main.go or a new scoped launcher/shared package | Argument, I/O, exit, signals and engine reuse |
| Android pure module | New module/root location TBD; android/settings.gradle.kts only if shared | Flutter-independent settings, package name and metadata |
| ABI producer | tool/build_go_runtime.ps1; new adapter build target | Separate two-ABI extension inventory |
| Native/package inspection | tool/ci/collect_native.py, tool/ci/app_build.py and tests | Executable ELF proof without losing app nine-export rules |
| Extension workflow | New/reused .github workflow after freeze | Same source revision, hosted emulator, no Flutter payload |
| Release descriptor | .github/release-artifacts.json | androidToolchain workflow/artifact/files/applicationId |
| OHOS receiver attach | EntryAbility.ets, module.json5, Go profile/runner adapter | Shared core API, validated receiver-local files |
| Hosted regression | integration_test and new toolchain/interop tests | Main UID, stdout/stderr/stdin, cancellation and negatives |
| Developer guidance | docs/development.md and runtime spec when assigned | Real capabilities and exact-SHA evidence |

Existing release descriptor has only android and ohos entries
(`.github/release-artifacts.json:1-17`). Extension artifact name, version metadata
and command map are intentionally unassigned until contract freeze.

## 9. Open questions for w6D:p1

1. Does native compile mean producing machine code, and is interpreter run an
   accepted initial Go capability? Which UI/metadata field identifies engine?
2. How does the Android design run newly compiled project output under [P1]?
   What concrete permitted mechanism will hosted testing establish?
3. What exact metadata keys, protocol version, capability action names,
   toolchain version and assets version are frozen?
4. How does PATH resolve `go` to libgo.so without relying on executable files
   extracted into app data? Who owns internal compiler-tool path translation?
5. Will the main application's actual UID be able to execute installed foreign
   nativeLibraryDir files under the chosen Android/OEM image? Require a real
   non-shell caller test, not adb shell success.
6. Is the first Go extension a subprocess interpreter adapter or a full compiler
   distribution? What minimum argv, stdin, streaming and termination semantics
   must it share with the language app?
7. Which shared core receiver API imports/validates OHOS files and invokes the
   runner? What are allowed paths, symlink rules, cancellation and size limits?
8. How does strict Android/OHOS capability parity handle later platform-specific
   compiler availability? Do not advertise compile on OHOS without tooling.
9. Which pure-Android Gradle layout, debug signer rule, release artifact glob
   and executable/data manifests should this repository implement?

## 10. Hosted validation scope after freeze

No passing result is claimed. Future required hosted evidence includes:

- Exact source SHA and producer/consumer run-attempt identities.
- Two extension ABIs, correct ELF machine, executable entry behavior, loader
  dependencies, >=16 KB LOAD alignment, final packaging and installed paths.
- Merged manifest/aapt2 proof of no launchable activity and no permissions.
- Main app plus extension x86_64 emulator case under the main application's UID,
  not only adb shell. Verify real interpreted hello output, diagnostic stderr,
  exit status, cancellation, stdin/streaming behavior per frozen scope.
- If compile is claimed, inspect the real generated machine-code artifact and
  separately prove the sanctioned run path. An interpreter or a success string
  is not native compiler evidence.
- Same-signer accept and wrong-signer reject cases under the frozen debug/release
  policy. Central signing remains the release coordinator's responsibility.
- OHOS protocol codec, malformed request, imported-path/symlink escape and
  capability parity unit coverage. List real-device Want/lifecycle and runtime
  execution as separate user-device verification until actually performed.

## 11. Primary upstream sources consulted

HTTP text was read on 2026-12-02. No SDK or binary artifact was downloaded.
References support only the stated public API/platform behavior, not a claim
that the proposed extension works.

- [P1] Android Developers, Behavior changes: apps targeting API 29+,
  section "Removed execute permission for app home directory":
  https://developer.android.com/about/versions/10/behavior-changes-10#execute-permission
- [P2] Android Developers, Support 16 KB page sizes, sections on checking ELF
  segment alignment, rebuilding native code and testing a 16 KB environment:
  https://developer.android.com/guide/practices/page-sizes
- [P3] Android ApplicationInfo.nativeLibraryDir API reference:
  https://developer.android.com/reference/android/content/pm/ApplicationInfo#nativeLibraryDir
- [P4] Android Gradle Plugin 8.11 JniLibsPackaging.useLegacyPackaging reference:
  https://developer.android.com/reference/tools/gradle-api/8.11/com/android/build/api/dsl/JniLibsPackaging
- [P5] Android Open Source Project, Application Sandbox, app UID and process
  isolation:
  https://source.android.com/docs/security/app-sandbox
- [P6] Go cgo command documentation, cgo enablement and cross-compilation:
  https://go.dev/cmd/cgo/
- [P7] Go, Installing Go from source, Android architecture targets and building
  a toolchain from source:
  https://go.dev/doc/install/source

[P7] documents Android as a compiler target. This is not proof that this
repository packages a full Android-hosted SDK, nor an exemption from [P1].
