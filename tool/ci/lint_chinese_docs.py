#!/usr/bin/env python3
"""Lint authored Chinese prose and verify the fixed approved AGENTS quotation."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
DOCUMENT_SUFFIXES = frozenset({".md", ".mdx", ".rst", ".txt", ".adoc"})
CHINESE_READMES = ("docs/README.zh-CN.md", "docs/README.zh-TW.md")
# Section 5 assigns the root user README to English, including language links.
ENGLISH_DOCUMENTS = frozenset({"README.md"})

# User-approved master-plan section 1.1 at b0cd70cc0a6a08c437032249c9b1980d25a6b089.
# This is a fixed quotation, not an editable style-lint exemption or a baseline.
APPROVED_COLLABORATION = r'''## 协作规则（用户 2026-12-02 批准）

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
'''
APPROVED_HEADING = APPROVED_COLLABORATION.splitlines()[0]
# Pin the normalized quotation independently of the editable text constant.
APPROVED_SHA256 = "f0884e619aba2251c19b2976895e4525d75805612ca653385d834bd3daff74c8"


def _load_linter() -> ModuleType:
    name = "qfli_ste_lint_zh"
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts/ste-lint-zh.py")
    if spec is None or spec.loader is None:
        raise ImportError("Could not load the existing Chinese linter")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


LINTER = _load_linter()


def _blank(text: str) -> str:
    """Keep physical line/column coordinates while removing non-authored prose."""
    return "".join(character if character in "\r\n" else " " for character in text)


def verify_approved_collaboration(text: str) -> tuple[str, dict]:
    """Reject any textual drift before masking exactly the fixed quotation."""
    # Path.read_text performs universal-newline decoding on hosted Windows/Unix.
    text = text.replace("\r\n", "\n")
    lines = text.splitlines(keepends=True)
    starts = [index for index, line in enumerate(lines)
              if line.rstrip("\n") == APPROVED_HEADING]
    if len(starts) != 1:
        raise ValueError("AGENTS.md must contain exactly one approved collaboration heading")
    start = starts[0]
    count = len(APPROVED_COLLABORATION.splitlines(keepends=True))
    block = "".join(lines[start:start + count])
    actual_digest = hashlib.sha256(block.encode("utf-8")).hexdigest()
    if block != APPROVED_COLLABORATION or actual_digest != APPROVED_SHA256:
        raise ValueError("AGENTS.md approved collaboration text/digest differs from master-plan section 1.1")
    lines[start:start + count] = [_blank(line) for line in lines[start:start + count]]
    return "".join(lines), {
        "source": "master-plan section 1.1 at b0cd70cc0a6a08c437032249c9b1980d25a6b089",
        "sha256": actual_digest, "startLine": start + 1, "endLine": start + count,
        "normalization": "CRLF transport newlines only; no textual or whitespace normalization",
    }


def authored_chinese(text: str) -> str:
    """Retain Chinese prose and fence delimiters; English-only lines stay blank."""
    lines = []
    for line in text.splitlines(keepends=True):
        if (line.strip().startswith(("```", "~~~"))
                or LINTER.CJK_RE.search(LINTER.mask_line(line))):
            lines.append(line)
        else:
            lines.append(_blank(line))
    return "".join(lines)


def lint_document(root: Path, name: str) -> dict:
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Document escapes the checkout: {name}")
    text = path.read_text(encoding="utf-8")
    record = {"path": name, "status": "success", "findings": []}
    if name == "AGENTS.md":
        text, record["verifiedVerbatimBlock"] = verify_approved_collaboration(text)
    # Reuse all existing hard/advisory rules with their default zero baseline.
    findings = LINTER.analyze(authored_chinese(text), name, LINTER.Options())
    record["findings"] = [finding.as_dict() for finding in findings]
    record["hardFindings"] = sum(finding.severity == LINTER.HARD for finding in findings)
    if record["hardFindings"]:
        record["status"] = "failure"
    return record


def select_documents(root: Path, changed: list[str]) -> list[str]:
    # AGENTS integrity and both maintained Chinese READMEs are checked every run.
    selected = {"AGENTS.md"}
    selected.update(name for name in CHINESE_READMES if (root / name).is_file())
    for name in changed:
        if not name or name in ENGLISH_DOCUMENTS:
            continue
        path = root / name
        if path.suffix.lower() not in DOCUMENT_SUFFIXES or not path.is_file():
            continue
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Document escapes the checkout: {name}")
        if LINTER.CJK_RE.search(path.read_text(encoding="utf-8")):
            selected.add(name)
    return sorted(selected)


def check_documents(root: Path, changed: list[str], base: str) -> dict:
    names = select_documents(root, changed)
    results = []
    for name in names:
        try:
            results.append(lint_document(root, name))
        except (OSError, UnicodeError, ValueError) as error:
            results.append({"path": name, "status": "failure", "error": str(error),
                            "findings": []})
    return {
        "baseSha": base, "files": names, "documents": results,
        "status": "success" if all(result["status"] == "success" for result in results) else "failure",
        "reason": "changed Chinese documents, AGENTS integrity and maintained Chinese READMEs",
        "englishDocuments": sorted(ENGLISH_DOCUMENTS),
        "absentChineseReadmes": [name for name in CHINESE_READMES if not (root / name).is_file()],
        "semanticPolicyScope": "full unmodified AGENTS.md remains checked separately by cloud_policy.py",
    }


def changed_documents(root: Path, base: str) -> tuple[str, list[str]]:
    if not base or not base.strip("0"):
        parent = subprocess.run(["git", "rev-parse", "--verify", "HEAD^"], cwd=root,
                                capture_output=True, text=True, check=False)
        base = (parent.stdout.strip() if parent.returncode == 0 else
                subprocess.check_output(["git", "hash-object", "-t", "tree", "--stdin"],
                                        cwd=root, input=b"").decode().strip())
    output = subprocess.check_output([
        "git", "diff", "--name-only", "--diff-filter=ACMR", "-z", base, "HEAD"
    ], cwd=root)
    return base, [name for name in output.decode("utf-8").split("\0") if name]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=os.environ.get("DIFF_BASE", ""))
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args(argv)
    record = {"status": "failure", "files": [], "reason": "selection did not complete"}
    try:
        base, changed = changed_documents(ROOT, args.base)
        record = check_documents(ROOT, changed, base)
        for document in record["documents"]:
            if "error" in document:
                print(f"{document['path']}: {document['error']}")
            for finding in document["findings"]:
                print(f"{finding['path']}:{finding['line']}:{finding['col']} "
                      f"{finding['rule']}: {finding['message']} [{finding['match']}]")
        print(json.dumps(record, ensure_ascii=False, indent=2))
    except (OSError, UnicodeError, ValueError, subprocess.CalledProcessError) as error:
        record["error"] = str(error)
        print(str(error), file=sys.stderr)
    finally:
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
    return 0 if record["status"] == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
