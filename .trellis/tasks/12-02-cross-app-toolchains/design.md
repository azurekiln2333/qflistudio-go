# Go cross-app toolchain design

Next froze revision 1 at `8be1e97651bd7a3ebd64e1ef2018bd5328b8ee5c` and integrated it into `main` at `f2f40db51cc9fa2fa9e87c75f24e3921548aae82`. This document assigns the Go work against baseline `7d26a5145b5261623e43a18e0bd348014f7d2529`. The platform gates below describe evidence still required for cross-app acceptance. [Frozen design](https://github.com/azurekiln2333/qflistudio-next/blob/8be1e97651bd7a3ebd64e1ef2018bd5328b8ee5c/.trellis/tasks/12-02-cross-app-toolchains/design.md) · [Implementation plan](https://github.com/azurekiln2333/qflistudio-next/blob/8be1e97651bd7a3ebd64e1ef2018bd5328b8ee5c/.trellis/tasks/12-02-cross-app-toolchains/implement.md) · [Capability matrix](https://github.com/azurekiln2333/qflistudio-next/blob/8be1e97651bd7a3ebd64e1ef2018bd5328b8ee5c/.trellis/tasks/12-02-cross-app-toolchains/research/capability-matrix.md)

## Product scope and ownership

Go supplies interpreted `run` of a `.go` entry and its project sources with the app’s vendored Yaegi runtime. There is no cross-app Go compiler, standalone `go` command, formatter, analyzer or preview in this release. The interpretation path does not produce an executable. The ordinary Android app is `com.azurekiln.qfli.goshift`, the separate Android extension is `com.azurekiln.qfli.go.toolchain`, and the OHOS receiver belongs to `com.azurekiln.qfli.go`.

| Owner | Deliverable |
| --- | --- |
| Go | Version `toolchain/capabilities.json`, package its canonical bytes in both products, implement the Android PIE and Go runtime adapter, bind the OHOS adapter to the Core receiver, produce the extension APK and its receipt. |
| QFLIStudio Core | Own the closed codec, catalog identities, shared receiver and session API. Pin Go wiring to the actual green Core commit after delivery. No Core implementation SHA has been supplied at design time. |
| QFLIStudio Next | Own discovery, current signer verification, installed package snapshot and asset leases, allowlisted environment, process-tree supervision, OHOS dispatch/callback correlation, and the test that runs the installed driver from Next’s UID. |
| Central release | Consume the exact producer run and attempt at the selected source SHA, verify payload, align and sign with the current Next key, verify final signer set and record the signed digest. |

One schema-1 `qfli-toolchain/1` document carries `revision`, `language`, `languages`, and exactly `platforms.android` and `platforms.ohos`. Both verified profiles have `run`, `mode=source-interpreter`, `.go`, `commands={}` and `nestedPath=false`. Android uses `delivery=jsonl` and `presentation=caller`. OHOS uses `delivery=final` and `presentation=receiver`. A platform without an implemented adapter uses empty actions and commands, `delivery=none`, and `nestedPath=false`. Core validates the entire document before a consumer uses either profile. Hosted checks compare the canonical source, Android `assets/qfli-toolchain/capabilities.json`, and the OHOS resource byte-for-byte and record their common SHA-256. Availability also requires the respective platform gate.

## Android driver and existing runtime

The native module currently exports synchronous `QfliGoRun`, `QfliGoCancel` and `QfliGoFree`. Its run result carries buffered `stdout`, `stderr` and `exitCode` as heap JSON. The runtime prepares the chosen file, eligible package siblings and `qfli-project/...` imports. Its entry function is empty because the app embeds it as a shared library. Standalone targets and Dart FFI clients retain their existing exports, result shape, cancellation and memory ownership. [Bridge](https://github.com/azurekiln2333/qflistudio-go/blob/7d26a5145b5261623e43a18e0bd348014f7d2529/native/go_runtime/bridge.go) · [Interpreter](https://github.com/azurekiln2333/qflistudio-go/blob/7d26a5145b5261623e43a18e0bd348014f7d2529/native/go_runtime/runtime.go) · [Entry](https://github.com/azurekiln2333/qflistudio-go/blob/7d26a5145b5261623e43a18e0bd348014f7d2529/native/go_runtime/main.go)

Build `libqfli_toolchain.so` as an NDK PIE executable with a real `main`. The action driver calls the installed same-ABI `libqfli_go_runtime.so` through a private execution interface. Share the evaluator and pinned Yaegi source with the app. Pass the finite argument vector, raw input/output handles, canonical project root, session temporary directory, cancellation state and typed exit status explicitly. Preserve the existing app’s entry selection, build constraints, local imports and standalone FFI behavior. A nested entry sees the project root as its execution cwd. Place cross-app scratch files under the leased session directory. On the cross-app path, propagate a typed `os.Exit` result and distinguish it from an evaluation failure or user panic.

The protocol parent alone owns its stdout and its event sequence. Run the interpreter in a supervised worker process with fd 0/1/2 attached to finite input and raw output pipes. The worker starts with only its assigned descriptors. Drain the two output streams concurrently, including output written through raw descriptors. Feed both through the parent’s single serializer. This preserves partial lines, stderr identity and per-stream byte order while preventing interpreted writes from becoming protocol frames. Keep each runtime session cancellable, including one waiting on I/O, and drain/close the owned handles before terminal completion.

### Invocation, limits and trust

Next launches `<installed extension nativeLibraryDir>/libqfli_toolchain.so --qfli-request <Next-private request.json>` as its own UID with project-root cwd. It supplies a verified lease, a session-owned `HOME` and `TMPDIR`, leased alias `PATH`, the installed native directory in `LD_LIBRARY_PATH`, and a UTF-8 locale. Verify the single request open against caller ownership, mode 0600, no-follow, regular-file requirements and 64 KiB maximum. Validate the declared action, language, lease and paths before evaluation. Resolve each project entry, sibling and local import under its permitted root with component-level no-follow checks. Apply the same confinement to scratch and output locations. The driver accepts only the public request invocation and descriptors defined in the frozen design.

Android input is finite raw stdin up to 1 MiB followed by EOF. Allow up to 64 program arguments, each at most 4 KiB and together at most 16 KiB. The requested timeout is 1–120 seconds and the host’s session deadline starts before asset preparation. Accepted requests emit `accepted` with the verified lease at sequence 1. Increment sequence exactly once per frame. Decode each output stream incrementally, replace invalid UTF-8, preserve multibyte boundaries, and split at 4 KiB of UTF-8 text. Each serialized frame including LF stays within 64 KiB. Retain at most 128 KiB combined across stdout, stderr and diagnostics while continuing to drain. Enforce 1 MiB/8,192 events for the serialized transport. Emit exactly one terminal `done` or `error` with truncation status and the process exit code. Host-enforced timeout 124 or cancellation 130 requires confirmed process-tree exit. Record unconfirmed stop as such.

## Android package and release receipt

The pure Android extension has no permissions, activities, services, receivers, providers, launcher or Dex. Set `android:hasCode="false"` and `packaging.jniLibs.useLegacyPackaging=true`. Package both `arm64-v8a` and `x86_64` in one universal APK. Each ABI contains the NDK-built PIE and the matching application runtime. Pin their build inputs, including the app’s Go runtime source, vendored Yaegi patches and NDK `28.2.13676358`. Record the runtime digest consumed by each ABI. Validate the manifest, dependencies, runtime exports, ELF machine/type, executable entry, Android `PT_INTERP` and PIE properties, absence of text relocations, and 16 KiB alignment of every load segment. Verify ZIP alignment as well. [Native workflow at the baseline](https://github.com/azurekiln2333/qflistudio-go/blob/7d26a5145b5261623e43a18e0bd348014f7d2529/.github/workflows/native-runtime.yml)

Add this exact `androidToolchain` object beside the ordinary product entries in `.github/release-artifacts.json`.

```json
{
  "workflow": "app-packages.yml",
  "artifact": "qfli-toolchain-go-android",
  "files": ["packages/qfli-toolchain-go-*-android-arm64-x64.apk"],
  "applicationId": "com.azurekiln.qfli.go.toolchain"
}
```

Publish `packages/qfli-toolchain-go-<version>-android-arm64-x64.apk` once after both ABIs and advertised-action gates pass. The exact artifact carries one matching APK, `toolchain-provenance.json` and `SHA256SUMS`. The receipt records schema 1, repository, workflow path, branch, full source SHA, numeric run ID and attempt, release version, application ID, decimal-string long version code, ordered ABIs, APK path/size/SHA-256, manifest and canonical capability digests, native input revisions/digests and producer signing state (`unsigned` or `debug`). Include the APK and provenance hashes in `SHA256SUMS`.

Central release selects the successful branch run at the descriptor’s source SHA and requires a single nonexpired artifact of the exact name. It matches the artifact ID/API digest, producer run and attempt, source, APK identity, version, ABIs, manifest and checksums before signing. When the ordinary Android app is selected from this workflow it must have the same run and source. Record both producer and signing run identities and the final signed checksum. A PR synthetic-merge artifact serves PR testing only. [Frozen release rules, §13](https://github.com/azurekiln2333/qflistudio-next/blob/8be1e97651bd7a3ebd64e1ef2018bd5328b8ee5c/.trellis/tasks/12-02-cross-app-toolchains/design.md#132-same-run-provenance-and-central-signing)

## OHOS receiver

Use the Core `qfli-interop/1` receiver on both cold `onCreate` and warm `onNewWant`, with a Go adapter for negotiated `run`. Authenticate the OS-populated `ohos.aafwk.param.callerBundleName`, `.callerUid` and `.callerToken` before copying a granted URI, replacing a pending Want, changing busy state, cancelling or sending a callback. Require Studio bundle `com.azurekiln.qflistudio`. Normalize UID and access token from integer or strict unsigned decimal into the signed 32-bit range. Require UID ≥ 0 and token > 0. Bind the expected receiver, OS identities, version, session ID, generation and independently generated 32-byte session token (64 lowercase hex). Next authenticates each callback against the session’s selected receiver. A busy receiver preserves existing work, and a stale generation cannot cancel or complete it. [Pinned OpenHarmony identity source](https://github.com/openharmony/ability_ability_runtime/blob/7ac9d0eba2f0ae1b933c7f1b6b1075f2e3373582/services/abilitymgr/src/utils/update_caller_info_util.cpp)

Use Core’s field tables for legacy probe, `capabilities`, `execute` and `cancel`. The payload-free probe retains `action=analyze` solely for negotiation. Capability responses carry the full canonical document and digest. For execute, independently verify the bounded inventory plus `filesDigest` and the ZIP from the actual read-granted Want URI. Stage in a fresh receiver-owned directory. Enforce at most 64 regular files, 256 KiB decoded total, 240-character relative paths, 4 KiB UTF-8 stdin without NUL, bounded `argv` and a 1–120 second timeout. Reject unsafe paths, links, inventory mismatches and oversize input before execution. Pass the verified staged project and finite inputs to the same evaluation engine.

Foreground delivers exactly one `seq=1` final with at most 4 KiB UTF-8 text and explicit truncation. The structured status, reason, confirmed stop and exit code must agree with the legacy final. Cancel must authenticate the bound session, signal the associated execution, release its resources, and confirm stop only after completion. A timeout or lost callback retains the distinction between requested and observed stop. Go has no preview action. Shared receiver integration must preserve the Core preview lifetime for other owners. Opening, readiness, pause and switching back preserve the session until explicit close, timeout, confirmed cancellation or receiver failure.

## Hosted acceptance

| Gate | Required evidence at the tested source |
| --- | --- |
| Go regression | Exercises the existing standalone C ABI and Dart/Go integration plus selected entry, sibling functions, project imports, genuine nonzero exit versus a similar panic string, root cwd, session temp and argument boundaries. |
| Driver transport | Runs the real action through finite stdin and EOF, interleaved partial stdout/stderr including fd writes, invalid/split UTF-8, bounded output plus continued draining, oversized or malformed requests, unsafe paths, cancellation during blocked I/O, and one terminal with matching exit. |
| Installed Android trust and execution | Installs separate test-signed Next and Go extension APKs. Next launches the installed executable, records its actual path and UID, and loads its same-ABI runtime. Test matching current signer sets, different current keys, historical-only matches and unequal multisigner sets. Assert update/lease invalidation, project results and tree cancellation. Require API 29+ and real 16 KiB-page x86_64 execution. Record arm64 packaging separately from any arm64 execution evidence. |
| Android producer | Inspects the final APK, both ELF inventories, alignment, canonical capability bytes, exact one-APK cardinality and matching producer run/attempt receipt. Keep ordinary application and extension artifacts distinct. |
| OHOS | On hosted execution, cover negotiation, authoritative cold/warm caller fields, legal source run, truncation, honest exit, bad grants/digests/paths, busy state, stale generation, cross-session cancel and lost callback. Record real device/emulator execution separately from host tests and HAP/APP inspection. |

Each handoff identifies the Go and pinned Core/Next SHAs, runner/platform, workflow/run/attempt/job, result and any skipped scope. Keep artifacts on GitHub. Existing rollout packaging results cover the standalone app only. Code and workflow changes go through a PR and exact-head successful checks before merge.

## Android protocol clarification

On December 2, 2026 the Next coordinator confirmed that Android sessionId contains exactly 32 lowercase hexadecimal characters derived from 16 CSPRNG bytes. Its validator is `^[0-9a-f]{32}$`. The OHOS sessionToken contains 32 random bytes encoded as 64 lowercase hexadecimal characters.

When the driver cannot trust the request, its session ID or its lease, it leaves stdout empty, writes a bounded raw diagnostic to stderr and exits nonzero. For a valid request, the first frame is a correlated accepted event. The session ends with one terminal frame under normal completion.

The Next owner is publishing a new immutable contract receipt for these clarifications. Record that revision before wiring the parser and its conformance cases.
