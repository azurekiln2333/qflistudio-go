# Go OHOS receiver integration boundaries

Historical scope (sections 0-8): map the Go OpenHarmony entry, native adapter and
Core receiver seam against immutable Next revision-1 amendment 1 §§11/12.
Section 9 preserves the earlier candidate receipt. Section 10 preserves the
2026-12-03 receiver SOURCE receipt. Section 11 preserves the accepted Core S3
before-adoption receipt. Section 12 records the PR #3 pin/source-sync adoption.
No local build, test, lint, analyzer, install, codegen or artifact download ran.
No device proof is supplied by these receipts.

## 0. Authority and gate

The protocol authority is the exact immutable Git object
`a22773e89f6a04bfcb3006342c10da84fd1217cb:.trellis/tasks/12-02-cross-app-toolchains/design.md`
in `qflistudio-next-toolchain-contract-20261202`. Its §11 spans blob lines
985-1233, and §12 spans lines 1236-1287. This amendment supersedes the affected
revision-1 receipt at `8be1e97651bd7a3ebd64e1ef2018bd5328b8ee5c`. All amended
OHOS field types, authentication, busy/session handling and artifact-grant rules
below use the exact amended blob and its line anchors.

The amendment unblocks parser wiring against this immutable receipt. The Go
implementation remains scoped to `617b18532d5c50bc0d57262fe668cfdababc1fdd`;
Core remains scoped to `3145f0bb4ea04b1dbb11741fd6d4b339ce32a32b`. The supplied
Go worktree head is `fcc726c`, while source baseline facts remain anchored to
`617b185`. Receiver wiring still waits for Core's green implementation SHA. Do
not guess a Core API.

## 1. Conclusion

The Go OHOS app has no receiver. At `617b185`, `ohos/` contains no interop code,
no receiver ability and no receiver resource. Core at `3145f0b` has no
`interop/ohos/` framework and no revision-1 codec. Both seams are open, so no
receiver line can be written against a green pin yet.

One item did land since the baseline. `toolchain/capabilities.json` is committed at
`70d3688` with both profiles inactive. The OHOS and Android copies of that document
are still absent.

Three concrete results:

1. Cold/warm entry points do not exist. `EntryAbility.ets` overrides only
   `onWindowStageCreate` and `configureFlutterEngine`.
2. The interpreter does not preserve an explicit program exit code today. A
   normal main return reports 0, an error reports 1, a path rejection reports 127,
   and `os.Exit(n)` is mapped to a panic and then to 1 (see section 3). No stdin
   surface exists either.
3. Capability bytes must be an ArkTS-readable rawfile resource, not a Dart asset.
   Nothing can read a Dart asset before Flutter readiness.

## 2. Current Go OHOS entry

OHOS tree inspected at `617b18532d5c50bc0d57262fe668cfdababc1fdd`, branch
`feat/cross-app-toolchains-20261202`. Commit `70d3688` on the same branch adds only
`toolchain/capabilities.json` and leaves the OHOS tree unchanged (`git diff
--stat 617b185 70d3688` shows one file). Every OHOS claim below is anchored to the
617b185 content.

| Fact | Evidence |
| --- | --- |
| One ability, exported, home skill only | `ohos/entry/src/main/module.json5:14-34` |
| No interop action in the module | `module.json5:14-34` lists one ability and one home skill |
| Permissions are INTERNET + READ_PASTEBOARD only | `module.json5:36-47` |
| Bundle is `com.azurekiln.qfli.go` | `ohos/AppScope/app.json5:3` |
| Version 1.0.0, code 1000000 | `ohos/AppScope/app.json5:5-6` |
| SDK 18 compatible, 24 target | `ohos/build-profile.json5:7-9` |
| `onCreate` / `onNewWant` absent | `EntryAbility.ets` is 78 lines, ends at `:78` |
| Flutter readiness starts at stage create | `EntryAbility.ets:19-32` |
| Engine and channels at configure | `EntryAbility.ets:34-45` |
| Offline-only host policy | `EntryAbility.ets:47-48` |
| rawfile holds only `buildinfo.json5` | `ohos/entry/src/main/resources/rawfile/` at 617b185 |
| No interop symbol anywhere under `ohos/` | `git grep -i -E 'interop\|capabilities\.json\|toolchain' -- ohos` returns 0 lines |
| No child-process surface under `ohos/` | `git grep -E 'childProcess\|process\.\|spawn\|fork' -- ohos` returns 0 lines |
| No capability resource under `ohos/` at 617b185 | `git ls-files | Select-String capabilities` matches only `toolchain/capabilities.json` at 70d3688 |

