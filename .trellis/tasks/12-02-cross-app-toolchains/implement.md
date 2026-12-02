# Go implementation and evidence

The frozen [Next implementation sequence](https://github.com/azurekiln2333/qflistudio-next/blob/8be1e97651bd7a3ebd64e1ef2018bd5328b8ee5c/.trellis/tasks/12-02-cross-app-toolchains/implement.md) governs integration. This task starts from Go rollout commit `7d26a5145b5261623e43a18e0bd348014f7d2529`.

| Work | Owner and acceptance |
| --- | --- |
| Yaegi runtime adapter | Go adds an opt-in execution path and hosted regressions while preserving standalone ABI callers. Check argv/stdin/EOF, selected entry, cwd, output limits, deadline and real exit status. |
| Android transport and package | Go builds an Android PIE against each matching runtime. Validate the two ABIs, immutable native inputs and permission-free universal extension. Use the shared contract for manifest, capabilities and framing. |
| Workflow and release | Go extends `app-packages.yml` and its strict gate. Publish `qfli-toolchain-go-android` once with `packages/qfli-toolchain-go-<version>-android-arm64-x64.apk`, `toolchain-provenance.json` and `SHA256SUMS`. Keep ordinary APK and OHOS inputs available to central signing. |
| OHOS | Core delivers its tested receiver and codec revision. Go pins that revision, provides its Yaegi adapter and canonical capability resource, then exercises bounded authenticated requests and stop handling with the receiver. |
| End-to-end | Next and Go install the two APKs on hosted Android runners. Verify current signers, the real Next UID and execution with 16 KiB pages. Record the OHOS tests and any device gate awaiting infrastructure. |
| Integration | The coordinator reviews every logical change and tracks the code PR. Record head and merge-source SHAs and exact gate outcomes. Verify main with gh after merging. |

## Inputs and decisions

- The rollout pre-research is in [the archived Go task](../archive/2026-12/12-02-product-rollout/research/cross-app-toolchains-preresearch.md).
- The Next coordinator confirmed the Android session ID width and failure before a trusted session and lease. The design records both decisions. Wire the parser once the owner publishes the amended commit.
- Record Core's green implementation SHA before receiver wiring. Record Next's build identity for end-to-end proof. A freeze SHA identifies the protocol document.
- If a required integration test fails, keep the affected profile unavailable and fix the failing boundary on the PR. Rollback uses a reviewed revert of the Go adapter and its pinned dependency.

## Evidence

Record receipts here as each gate completes. At task creation, the Go extension, OHOS negotiation and cross-app device gates are pending.
