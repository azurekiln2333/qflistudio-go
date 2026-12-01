# Execution plan

The user approved this scope and implementation on 2026-12-02.

1. [x] Read ordered rules, workflow and spec indexes.
2. [x] Verify coordinator and all four Pi model/effort settings.
3. [x] Prepare PRD, design and curated implement/check contexts.
4. [ ] Activate task and dispatch disjoint Pi assignments.
5. [ ] Commit/push approved rules and reviewed Trellis updates separately.
6. [ ] Create rollout branch before code/workflow edits; open PR after push.
7. [ ] Implement OHOS APP, release descriptor and PR triggers.
8. [ ] Complete UI/l10n audit and any corrections.
8a. [ ] Rewrite three user READMEs in an isolated worktree and preserve developer
    notes, committing each file separately. Review and integrate the docs branch.
9. [ ] Independently review full changes and fix findings.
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
