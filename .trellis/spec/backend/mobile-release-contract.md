# Mobile release and pull-request contract

## 1. Scope / Trigger

Apply this contract when changing mobile collection, release descriptors or
workflow dependencies. Project validation runs only on GitHub-hosted runners.
Source review is not evidence that a package builds or runs on a device.

## 2. Signatures

- `python tool/ci/app_build.py build` builds and inspects the selected target.
- OHOS additionally runs `hvigorw assembleApp --mode project -p product=default
  -p buildMode=release --no-daemon` from `ohos/` after the unsigned release HAP.
- `.github/release-artifacts.json` uses schema 1, branch `main` and workflow
  `app-packages.yml` for Android and OHOS.
- `python tool/ci/lint_chinese_docs.py --evidence <json>` records selection,
  authored-prose findings and approved-rule integrity on the hosted runner.

## 3. Contracts

Every application checkout, native artifact name and consumer source identity
uses `github.sha`. For pull requests this is the synthetic merge commit.
Consumers also require the same run ID and attempt as the native producer.

Keep full `app-<platform>-<arch>-<sha>` evidence artifacts. Successful mobile
jobs additionally upload the contents of `packages/` as flat release artifacts:

| Platform | Artifact glob | Files | Application identity |
| --- | --- | --- | --- |
| Android | `qfli-go-android-*` | three ABI-specific `*.apk` | `com.azurekiln.qfli.goshift` |
| OHOS | `qfli-go-ohos-*` | one `*.hap` and one `*.app` | `com.azurekiln.qfli.go` |

Android retains release split APKs with the existing debug signing key,
zipalign and apksigner checks. OHOS retains empty `signingConfigs`. Production
signing belongs to the central release repository.

OHOS collection requires one nonempty `ohos/build/outputs/default/*.app`.
The APP contains one entry HAP. Inspect standalone and nested HAPs through the
same ABI, ELF, export, native provenance, LOAD hash and authored-asset checks.
Validate the enclosing APP identity as well as the nested module identity.
The packer can insert `pack.info` into a HAP. Record byte equality with the
standalone HAP, but use the substantive inspections to decide correctness.
Stage both validated files before publishing their directory in one move.

All three workflows have unfiltered `pull_request` triggers. Concurrency groups
include a literal workflow-role prefix, `github.workflow`, `github.event_name`
and PR number/ref. This separates push, PR, direct native and reusable native
runs. Every `all-success` job runs with `always()` and accepts only `success`
from every required dependency group. A gate with no checkout must not inherit
an application working directory that does not exist.

Chinese documentation validation always checks AGENTS integrity and both
maintained Chinese READMEs when present. Other changed CJK documents retain ACMR
selection. The English root README is excluded from Chinese style checks.
Only the exact approved master section 1.1 is masked after fixed text and
independent SHA-256 verification. Authored CJK keeps all default hard rules,
zero baseline and physical coordinates. Raw policy scanning includes the
complete AGENTS file, including the approved quotation.

## 4. Validation & Error Matrix

| Condition | Result |
| --- | --- |
| Failed source checks, skipped target or cancelled dependency | Aggregate gate fails |
| Consumer SHA, source digest, run or attempt differs | Reject native consumption |
| Missing/multiple APP or nested HAP | Reject collection |
| Wrong APP/HAP identity or invalid native/assets payload | Reject collection |
| Second-package inspection or copy fails | Publish neither mobile package |
| Nested HAP differs only through repacking metadata | Record hashes and inspect payload |
| Approved quotation differs or appears twice | Fail documentation validation |
| Authored Chinese violates a hard rule | Fail documentation validation |

## 5. Good / Base / Bad Cases

Good: a PR's native producer and mobile consumer inspect the same merge SHA,
then publish complete flat packages. Base: Android retains its three release
APKs. Bad: treat report-only artifacts, skipped jobs, a stale native manifest
or a green syntax check as release-package evidence.

## 6. Required Hosted Tests

`tool/ci/test_app_build.py` covers workflow identities, descriptor/upload
agreement, unsigned commands, nested payload rejection and atomic publication.
`tool/ci/test_lint_chinese_docs.py` covers quotation/constant tampering,
line preservation, language selection and all default hard rules.
`tool/ci/test_cloud_policy.py` covers Chinese prohibitions and later affirmative
local instructions in the same line. Keep the semantic scan independent.

Before merging, require all PR jobs at the current head to succeed. Verify all
three workflows at the final main SHA. Record head and checked-out SHA, run,
attempt, job conclusions and artifact metadata. Keep binaries on GitHub.

## 7. Wrong vs Correct

Wrong: compare only HAP ZIP bytes, or upload the evidence directory for a
consumer expecting `*.hap` at archive root. Correct: inspect both payloads and
upload successful `packages/` contents under a separate release artifact name.

Wrong: infer success from a skipped matrix or use a mutable quotation digest
calculated from the same editable constant. Correct: strict aggregate results
and an independently pinned approved-text digest.
