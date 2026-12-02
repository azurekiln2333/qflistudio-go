# Trellis 0.6.17 provenance review

Reviewed at source `2d71dd6b5fe24fb87ce37e5c70d8ff1f213fd856` on branch
`feat/product-rollout-20261202`. This review is local, read-only provenance
inspection. It does not establish that an update command produced any file.

## Portable baseline

- `.trellis/.version` is tracked and contains `0.6.17`; it matches `HEAD`.
- `.gitignore` is tracked and unchanged. It ignores the entire root `.pi/`
  directory through `/.pi/`.
- `.agents/` contains 46 tracked paths. `.codex/` contains eight tracked paths.
  These paths are available in the repository baseline.
- The only pre-existing change in `.trellis/.template-hashes.json` adds eight
  `.pi/` hash entries. This review did not modify that file.

## Hash additions

Each recorded SHA-256 matches the corresponding local file at inspection time:

- `.pi/prompts/trellis-start.md`
- `.pi/prompts/trellis-continue.md`
- `.pi/prompts/trellis-finish-work.md`
- `.pi/agents/trellis-check.md`
- `.pi/agents/trellis-implement.md`
- `.pi/agents/trellis-research.md`
- `.pi/extensions/trellis/index.ts`
- `.pi/settings.json`

All eight files are ignored by `/.pi/` and absent from the Git index. A fresh
clone cannot provide these files, so the added hashes alone are opaque,
non-portable references. Matching local contents prove hash consistency only;
they do not prove that Trellis 0.6.17 generated these files or that the files
belong in source control. Do not commit the hash additions alone or force-add
`.pi/` without coordinator review and portable-source evidence.

## Commit assessment

- The existing `.version` and `.gitignore` baselines are already committed.
- The `.template-hashes.json` edit is unsafe to commit independently because
  the referenced Pi files are ignored and untracked.
- No Trellis install, update, generator, or project validation command ran.
- `AGENTS.md` is a separate approved edit and was reported frozen to the
  coordinator for immediate commit.
