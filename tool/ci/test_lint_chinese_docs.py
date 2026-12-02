"""Hosted regressions for exact approved text and authored Chinese style scope."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import lint_chinese_docs as docs


class ChineseDocumentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.write("AGENTS.md", "# Guidance\n\n打开文档。\n\n" + docs.APPROVED_COLLABORATION)

    def write(self, name: str, text: str) -> None:
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def test_masks_only_the_exact_approved_block_and_records_its_digest(self) -> None:
        text = "先读文档。\n" + docs.APPROVED_COLLABORATION + "\n读取日志。\n"
        masked, record = docs.verify_approved_collaboration(text)
        self.assertEqual(masked.splitlines()[0], "先读文档。")
        self.assertEqual(masked.splitlines()[-1], "读取日志。")
        self.assertEqual(len(masked.splitlines()), len(text.splitlines()))
        start = record["startLine"] - 1
        end = record["endLine"]
        self.assertTrue(all(not line.strip() for line in masked.splitlines()[start:end]))
        self.assertEqual(record["sha256"], hashlib.sha256(
            docs.APPROVED_COLLABORATION.encode("utf-8")).hexdigest())
        self.assertEqual(record["sha256"], docs.APPROVED_SHA256)

    def test_changed_verbatim_rule_fails_even_when_it_is_clean_style(self) -> None:
        original = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        self.write("AGENTS.md", original.replace("每次推送后修到 CI 全绿再汇报。", "每次推送后汇报。"))
        result = docs.check_documents(self.root, [], "base")
        self.assertEqual(result["status"], "failure")
        self.assertIn("text/digest differs", result["documents"][0]["error"])

    def test_editing_the_quotation_constant_cannot_redefine_approved_text(self) -> None:
        changed = docs.APPROVED_COLLABORATION.replace(
            "每次推送后修到 CI 全绿再汇报。", "每次推送后汇报。")
        with patch.object(docs, "APPROVED_COLLABORATION", changed):
            with self.assertRaisesRegex(ValueError, "text/digest differs"):
                docs.verify_approved_collaboration(changed)

    def test_missing_heading_or_duplicate_block_fails(self) -> None:
        for text in ("打开文档。\n", docs.APPROVED_COLLABORATION * 2):
            with self.subTest(text=text[:30]):
                with self.assertRaisesRegex(ValueError, "exactly one"):
                    docs.verify_approved_collaboration(text)

    def test_added_or_removed_whitespace_in_the_verbatim_block_fails(self) -> None:
        for changed in (docs.APPROVED_COLLABORATION.replace("\n\n", "\n", 1),
                        docs.APPROVED_COLLABORATION.replace("- 回答", "-  回答", 1),
                        docs.APPROVED_COLLABORATION.rstrip("\n")):
            with self.subTest(changed=changed[:50]):
                with self.assertRaises(ValueError):
                    docs.verify_approved_collaboration(changed)

    def test_crlf_transport_preserves_the_same_text_identity(self) -> None:
        _, record = docs.verify_approved_collaboration(
            docs.APPROVED_COLLABORATION.replace("\n", "\r\n"))
        self.assertEqual(record["sha256"], docs.APPROVED_SHA256)

    def test_authored_violation_before_the_block_fails_at_its_real_line(self) -> None:
        self.write("AGENTS.md", "# Guidance\n\n先读；再写。\n\n" + docs.APPROVED_COLLABORATION)
        result = docs.lint_document(self.root, "AGENTS.md")
        self.assertEqual(result["status"], "failure")
        self.assertTrue(any(item["rule"] == "semicolon" and item["line"] == 3
                            for item in result["findings"]))

    def test_authored_violation_after_the_block_is_not_masked(self) -> None:
        text = docs.APPROVED_COLLABORATION + "\n这是强大的工具。\n"
        self.write("AGENTS.md", text)
        result = docs.lint_document(self.root, "AGENTS.md")
        self.assertEqual(result["status"], "failure")
        self.assertTrue(any(item["rule"] == "marketing-adjective"
                            and item["line"] == len(text.splitlines())
                            and item["col"] == 3
                            for item in result["findings"]))

    def test_normal_chinese_document_violations_still_fail(self) -> None:
        self.write("docs/guide.md", "先读；再写。这是强大的工具。\n")
        result = docs.check_documents(self.root, ["docs/guide.md"], "base")
        self.assertEqual(result["status"], "failure")
        guide = next(item for item in result["documents"] if item["path"] == "docs/guide.md")
        self.assertEqual({item["rule"] for item in guide["findings"]},
                         {"semicolon", "marketing-adjective"})

    def test_other_documents_cannot_borrow_the_agents_verbatim_exception(self) -> None:
        self.write("docs/guide.md", docs.APPROVED_COLLABORATION)
        result = docs.lint_document(self.root, "docs/guide.md")
        self.assertEqual(result["status"], "failure")
        self.assertNotIn("verifiedVerbatimBlock", result)

    def test_english_semicolon_is_not_a_chinese_style_violation(self) -> None:
        self.write("docs/guide.md", "English prose; two clauses.\n\n读取文档。\n")
        result = docs.lint_document(self.root, "docs/guide.md")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["findings"], [])

    def test_mixed_chinese_english_semicolon_still_fails(self) -> None:
        self.write("docs/guide.md", "读取文档; then review.\n")
        result = docs.lint_document(self.root, "docs/guide.md")
        self.assertEqual(result["status"], "failure")
        self.assertEqual(result["findings"][0]["rule"], "semicolon")

    def test_fenced_examples_and_inline_quoted_words_keep_existing_behavior(self) -> None:
        self.write("docs/guide.md", "引用 `强大` 一词。\n\n```text\n先读；再写。\n```\n读取文档。\n")
        result = docs.lint_document(self.root, "docs/guide.md")
        self.assertEqual(result["status"], "success")

    def test_synonym_rotation_and_long_sentences_remain_hard_rules(self) -> None:
        self.write("docs/guide.md", "用户打开文档。客户关闭文档。\n" + "读取文档" * 12 + "。\n")
        result = docs.lint_document(self.root, "docs/guide.md")
        self.assertEqual(result["status"], "failure")
        self.assertIn("synonym-rotation", {item["rule"] for item in result["findings"]})
        self.assertIn("long-sentence", {item["rule"] for item in result["findings"]})

    def test_all_default_hard_rules_keep_zero_tolerance(self) -> None:
        self.write("docs/guide.md", "先读；再写。\n对文档进行分析。\n"
                   "需要注意的是，这是强大的工具。\n用户打开文档。客户关闭文档。\n"
                   + "读取文档" * 12 + "。\n")
        result = docs.lint_document(self.root, "docs/guide.md")
        self.assertEqual(result["status"], "failure")
        self.assertEqual({item["rule"] for item in result["findings"]
                          if item["severity"] == docs.LINTER.HARD},
                         {"semicolon", "long-sentence", "nominalization",
                          "marketing-adjective", "empty-phrase", "synonym-rotation"})

    def test_both_chinese_readmes_are_selected_without_changes_and_root_is_english(self) -> None:
        for name in docs.CHINESE_READMES:
            self.write(name, "读取文档。\n")
        self.write("README.md", "# English\n\n[简体中文](docs/README.zh-CN.md)\n")
        self.assertEqual(docs.select_documents(self.root, ["README.md"]),
                         ["AGENTS.md", *docs.CHINESE_READMES])
        result = docs.check_documents(self.root, ["README.md"], "base")
        self.assertEqual(result["englishDocuments"], ["README.md"])
        self.assertEqual(result["absentChineseReadmes"], [])

    def test_missing_readmes_are_reported_without_requiring_unmerged_files(self) -> None:
        result = docs.check_documents(self.root, [], "base")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["absentChineseReadmes"], list(docs.CHINESE_READMES))

    def test_other_changed_cjk_paths_remain_selected(self) -> None:
        self.write("docs/renamed.adoc", "读取文档。\n")
        self.write("docs/English.md", "English prose; only.\n")
        selected = docs.select_documents(self.root, ["docs/renamed.adoc", "docs/English.md"])
        self.assertEqual(selected, ["AGENTS.md", "docs/renamed.adoc"])

    def test_changed_path_query_keeps_added_copied_modified_and_renamed_files(self) -> None:
        with patch.object(docs.subprocess, "check_output", return_value=b"docs/renamed.md\0") as query:
            base, changed = docs.changed_documents(self.root, "base")
        self.assertEqual(base, "base")
        self.assertEqual(changed, ["docs/renamed.md"])
        self.assertIn("--diff-filter=ACMR", query.call_args.args[0])

    def test_command_fails_and_records_evidence_for_authored_violations(self) -> None:
        self.write("docs/guide.md", "先读；再写。\n")
        evidence = self.root / "evidence/outcomes.json"
        with patch.object(docs, "ROOT", self.root), patch.object(
                docs, "changed_documents", return_value=("base", ["docs/guide.md"])), redirect_stdout(io.StringIO()):
            code = docs.main(["--evidence", str(evidence)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(evidence.read_text(encoding="utf-8"))["status"], "failure")

    def test_selection_errors_cannot_produce_success(self) -> None:
        evidence = self.root / "outcomes.json"
        with patch.object(docs, "changed_documents", side_effect=ValueError("selection failed")), \
                redirect_stderr(io.StringIO()):
            code = docs.main(["--evidence", str(evidence)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(evidence.read_text(encoding="utf-8"))["error"], "selection failed")

    def test_quality_keeps_full_semantic_policy_scan_before_style_wrapper(self) -> None:
        quality = (docs.ROOT / ".github/workflows/quality.yml").read_text(encoding="utf-8")
        self.assertIn("python tool/ci/cloud_policy.py check", quality)
        self.assertIn("python tool/ci/lint_chinese_docs.py", quality)
        self.assertIn("python -m unittest discover -s tool/ci -p 'test_*.py'", quality)


if __name__ == "__main__":
    unittest.main()
