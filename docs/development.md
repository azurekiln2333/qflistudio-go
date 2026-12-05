# Development

本文档收录从用户 README 移出的开发资料。
原始英文、简体和繁体文档保留在[历史原文](#历史原文)中。

## 云端规则

构建、测试、分析、中文 lint 和依赖安装只在 GitHub 托管运行器运行。
SDK 下载、代码生成和应用包检查也只在托管运行器运行。
本机只读写源码和查看 Git、GitHub 元数据。
产物留在 GitHub，不下载到本机。

- [仓库规则](../AGENTS.md)
- [云端操作与证据合同](../.trellis/spec/backend/cloud-only-execution.md)

## 项目与开发前提

QFLIGoShift 使用 Flutter，Dart 包名是 `qfli_go`。
Dart SDK 版本范围是 `>=3.11.5 <4.0.0`。
共享内核包名是 `qfli_studio_core`。
仓库通过本地路径依赖同级的 `qflistudio-core`。
共享编辑器位于 `../qflistudio-core/vendor/re_editor`。

当前目录布局：

```text
checkout-parent/
  qflistudio-core/
  qflistudio-go/
```

历史 README 使用 `qfli_studio_core/` 和 `qfli_go/` 作为目录名。
历史路径 `../qfli_studio_core/vendor/re_editor` 对应上面的共享编辑器。
历史命令的应用目录 `qfli_go` 现为 `qflistudio-go`。

托管运行器按目标平台准备下列工具：

- Flutter SDK。
- 桌面 Go 程序所需的官方 Go SDK。
- Android 原生库所需的 Android NDK。
- OpenHarmony 所需的 OHOS SDK 和 OHOS 版 Flutter SDK。
- OpenHarmony 原生库所需的固定版本 OHOS Go 移植版。
- Apple 目标所需的 macOS、Xcode 和 Go SDK。

旧文档提示，取得 Flutter 依赖可能需要联网。
离线开发前需备齐依赖和工具链。
这两项前提不改变云端规则。

## 开发命令索引

下列命令来自旧 README，只供托管运行器使用。
它们不是本次改写的验证结果。

取得 Flutter 依赖：

```powershell
flutter pub get
```

启动应用：

```powershell
flutter run
```

其余命令已有完整合同，本文不重复：

| 开发工作 | 命令与前提 |
| --- | --- |
| Dart 分析、测试和原生集成 | [原生运行合同的检查项](../.trellis/spec/backend/native-go-runtime.md#required-checks) |
| 测试用 Go SDK 路径 | [原生运行合同](../.trellis/spec/backend/native-go-runtime.md#required-checks)，使用 `QFLI_GO_TEST_EXECUTABLE` |
| 课程 assemble、verify、dedup | [课程工具合同](../.trellis/spec/backend/go-curriculum-tooling.md) |
| OHOS Go 主机工具链 | [OHOS 工具链说明](../native/go_runtime/README.md#openharmony-toolchain) |
| Android 与 OHOS 的五个原生库 | [原生库构建合同](../.trellis/spec/backend/native-go-runtime.md#signatures) |
| iOS 原生库构建阶段 | [Apple 集成合同](../.trellis/spec/backend/native-go-runtime.md#platform-selection-and-apple-integration) |

原生库构建覆盖三个 Android ABI 和两个 OpenHarmony ABI。
iOS 的 Xcode 阶段调用 `tool/build_ios_go_runtime.sh`。
原生源码修复要求重建应用包使用的原生库。
这些构建细节以[原生运行合同](../.trellis/spec/backend/native-go-runtime.md)为准。

旧 README 还保留下列 OHOS 调试包命令。
托管运行器须使用 OHOS 版 Flutter SDK。

```powershell
flutter build hap --debug --no-pub
```

## 原生库、应用包与签名

- [原生库远程构建指南](../native/go_runtime/CI.md)说明 `Native runtime` 工作流及产物。
- [应用包构建指南](app-packages-ci.md)说明 `App packages` 工作流及产物。
- [原生运行合同](../.trellis/spec/backend/native-go-runtime.md)说明平台映射、ABI 和重建要求。

`Native runtime` 产出原生库，不产出应用包。
`App packages` 的六个平台是 Android、iOS、OHOS、Linux、Windows 和 macOS。
旧 README 的产物名称是 `app-<平台>-<架构>`。
当前触发方式、产物布局和保留时间见上面的构建指南。
工作区规则要求产物始终留在 GitHub。
旧 README 中的下载步骤不适用于本工作区。

旧英文 README 补充了各平台的签名状态：

> None of these packages carries a release signature.
> The Android APKs use the debug key, and the iOS IPA and OHOS HAP are unsigned.
> The macOS app is ad hoc signed and not notarized, and the Windows executable is unsigned.

这些句子记录旧文档的状态。
当前签名状态见[应用包构建指南](app-packages-ci.md#签名状态)。
正式签名由私有仓库 `qflistudio-release` 统一处理。
本仓库不保存正式签名密钥。

## 运行后端与离线范围

平台映射由 `lib/go_platform.dart` 定义。
桌面端调用官方 Go SDK，移动端使用内置解释器。
后端标识和能力边界见[原生运行合同](../.trellis/spec/backend/native-go-runtime.md#platform-selection-and-apple-integration)。
桌面 SDK 的运行、构建、测试、格式化和模块行为也见该合同。
移动端解释器不提供完整 Go SDK 的能力。

终端支持范围见[终端合同](../.trellis/spec/frontend/editor-terminal-run.md#go-terminal-delegate-2026-10-15)。
旧 README 曾把移动端终端范围写为仅支持 `go run`。
当前合同另含受限的测试支持。

应用的课程和项目功能面向离线使用。
内置课程不要求下载 Go 依赖包。
应用不提供通用网络沙箱。
自定义 Go 程序可能访问网络或主机文件。
文件访问边界见[原生运行合同](../.trellis/spec/backend/native-go-runtime.md#scenario-offline-ide-and-embedded-package-execution-2026-10-23)。

## 课程与历史验证状态

旧 README 记载 120 个 Go 主题。
每个主题有一篇教程和一个示例，共享内核提供课程界面。
旧文档还记载开发工作区有 160 个草稿主题。
这些草稿未进入当时的正式课程。

- [课程工具](../tool/go_curriculum/README.md)
- [学习路线](../tool/go_curriculum/GUIDE.md)
- [课程内容格式](../tool/go_curriculum/schema.md)
- [主机探测说明](../tool/go_curriculum/mobile_check/README.md)
- [课程内容与集成合同](../.trellis/spec/backend/go-curriculum-tooling.md)
- [教程和示例导入合同](../.trellis/spec/frontend/content-code-import.md)

旧 README 将以下项目列为未发布改动：

- 语法诊断与编辑器波浪线。
- 格式化、导入、符号和本地模块工具。
- JSON 转 Go 结构体工具。
- 断点、单步、调用栈和变量查看。
- 命名工作区与多根项目恢复。

旧文档对这些改动保留“可能存在问题”的判断。
旧文档未把源码存在视为安装包已包含功能的证据。
该历史判断不改变主分支当前的功能注册。

旧文档记录了主机检查的历史结果。
原始示例的 OHOS 全量检查当时仍未完成。
当时的原生改动未通过完整检查，界面改动也未验证。
各平台的历史结果见[平台证据](../native/go_runtime/README.md#platform-evidence)。
该表保留 Android 与 OHOS 的 x86_64 记录、ARM 范围和 Apple 状态。
该表也保留 Windows、Linux 的后端结果和界面范围。

主机检查、应用包构建与设备运行属于不同验证范围。
当前证据须对应实际源码和应用包。
源码 SHA、工作流、run、job 和未验证范围按[云端合同](../.trellis/spec/backend/cloud-only-execution.md)记录。
本文不新增构建、测试或设备通过声明。

## 历史原文

以下链接固定到改写前的提交 `29829f0d0596c8791484b202e32f0885fe8ff927`。
三份原文保留各自语言、旧路径、开发命令和历史判断。
本节与上面的合同索引共同保留旧 README 的开发资料。

- [简体中文原文](https://github.com/azurekiln2333/qflistudio-go/blob/29829f0d0596c8791484b202e32f0885fe8ff927/README.md)
- [繁體中文原文](https://github.com/azurekiln2333/qflistudio-go/blob/29829f0d0596c8791484b202e32f0885fe8ff927/README.zh-TW.md)
- [English original](https://github.com/azurekiln2333/qflistudio-go/blob/29829f0d0596c8791484b202e32f0885fe8ff927/README.en.md)

## 第三方声明与许可证

- [Go 标准库声明](../assets/licenses/go.txt)
- [Yaegi 声明](../assets/licenses/yaegi.txt)
- [GNU General Public License v3.0](../LICENSE)

单独声明许可证的内容沿用原许可证。

## Go cross-app foundation merge receipt

PR #2 merged the inactive Go cross-app foundation into `main` as
`7e463eac2cd88fa824c15fd93cdfdeb8d46b8640`. Its PR source head was
`c9d30745b85b982602ffb012accd2b6657604e06`. Checkout verification was pending
at that receipt. The later Native source job `144706082788` log verifies
synthetic PR checkout `eb1ae63241bb67dc5e7be7fe6bc8f9f953da6f5f`. This is
separate from the PR head and actual merge commit.

All jobs in the three PR workflows below succeeded on attempt 1. These are
foundation source and package receipts. The source-owned A46 package-name
checks have hosted success; full cross-owner A46 acceptance remains pending.

| PR workflow | Run / attempt | Successful jobs | Selected successful job IDs |
| --- | --- | --- | --- |
| Quality | `47233403572` / `1` | `3/3` | Strict gate `144719415530` |
| Native runtime | `47233403474` / `1` | `9/9` | Source `144706082788`; strict gate `144727512188` |
| App packages | `47233403586` / `1` | `18/18` | Inactive foundation `144801481835`; internal native strict gate `144801433883`; app strict gate `144814495576` |

The separate post-merge receipts below target actual `main` source
`7e463eac2cd88fa824c15fd93cdfdeb8d46b8640`. All three main workflows completed
successfully on attempt 1, including their strict aggregate jobs.

| Main workflow | Run / attempt | Successful jobs | Strict aggregate |
| --- | --- | --- | --- |
| Quality | `47266997389` / `1` | `3/3` | `144821792939` |
| Native runtime | `47266997396` / `1` | `9/9` | `144843158714` |
| App packages | `47266997445` / `1` | `18/18` | `144850060078` |

The retained Core source pin is
`8e031313ffc8d531c5a6b4d131f721f35da04c86`. The active Next amendment 5
contract is `67b384e0be946af43796852ceb920f15ee0b5c42`. These pins do not
establish accepted Core S3 or Next implementation, device execution, central
signing or release eligibility. All cross-app capability profiles remain
inactive. A45 remains deferred for empty actions, empty asset inventories and
absent artifact events.

The cross-app task remains `in_progress` with `allGreen=false`. Its earlier
document handoff is a historical freeze; the current foundation receipts live
in `meta.goFoundationMergeReceipt` in
[the task record](../.trellis/tasks/12-02-cross-app-toolchains/task.json).
Branch removal and worktree recycling were pending at this receipt. The dated
update below records completion. The coordinator owns Git, CI and cleanup.
Artifacts remain on GitHub.

## Cross-app dependency and worktree update (2026-12-04)

The validated Go main source is `be8a145ca637bbe982b7455767bce5bc42b28279`.
Its exact-source attempt-1 workflows all completed successfully:

| Workflow | Run | Successful jobs | Strict aggregate |
| --- | --- | --- | --- |
| Quality | `47279488867` | `3/3` | `144863180221` |
| Native runtime | `47279553011` | `9/9` | `144867370207` |
| App packages | `47279660715` | `18/18` | `144915407572` |

Core's accepted S3 receiver merge is `97cad7ed134f6f9f3f1dae00a1a4a51586b4a524`,
from PR #5 head `552f57d416fb63e03f598b2da5f467275d46752f`. Its exact-source
attempt-1 push `core-check` run `47254204593` passed `9/9` jobs, and
`core-consumer-check` run `47254204633` passed `2/2`. Core main
`d45a0415cc66f6a1a6b455c81235efbbeb464103` also passed current-source
`core-check` run `47303390808` (`9/9`) and
`core-consumer-check` run `47303390832` (`2/2`). At that receipt, Go had not
adopted this source and still pinned `8e031313ffc8d531c5a6b4d131f721f35da04c86`.

Historical Next main `5fd42d5127c22d735603470436127cfd6da31e37` had no accepted Android
UID/device gate receipt. Its only returned exact-source run,
`47266006181`, validates unrelated conversation UI jobs. The Core Want metadata
projection and revision-2 transport remain proposals. No wire or budget change
is adopted here. Android API 29/16 KiB execution, cross-app identity, signing,
release promotion and full task acceptance remain pending. Capability profiles
remain inactive and A45 remains deferred.

After the recorded Go main workflows succeeded, the integrated feature branch was
deleted locally and remotely with a lease for
`c9d30745b85b982602ffb012accd2b6657604e06`. Its detached worktree moved to
`E:/MyNewProjects/Temp/ARecyclerBin/qflistudio-go-cross-app-toolchains-20261202`
with ignored `.trellis/.runtime` preserved. Only local and remote `main` remained
at that cleanup checkpoint. The later PR #3 adoption is recorded below.
The pre-existing root changes in `.trellis/.template-hashes.json` and `icon/`
remain untouched. The task remains `in_progress` with `allGreen=false` and is
not archived.

## Core S3 source synchronization

PR #3 merged at `2026-12-04T12:39:02Z` as Go main
`ebece350e6c4617d1f2cee98b063a1cc58ae6381`. Its source head was
`33e05bff22bd9e888d2a406168c02dcf6bbcfe52`. The OHOS job
`145025724160` checkout log verifies synthetic PR source
`8cd9a874ed10aab5245e7fa72e13a547733d2389`. These identities are distinct.
The change adopts accepted Core merge
`97cad7ed134f6f9f3f1dae00a1a4a51586b4a524` in Quality, App packages and the
application build helper. The OHOS package job runs that checkout's official
receiver synchronizer with `--sync`, then `--check`, before building. Both
commands bind the full Core revision and use `ohos/entry/src/main/ets` as the
consumer root. The generated tree is `interop/shared/core` below that root.
OHOS job `145025724160` completed the official sync/check in step 18, ordinary
packaging in step 20 and report upload. The upload includes command logs and
the `CORE-SOURCE-MANIFEST.json` and `CORE-SOURCE.sha256` provenance files.
Their uploaded bytes and digest were not inspected.

All PR workflows succeeded on attempt 1 at the PR source above:

| PR workflow | Run | Successful jobs | Selected successful jobs |
| --- | --- | --- | --- |
| Quality | `47319412054` | `3/3` | Strict `144997825268` |
| Native runtime | `47319412463` | `9/9` | Strict `145017531833` |
| App packages | `47319412043` | `18/18` | Strict `145042618049`; internal native strict `145025075584` |

The historical separate push snapshot targets actual main source
`ebece350e6c4617d1f2cee98b063a1cc58ae6381`. Quality run `47336203415`
succeeded with `3/3` jobs, including strict job `145054735899`. Native runtime
run `47336203349` and App packages run `47336203503` remained pending at that
observation. The successful PR runs did not replace those main results.

Historical main observation at `2026-12-04T15:24:00Z`: App packages `47336203503`, attempt 1, completed/success with all 18 jobs. App strict `145146213566` and internal native strict `145066773323` succeeded. This superseded the pending App snapshot above. Independent Native runtime `47336203349` still had six successes and two queued iOS jobs at `15:22:04Z`; its strict aggregate remained absent. The final merge-source receipt below supersedes these pending states.

### PR #3 final merge-source receipt and disposition

Root supplied the final exact-source receipts for actual merge
`ebece350e6c4617d1f2cee98b063a1cc58ae6381`. All three main workflows completed
successfully on attempt 1, with all `30/30` jobs successful:

| Main workflow | Run / attempt | Successful jobs | Successful strict jobs |
| --- | --- | --- | --- |
| Quality | `47336203415` / `1` | `3/3` | `145054735899` |
| Native runtime | `47336203349` / `1` | `9/9` | `145172048649` |
| App packages | `47336203503` / `1` | `18/18` | App `145146213566`; internal native `145066773323` |

After clean preflight and integration, root removed
`feat/core-s3-receiver-sync-20261204` locally and remotely. Remote deletion
used an exact lease. Root detached the worktree at
`33e05bff22bd9e888d2a406168c02dcf6bbcfe52` and moved it intact to
`E:/MyNewProjects/Temp/ARecyclerBin/qflistudio-go-core-s3-sync-20261204`.
The PR body directory moved intact to
`E:/MyNewProjects/Temp/ARecyclerBin/qflistudio-go-core-s3-sync-pr-20261204`.
These are root-supplied preservation receipts, not cleanup by this document
worker. No new CI query or automated validation accompanies this update.

Latest canonical main is `d047869b036791fbeb198da87f62272b27139a2b`.
Its exact-source Native runtime and App packages checks remain pending in the
separate coordinator receipt. The PR #3 merge-source success does not validate
that later revision. The completed slice covers pinning, source synchronization
and ordinary package regression only, not runtime or device acceptance.

This change covers dependency selection, source synchronization and ordinary
package regression. The existing ability
does not import or create the receiver, so package success alone does not prove
receiver compiler reachability or device execution. Go's compile API 26,
target API 24 and compatible API 18 remain unchanged. Receiver wiring, runtime
cleanup, actual OS grants and identity, Next UID gates and release acceptance
remain open. The prior immutable-tree observation of Next main
`a0432acb2e45c242a730c59ebbf6bdb9380d451b` recorded the reusable gate
workflow as absent. Next has since published A6 for bounded JSON Android
product applicability only. Go requirements and the A5 pin remain unchanged.
Capability profiles remain inactive. A45 remains deferred. The task stays
`in_progress` with `allGreen=false`.
