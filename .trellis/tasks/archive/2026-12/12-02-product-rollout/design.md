# Design

## Change boundary

Extend the existing tool/ci/app_build.py pipeline with Hvigor assembleApp,
APP inspection and package staging. Preserve source-matched native libraries,
asset checks and existing Android release APK behavior. Describe real workflow
and artifact names in .github/release-artifacts.json.

## Ownership

- Coordinator: task planning, Git index/refs, PR/CI tracking, branch archival,
  integration, evidence and recycling. Only the coordinator commits.
- Pi p2: tool/ci/app_build.py, tool/ci/test_app_build.py and necessary OHOS
  packaging changes. No workflow/descriptor writes.
- Pi p3: .github/workflows/* and .github/release-artifacts.json.
- Pi p4: AGENTS.md, template metadata review and its research report.
- Pi p5: UI/l10n audit and owned UI corrections; read-only branch/PR review.

After its rule review, Pi p4 owns README work in an isolated worktree at
E:/MyNewProjects/Temp/qflistudio-go-readme-20261202, on docs/user-readmes-20261202.
Its Git authority is limited to that branch and its document files. It commits
and pushes each file separately. Coordinator reviews and integrates the branch
into the rollout PR, then detaches and recycles the worktree after main passes.

Workers share the checkout, preserve all other edits and notify the coordinator
at each complete logical change. Git commits/pushes are serialized immediately.
Code/workflow edits use one rollout branch and PR. Documentation/Trellis updates
may go directly to main.

## Validation

Extend existing hosted helper tests with meaningful APP contract coverage.
Keep native producers and package consumers on the same checked-out PR revision.
Retain SHA-pinned actions. Read CI logs and artifact metadata with gh; artifacts
stay on GitHub. Branch decisions use ancestry and patch-equivalence evidence.

## Retention and rollback

Preserve obsolete tips with remote archive tags. Temporary paths stay below
E:/MyNewProjects/Temp/qflistudio-go-<purpose>-20261202 and move to ARecyclerBin
after verification/integration. Preserve user icon/. Revert published regressions
with new PR commits; never rewrite shared history or overwrite archive tags.