The two gaps that block every later receiver task:

- No `onCreate(request)` and no `onNewWant(want, launchParam)`, so there is no
  authenticated cold path and no pending-Want replacement path.
- No receiver readiness signal independent of Flutter. Core must hold a cold
  request until the receiver is ready (`§11.1` step 5, blob lines 1071-1089). The
  only readiness point in Go today is Flutter engine configuration at
  `EntryAbility.ets:34`.

## 3. Current native adapter

| Fact | Evidence |
| --- | --- |
| Library build, empty `main` | `native/go_runtime/main.go:1-3` |
| Exports are `QfliGoRun`, `QfliGoCancel`, `QfliGoFree` | `native/go_runtime/bridge.go:23,48,60` |
| Run returns one JSON blob | `bridge.go:40` |
| Encode failure falls back to exit 127 | `bridge.go:42` |
| Cancel-before-register is remembered | `bridge.go:26-37,48-57` |
| Result shape is stdout/stderr/exitCode | `native/go_runtime/runtime.go:23-28` |
| Entry must be inside project, else 127 | `runtime.go:189-194` |
| Interpreter argv is the absolute entry only | `runtime.go:248` |
| Per-run cwd and temp come from the environment adapter | `runtime.go:254`, `project_environment.go:18,29` |
| Adapter is path resolution, not a sandbox | `project_environment.go:16` |
| Temp is `<project>/.qfli/tmp` | `project_environment.go:29` |
| `os.Exit(n)` panics as `os.Exit(n)` | `vendor/.../stdlib/restricted.go:18-19` |
| Normal success returns 0 | `runtime.go:23-28`; the final `return runResult{}` leaves `ExitCode` zero |
| Only 0, 1 and 127 are produced today | `runtime.go:183,187,191,194,201,209,215,233,252,256,261,270,274`; `embedded_testing.go:532,543,547,551,645,650,654` |
| No request stdin seam in the runtime adapter | `git grep -I -n 'Stdin' -- native/go_runtime` returns no adapter matches; vendored Yaegi has an `Options.Stdin` seam, but `runtime.go` does not set it |
| Dart FFI keeps the standalone ABI | `lib/native_go_bridge_ffi.dart:78-79,101` |
| OHOS smoke loads the library by dlopen | `native/go_runtime/testdata/smoke/ohos.c:14-34` |
| OHOS toolchain pin | `tool/build_ohos_go_toolchain.ps1:5-6`, `f2cb44316b789bc12d0b5fd562d853f6fec3ab28` |

Two adapter deltas follow from this table.

- Typed exit needs a new path. The frozen contract requires an explicit program
  exit code to survive. Today a normal main returns 0, an error returns 1, and
  `os.Exit(n)` returns 1 with an `os.Exit(n)` diagnostic. So an explicit
  `os.Exit(3)` is not preserved as 3. Go must add an out-of-band exit signal on
  the cross-app adapter and keep the standalone JSON shape unchanged.
- Finite stdin needs a new seam in each product, and the two are not the same
  seam. Android uses a supervised worker with fd 0 up to 1 MiB and EOF. The OHOS
  receiver is an in-app request handler with at most 4 KiB UTF-8 stdin and no
  NUL, so it must not assume a child process, a raw descriptor or a 1 MiB budget.
  The runtime library itself has no stdin surface for either product.

## 4. Amended contract anchors

Read from the exact immutable Git object
`a22773e89f6a04bfcb3006342c10da84fd1217cb:.trellis/tasks/12-02-cross-app-toolchains/design.md`
in `qflistudio-next-toolchain-contract-20261202`. These are blob line numbers.
The amendment supersedes the affected details in the original receipt.

