# Journal - lichengyu (Part 1)

> AI development session journal
> Started: 2026-09-30

---



## Session 1: Bundle and verify mobile Go runtime
<!-- trellis-session: v=2 fp=d42ecac0cc820520 -->

**Date**: 2026-09-30
**Task**: Bundle and verify mobile Go runtime
**Branch**: `main`

### Summary

Bundled a patched Yaegi FFI runtime for Android and OpenHarmony; verified OHOS x86_64 execution and restored the normal signed application.

### Main Changes

- Added synchronized output, context cancellation, and recovery for main/worker panics.
- Pinned and built the community OHOS Go compiler to fix dynamic TLS loading.

### Git Commits

| Hash | Message |
|------|---------|
| `5d59143` | feat(go): bundle cancellable mobile runtime |

### Testing

- [OK] OHOS x86_64: three device integration tests passed; normal signed HAP installed and launched.
- [OK] Flutter analyze passed; all 14 tests passed with official Go SDK integration enabled.
- [OK] Final Android APK built with three runtime ABIs; 16 KB zip alignment passed.

### Status

[OK] **Completed**

### Next Steps

- Implement the remaining official mobile SDK commands: build, test, vet, formatting, and module management.
- Verify runtime execution on Android and OHOS arm64 devices.


## Session 2: Simplify learning lists and import detail code
<!-- trellis-session: v=2 fp=d2a590ca41e65c54 -->

**Date**: 2026-10-01
**Task**: Simplify learning lists and import detail code
**Branch**: `main`

### Summary

Completed MD3 tutorial/example lists and code import with custom filenames, project registration, and automatic project/file opening.

### Main Changes

- Added shared detail code actions, confirmed replacement, custom Go entries, and restored editor selection and explorer root.
- Recorded the content import contract and completed the task review; commits and archive are deferred.

### Git Commits

(No commits - planning session)

### Testing

- [OK] All 17 focused import tests passed; application/shared regressions passed 32 tests with 1 official Go SDK test skipped because go version is unavailable.
- [OK] Flutter analysis and targeted shared analysis passed without issues; 24 phone, desktop, dark, and large-text screenshots passed pixel checks and visual inspection.

### Status

[OK] **Completed**


## Session 3: Keep native startup progress until the Flutter home frame
<!-- trellis-session: v=2 fp=7e800bee75894e71 -->

**Date**: 2026-10-01
**Task**: Keep native startup progress until the Flutter home frame
**Branch**: `main`

### Summary

Ported qflistudio OHOS startup progress and deferred the Go app first frame until bootstrap and home layout complete.

### Main Changes

- Added native splash builder and validated startupProgress event bridge; documented the native startup contract.

### Git Commits

(No commits - planning session)

### Testing

- [OK] Three startup regression tests and 11 existing Go application tests passed; Flutter analysis and scoped diff checks passed.
- [OK] Signed arm64 debug HAP built after retrying PackageHap with temporary JVM heap limits to resolve Windows errno=1455.

### Status

[OK] **Completed**

### Next Steps

- Confirm the visible cold-start transition on a connected HarmonyOS device; hdc reported no connected targets.


## Session 4: Complete Go native platform integration and validation
<!-- trellis-session: v=2 fp=8c6a5ca0ac28fd01 -->

**Date**: 2026-10-02
**Task**: Complete Go native platform integration and validation
**Branch**: `main`

### Summary

Added iOS c-archive/Xcode integration and shared backend metadata; verified Windows SDK, Android FFI and Linux backend/source behavior, with unavailable Apple/GUI/OHOS execution recorded.

### Main Changes

- Added shared Go platform mapping and iOS process-symbol loading; configured Xcode archive build, retained exports and LF shell checkout.
- Recorded platform evidence and fixed two content-regression waits on fake-clock registry writes while preserving shared-core production code.

### Git Commits

(No commits - planning session)

### Testing

- [OK] All 38 Flutter application tests passed with the official Windows SDK enabled; Flutter analysis passed without issues.
- [OK] All 3 Android FFI cases passed; APK includes three native ABIs with 16 KB ELF alignment.
- [OK] Windows SDK actions/errors/cancellation passed; Windows and Linux native modules each passed 8 top-level tests and vet.
- [OK] Linux official SDK command checks passed in qfli-java-build WSL; Apple build/runtime and desktop GUI checks were skipped where tools were unavailable.

