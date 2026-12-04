"""Hosted recipe tests with fake NDK executables; no native build is claimed."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tool/build_go_toolchain_driver.sh"
FAKE_TOOL = r'''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

stripper = Path(sys.argv[0]).name == "llvm-strip"
if sys.argv[1:] == ["--version"]:
    version = os.environ.get("TOOLCHAIN_RECIPE_STRIP_VERSION" if stripper else
                             "TOOLCHAIN_RECIPE_COMPILER_VERSION", "19.0.1")
    print(("LLVM version " if stripper else "Android clang version ") + version)
    raise SystemExit(0)
with open(os.environ["TOOLCHAIN_RECIPE_LOG"], "a", encoding="utf-8") as stream:
    stream.write(json.dumps({"tool": "strip" if stripper else "compile", "args": sys.argv[1:]}) + "\n")
if stripper:
    target = Path(sys.argv[-1])
    if os.environ.get("TOOLCHAIN_RECIPE_FAIL_STRIP") == target.parent.name:
        raise SystemExit(7)
    with target.open("ab") as stream:
        stream.write(b"-stripped")
else:
    Path(sys.argv[sys.argv.index("-o") + 1]).write_bytes(b"fixture-driver")
'''


@unittest.skipUnless(sys.platform == "linux" and platform.machine() == "x86_64" and shutil.which("bash"),
                     "Linux x86_64 Bash recipe")
class ToolchainDriverBuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="qfli-driver-recipe-", dir=os.environ.get("RUNNER_TEMP"))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ndk = self.root / "ndk with spaces"
        toolchain = self.ndk / "toolchains/llvm/prebuilt/linux-x86_64"
        self.bin = toolchain / "bin"
        self.bin.mkdir(parents=True)
        (toolchain / "sysroot").mkdir()
        (toolchain / "AndroidVersion.txt").write_text("19.0.1\nbased on fixture\n", encoding="utf-8")
        (self.ndk / "source.properties").write_text("Pkg.Revision = 28.2.13676358\n", encoding="utf-8")
        for name in ("clang++", "llvm-strip"):
            target = self.bin / name
            target.write_text(FAKE_TOOL, encoding="utf-8")
            target.chmod(0o755)
        self.output = self.root / "result with spaces"
        self.log = self.root / "calls.jsonl"
        self.env = dict(os.environ, GITHUB_ACTIONS="true", RUNNER_ENVIRONMENT="github-hosted",
                        TOOLCHAIN_RECIPE_LOG=str(self.log))

    def invoke(self) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(SCRIPT), "--ndk", str(self.ndk),
                               "--output-dir", str(self.output)], env=self.env,
                              capture_output=True, text=True, timeout=30)

    def test_two_production_pies_and_final_stripped_inventory(self) -> None:
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([call["tool"] for call in calls], ["compile", "strip", "compile", "strip"])
        for call, target in zip(calls[::2], ("aarch64-linux-android29", "x86_64-linux-android29")):
            args = call["args"]
            for flag in (f"--target={target}", "-std=c++17", "-O2", "-fPIE", "-pie",
                         "-stdlib=libc++", "-static-libstdc++", "-ldl",
                         "-Wl,-z,max-page-size=16384", "-Wl,-z,common-page-size=16384"):
                self.assertIn(flag, args)
            self.assertEqual([Path(arg).name for arg in args if arg.endswith(".cpp")],
                             ["driver.cpp", "request.cpp", "event_stream.cpp", "process_supervisor.cpp"])
        digest = hashlib.sha256(b"fixture-driver-stripped").hexdigest()
        self.assertEqual((self.output / "SHA256SUMS").read_text(encoding="utf-8"),
                         "".join(f"{digest}  {abi}/libqfli_toolchain.so\n" for abi in ("arm64-v8a", "x86_64")))

    def test_wrong_ndk_rejects_before_output(self) -> None:
        (self.ndk / "source.properties").write_text("Pkg.Revision = 27.0.0\n", encoding="utf-8")
        self.assertNotEqual(self.invoke().returncode, 0)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.log.exists())

    def test_crlf_version_record_is_accepted(self) -> None:
        (self.bin.parent / "AndroidVersion.txt").write_bytes(b"19.0.1\r\nbased on fixture\r\n")
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.output / "SHA256SUMS").is_file())

    def test_version_mismatch_rejects_before_output(self) -> None:
        (self.bin.parent / "AndroidVersion.txt").write_text("20.0.0\n", encoding="utf-8")
        self.assertNotEqual(self.invoke().returncode, 0)
        self.assertFalse(self.output.exists())

    def test_external_compiler_link_rejected(self) -> None:
        compiler = self.bin / "clang++"
        external = self.root / "external-compiler"
        compiler.rename(external)
        compiler.symlink_to(external)
        self.assertNotEqual(self.invoke().returncode, 0)
        self.assertFalse(self.output.exists())

    def test_version_prefix_does_not_accept_a_longer_patch_token(self) -> None:
        for key in ("TOOLCHAIN_RECIPE_COMPILER_VERSION", "TOOLCHAIN_RECIPE_STRIP_VERSION"):
            with self.subTest(tool=key):
                self.env[key] = "19.0.10"
                self.assertNotEqual(self.invoke().returncode, 0)
                self.assertFalse(self.output.exists())
                self.assertFalse(self.log.exists())
                del self.env[key]

    def test_strip_failure_leaves_no_completion_inventory(self) -> None:
        self.env["TOOLCHAIN_RECIPE_FAIL_STRIP"] = "x86_64"
        self.assertNotEqual(self.invoke().returncode, 0)
        self.assertFalse((self.output / "SHA256SUMS").exists())

    def test_existing_output_and_nonhosted_context_rejected(self) -> None:
        self.output.mkdir()
        self.assertNotEqual(self.invoke().returncode, 0)
        self.assertFalse(self.log.exists())
        self.output = self.root / "nonhosted-output"
        self.env["RUNNER_ENVIRONMENT"] = "self-hosted"
        self.assertNotEqual(self.invoke().returncode, 0)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