| Requirement | Exact amended anchor |
| --- | --- |
| Additive `qfli-interop/1`; legacy fields and Java compatibility stay unchanged | `§11`, 985-1003, 1025-1029 |
| Negotiation: legacy payload-free probe, then capabilities, then advertised execution | `§11`, 1004-1023 |
| Shared receiver codec/lifecycle/catalog and deterministic sync originate in Core; Go keeps a local copy and provenance SHA | `§11`, 1031-1037 |
| Trust only system-populated Want caller bundle/UID/access token; exact Studio bundle; normalize UID/token; caller token is not sessionToken | `§11.1`, 1041-1069 |
| Authenticate cold and warm Wants before mutation; silently reject untrusted identity/correlation; one pending authenticated request; queue deadline; busy does not replace work | `§11.1`, 1071-1089 |
| Bind the expected receiver identity and callback identity; revision-1 sessionId is 16 CSPRNG bytes as 32 lowercase hex; bind session, version and generation | `§11.1`, 1091-1108 |
| `delivery=final`, exactly one `seq=1` terminal, 4 KiB UTF-8 and truncation status; deadline includes URI copy, readiness and callback wait | `§11.2`, 1112-1127 |
| Cancel only matching bound session; confirmed stop waits for runtime/input/execution cleanup, not output artifact retention | `§11.2`, 1129-1139 |
| Revision-1 `generation` is native Want number, safe integer 1..9007199254740991; `receiverVersion` is canonical decimal versionCode; `capabilitiesDigest` is lowercase SHA-256 of canonical UTF-8 capabilitiesJson | `§11.3`, 1160-1167 |
| Every revision-1 request requires native boolean `stdinPresent`, `generation` and `expectedReceiverBundle`; strings `"true"`/`"false"` do not count; legacy probe omits `stdinPresent` | `§11.3`, 1171-1182 |
| Capabilities and cancel require `stdinPresent=false`; execute supplies it explicitly; false requires empty stdin, true permits finite UTF-8 up to 4 KiB without NUL and follows declared `stdinPolicy` | `§11.3`, 1184-1202 |
| Reject missing/contradictory fields before state mutation; no-payload purposes omit payload fields; cancel preserves legacy request fields | `§11.3`, 1191-1207 |
| Responses echo session identity/generation and authenticated receiver identity; capability response includes `capabilitiesDigest`; terminal result carries status, exitCode, confirmedStop, reason and outputTruncated; busy reason is defined | `§11.3`, 1211-1233 |
| Forward ZIP grant is the Want `uri`, not a path; request limits are 256 KiB, 64 files, 240-character paths, 4 KiB stdin and 1..120 s; argv limit is 64 strings/16 KiB/4096 bytes each | `§12`, 1238-1254 |
| Output grant is receiver-owned and read-only, capped at 32 MiB/64 files, with fixed 900000 ms (15-minute) monotonic TTL; no renew/release; expiry revokes and cleans grant-owned files | `§12`, 1256-1274 |
| Metadata must preserve the original deadline across restart; never extend/reset; expire if safe recovery fails; sweep and cleanup are bounded/idempotent; grants do not prolong runtime/session or delay stop | `§12`, 1263-1274 |
| Oversized input/output remains unavailable rather than silently truncating or claiming successful delivery | `§12`, 1276-1287 |

The Android parser clarification is independently adopted in the Go design at
its immutable task receipt. The Go task records a 32-lowercase-hex sessionId and
rejects an untrusted request, session or lease with empty stdout, one fixed
UTF-8 stderr diagnostic of at most 4096 bytes including LF, and exit 2. Those
Android facts do not replace the OHOS Want rules above.

## 5. Core receiver boundaries and pending pin

Core checkout at `E:/MyNewProjects/QFLIProjects/qflistudio-core`, HEAD
`3145f0bb4ea04b1dbb11741fd6d4b339ce32a32b`.

| Finding | Evidence |
| --- | --- |
| Core `lib/interop/` holds 11 Dart files, no OHOS resources at this commit | `Get-ChildItem lib/interop` |
| No `interop/ohos/` directory at this commit | `git ls-files | Select-String 'interop/'` |
| No revision-1 identifier at this commit | grep for `extensionRevision`, `expectedReceiverBundle`, `capabilitiesJson`, `purpose`, `generation` matched only the words "on purpose" at `interop_payload.dart:5` and `interop_runner.dart:3` |
| Studio bundle constant exists | `lib/interop/interop_targets.dart:36` |
| Targets still number three | `interop_targets.dart:48-71`, `all = [java, cpp, python]` at `:71` |

