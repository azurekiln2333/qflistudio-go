# Execution plan

The user approved this scope and implementation on 2026-12-02.

1. [x] Read ordered rules, workflow and spec indexes.
2. [x] Verify coordinator and all four Pi model/effort settings.
3. [x] Prepare PRD, design and curated implement/check contexts.
4. [x] Activate task and dispatch disjoint Pi assignments.
5. [x] Commit/push approved rules and reviewed Trellis updates separately.
6. [x] Create rollout branch before code/workflow edits; open PR after push.
7. [x] Implement OHOS APP, release descriptor and PR triggers.
8. [x] Complete UI/l10n audit and any corrections.
8a. [x] Rewrite three user READMEs in an isolated worktree and preserve developer
    notes, committing each file separately. Review and integrate the docs branch.
9. [x] Independently review full changes and fix findings; see [review report](research/review.md).
10. [ ] Track pushes with gh; fix failures through GitHub-hosted Actions.
11. [ ] Merge only after PR CI succeeds; verify all main workflows.
12. [ ] Archive/delete obsolete branches and settle every open PR.
13. [ ] Record exact SHA/run/job and archive/recycle evidence.
14. [ ] Finish task/journal and verify final main workflows.

## Validation and evidence

Local execution is limited to Git/file inspection and python -B task metadata.
Project checks run in Quality, Native runtime and App packages on GitHub-hosted
runners. Inspect gh run list, gh run view --log-failed, job and artifact APIs.
PR gate: every current-revision job succeeds. Final gate: only main/origin/main,
empty gh pr list, and all workflows successful at final main SHA.

## Reviewed integration state

PR #1 integrates the rollout branch and the isolated README branch. The latter
was merged without squash, preserving one-file README commits. Original English,
Simplified and Traditional commits are `2a62f9f`, `d245c61` and `0b70082`.
Scope/import wording corrections are `5b5daa6`, `4308692` and `0574f9b`.
The development notes and existing screenshot are preserved in docs/.

The initial `.trellis/.template-hashes.json` difference remains local because
its eight new entries refer only to ignored, untracked Pi files. Trellis version
0.6.17 and the tracked platform integration were already present. User icon/
remains untracked. These paths are outside this task's commit batches.

APP implementation `a19e380` requires complete independent and nested HAP
inspection, outer pack.info identity and atomic two-file publication. A reviewer
found a negative-test fixture missing its initial applicationPackage field.
Fix `17efb0cfa52ed41d48ed0cc9c7957c728fba9af6` initializes that field.
At that source SHA, Quality push run `46793423396`, `Hosted helper and policy
checks` job `143162288530`, passed (120 tests, 1 skip). Full PR validation,
actual OHOS assembly and all final-main checks remain pending. Superseded CI
runs are historical, not passing evidence.

The user approved a subsequent cross-app-toolchains task. Pi p4 completed
the [Go runtime and OHOS pre-research](research/cross-app-toolchains-preresearch.md).
Implementation follows
this rollout and requires the next coordinator's explicit contract-freeze
notification. Research does not authorize pre-freeze source changes.
