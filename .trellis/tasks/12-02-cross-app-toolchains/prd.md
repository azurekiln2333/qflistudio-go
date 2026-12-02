# Run Go projects from QFLIStudio Next

A user selects a Go entry file in Next and runs it with the Go app's Yaegi runtime. Android runs the installed Go extension in a child process under Next's UID. On OpenHarmony, Next requests an authenticated foreground run from the Go app and receives the final result.

The upstream contract is [Next design revision 1 amendment 1](https://github.com/azurekiln2333/qflistudio-next/blob/a22773e89f6a04bfcb3006342c10da84fd1217cb/.trellis/tasks/12-02-cross-app-toolchains/design.md). The Go coordinator acknowledged this exact revision to the Next owner. Shared Core implementation and device acceptance have separate receipts. The adopted candidate/gate/promotion records govern Android publication.

## Scope

- Offer interpreted Go source runs for selected entries, same-package helpers and supported project imports. Preserve the standalone app ABI and entry selection.
- Use one canonical capability source and revision with independent Android and OHOS profiles. A platform becomes available after its corresponding execution and integration gates pass.
- Package one pure Android extension with application ID `com.azurekiln.qfli.go.toolchain`, a real PIE driver and the same Yaegi shared runtime used by the app for each of the two target ABIs.
- Wire the Go receiver to the green, pinned Core codec and receiver framework. The OHOS application ID is `com.azurekiln.qfli.go`.
- The Go scope covers source interpretation. Compiler output, the Go SDK CLI and preview actions are outside the revision 1 Go profile.

## Acceptance

1. A hosted run builds the ordinary app and extension from the same commit, run and attempt. It records the shared runtime identity and SHA-256 for arm64-v8a and x86_64.
2. Hosted package inspection verifies one universal APK, both native inventories, PIE entry point and dependencies, 16 KiB alignment, canonical metadata and a permission-free merged manifest without Android components.
3. A hosted two-APK test launches the installed driver from Next on API 29+ and a real 16 KiB page x86_64 environment. It checks the Next UID, identical current signer sets, mismatched signer rejection, real output and cancellation.
4. Run cases cover entry selection, local imports, finite stdin and EOF, argv, project cwd, session temp storage, separated output, program exit and bounded cancellation. The final result must agree with observed process termination.
5. The OHOS receiver binds the system caller identity to the negotiated session, validates the bounded transfer, cancels only the requested generation and returns the observed final state. Record host and device coverage separately.
6. The release descriptor supplies exactly the four frozen androidToolchain fields. The selected App packages run contains exactly one extension APK and verified provenance. Private release signing remains with the release owner.
7. Record the Go source, tested PR merge source, Core/Next pins, workflow run and attempt, job conclusions, and artifact identities. Merge after all required checks succeed and verify the resulting main revision.