Consequence, scoped to the inspected commit: Core has no revision-1 codec and no
`interop/ohos/` framework at `3145f0b`. I did not inspect a later Core commit or an
open Core branch, so this is absence at one commit, not a claim that Core never
implemented it. Go cannot pin a receiver revision yet and must not guess a Core
API. The green pin stays `pending`. The check that settles it is a Core commit
containing `interop/ohos/` plus the revision-1 codec, relayed by the coordinator
with its SHA.

Ownership split to keep:

- Core: codec, path/count/digest checks, sequence and final delivery, busy and
  cancel state, callback construction, `interop/ohos/` provenance SHA.
- Go: the local compiled ArkTS copy, the `run` adapter that maps a verified staged
  project to the Yaegi engine, the typed exit and truncation status, and the
  canonical capability rawfile.

## 6. Integration seam the Go adapter needs

There are two seams, not one.

**Android** uses a supervised worker process. The protocol parent owns its stdout
and event sequence, the worker owns fd 0/1/2, stdin is finite up to 1 MiB then EOF,
and both outputs are drained concurrently through one serializer (Go `design.md`
"Android driver and existing runtime").

**OHOS** uses an in-app request handler inside the receiver ability. The amended
blob sets `delivery=final`, one `seq=1` callback, at most 4 KiB UTF-8 stdin with no
NUL, and a 1-120 s timeout (`§11.2`, blob lines 1112-1127; `§12`, lines
1249-1252). It does not describe a child process, a raw descriptor or a 1 MiB
input budget. The Go OHOS tree has no child-process surface today (`git grep
-E 'childProcess|process\.|spawn|fork' -- ohos` returns 0 lines), so the adapter
must be designed for in-process execution with parented output capture, not
ported from the Android worker by assumption.

Common sequence either way:

1. Authenticate the caller and bind the session before any state change.
2. Validate and stage the verified project in a receiver-owned directory.
3. Execute the shared Yaegi engine with explicit argv, cwd, session temp and a
   cancellation handle.
4. Capture output streams in order without letting interpreted writes become
   protocol frames.
5. Emit the observed final state, and report stop as unconfirmed until the engine
   and owned files actually stop.

Library surface needed from the native side. None of these exist at `617b185`:

| Need | Current state |
| --- | --- |
| argv vector | `runtime.go:248` hardcodes one element |
| stdin reader | absent |
| session temp override | fixed to `<project>/.qfli/tmp` at `project_environment.go:29` |
| typed exit code | not preserved; `restricted.go:18-19` turns `os.Exit(n)` into exit 1 |
| confirmed stop | cancel exists, confirmation does not |

Each is additive. The standalone JSON result and the nine exported symbols stay
as they are.
### Capability resource placement

Go versions `toolchain/capabilities.json` as the single input (Go `design.md:11`).
Deterministic generation writes its canonical content to the Android asset and
to the OHOS receiver resource, and CI compares decoded canonical content
byte-for-byte and records one SHA-256 (amended blob `§11`, lines 1031-1037, Go
`design.md:16`).

For OHOS the resource must be readable before `configureFlutterEngine`. The
`rawfile/` directory at `ohos/entry/src/main/resources/rawfile/` is that seam
today; it holds only `buildinfo.json5`. The destination filename and the generator
belong to the Core delivery, so both stay unset until the green pin.

State observed this pass, read only, not edited:

- `toolchain/capabilities.json` is committed at `70d3688` on
  `feat/cross-app-toolchains-20261202`. It carries `schema=1`,
  `protocol=qfli-toolchain/1`, `revision=1`, `language=go`, `languages=[go]`, and
  both profiles with `actions=[]`, `commands={}`, `delivery=none`,
  `nestedPath=false`.
- That document matches the pre-gate shape Go `design.md:16` requires, so the OHOS
  adapter must not advertise `run` before its gate passes.
- No copy exists under `ohos/entry/src/main/resources/rawfile/`, and the Android
  asset copy is also absent at `fcc726c`. The inactive `android/toolchain/`
  scaffold was committed at `b0a7d5d`; both asset copies remain outstanding.

