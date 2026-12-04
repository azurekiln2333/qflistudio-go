# GitHub 应用包构建

工作流名称是 `App packages`。
工作流文件是 `.github/workflows/app-packages.yml`。
工作流构建六个平台的应用包。
工作流调用 `Native runtime` 构建原生库。
原生库与应用包使用同一次运行的源码。
原生库说明见[原生库构建指南](../native/go_runtime/CI.md)。

本文档描述工作流的设计。
各任务的实际结果以运行记录为准。

## 构建任务

应用矩阵包含七项。
每项上传一个独立的报告产物。
Android 和 OHOS 另上传成功的发布包。

| 平台 | 架构 | Runner | 应用包文件 | 产物名称 |
| --- | --- | --- | --- | --- |
| Android | universal | `ubuntu-24.04` | `qfligoshift-android-<abi>.apk`，共三个 | `app-android-universal` |
| iOS | arm64 | `macos-15-intel` | `qfligoshift-ios-arm64-unsigned.ipa` | `app-ios-arm64` |
| OHOS | arm64-v8a | `ubuntu-24.04` | `qfligoshift-ohos-arm64-v8a-unsigned.hap` 和同名 `.app` | `app-ohos-arm64-v8a` |
| Linux | x86_64 | `ubuntu-24.04` | `qfligoshift-linux-x86_64.tar.gz` | `app-linux-x86_64` |
| Windows | x86_64 | `windows-2025` | `qfligoshift-windows-x86_64.zip` | `app-windows-x86_64` |
| macOS | arm64 | `macos-26` | `qfligoshift-macos-arm64.tar.gz` | `app-macos-arm64` |
| macOS | x86_64 | `macos-15-intel` | `qfligoshift-macos-x86_64.tar.gz` | `app-macos-x86_64` |

Android 任务输出三个 ABI 的 APK。
三个 ABI 是 arm64-v8a、armeabi-v7a 和 x86_64。
OHOS 任务输出一个未签名 HAP 和一个 APP。
APP 由 Hvigor 的 `assembleApp` 生成。
Windows 应用包是便携 ZIP。
Linux 应用包是便携 tar.gz。
每个 macOS tar.gz 包含 `QFLIGoShift.app`。

## 触发方式

每次 PR 都触发构建。
PR 构建使用 GitHub 生成的合并提交。
原生库与应用包检出相同的提交 SHA。

手动运行的步骤：

1. 打开 GitHub 仓库的 **Actions**。
2. 打开 **App packages**。
3. 点击 **Run workflow**。
4. 选择源码分支。

默认分支包含工作流后，页面才提供 **Run workflow**。

推送下列路径的改动也会触发工作流。
推送触发不限制分支。

- `.github/workflows/app-packages.yml`
- `.github/workflows/native-runtime.yml`
- `.github/release-artifacts.json`
- `tool/ci/collect_native.py` 和对应测试
- `tool/ci/app_build.py` 和 `tool/ci/test_app_build.py`
- `tool/inspect_go_catalog_hap.py` 和 `tool/go_curriculum/audit_native.py`
- `tool/build_ios_go_runtime.sh` 和 `tool/build_macos_go_runtime.sh`
- `lib/**`、`assets/**` 和 `native/go_runtime/**`
- 各平台的工程目录
- `pubspec.*`

完整路径以工作流文件的 `paths` 为准。

## 下载产物

1. 打开 **App packages** 的运行记录。
2. 在 **Artifacts** 中找到目标产物。
3. 下载产物 ZIP。
4. 解压 ZIP。
5. 从 `packages/` 取出应用包。

报告产物名称为 `app-<平台>-<架构>-<SHA>`。
下载需要登录 GitHub。
GitHub 保留产物 14 天。
过期后重新运行工作流。
工作流不发布 GitHub Release。

发布包产物只含应用包，文件位于 ZIP 根目录。
这些产物在应用任务成功后上传。

| 产物名称 | 根目录文件 |
| --- | --- |
| `qfli-go-android-<SHA>` | 三个 ABI 的 `*.apk` |
| `qfli-go-ohos-<SHA>` | 一个 `*.hap` 和一个 `*.app` |