### Status

[OK] **Completed**

### Next Steps

- On a Mac with Xcode, build iOS and run the existing native FFI integration test; confirm cold-start visuals when a HarmonyOS device is connected.


## Session 5: Go release integrity audit and Android 16KB integration
<!-- trellis-session: v=2 fp=7ab81d1d814af51b -->

**Date**: 2026-10-15
**Task**: Go release integrity audit and Android 16KB integration
**Branch**: `fix/go-release-integrity`

### Summary

Completed scoped Go terminal/runtime, offline-policy and 120-topic curriculum audit; committed changes and archived linked product tasks with explicit release blockers.

### Main Changes

- Both terminal surfaces use real Go delegates; selected-entry and modern build constraints verified; shared-core offline guards and exact imports integrated without sibling workspace edits.
- Replaced Go placeholders with120 substantive tutorials/examples, preserved non-Go content; rebuilt five native runtime ABIs and retained current APK/unsigned HAP.

### Git Commits

| Hash | Message |
|------|---------|
| `775c207` | fix(ohos): complete native startup and remove unused account bridge |
| `96df3ad` | feat(go): add 120 verified tutorials and curriculum tooling |
| `4ace2f4` | fix(go): honor selected entries and modern build constraints |
| `df2f46d` | fix(go): route both terminals through the Go toolchain |
| `2b2fef6` | test(go): cover offline entry points and exact code imports |
| `7502c08` | style(go): apply canonical Dart formatting |
| `6b1373d` | docs(trellis): record Android integration and final release gates |

### Testing

- [OK] Flutter analyze clean; Go Flutter111 passed; curriculum120 passed; selected real race4 passed; shared terminal/offline/layout99 and import75 passed; native go test/vet clean.
- [OK] Android API37 x86_64 emulator with16384-byte pages: five real FFI/terminal integration cases passed, driver exit0; normal release installed/cold-launched, five product pages and terminal refusal inspected, normal app restored/stopped.

### Status

[OK] **Completed**

### Next Steps

- Before store submission supply Android production signing and matching Go OHOS key/certificate/profile, then run current signed OHOS and Android arm64 physical-device gates. Do not substitute historical results.
- Rust accepted temporary emulator5580/privateADB5039 ownership and cleanup via global channel seq49; no further Go device actions.


## Session 6: Safe Android handoff to Dart and isolated Go test build
<!-- trellis-session: v=2 fp=228489b7edaa1095 -->

**Date**: 2026-10-15
**Task**: Safe Android handoff to Dart and isolated Go test build
**Branch**: `fix/go-release-integrity`

### Summary

Accepted Rust physical handoff, preserved installed Go app after signature mismatch, explicitly handed OPD2413 to Dart; isolated ARM64 test APK ready and queued.

### Main Changes

- Authoritative global channel Go release61/63 accepted by Dart64; Python coordinator confirmed no earlier reservation. Go has no device commands in flight.
- Temporary applicationId override restored byte-for-byte; isolated integration APK hash d39c8ff9ace5679ec967e43a8fce0698cce8a0154f19a7f7ca2a8a0f9d661887; native ARM64 member matches prior verified runtime.

### Git Commits

| Hash | Message |
|------|---------|
| `e367769` | docs(android): record safe device handoff and isolated test build |

### Testing

- [OK] Physical preflight ARM64/API36/4096-byte pages; production-ID adb install-r failed UPDATE_INCOMPATIBLE with data preserved; not counted as passing integration.
- [OK] Host isolated integration APK build exit0; package/Activity badging and native member hashes verified; no source change.

### Status

[OK] **Completed**

### Next Steps

- Wait for Dart coordinator explicit release before isolated Go ARM64 tests using manual install-r plus Flutter drive use-existing-app; do not uninstall or clear production data.


## Session 7: GitHub native builds and GPL alignment
<!-- trellis-session: v=2 fp=8ca21c36e6b51024 -->

**Date**: 2026-11-17
**Task**: GitHub native builds and GPL alignment
**Branch**: `feat/go-offline-ide`

### Summary

Added and pushed native CI, aligned GPL notices, verified hosted Android/OHOS builds and earlier macOS build, observed iOS device success. Existing source tests fail; latest macOS and simulator remain queued.

### Main Changes

- Built Android, OHOS and Apple native artifacts through GitHub Actions with provenance and checksums.
- Aligned three README license sections with qflistudio GPL v3 text.