Two facts do not change: the resource is generated, never hand-maintained, and the
Go `ohos` profile keeps `delivery=none` with empty actions until its gate passes.

## 7. Bounded authenticated checks, planned

All rows are planned hosted checks. None ran. No row may be reported as a pass.

| Check | Pass condition | Runs on |
| --- | --- | --- |
| Cold identity rejection | Missing, invalid or untrusted system caller identity is silently rejected before callback or mutation; no caller-supplied callback destination is used | hosted OHOS job |
| Correlated malformed request | Invalid correlation is silently rejected; a trusted correlated invalid warm request returns `bad_request` and leaves pending Want, grants, busy state and stop handle unchanged | hosted OHOS job |
| Warm identity | `onNewWant` authenticates the system-injected bundle, UID and access token before replacing pending work or touching grants/runtime state | hosted OHOS job |
| Session binding | Revision-1 sessionId is 32 lowercase hex; callback binds expected receiver, actual receiver identity/version, sessionToken and generation | hosted OHOS job |
| Capability identity | Capability response includes canonical capabilities JSON and its matching SHA-256 digest; installed receiver version uses canonical decimal | hosted OHOS job |
| Generation | Generation is a native safe-integer Want number, echoed exactly; stale-generation callback cannot complete newer work | hosted OHOS job |
| Request shape | Probe and cancel require `files="[]"` with its SHA-256 and omit payload fields | hosted OHOS job |
| Stdin boundary | OHOS accepts up to 4 KiB UTF-8 with no NUL and rejects 4 KiB + 1 | hosted OHOS job |
| Grant | Missing, expired, foreign or non-ZIP URI rejects before extraction or write | hosted OHOS job |
| Grant lifetime | Grant expires 900000 ms after creation, has no renew/release path, does not extend runtime/session lifetime, and cleanup is idempotent; process restart never resets the deadline | hosted OHOS job |
| Grant inventory | ZIP inventory disagreeing with `files`/`filesDigest`, links, `..`, oversize or extra files reject | hosted OHOS job |
| Final | Exactly one `seq=1` terminal, 4 KiB UTF-8, Unicode boundary preserved, truncation flag set when limited | hosted OHOS job |
| Exit honesty | A normal main reports 0, `os.Exit(3)` reports 3, and a panic whose text resembles an exit does not | hosted OHOS job |
| Busy | Second run returns `toolchain_unavailable` with `reason=busy` and does not disturb the first | hosted OHOS job |
| Stale generation | Old-generation cancel or terminal cannot settle or complete the new run | hosted OHOS job |
| Cancel | Matching session cancels; `confirmedStop=true` only after the engine and owned files stop | hosted OHOS job |
| Lost callback | No terminal yields `confirmedStop=false` with `cancelRequested`, never `stopped` | hosted OHOS job |
| Capability bytes | Canonical source, Android asset and OHOS rawfile are byte-equal with one SHA-256 | hosted package job |

## 8. Gated items and non-claims

- The amended receipt unblocks parser wiring. The report now maps native Want
  field types, generation/version/digest correlation, authentication and busy
  behavior, plus fixed expiry-only grants to exact §11/§12 anchors.
- At this historical receipt, receiver wiring waits for the Core green SHA.
  The inspected commit `3145f0b` supplies no receiver API.
- Go OHOS claims in sections 0-8 are anchored to `617b185`, which `70d3688`
  does not change. Later source receipts are scoped separately below.
- No HAP, APP, ability, Want or capability test executed. `ohosTest` content was
  not read this pass; `ohos/entry/src/ohosTest/ets/test/Ability.test.ets` is the
  intended extension point.
- No hosted run ID, job conclusion or artifact identity is claimed here. Cloud
  evidence belongs to the run that executes the rows in section 7.

## 9. 2026-12-03 historical candidate API receipt

Core `f3fc4a3a17299490f2e627b50b0652fd36a2fc79` was resolved by GitHub API
`repos/azurekiln2333/qflistudio-core/commits/f3fc4a3` and matched the local object.
Go comparison source was `486e28ef011978579f65b8349d999ec1851e2edc`.
All Core anchors in this section refer only to that historical candidate.