中央签名仓按发布描述文件取包。
描述文件是 [release-artifacts.json](../.github/release-artifacts.json)。
Android 标识为 `com.azurekiln.qfli.goshift`。
OHOS 标识为 `com.azurekiln.qfli.go`。

## 产物内容

报告产物保留以下目录和文件。

| 路径 | 内容 |
| --- | --- |
| `packages/` | 通过全部检查的应用包 |
| `reports/` | 命令日志、`package-inspection.json` 和失败记录 |
| `licenses/` | 许可证文件 |
| `manifest.json` | 清单 |
| `SHA256SUMS` | 产物文件的 SHA-256 摘要 |

包检查通过后，辅助脚本才写入 `packages/`。
辅助脚本失败时撤销 `packages/`。
清单把该任务标记为失败。
失败任务的产物不包含 `packages/`。
失败任务的产物只用于查看报告。

清单记录签名状态和检查范围。
清单的 `signing` 记录签名状态。
清单的 `goRuntime` 记录 Go 原生库的来源。
清单的 `deviceTests` 和 `runtimeTests` 都是 `not_run`。

## 签名状态

仓库没有配置签名密钥。
工作流不提供商店发布签名和公证。

| 平台 | 签名状态 | 清单的 `signing` | 使用限制 |
| --- | --- | --- | --- |
| Android | APK 使用调试密钥签名 | `debug_key_for_testing_not_store_release` | 只用于测试安装。不能用于商店发布 |
| iOS | IPA 未签名 | `unsigned_requires_signing_before_device_installation` | 安装到设备前必须重新签名 |
| OHOS | HAP 和 APP 未签名 | `unsigned_requires_signing_before_device_installation` | 分发前必须签名 |
| macOS | 应用使用临时签名，未公证 | `ad_hoc_not_notarized` | Gatekeeper 会发出警告 |
| Windows | EXE 未签名 | `unsigned_executable` | 无 |
| Linux | 不适用 | `not_applicable` | 无 |

## 使用桌面应用包

Windows：

1. 解压 `qfligoshift-windows-x86_64.zip`。
2. 运行 `qfli_go.exe`。

Linux：

1. 解压 `qfligoshift-linux-x86_64.tar.gz`。
2. 运行 `qfli_go`。

macOS：

1. 解压与本机架构对应的 tar.gz。
2. 打开解压得到的 `QFLIGoShift.app`。

Windows 和 Linux 的主程序依赖同目录的库和资源。
请保留解压后的完整目录。
桌面应用通过官方 Go SDK 运行 Go 程序。
本机需要安装 Go SDK。

## 上传前的检查

任务在写入 `packages/` 前检查应用包。
所有平台都检查九个 C ABI 导出符号。
所有平台都比较包内 Flutter 资源与源码资源的字节。
资源范围来自 `pubspec.yaml` 的声明。

| 平台 | 其他检查 |
| --- | --- |
| Android | APK 的 ABI 等于目标 ABI。包内有 `libflutter.so`、`libapp.so` 和 `libqfli_go_runtime.so`。ELF 类型和机器架构正确。64 位 ABI 的 LOAD 对齐不小于 16 KiB。包内有 `AndroidManifest.xml`。`zipalign` 和 `apksigner` 检查通过 |
| OHOS | 独立 HAP 和 APP 内的 HAP 均检查原生库、资源和应用标识。HAP 的 `libs/arm64-v8a/` 有同一组库。ELF 类型和机器架构正确。包内有 `module.json` |
| Linux | 包内有 `qfli_go`、Flutter 库、`libapp.so` 和 `libqfli_go_runtime.so`。包内有 `data/icudtl.dat`。ELF 类型和机器架构正确 |
| Windows | 包内有 `qfli_go.exe`、`flutter_windows.dll` 和 `qfli_go_runtime.dll`。包内有 `data/app.so` 和 `data/icudtl.dat`。主程序和 DLL 是 x64 PE。包内有每个导入的 `lib*.dll` |
| macOS | 包内有 `QFLIGoShift.app`。主程序架构等于任务架构。框架和 `libqfli_go_runtime.dylib` 包含该架构。`codesign` 深度检查通过 |
| iOS | 包内有 `Runner.app`。主程序架构是 arm64。包内有所需框架。导出符号检查针对主程序 |

