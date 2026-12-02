# OHOS HAP and APP packaging

## Ownership and execution

Target Codex implementer owns `tool/ci/app_build.py`,
`tool/ci/test_app_build.py` and this report. Coordinator owns Git operations.
Ownership transferred after source worker p2's repeated stream failures.
The initial working tree contained no `app_build.py` changes.
The existing workflow-contract test batch was repaired and committed by the
coordinator as `6c77ee2` before APP implementation resumed.

Only source, Git metadata and task context were reviewed locally.
No project build, test, lint, dependency/SDK setup, code generation or binary
artifact validation/download ran locally.

## Source contracts

- `ohos/AppScope/app.json5` declares bundle `com.azurekiln.qfli.go`.
- `ohos/build-profile.json5` has an empty `app.signingConfigs` list.
  `unsigned_ohos_profile()` preserves the existing SDK targets and removes
  product signing references only in a clean GitHub Actions checkout.
- `ohos/entry/build-profile.json5` selects `arm64-v8a` and excludes the other
  packaged ABIs. The project has one `entry` application module.
- `setup_ohos()` adds the verified command-line tools' `bin` directory to PATH.
  The APP build uses that existing `hvigorw` after Flutter's release unsigned
  HAP build, with cwd `ohos/` and the same build environment:

  ```text
  hvigorw assembleApp --mode project -p product=default -p buildMode=release --no-daemon
  ```

- The requested APP output contract is `ohos/build/outputs/default/*.app`.
  Collection requires one nonempty APP and the existing standalone unsigned HAP.
  Zero or multiple APPs fail before an uploadable package directory exists.
- The coordinator supplied the upstream packer observation that APP assembly
  adds `pack.info` inside the HAP. Exact HAP byte equality is recorded as evidence,
  not used as a correctness condition. The APP inspector opens the sole nested
  HAP in memory and shares the complete existing mobile inspection path.
- The upstream OpenHarmony `developtools_packing_tool` source at commit
  `200bc8661dfbd1939f430abc4dc03212de1f6224`,
  `adapter/ohos/Compressor.java`, documents APP member order with root `pack.info`
  preceding HAP members. `parseAndModifyPackInfo()` reads the `summary.app` object.
  The APP inspector therefore requires exactly one root `pack.info`, valid JSON,
  object-valued `summary` and `app`, and string `summary.app.bundleName` equal to
  `com.azurekiln.qfli.go`. Missing, malformed and mismatched outer identity fails.
  The packer source also declares `BUNDLE_NAME` and applies bundle-name
  normalization to the `summary.app` object in `parseAndModifyGeneralPackInfo()`.
  Source reference:
  <https://github.com/openharmony/developtools_packing_tool/blob/200bc8661dfbd1939f430abc4dc03212de1f6224/adapter/ohos/Compressor.java>
- `docs/app-packages-ci.md` documents the same pack-info and release contract.
  `.github/release-artifacts.json` and the workflow owner supply flat mobile
  uploads from `packages/`, including `*.hap` and `*.app`.

## Resulting validation and publication

Both standalone and nested HAPs require the fixed bundle name and an `entry`
module. Shared inspection retains the exact ABI inventory, every packaged ELF
machine/class, all nine Go runtime exports, staged-runtime hash, source SHA,
run/attempt identity, validated runtime LOAD hashes and authored asset hashes.
The report records the nested HAP path, size, hash, standalone hash, byte-equality
flag and complete nested native/asset inspection. It also records the validated
outer pack.info bundle identity and its SHA-256.

After both inspections succeed, collection stages and hashes both outputs before
one directory move publishes:

- `packages/qfligoshift-ohos-arm64-v8a-unsigned.hap`
- `packages/qfligoshift-ohos-arm64-v8a-unsigned.app`

An APP compiler failure prevents collection. An inspection or staging-copy
failure publishes neither package. Android release APK splitting, zipalign,
apksigner and its native provenance checks retain the existing code paths.
No signing key, production signature or device-execution claim was added.

## Hosted regression coverage and pending evidence

New fixtures cover identical and pack-info-repacked nested HAPs with real asset
hash checks. Rejection cases cover missing HAP/APP, multiple APPs, empty APP,
missing/multiple embedded HAPs, wrong bundle/module/ABI/ELF machine, missing Go
exports, changed native LOAD bytes, stale/missing assets and source/run/attempt
mismatch. Outer APP metadata fixtures reject missing/duplicate pack.info,
malformed JSON/encoding/shapes, missing identity and a wrong bundle name. A
second-package copy failure proves directory publication remains atomic. Build
orchestration tests cover the exact unsigned release commands and the APP failure
path before collection.

The Quality and Native runtime source-check jobs discover `tool/ci/test_*.py`
on GitHub-hosted runners. App packages must additionally complete an actual
OHOS release build and APP inspection at the changed source revision.
Current implementation evidence is pending. Coordinator will record the exact
source SHA, workflow/run/attempt/job IDs, conclusions and uploaded artifact
metadata after pushing this batch. Existing green runs do not validate it.
Signature verification and device execution remain outside this task's checks.
