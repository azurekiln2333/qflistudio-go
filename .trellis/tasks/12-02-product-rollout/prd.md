# Go product rollout

## Goal and authority

Apply sections 0, 1 and 2 of the approved cross-product plan at
`../qflistudio-next/.trellis/tasks/12-02-product-rollout/prd.md`.
The user approved task creation, implementation, commits, pushes, green PR
integration, branch archival and recycling on 2026-12-02. Revision `b0cd70c`
supersedes the earlier deletion rule. No product decision remains open.

## Baseline

- Main: `8f80e8052d8c09eedb880642c053c9f92de94ac7`.
- Existing changes: Trellis template hashes and untracked user `icon/`.
- Coordinator `w6K:p1`: verified `gpt-6-astra ultra`.
- Pi panes p2/p3/p4/p5: verified `newapi/gpt-6.1-sol`, thinking `max`.
- Android already produces release APKs. OHOS currently publishes unsigned HAP.
- App packages and Native runtime lack pull-request triggers.

## Requirements

1. Append the latest approved collaboration section verbatim to AGENTS.md,
   including slash-command handling, green PR gates and recycling.
2. Review Trellis 0.6.17 metadata and preserve portable context. Preserve icon/
   without staging it; keep runtime state, logs, caches and secrets excluded.
3. Audit UI/l10n defensive wording. State actual status or coverage directly.
   Preserve tutorial technical facts and update English/Chinese pairs together.
4. Publish one unsigned OHOS HAP and one APP built using Hvigor assembleApp.
   Keep signingConfigs empty and bundleName com.azurekiln.qfli.go unchanged.
5. Retain release APK artifacts without production signing keys.
6. Add .github/release-artifacts.json using the exact section 2.3 schema and
   actual workflow/artifact names.
7. Add pull_request triggers to all build/test workflows. Code/workflow changes
   must use a branch and PR; merge only after all current PR CI jobs succeed.
8. Inspect every branch, worktree and open PR. Merge needed work; tag obsolete
   unmerged tips as archive/<branch> and push tags before deleting branches.
9. Finish with only main and origin/main and no open PR. Detach temporary
   worktrees before git worktree move into E:/MyNewProjects/Temp/ARecyclerBin.
   Only report worktrees outside E:/MyNewProjects/Temp; do not move them.
10. Use GitHub-hosted validation exclusively and record final SHA/run/job outcomes.
11. Apply the additionally approved master-plan section 5. Rewrite README.md in
    English, docs/README.zh-CN.md in Simplified Chinese and docs/README.zh-TW.md
    in Taiwan Traditional Chinese. Use the UI title QFLIGoShift, identical facts
    and sections, 40-100 lines each, and user-focused content. Preserve developer
    material in docs/development.md and update old README links. Use the supplied
    ste-zh skill in Chinese-flow mode. Commit each README file separately.

## Acceptance

- Rules and reviewed Trellis updates are committed and pushed separately.
- UI audit records searched scope and any precise text corrections.
- Hosted packages include release APK, unsigned HAP and APP.
- The central release descriptor matches uploaded artifact metadata.
- All current PR jobs pass before merge; all final-main workflows pass.
- Branch/PR inventory, archive tags and recycling paths are documented.
- Three user README files and developer notes preserve existing information,
  use correct relative links, and have hosted Chinese lint evidence.
- No local project validation, SDK/dependency setup or artifact download occurs.

## Exclusions

Central signing implementation, production signing, core edits, icon publication,
technical tutorial rewrites and deletion of local files.
