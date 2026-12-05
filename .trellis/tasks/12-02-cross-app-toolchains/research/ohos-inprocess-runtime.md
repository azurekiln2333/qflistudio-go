# Private OHOS in-process Go runtime operation

Date: 2026-12-04. Status: **READY for root implementation review**.
This note combines the frozen boundary extraction with the relayed
`go_ohos_seams` plan. It is design, not an implementation or test receipt.
Private API names and signatures remain illustrative and unfinalized.

## Scope and ownership

The proposed slice has exactly two private Go files:

- `native/go_runtime/toolchain_inprocess.go`: manager/operation lifecycle,
  detached finite input, shared bounded output, owned temporary directory,
  actual-return observation and resource-cleanup proof.
- `native/go_runtime/toolchain_inprocess_test.go`: hosted lifecycle, bounds,
  execution and concurrency coverage described below.

Reuse `runGoToolchain` without changing legacy entrypoints. Production and tests
belong to their assigned writers. This note authorizes no public FFI, NAPI,
Ability, Dart, UI, defaults, interface, wire or capability-profile change. Both
profiles remain inactive. Projection and transport revision 2 remain proposals.
Root alone owns Git, CI and integration.

## Immutable authority

All citations below use these exact revisions, not mutable branch content:

- **N**: Next `67b384e0be946af43796852ceb920f15ee0b5c42`,
  `.trellis/tasks/12-02-cross-app-toolchains/design.md`, Git blob
  `40c81bc0e2da3c9339ecaab8c0069627d92c637a`.
- **C**: Core `97cad7ed134f6f9f3f1dae00a1a4a51586b4a524`.
  Receiver paths below are relative to `interop/ohos/receiver/v1/`.
  `types.ets` blob: `26ea1c21358381f95eaca82c0369bee5e94b6317`.
  `receiver_host.ets` blob: `87ad926e9e96639639d7738ed10bf7b14dca38cf`.

N is the adopted revision-1 amendment-5 authority. The manager states, resource
layout, cleanup-retry mechanism and `stopWait` below are private design choices,
not additions to that contract.

## Detached input and shared output

| Input or result | Private operation requirement | Frozen evidence |
| --- | --- | --- |
| Stdin | Snapshot bytes and explicit presence before asynchronous work. Accept at most 4096 UTF-8 bytes, valid Unicode and no NUL. Reject invalid/oversized input; do not truncate. False presence requires empty bytes. True permits explicit empty input and EOF. | N `:1361,1422-1425`; C `request_codec.ets:202-208,224-227` |
| Input source | Use finite operation-owned input, never inherited/global stdin. Do not infer a missing policy or introduce a project-file fallback. | C `types.ets:139-159`; `receiver_host.ets:203-217` |
| Argv | Detach the vector. At most 64 strings, 4096 UTF-8 bytes each and 16384 combined, all without NUL. Empty argv is valid; never reinterpret it as a shell string. | N `:1426-1427`; C `request_codec.ets:121-133` |
| Text | One 4096-UTF-8-byte retention budget shared across stdout and stderr, not 4096 per stream. Include any diagnostic appended to the final text in that budget. Retain Unicode-boundary prefixes and explicit truncation. | N `:1285-1290`; C `types.ets:125-129`; `event_writer.ets:12-32,63-74` |

The private stream collectors must coordinate the shared budget. Exhaustion
must not block execution: consume/drop excess writes and retain the truncation
flag. Avoid partial UTF-8 in retained text. The snapshot returned to readers
must not expose mutable buffers. OHOS freezes neither per-stream quotas nor a
cross-stream merge order or raw-byte decoding policy. Those remain private
implementation choices, not new transport rules. Core later ORs the runtime's
truncation flag with final clipping (`C event_writer.ets:66-74`).

This operation does not collect or validate the receiver's project ZIP.
Core/adapter staging retains its separate 262144-byte/64-file input limits
(N `:1422-1425`; C `request_codec.ets:12-13`).

## Lifecycle and stop

One manager owns one active slot. Its conceptual states are **reserved ->
preparing -> running -> returned -> releasing -> released**. These are not
public enums. Reserve the slot and operation identity before asynchronous
preparation. A stop latched during preparation prevents later execution.
A stale operation can neither stop a replacement nor release its resources.

Carry the original absolute monotonic deadline through preparation and
execution. Do not start a fresh timeout when the evaluator begins. Core derives
its deadline from `receivedAt + timeoutMs`, with timeout in 1000..120000 ms;
readiness and preparation consume that budget. Studio's separate three-second
callback grace does not extend execution (N `:1292-1300,1424`;
C `session_registry.ets:66-73`, `receiver_host.ets:138-142,221-222`).