## 工作流不做的事

- 不把应用包安装到设备。
- 不运行设备测试。
- 不运行界面测试。
- 不提供商店发布签名、公证和上架。
- 不制作安装程序，例如 Inno Setup、dmg 和 deb。
- 不输出 Android App Bundle。
- 不发布 GitHub Release。
- 应用矩阵不重建 Android、OHOS、Windows 和 Linux 原生库。

原生库任务先运行源码测试。
测试通过后构建各平台原生库。
应用矩阵等待原生库工作流成功。
Android、OHOS、Windows 和 Linux 消费这些产物。
检查产物的源码 SHA、摘要和运行信息。
运行 ID 和尝试次数必须匹配当前任务。
macOS 和 iOS 在应用任务中从源码编译原生库。
清单的 `goRuntime` 记录原生库来源。

Android 和 OHOS 的报告记录两个摘要。
一个摘要属于本次原生库产物。
另一个摘要属于包内的库。
打包工具可能裁剪库文件。
报告记录两个库是否逐字节相同。
包内运行库的 ELF 加载段必须匹配产物。
Windows 和 Linux 要求打包库与产物逐字节相同。
APP 打包器会插入 `pack.info`。
报告记录内嵌 HAP 与独立 HAP 的字节差异。
字节差异不决定 APP 是否通过检查。

构建通过不能证明设备运行通过。

## 固定输入

| 输入 | 固定值 |
| --- | --- |
| 共享内核 | `azurekiln2333/qflistudio-core@97cad7ed134f6f9f3f1dae00a1a4a51586b4a524` |
| Flutter-OH | 标签 `3.41.9+ohos-1.0.2`，提交 `62357a93d653bf844f730bb1f4b7cc9e2139d14e`，Dart 3.11.5 |
| Go | 1.27.1 |
| OHOS SDK | API 26 命令行工具 `26.0.0.821` |
| Java | Temurin 17，用于 Android 和 OHOS |
| Windows 的 C 编译器 | MSYS2 UCRT64 的 `mingw-w64-ucrt-x86_64-gcc` |

CI 在应用目录旁检出共享内核。
检出目录的名称是 `qflistudio-core`。
应用检出目录的名称是 `qfli_go`。
Flutter-OH 来自 `https://gitcode.com/CPF-Flutter/flutter_flutter.git`。
OHOS SDK 来自 `ErBWs/ohos-sdk` 镜像。
OHOS SDK 分为两个下载包。
任务检查每个下载包的 SHA-256。
工作流使用的 Actions 固定到提交 SHA。
仓库不提交 SDK、工具链和缓存。

OHOS 任务使用固定内核的同步工具。
工具先同步接收器源码。
工具随后校验来源。
目标目录如下。

`ohos/entry/src/main/ets/interop/shared/core/`

报告保留两次调用的日志。
报告保留来源清单和摘要。
此步骤验证源码同步。
接收器接线和设备验证仍待完成。

## OHOS 签名配置

已提交配置的 `signingConfigs` 为空。
配置文件是 `ohos/build-profile.json5`。
CI 在临时检出中保留空签名列表。
辅助脚本拒绝覆盖已修改的配置文件。
辅助脚本只在 GitHub Actions 中处理配置。
正式签名由私有仓 `qflistudio-release` 完成。

## 云端验证

辅助脚本是 `tool/ci/app_build.py`。
构建、测试、分析和中文检查均使用 GitHub 托管 runner。
本机仅编辑源码、检查 Git 和读取运行记录。

Quality 运行辅助脚本测试和中文文档检查。
Quality 还运行 Flutter 分析和真实原生库测试。
Native runtime 运行 Go 测试、vet 和竞态检查。
App packages 构建并检查应用包。
三个工作流都以 `all-success` 汇总任务结论。
每个汇总任务要求全部依赖成功。

使用 gh 读取云端结果：

```powershell
gh run list --branch main
gh run view <run-id> --log-failed
```

验证记录保留源码 SHA、run ID 和 job 结论。
PR 全部任务成功后才能合入 main。
合入后检查 main 最新提交的全部工作流。
