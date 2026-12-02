# Workflow and release contract review

## Scope and authority

Worker p3 authored the workflow/release changes and initial report. After its
connection failures, the coordinator assigned the target reviewer ownership of
`quality.yml`, the Chinese-document wrapper/tests and this report. Coordinator
w6K:p1 alone stages, commits, pushes and merges. The master
plan at `../qflistudio-next/.trellis/tasks/12-02-product-rollout/prd.md`, revision
`b0cd70cc0a6a08c437032249c9b1980d25a6b089`, sections 0/1/2 governs this work.
The additionally approved section 5 adds the three-language README deliverable.
No local project checks, dependency/SDK setup, code generation or artifact
verification/download occurred. Git/file inspection and GitHub metadata reads
are source review, not hosted validation evidence.

## Baseline findings

- Three build/test workflows exist: `quality.yml`, `native-runtime.yml` and
  `app-packages.yml`. Only Quality initially had `pull_request`.
- App packages invokes Native runtime through a same-repository relative
  reusable workflow. Native download names already use `github.sha`, and the
  package helper validates artifact provenance against actual `git rev-parse
  HEAD`, source hashes and run identity.
- Native runtime and application package jobs initially relied on implicit
  checkout selection. Every application checkout now explicitly uses
  `ref: ${{ github.sha }}`, including the native reusable producer and Quality.
  On PR runs this is the synthetic merge commit, not the PR head alone.
- Workflow concurrency retains distinct literal role prefixes, caller workflow
  identity and cancellation of superseded runs. It also separates event types
  and PR numbers/refs so direct Native runtime runs, called native runs, push
  checks and PR checks do not cancel one another.
- No substantive source, race, repeated-debugger, helper, policy, Chinese-doc,
  Flutter analysis/test, packaging or provenance checks were removed or relaxed.
  Existing matrix `fail-fast: false` remains. No `continue-on-error` was added.
- Strict always-run aggregate jobs require `success` for every dependency group.
  Native requires source checks and all five target job groups, including all
  Apple matrix entries. App packages requires the native reusable workflow and
  all application matrix entries. Quality requires policy and Flutter jobs.
  Failure, cancellation and dependency skips are not accepted as success.
- Runners remain explicit GitHub-hosted Ubuntu, Windows and macOS labels. All
  external actions retain their reviewed full commit SHA pins. No secrets or
  production signing credentials were introduced.

## Release artifact contract

Coordinator approved separate success-only flat mobile artifacts while retaining
existing `app-*` package/report/provenance artifacts. The package helper owner p2
retains `packages/` staging and adds the OHOS APP there.

| Field | Android | OHOS |
| --- | --- | --- |
| Workflow | `app-packages.yml` | `app-packages.yml` |
| Artifact glob | `qfli-go-android-*` | `qfli-go-ohos-*` |
| Uploaded directory | `app-android-universal/packages/` | `app-ohos-arm64-v8a/packages/` |
| Root package globs | `*.apk` | `*.hap`, `*.app` |
| Identifier | `com.azurekiln.qfli.goshift` | `com.azurekiln.qfli.go` |

Android identity comes from `android/app/build.gradle.kts`. Release uses the
existing debug signing configuration, not production keys. The helper stages
three ABI-specific release APKs as `qfligoshift-android-<abi>.apk`; the matrix
label `universal` identifies the collection job, not a single universal APK.
OHOS identity comes from `ohos/AppScope/app.json5`. Expected staged OHOS names are
`qfligoshift-ohos-arm64-v8a-unsigned.hap` and
`qfligoshift-ohos-arm64-v8a-unsigned.app`. The helper owns validation and rejects
failed outputs before staging. Central release consumers use the exact section
2.3 schema without adding fields or assuming packages live at an evidence
artifact's root.

## Chinese documentation gate review

Quality uses `tool/ci/lint_chinese_docs.py` after the independent raw
`cloud_policy.py check`. The wrapper retains added/copied/modified/renamed CJK
documents in `.md`, `.mdx`, `.rst`, `.txt` and `.adoc` from the PR base SHA or
push-before SHA. It always checks AGENTS and both maintained Chinese READMEs when
they exist. The user-assigned English root README is classified separately,
including its Chinese language-link labels. Missing Chinese READMEs remain
explicit evidence until their documentation branch is integrated.

The wrapper imports the existing linter and uses every default hard/advisory rule
with baseline zero and no disabled rules. English-only lines are blanked. Fence
delimiters remain so existing code-block semantics are preserved. Chinese prose
outside inline code/links keeps its original line and column positions.

