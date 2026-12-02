<!-- TRELLIS:START -->
# Trellis Instructions

These instructions are for AI assistants working in this project.

This project is managed by Trellis. The working knowledge you need lives under `.trellis/`:

- `.trellis/workflow.md` — development phases, when to create tasks, skill routing
- `.trellis/spec/` — package- and layer-scoped coding guidelines (read before writing code in a given layer)
- `.trellis/workspace/` — per-developer journals and session traces
- `.trellis/tasks/` — active and archived tasks (PRDs, research, jsonl context)

If a Trellis command is available on your platform (e.g. `/trellis:finish-work`, `/trellis:continue`), prefer it over manual steps. Not every platform exposes every command.

If you're using Codex or another agent-capable tool, additional project-scoped helpers may live in:
- `.agents/skills/` — reusable Trellis skills
- `.codex/agents/` — optional custom subagents

Managed by Trellis. Edits outside this block are preserved; edits inside may be overwritten by a future `trellis update`.

<!-- TRELLIS:END -->

## Cloud-only execution policy

This project rule applies to every agent, skill, sub-agent, script example and
verification instruction in this repository, including imported Trellis guidance.
It takes precedence over generic instructions to run checks locally.

- Run builds, tests, lint, type-checking/analyze, dependency resolution or installs,
  SDK/toolchain downloads, code generation and package/artifact verification only
  on GitHub-hosted Actions runners. Never run them locally or on a self-hosted
  runner backed by the user's machine. Do not download build artifacts locally.
- Chinese documentation lint is also cloud-only. A missing hosted check is a
  pending verification item, not permission to run the command locally.
- Local source edits, file review, read-only Git inspection, GitHub run/log/API
  metadata queries and lightweight task metadata maintenance are allowed within
  assigned ownership. Use `python -B` for permitted Python task metadata commands.
  Do not use project helpers that create caches/output as inspection shortcuts.
- Record the exact source SHA, workflow/run/job identity, outcome and skipped or
  unverified scope for cloud checks. Never turn an old, skipped, failed or pending
  cloud result into a current pass. Keep credentials, SDKs, caches and generated
  output out of source and task evidence.
- Preserve other writers' changes. Do not force-add ignored trees, rewrite shared
  history or run cleanup without explicit path-specific preservation approval.

For the pre-handoff source migration only, `w5V:p2` is the sole Git executor.
It stages, commits, merges and pushes only on explicit sequenced instructions
from coordinator `w5V:p1`. Other workers do not mutate the index or refs. The
source coordinator assigns, reviews and starts eligible tasks without implementing.
Source workers report only to `w5V:p1` through Herdr, never to `w5V:p6`.
After verified Herdr handoff, target Codex assigns its own workers and Git executor;
the source pane IDs do not govern target work. Task/journal auto-commit is disabled.

Prefer `gpt-6.1-sol`. On model limits, use bounded retries, then context compaction
or a new session. Use `deepseek-v4.1-flash` only as the final fallback after those
recovery options fail.

See `.trellis/spec/backend/cloud-only-execution.md` for the portable execution
and evidence contract.

改写中文技术文本时遵守受控中文规则。
一句只写一个动作。使用主动语态。
同一概念全篇使用同一个词。
不用分号连接动作。
指令不超过 25 字。说明不超过 40 字。
去掉 `进行 / 加以 + 名词` 这类虚动词结构。
删去 `需要注意的是`、`在一定程度上` 这类套话。
删去 `无缝`、`强大`、`赋能`、`闭环` 这类营销形容词。
用明确数量或范围替换 `若干`、`一些`、`相关`。
不得改动 `可能`、`也许` 这类情态词。
置信度是内容。机械首查只在 GitHub Actions 运行。
命令：`python scripts/ste-lint-zh.py <文件>`。
禁止在本机运行此检查。

## Workspace cloud rules (verbatim)

- Do not run local builds, tests, benchmarks, emulators, or native compilation.
- Do not run dependency installation, SDK installation, or dependency restore.
- Do not download build artifacts, installers, SDKs, or build caches to this workspace.
- Do not run Flutter, Dart, Gradle, CMake, Ninja, Xcode, Hvigor, or package-manager commands that generate output.
- Read and edit source locally. Inspect Git metadata and text without creating build or test outputs.
- Run validation through the repository's GitHub Actions workflows. Read results through GitHub API or log output.
- Keep artifacts on GitHub. Record immutable source revisions, run IDs, job conclusions, checksums, and signing limitations in Trellis.
- Keep durable Trellis tasks, specs, research, journals, and project instructions in version control. Keep local runtime/session state and secrets ignored.
- Use GitHub as the sole remote for migrated clones. Check both fetch and push URLs.
- Preserve another agent's work. Coordinate repository ownership and handoff through Herdr.
- Do not delete shared WSL distributions or old source workspaces without the owning coordinators' preservation decision.
- Folder names follow GitHub repository names. Shared core is `qflistudio-core`; its Dart package name remains `qfli_studio_core`.

## 协作规则（用户 2026-12-02 批准）

- 回答先给结论，再给证据（file:line、命令输出、SHA、run ID）。不写防御性、含糊的话。真不知道的事只说一句，并写明用什么检查解决。
- 界面文案直接陈述事实和数据范围，例如"统计从 {date} 开始"。不写"可能未包含……"这类提醒。
- 每完成一处改动就提交。提交信息用 Conventional Commits，英文祈使句。不加 AI 署名。
- 临时 worktree、仓库副本和临时文件只建在 `E:\MyNewProjects\Temp\<仓库>-<用途>-<YYYYMMDD>`。
- 校验通过并合入 main 后，把它们移到 `E:\MyNewProjects\Temp\ARecyclerBin\`。worktree 用 `git worktree move` 移动。不要自行删除任何文件，回收目录由用户清空。
- 不在仓库和工作区目录放临时文件。不提交缓存、日志、下载产物和密钥。
- 本机不跑构建、测试、分析和依赖安装。全部在 GitHub Actions 跑。gh 已登录，直接读 run 状态和日志。
- 每次推送后修到 CI 全绿再汇报。
- 仓库不放签名密钥。正式签名由私有仓 `qflistudio-release` 统一完成。仓库 CI 只产出未签名或 debug 签名的包。
- 改代码或工作流：先推到分支并开 PR。PR 上的 CI 全部 success 后才能合入 main。只改文档和 Trellis 记录可以直接推 main。
- 构建和测试工作流必须有 `pull_request` 触发，保证 PR 上能跑 CI。
- 只保留 `main` 一个分支。分支合入 main 后，删除本地分支和远端分支，把对应的 worktree 移到 `E:\MyNewProjects\Temp\ARecyclerBin\`。
- CI 状态用 gh 读：`gh run list --branch main`。main 最新提交的全部工作流都要是 success。
- 在 Git Bash 里用 herdr 发 `/new`、`/model`、`/thinking` 这类斜杠命令时，先设 `MSYS_NO_PATHCONV=1`，或改用 PowerShell。否则 Git Bash 会把 `/new` 改写成 `D:/ProgramFiles/Git/new`。
- README 只写给用户：英文 README.md，简繁中文放 docs/。构建、测试、CI、签名和验收记录写进 docs/development.md。