- `lib/interop/interop_toolchain.dart:8-12` exports the capability, Android JSONL,
  catalog, command and protocol modules. Capability signatures include
  `factory ToolchainCapabilities.decode(List<int> utf8Bytes)`,
  `Uint8List get canonicalUtf8`, `String sha256`, and
  `ToolchainPlatformProfile profile(String platform)`
  (`lib/interop/interop_capabilities.dart:98,179-185`).
- `ToolchainLauncher` is
  `Future<ToolchainProcess> Function(ToolchainLaunchContext context)`.
  Its process port has byte stdout/stderr streams, a process-exit Future and
  `requestStop`; these are Android caller/supervisor APIs, not an OHOS receiver
  (`lib/interop/interop_jsonl.dart:257-291,335-336`).
- `interop/ohos/receiver/v1` was absent only at this candidate. Section 10
  supersedes that absence with an exact newer source object.
- Legacy `InteropRequest.toLaunchParameters()` returns `Map<String, String>`
  and lacks native Want `stdinPresent`, `generation` and `expectedReceiverBundle`
  (`lib/interop/interop_protocol.dart:285-344`). It is not the revision-1 native
  Want codec. This candidate was not adopted as a green pin.

## 10. 2026-12-03 receiver SOURCE receipt — READY freeze

**READY — document-only SOURCE review.** Core PR #5 source
`009fbc3c23860780f9383a4c994fa95b3334b6b8` exists in the local Core object store.
Read-only `git show` and `git ls-tree` inspected that exact object, not mutable
`main`. It contains ten receiver `.ets` files under `interop/ohos/receiver/v1`.
This supersedes the earlier missing-source/signature status. It does not supply
Core or Next green implementation receipts. Go comparison source for this
supplement is `27fa650a4bb68c2991905ba83a57121e09d9d0e8`.

### Exact receiver API

All Core anchors below are relative to `interop/ohos/receiver/v1/` at the full
SOURCE SHA above. `index.ets:1-19` exports the typed receiver API and factory.

```typescript
export function createInteropReceiverHost(ports: ReceiverPorts): InteropReceiverHost
```

The factory is implemented at `receiver_host.ets:351-353`. Its returned contract
is `types.ets:229-237`:

```typescript
export interface InteropReceiverHost {
  readonly onColdStart: (want: ReceiverWantEnvelope) => Promise<ReceiverDecision>;
  readonly onWarmWant: (want: ReceiverWantEnvelope) => Promise<ReceiverDecision>;
  readonly requestCancel: (want: ReceiverWantEnvelope) => Promise<ReceiverDecision>;
  readonly onReady: () => Promise<void>;
  readonly dispose: () => Promise<void>;
  readonly publishArtifactGrant: (binding: ReceiverRuntimeBinding, files: readonly ReceiverArtifact[]) => Promise<ReceiverGrantRecord>;
  readonly sweepGrants: () => Promise<void>;
}
```

The Go runtime must satisfy these interface members, not the Android caller port
(`types.ets:112-126,208-224`):

```typescript
// ReceiverPorts member: return synchronously before any asynchronous native start.
readonly startRuntime: (request: ReceiverRequest, context: ReceiverExecutionContext) => ReceiverRuntimeHandle;

export interface ReceiverRuntimeHandle {
  readonly completion: Promise<ReceiverRuntimeOutcome>;
  readonly stopAndRelease: (reason: ReceiverStopReason) => Promise<ReceiverStopOutcome>;
}
```

`ReceiverRuntimeOutcome` carries `exitCode`, `reason`, `text` and
`outputTruncated`. `ReceiverStopOutcome` separately carries `runtimeStopped` and
`resourcesReleased`. The host confirms stop only when both are true and
`stage.release()` succeeds (`receiver_host.ets:255-289`).

### Go wiring requirements after green delivery

- **Shared source and lifecycle:** retain the deterministic consumer copy at
  `interop/shared/core`, with `CORE-SOURCE-MANIFEST.json` and `CORE-SOURCE.sha256`
  from the approved immutable Core revision
  (`tool/interop/sync_ohos_receiver.py:19-22`). Wire `EntryAbility.ets` cold/warm
  Wants to `onColdStart`/`onWarmWant`, runtime readiness to `onReady`, and ability
  teardown to `dispose`. Configure the corresponding `module.json5` route.
  Go currently has only window/engine hooks
  (`ohos/entry/src/main/ets/entryability/EntryAbility.ets:18-35`).