### Git Commits

| Hash | Message |
|------|---------|
| `0cb91fd` | ci(native): build mobile and Apple runtimes on GitHub |
| `b324c92` | docs(license): align GPL v3 notices with qflistudio |
| `3fabba8` | fix(ci): build artifacts while preserving source test failures |
| `9f815ba` | fix(ci): align Apple deployment targets with Go toolchain |

### Testing

- [OK] Actionlint, parser checks, Chinese lint and 11 collector tests passed; hosted Go vet passed.
- [OK] Latest Android and OHOS archives passed local file and SHA-256 checks. iOS device upload succeeded; local download hit TLS EOF.

### Status

[OK] **Completed**

### Next Steps

- Observe remaining queued Apple jobs in run 43942972002 and validate their artifacts.
- Resolve existing native debugger test failures before accepting source checks; keep current task in progress.


## Session 8: Application package CI for six platforms
<!-- trellis-session: v=2 fp=c4d18e57b902a1f6 -->

**Date**: 2026-11-25
**Task**: Application package CI for six platforms
**Branch**: `ci/app-packages`

### Summary

Added the application package workflow, fixed both failures of the first run, and
confirmed all seven jobs pass. Native runtime builds five platform libraries; its
source tests still fail on the known debugger defect.

### Main Changes

- Added `.github/workflows/app-packages.yml` with one job per platform and one
  artifact per job, plus `tool/ci/app_build.py` and its 44 unit tests.
- Documented triggers, download locations and signing limits in
  `docs/app-packages-ci.md` and the three README files.
- Retried the network-bound Flutter commands and dropped `--no-pub` so the
  Android build regenerates its release plugin registrant.
- Tracked the Trellis project knowledge under `.trellis/` again: the specs, the
  workflow, the task records and the workspace journals now enter git.

### Git Commits

| Hash | Message |
|------|---------|
| `ca8b5a4` | ci: add application package workflow for six platforms |
| `f279134` | fix(ci): retry Flutter downloads and regenerate the Android registrant |

### Testing

- [OK] Run 45484027345: seven application package jobs passed and uploaded seven
  artifacts covering Android, OHOS, iOS, Linux, Windows and both macOS targets.
- [OK] Run 45484027361: Android, OHOS, macOS universal, iOS device and iOS
  simulator libraries all built and uploaded.
- [FAIL] Run 45484027361 `Native source tests`: `Test vendored runtime` fails.
  This is the known debugger defect, not an environment limit. `go vet` and the
  artifact validation checks pass in the same job.

### Status

[OK] **Completed** for the package build; the debugger defect stays open in
`11-17-github-native-build` and `10-22-go-offline-ide`.

### Next Steps

- Fix the debugger source tests before claiming embedded debugging works.
- Install a package on a real device; no device run has happened yet.



## Session 9: Complete Go product rollout
<!-- trellis-session: v=2 fp=eba89537471a9514 -->

**Date**: 2026-12-02
**Task**: Complete Go product rollout
**Branch**: `feat/product-rollout-20261202`

### Summary

Publish the Go mobile signing inputs, user guides and cloud checks. PR 1 merged with 32 successful checks. Retire the merged branches and recycle the detached README worktree.

### Main Changes

- Record the three README commits and the Android and OHOS artifact IDs and digests in the archived rollout plan.

### Git Commits

| Hash | Message |
|------|---------|
| `44a1d9679533dc93bf98f0599b2e293ad9cea1b4` | docs(trellis): record reviewed fixes and hosted helper success |
| `4dbaa5f62589cbb4125bd606cf372a7f4b08c384` | feat(release): publish Go mobile packages and user guides |
| `ea564544f55c558c388cbcdb85e6d90659b07ceb` | docs(claude): forbid Claude Code from spawning subagents |

### Testing

- [OK] Main merge 4dbaa5f62589cbb4125bd606cf372a7f4b08c384 passed Quality 46810425370, Native runtime 46810425385 and App packages 46810425560. The respective all-success jobs were 143229997743, 143232204193 and 143258754826.
- [OK] The separate Claude rules commit ea564544f55c558c388cbcdb85e6d90659b07ceb passed Quality run 46820232581.

### Status

[OK] **Completed**

### Next Steps

- Await the explicit cross-app toolchain contract freeze before implementing the Go integration.