Latch the first cancellation/timeout cause independently of the program's exit
code. Check the original deadline even when a watchdog callback is delayed.
Repeated stop requests join owned work rather than resetting its deadline or
rewriting the first cause (C `receiver_host.ets:237-270`). `stopWait` is a
positive, bounded private waiting policy. It is not the frozen Android signal
or acknowledgement grace, and expiry proves no runtime termination.

Publish an immutable outcome snapshot and close the completion notification
when the evaluator actually returns. Completion neither waits for cleanup nor
starts it automatically. Core's completion callback stores the outcome, then
calls stop; `stopAndRelease` separately returns runtime/resource proofs before
Core releases the stage (C `receiver_host.ets:230-233,281-294`;
`types.ets:121-135`).

`stopAndRelease` starts or retries owned cleanup and applies the bounded private
wait. It must not release resources while execution remains active. Concurrent
calls join the active cleanup attempt. Cleanup failure retains ownership for a
later retry without rerunning the evaluator or changing its frozen outcome.
Only successful cleanup releases the matching manager slot.

A blocked compiled call can outlive cancellation, timeout or `stopWait`. Keep
its operation active, manager busy and temporary directory retained. Do not
start a replacement or delete files still in use. If stop times out before
execution returns, later completion permits an explicit cleanup retry; evaluator
finish itself performs no automatic cleanup or slot release. Core preserves
the stage/busy slot when stop or cleanup is unconfirmed
(C `receiver_host.ets:274-308`; `session_registry.ets:56-63`).

## Resource and outcome proof

Delete only the random temporary child created and recorded by this manager.
Never remove a caller-selected directory or Core's project stage. Core owns
stage/input-grant release and calls it only after both `runtimeStopped` and
`resourcesReleased` are true. Its final `confirmedStop` additionally requires
successful stage release (C `types.ets:148-162`; `receiver_host.ets:281-307`).
Core's execution context defines no temp-directory field or temp naming/quota
policy (`C types.ets:164-173`). The temporary child and retry bookkeeping are
private implementation details. Cleanup must be idempotent and reflect actual
closed/quiescent operation-owned I/O and released temp resources, not a
successful cancellation Future.

Wrap the existing per-interpreter typed Exit hook to observe the actual numeric
program outcome. Never call host-process `os.Exit` or classify panic/error text
as program exit. Ordinary panic/runtime failure remains a receiver-error-class
failure. After confirmed cleanup Core maps zero to `completed/completed` and
nonzero to `failed/program_exit`, preserving a valid 0..255 code. Program exit
124 or 130 alone is not timeout or cancellation; latched stop cause is separate.
Core selects timeout 124, cancel/dispose 130, internal failure and unconfirmed
stop explicitly (`C types.ets:115-134`; `receiver_host.ets:311-331`).

The frozen OHOS sources do not define Go out-of-range exit normalization or
exact defer/recover behavior. Typed in-process unwinding does not establish
Android's process-exit-without-defers semantics. No such parity is claimed.

## Limits of an in-process operation

- This path adapter is **not an OS sandbox**. Code executes with the language
  application's privileges. Rooted project access is not hostile-code isolation.
- Epoch/ownership checks prove only this operation's tracked resources. Returning
  from evaluation does not prove arbitrary goroutines, native compiled-library
  work or process-global resources have stopped. Unobserved work cannot be
  promoted into cleanup confirmation.
- Do not claim exclusive ownership of process-global cwd, environment or stdio.
  Cooperation with concurrent ordinary execution needs hosted evidence. Raw file
  descriptors and compiled libraries can bypass virtual stdout/stderr, input
  policy and output caps; these collectors provide no process-wide capture.
- A blocked in-process native call has no safe arbitrary-thread kill guarantee.
  Retain busy/temp and report unconfirmed stop rather than borrowing Android's
  PID/group SIGTERM/SIGKILL/reap contract (N `:40-45,951-989`).

## Pending evidence and integration

The test plan covers an injected blocked executor, a real Yaegi blocked compiled
call, completion with a frozen outcome before explicit cleanup, and a stop that
times out before return. Later completion must leave busy/temp retained until
an explicit cleanup retry succeeds. It also covers cleanup failure/retry,
stale-operation isolation, input/UTF-8/output limits, typed exit versus runtime
failure, and concurrent ordinary execution. These are planned hosted tests, not
passed results. No private API is finalized by this note.

Public bridge/FFI or NAPI exposure, receiver ports and lifecycle wiring, native
Want projection, capability activation, SDK/package integration and real OHOS
device acceptance remain outside this slice. Signing and release acceptance
remain separate. A private runtime operation or source-only test cannot close
those gates (N `:332-347`; C `types.ets:222-241`).

This assignment writes only this new research note. No local tests, builds,
analysis, generation, installs, downloads, artifact/session reads or Git/CI
mutations were performed. Production and test edits remain with their owners.