- **Native Want and identity:** `ReceiverParameters` is
  `ReadonlyMap<string, ReceiverParameterValue>`, preserving string/number/boolean
  scalar values. `ReceiverWantEnvelope` carries `parameters`, optional `uri`,
  `flags` and `type` (`types.ets:2-11`). Pass actual OS-injected caller fields,
  not application-supplied substitutes (`identity.ets:3-24`). Keep native boolean
  `stdinPresent` and numeric safe-integer `generation`; never stringify the Want
  through the legacy string-map codec (`request_codec.ets:54-75,188-244`).
- **Platform ports:** supply `receiverBundle=com.azurekiln.qfli.go`, a fixed
  reviewed `studioBridgeAction`, `clock`, `sha256`, `readOwnIdentity`,
  `readCapabilities`, `hasInputReadGrant`, `createStage`, `startRuntime`,
  `replyToStudio` and `grants` (`types.ets:160-165,208-224`). Read the real own
  UID/token/version. Apply the pinned SDK's actual read-grant bit. Send replies
  to the fixed Studio destination, never a caller-selected route. Expose the
  canonical capability rawfile before Flutter readiness.
- **Stage and finite input:** `createStage(binding)` returns
  `Promise<ReceiverProjectStage>`. The stage supplies `readArchive(uri, flags)`,
  `materialize(files)`, `prepareInput(input)` and `release()`
  (`types.ets:139-150`). Preserve a fresh receiver-owned root and bound inventory
  before extraction: 64 files and 262144 decoded bytes. The host compares archive
  bytes to the request before materializing (`receiver_host.ets:175-214`).
  Honor `ReceiverFiniteInput` bytes, policy, fallback, overlay and EOF. Do not
  inherit global stdin or replace explicit input with a project fallback.
- **Runtime mapping and cleanup:** bind request `entry`/`argv` and context
  `projectRoot`/`input`/`deadlineMs` to the additive Go evaluator. The context has
  no temporary-directory field; keep session-temp ownership in the Go adapter
  under the same binding (`types.ets:67-81,130-159`). Existing
  `startNativeGo({required String projectPath, required String entryFile})`
  does not satisfy this contract. Its cancel Future requests cancellation,
  not observed stop (`lib/native_go_bridge_ffi.dart:24-47`). Return the Core
  handle before starting asynchronously, preserve the actual exit/truncation
  outcome, and resolve cleanup flags only after runtime/output resources stop.
  Reuse the internal `runGoToolchain` options without changing the standalone
  `QfliGoRun`/`QfliGoCancel`/`QfliGoFree` ABI
  (`native/go_runtime/toolchain_runtime.go:23-38`, `bridge.go:24,48,60`).
- **Final delivery and grants:** let the Core host construct the final callback;
  it bounds text to 4096 UTF-8 bytes and carries the truncation state
  (`event_writer.ets:12-32,63-85`). `ReceiverPorts.grants` still requires
  create/persist/recover/revoke/deleteOwnedData (`types.ets:199-224`). Output
  retention is independent of execution-stage cleanup, including for the Go
  run-only adapter (`receiver_host.ets:43-49,269-275`).

### Gate and handoff at the 2026-12-03 SOURCE freeze

At that freeze, Core S3 and Next UID green implementation receipts had not been
delivered. Section 11 supersedes that Core-delivery observation. Source presence
alone did not establish SDK compilation, hosted integration or device proof.
At the reviewed Go source, Core pins remained
`8e031313ffc8d531c5a6b4d131f721f35da04c86`
(`.github/workflows/app-packages.yml:49`, `.github/workflows/quality.yml:23`).
Both profiles retained empty actions and `delivery=none`
(`toolchain/capabilities.json:1`). That SOURCE review authorized no pin or
availability changes.

That document-only SOURCE review was **READY for w6K:p1 / root Git handoff**.
It changed only this research file. It ran no runtime/workflow edits, index/ref
mutations, new ledger/log queries, local checks, builds, installs or downloads.
Hosted verification was pending at that freeze. Other owners' changes were
preserved.

## 11. 2026-12-04 superseding Core S3 and integration receipt