Before masking only AGENTS' approved section 1.1 quotation, every run verifies
exact normalized text and the independently pinned SHA-256
`f0884e619aba2251c19b2976895e4525d75805612ca653385d834bd3daff74c8`.
The quoted source is master-plan revision
`b0cd70cc0a6a08c437032249c9b1980d25a6b089`. Only CRLF transport newlines are
normalized. Changed text, spaces, missing/duplicate headings or missing terminal
newlines fail. Outside Chinese prose remains under all default rules. The complete
raw AGENTS file stays under the existing cloud-policy scan.

Hosted regressions cover quotation tampering, constant tampering, CRLF identity,
line/column preservation, violations before/after the quotation, all six default
hard rules, English/mixed prose, both maintained READMEs, other changed CJK paths,
ACMR selection and failure evidence. No wrapper tests ran locally.

### Exact hosted AGENTS findings

PR Quality run `46727697507`, attempt 1, at head
`fb10db7b0acc45da26df276ea336a806bc2bbfd4`, policy job `142930431415`, completed
with failure. Logs were read through the GitHub job-log API without downloading
artifacts. Helper tests passed. Cloud policy and Chinese documentation lint failed.

Cloud policy reports `AGENTS.md:88` as authorizing local execution although the
sentence explicitly prohibits it with the Chinese negation form `不跑`. The
policy parser does not yet recognize that form. This is a detector defect, not a
request to weaken or skip policy checking. Coordinator must assign its owner.

The Chinese linter reports 12 hard findings (baseline 0):

| Rule | Exact positions in AGENTS.md |
| --- | --- |
| Semicolon | 19:59, 51:84, 61:150, 78:80 |
| Long sentence (122 characters, limit 40) | 61:1 |
| Empty phrases listed as prohibited examples | 61:103, 61:110 |
| Marketing words listed as prohibited examples | 61:124, 61:127, 61:130, 61:133 |
| Synonym rotation (checking terms, 2 vs 1) | 86:3 |

Four additional vague-word findings at 61:111, 61:141, 61:144 and 61:147 are
advisory. English semicolons are counted because whole selected files are linted,
including English paragraphs. The earlier static concern about the required
slash-command sentence exceeding the length limit was disproved by hosted logs;
no such finding exists. No running/execution synonym finding exists in this run.

These failures motivated the approved language/verbatim distinction above. The
authored Chinese paragraph was shortened in `3a9a8b5`, retaining its meaning and
marking prohibited-word examples as inline quotations. The required section 1.1
block remains unchanged. Cloud-policy negation recognition was fixed separately
in `440fba8`; its full raw-file scanning scope remains intact. Historical failures
remain failed evidence rather than a pass for the new wrapper.

## Official reference checks

- GitHub pull-request events document that `GITHUB_SHA` is the synthetic merge
  commit and `GITHUB_REF` is the PR merge ref:
  <https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request>.
- GitHub reusable-workflow guidance states that called workflow contexts use the
  caller's workflow identity, so caller/callee concurrency groups must differ:
  <https://docs.github.com/en/actions/reference/workflows-and-actions/reusing-workflow-configurations>.
- GitHub workflow syntax documents workflow-unique concurrency groups and
  fallback values for event-specific properties:
  <https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#concurrency>.

## Validation status

First workflow batch was committed and pushed by the coordinator as
`077bedd0ae5d33d0646a249560744cd84598fddd`. Follow-up
`cda20d7` fixes Quality's aggregate step to run from `github.workspace` instead of
inheriting a nonexistent `qfli_go` directory in its checkout-free job.

At revision `077bedd0ae5d33d0646a249560744cd84598fddd`, PR App packages run
`46727897086`, native source job `142930873989`, passed vendored Go tests, vet,
20 repetitions of debugger regressions and Linux debugger race coverage, then
failed helper regressions. Native target groups were skipped because the required
source job failed. Source review found a stale concurrency expectation in
`tool/ci/test_app_build.py:561`; its owner p2 was notified to assert the new event
isolation and distinct prefixes without removing other contract coverage. The
new aggregate gate correctly keeps skipped target groups from becoming success.
The coordinator committed the updated workflow/release contract regressions as
`6c77ee2`. The Chinese wrapper batch still requires exact-SHA hosted verification.

Changes require a PR and all current-revision hosted jobs to succeed before
merge. No current-source pass is claimed. Coordinator owns exact source SHA,
PR merge SHA, workflow/run/job/attempt conclusions, uploaded mobile artifact
metadata and final-main reruns. Historical native/app runs at
`8f80e8052d8c09eedb880642c053c9f92de94ac7` are not evidence for these changes.