The coordinator supplied accepted Core S3 merge source
`97cad7ed134f6f9f3f1dae00a1a4a51586b4a524`, from PR head
`552f57d416fb63e03f598b2da5f467275d46752f`. Exact merge-source push runs
`47254204593` (9/9) and `47254204633` (2/2) succeeded at attempt `1`.
Observed Core main at that receipt was `d45a0415cc66f6a1a6b455c81235efbbeb464103`.
Main push runs `47303390808` (9/9) and `47303390832` (2/2) succeeded on attempt 1.
Their terminal identities were observed at 09:17:53–09:17:56Z. Main green does not
replace the immutable accepted S3 merge identity. This addendum does not verify
or infer a PR checkout SHA.

At this historical before-adoption receipt, Core S3 was **accepted**, but Go's
workflow source retained `8e031313ffc8d531c5a6b4d131f721f35da04c86`.
Section 12 records the later PR #3 adoption for pinning/source sync only.
Root alone owns integration.
Go receiver wiring, SDK compilation against the selected copy, bounded runtime
integration and actual OHOS device acceptance remain separate gates. The API
anchors in section 10 belong to its historical source object, not an unreviewed
assumption about the accepted merge's line numbers or interfaces.

Historical Next main `5fd42d5127c22d735603470436127cfd6da31e37` lacked an accepted
UID/device gate, harness and verifier. Its only returned run `47266006181`,
attempt `1`, is unrelated Agent conversation UI, 2/2 success. Host/static JUnit,
API29 cross-compilation and ELF 16 KiB alignment do not establish real Next-UID
launch or observed API29/16 KiB device execution.

Amendment 5 `67b384e0be946af43796852ceb920f15ee0b5c42` remains the current
contract authority. Projection and transport revision 2 remain unauthorized
proposals. This addendum changes no Want/wire fields, protocol version, limits,
UI, defaults or interfaces. All capability profiles stay inactive. A45 remains
deferred. Go A46 has hosted source success only; full cross-owner acceptance,
signing and release remain pending. The independent inactive Go foundation
merge does not close those gates. The [dated integration receipt](../implement.md#2026-12-04-superseding-integration-receipt)
records the Go source checks and the later verified synthetic PR #2 checkout
`eb1ae63241bb67dc5e7be7fe6bc8f9f953da6f5f` from source job `144706082788`.

Historical original-branch disposition is completed: root deleted the integrated
feature branch and moved its detached worktree, with ignored `.runtime`
preserved, to
`E:/MyNewProjects/Temp/ARecyclerBin/qflistudio-go-cross-app-toolchains-20261202`.
This records root's supplied disposition, not a PR #3 branch-cleanup receipt.
No cleanup or task archive ran here.

## 12. Core S3 pin/source-sync adoption

PR #3 merged at `2026-12-04T12:39:02Z` as Go main
`ebece350e6c4617d1f2cee98b063a1cc58ae6381`. Its head was
`33e05bff22bd9e888d2a406168c02dcf6bbcfe52`. OHOS job `145025724160`
logs verify synthetic checkout `8cd9a874ed10aab5245e7fa72e13a547733d2389`.
It adopts Core `97cad7ed134f6f9f3f1dae00a1a4a51586b4a524` for pinning
and source sync only. The [slice receipt](../implement.md#core-s3-pin-and-receiver-source-sync-slice)
records all 30 successful PR jobs and the separate main push snapshot.
Main Quality passed. Main Native runtime and App packages were pending.

OHOS step 18 completed official sync/check. Step 20 completed ordinary packaging.
Report upload completed. Uploaded manifest bytes and digest remain uninspected.

Receiver runtime imports and wiring are outside this slice. Source sync and an
ordinary package regression do not establish receiver compiler reachability or
device execution. Profiles remain inactive. Amendment 5 and the pending Next
gates are unchanged. A45 stays deferred. The full task remains `in_progress`
with `allGreen=false`. The prior immutable-tree observation of Next main
`a0432acb2e45c242a730c59ebbf6bdb9380d451b` recorded the reusable gate
workflow as absent. Next has published A6, accepted only for bounded JSON
Android product applicability. Go requirements and the A5 pin remain unchanged.

The earlier five-document addendum left `task.json` unchanged. This update uses
coordinator-supplied exact-source receipts. Root owns Git and follow-up main
verification. Hosted validation of this document update remains pending.
