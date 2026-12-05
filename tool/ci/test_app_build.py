"""Regression tests for package rejection and non-destructive CI boundaries."""
from __future__ import annotations

import argparse
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shlex
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import app_build as ci
import collect_native as collector

EXPORTS = sorted(ci.SYMBOLS)


def make_elf(machine, *, wide=True, alignment=16384, symbols=(), imported=(), kind=3) -> bytes:
    """Create a minimal shared object: one LOAD segment and a dynamic symbol table."""
    names = b"\0"
    entries = [(0, 0, 0)]
    for group, section in ((symbols, 1), (imported, 0)):
        for symbol in group:
            entries.append((len(names), 0x12, section))
            names += symbol.encode() + b"\0"
    header_size, program_size, section_size = (64, 56, 64) if wide else (52, 32, 40)
    table = b"".join(struct.pack("<IBBHQQ", name, info, 0, section, 0, 0) if wide
                     else struct.pack("<IIIBBH", name, 0, 0, info, 0, section)
                     for name, info, section in entries)
    names_offset = header_size + program_size
    table_offset = names_offset + len(names)
    sections_offset = table_offset + len(table)
    data = bytearray(sections_offset + 3 * section_size)
    data[:6] = b"\x7fELF" + bytes([2 if wide else 1, 1])
    struct.pack_into("<HH", data, 16, kind, machine)
    struct.pack_into("<QQ" if wide else "<II", data, 32 if wide else 28, header_size, sections_offset)
    struct.pack_into("<HHHH", data, 54 if wide else 42, program_size, 1, section_size, 3)
    if wide:
        struct.pack_into("<IIQQQQQQ", data, header_size, 1, 5, 0, 0, 0,
                         sections_offset, sections_offset, alignment)
    else:
        struct.pack_into("<IIIIIIII", data, header_size, 1, 0, 0, 0,
                         sections_offset, sections_offset, 5, alignment)
    data[names_offset:table_offset] = names
    data[table_offset:sections_offset] = table
    for index, (kind_, start, size, link, entry) in enumerate((
            (0, 0, 0, 0, 0),
            (11, table_offset, len(table), 2, len(table) // len(entries)),
            (3, names_offset, len(names), 0, 0))):
        offset = sections_offset + index * section_size
        struct.pack_into("<I", data, offset + 4, kind_)
        struct.pack_into("<QQI" if wide else "<III", data, offset + (24 if wide else 16), start, size, link)
        struct.pack_into("<Q" if wide else "<I", data, offset + (56 if wide else 36), entry)
    return bytes(data)


def make_pe(*, exports=(), imports=(), machine=0x8664) -> bytes:
    """Create a minimal PE32+ image with one section holding both directories."""
    section = bytearray(40)
    struct.pack_into("<I", section, 24, len(exports))
    struct.pack_into("<I", section, 32, 0x1000 + 40)
    pointers, strings = bytearray(), bytearray()
    for name in exports:
        pointers += struct.pack("<I", 0x1000 + 40 + 4 * len(exports) + len(strings))
        strings += name.encode() + b"\0"
    section += pointers + strings
    import_table = len(section)
    descriptors, strings = bytearray(20 * (len(imports) + 1)), bytearray()
    for index, name in enumerate(imports):
        struct.pack_into("<I", descriptors, 20 * index + 12,
                         0x1000 + import_table + len(descriptors) + len(strings))
        strings += name.encode() + b"\0"
    section += descriptors + strings
    data = bytearray(0x400) + section
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<HH", data, 0x84, machine, 1)
    struct.pack_into("<H", data, 0x94, 240)
    optional = 0x98
    struct.pack_into("<H", data, optional, 0x20B)
    struct.pack_into("<I", data, optional + 108, 16)
    struct.pack_into("<II", data, optional + 112, 0x1000 if exports else 0, 40)
    struct.pack_into("<II", data, optional + 120, 0x1000 + import_table if imports else 0, len(descriptors))
    struct.pack_into("<IIII", data, optional + 240 + 8, len(section), 0x1000, len(section), 0x400)
    return bytes(data)


def write_mobile_package(path: Path, prefix: str, abi: str, *, runtime=None,
                         bundle_name=ci.OHOS_BUNDLE_NAME, module_type="entry", assets=None) -> bytes:
    wide = abi != "armeabi-v7a"
    if runtime is None:
        runtime = make_elf(ci.MACHINES[abi], wide=wide, symbols=EXPORTS)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for library in ("libflutter.so", "libapp.so"):
            archive.writestr(f"{prefix}{abi}/{library}", make_elf(ci.MACHINES[abi], wide=wide))
        archive.writestr(f"{prefix}{abi}/{ci.RUNTIME_LIBRARY}", runtime)
        if prefix == "lib/":
            archive.writestr("AndroidManifest.xml", b"manifest")
        else:
            archive.writestr("module.json", json.dumps({"app": {"bundleName": bundle_name},
                                                       "module": {"name": "entry", "type": module_type}}))
        for name, data in (assets or {}).items():
            archive.writestr("resources/rawfile/flutter_assets/" + name, data)
    return runtime


def write_ohos_app(path: Path, hap: Path, *, entries=("entry-default-unsigned.hap",),
                   pack_info=False, outer_pack_info=None, include_outer_pack_info=True,
                   duplicate_outer_pack_info=False) -> None:
    data = hap.read_bytes()
    if pack_info:
        stream = BytesIO(data)
        with zipfile.ZipFile(stream, "a") as archive:
            archive.writestr("pack.info", json.dumps({"summary": {"app": {"bundleName": ci.OHOS_BUNDLE_NAME}}}))
        data = stream.getvalue()
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        if include_outer_pack_info:
            value = (outer_pack_info if outer_pack_info is not None else
                     {"summary": {"app": {"bundleName": ci.OHOS_BUNDLE_NAME}}})
            pack_info_data = value if isinstance(value, bytes) else json.dumps(value)
            archive.writestr("pack.info", pack_info_data)
            if duplicate_outer_pack_info:
                archive.writestr("pack.info", pack_info_data)
        for name in entries:
            archive.writestr(name, data)


def write_windows_bundle(root: Path, *, imports=("KERNEL32.dll",), shipped=()) -> Path:
    bundle = root / ci.BUNDLES["windows"]
    (bundle / "data").mkdir(parents=True)
    for name in ("qfli_go.exe", "flutter_windows.dll", *shipped):
        (bundle / name).write_bytes(make_pe())
    (bundle / "qfli_go_runtime.dll").write_bytes(make_pe(exports=EXPORTS, imports=imports))
    (bundle / "data/app.so").write_bytes(make_elf(62))
    (bundle / "data/icudtl.dat").write_bytes(b"icu")
    return bundle


def write_linux_bundle(root: Path, *, symbols=EXPORTS) -> Path:
    bundle = root / ci.BUNDLES["linux"]
    for name in ("lib", "data"):
        (bundle / name).mkdir(parents=True)
    (bundle / "qfli_go").write_bytes(b"\x7fELF fixture executable")
    for name in ("libflutter_linux_gtk.so", "libapp.so"):
        (bundle / "lib" / name).write_bytes(make_elf(62))
    (bundle / "lib" / ci.RUNTIME_LIBRARY).write_bytes(make_elf(62, symbols=symbols))
    (bundle / "data/icudtl.dat").write_bytes(b"icu")
    return bundle


def write_apple_bundle(root: Path, platform_name: str) -> Path:
    bundle = root / ci.BUNDLES[platform_name]
    macos = platform_name == "macos"
    contents = bundle / "Contents" if macos else bundle
    executable = "QFLIGoShift" if macos else "Runner"
    files = [("MacOS/" if macos else "") + executable, "Frameworks/App.framework/App",
             "Frameworks/FlutterMacOS.framework/FlutterMacOS" if macos
             else "Frameworks/Flutter.framework/Flutter"]
    if macos:
        files.append("Frameworks/libqfli_go_runtime.dylib")
    for name in files:
        path = contents / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture Mach-O")
    (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": executable}))
    return bundle


def apple_tools(arch: str, *, symbols=EXPORTS, signed=True):
    """Stand in for lipo, nm, codesign and zip on a runner without Xcode."""
    def tool(command, log, **kwargs):
        if command[0] == "lipo":
            return arch + "\n"
        if command[0] == "nm":
            return "".join(f"0000000000001000 T _{symbol}\n" for symbol in symbols)
        if command[:2] == ["codesign", "--verify"] and not signed:
            raise RuntimeError("App.framework is not signed at all")
        if command[0] == "zip":
            payload = Path(kwargs["cwd"]) / "Payload/Runner.app/Runner"
            Path(command[2]).write_bytes(b"ipa:" + payload.read_bytes())
        return "valid on disk\n"
    return tool


def native_manifest(root: Path, platform_name: str) -> dict:
    """Create an already-validated consumption receipt for package-only tests."""
    record = {"sourceSha": "0" * 40, "platform": platform_name,
              "runId": os.environ.get("GITHUB_RUN_ID"),
              "runAttempt": os.environ.get("GITHUB_RUN_ATTEMPT")}
    if platform_name in ("windows", "linux"):
        name = "qfli_go_runtime.dll" if platform_name == "windows" else ci.RUNTIME_LIBRARY
        packaged = root / ci.BUNDLES[platform_name] / (name if platform_name == "windows" else "lib/" + name)
        data = (packaged.read_bytes() if packaged.is_file() else
                make_pe(exports=EXPORTS) if platform_name == "windows" else make_elf(62, symbols=EXPORTS))
        artifact = root / "build/native-artifacts" / platform_name / name
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_bytes(data)
        record.update(artifactPath=artifact.relative_to(root).as_posix(), librarySha256=ci.digest(artifact))
    else:
        abis = ci.ANDROID_ABIS if platform_name == "android" else ("arm64-v8a", "x86_64")
        record["files"] = []
        for abi in abis:
            data = make_elf(ci.MACHINES[abi], wide=abi != "armeabi-v7a", symbols=EXPORTS)
            path = root / ci.MOBILE_RUNTIME_DIRS[platform_name] / abi / ci.RUNTIME_LIBRARY
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            record["files"].append({"path": f"{abi}/{ci.RUNTIME_LIBRARY}", "bytes": len(data),
                                    "sha256": ci.digest(path), "loadSha256": ci.elf_load_digest(data)})
    return {"sourceCommit": "0" * 40, "nativeRuntime": record}


class ApplicationPackageTests(unittest.TestCase):
    def setUp(self):
        # Keep the suite hermetic when a workflow job runs it with job variables set.
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for name in ("GITHUB_ACTIONS", "GITHUB_ENV", "GITHUB_PATH", "GITHUB_STEP_SUMMARY",
                     "QFLI_GO_EXECUTABLE", "QFLI_GO_CC", "CGO_LDFLAGS", "MSYS2_LOCATION",
                     "QFLI_PLATFORM", "QFLI_ARCH", "QFLI_FLUTTER_ROOT",
                     "QFLI_GO_RUNTIME_ARTIFACT", "QFLI_NATIVE_ARTIFACT_DIR",
                     "QFLI_NATIVE_ARTIFACT_RUN_ID", "QFLI_NATIVE_ARTIFACT_RUN_ATTEMPT",
                     "QFLI_NATIVE_ARTIFACT_RUN_URL"):
            os.environ.pop(name, None)
        os.environ.update(GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="2")

    def arguments(self, root: Path, platform_name: str, arch: str, **extra) -> argparse.Namespace:
        output = root / "artifact"
        (output / "reports").mkdir(parents=True, exist_ok=True)
        return argparse.Namespace(platform=platform_name, arch=arch, output=output,
                                  flutter_root=root / "sdk", **extra)

    def test_failed_command_annotation_escapes_workflow_data(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "build.log"

            def failed(*args, **kwargs):
                kwargs["stdout"].write("Compiler failed at 50%\n::warning::literal source\n")
                return subprocess.CompletedProcess(args[0], 7)

            with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
                with patch.object(ci.subprocess, "run", side_effect=failed), patch("builtins.print") as printed:
                    with self.assertRaisesRegex(RuntimeError, "Command failed \\(7\\)"):
                        ci.run(["fixture-compiler"], log)
            annotations = [call.args[0] for call in printed.call_args_list
                           if call.args[0].startswith("::error::")]
            self.assertEqual(len(annotations), 1)
            self.assertIn("Compiler failed at 50%25%0A::warning::literal source%0A", annotations[0])
            self.assertNotIn("\n", annotations[0])
            self.assertIn("Compiler failed", log.read_text(encoding="utf-8"))

    def test_failure_annotation_redacts_before_truncation_and_stays_bounded(self):
        output = ("Command: fixture\n\n" + "earlier diagnostics\n" * 500
                  + "password=" + "PRIVATE_VALUE" * 500 + "\n"
                  + "Authorization: Bearer private-bearer\n"
                  + '"storePassword": "private-signing-password"\n'
                  + "https://user:private-userinfo@example.invalid/path?sig=private-signature\n"
                  + "-----" + "BEGIN PRIVATE KEY-----\nprivate-key-body\n-----END PRIVATE KEY-----\n"
                  + "final failure 100%\r\n")
        with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), patch("builtins.print") as printed:
            ci.annotate_command_failure(Path("compiler.log"), 1, output)
        annotation = printed.call_args.args[0]
        for secret in ("PRIVATE_VALUE", "private-bearer", "private-signing-password",
                       "private-userinfo", "private-signature", "private-key-body"):
            self.assertNotIn(secret, annotation)
        decoded = annotation.removeprefix("::error::").replace("%0D", "\r").replace("%0A", "\n").replace("%25", "%")
        self.assertLessEqual(len(decoded), 4100)
        self.assertTrue(annotation.endswith("final failure 100%25%0D%0A"))

    def test_successful_and_local_commands_do_not_emit_failure_annotations(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "build.log"

            def succeeded(*args, **kwargs):
                kwargs["stdout"].write("Build succeeded\n")
                return subprocess.CompletedProcess(args[0], 0)

            with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
                with patch.object(ci.subprocess, "run", side_effect=succeeded), patch("builtins.print") as printed:
                    self.assertEqual(ci.run(["fixture-compiler"], log), "Build succeeded\n")
            self.assertFalse(any(call.args[0].startswith("::error::") for call in printed.call_args_list))
            with patch("builtins.print") as printed:
                ci.annotate_command_failure(log, 1, "Local failure")
            printed.assert_not_called()

    def test_init_refusal_preserves_an_existing_successful_run(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "artifact"
            (output / "packages").mkdir(parents=True)
            (output / "packages/previous.tar.gz").write_bytes(b"previous successful package")
            (output / "manifest.json").write_bytes(b'{"status":"passed","applicationPackage":true}\n')
            (output / "SHA256SUMS").write_bytes(b"previous checksums\n")
            before = {p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()}
            argv = ["app_build.py", "init", "--platform", "android", "--arch", "universal",
                    "--output-dir", str(output)]
            with patch.object(sys, "argv", argv), patch.object(ci, "annotate_command_failure") as annotate:
                with self.assertRaisesRegex(RuntimeError, "Refusing to reuse existing application packages"):
                    ci.main()
            annotate.assert_not_called()
            after = {p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()}
            self.assertEqual(after, before)

    def test_init_manifest_states_signing_and_runtime_origin(self):
        expected = {"android": "source_matched_native_artifact",
                    "ohos": "source_matched_native_artifact",
                    "windows": "source_matched_native_artifact",
                    "linux": "source_matched_native_artifact",
                    "macos": "compiled_from_source_in_this_job",
                    "ios": "compiled_from_source_in_this_job"}
        self.assertEqual(set(expected), set(ci.SIGNING))
        for platform_name, origin in expected.items():
            with self.subTest(platform=platform_name), tempfile.TemporaryDirectory() as directory:
                args = argparse.Namespace(platform=platform_name, arch="fixture",
                                          output=Path(directory) / "artifact")
                with patch.object(ci, "git_head", return_value="0" * 40):
                    manifest = ci.initialize(args)
                self.assertEqual(manifest["goRuntime"], origin)
                self.assertEqual(manifest["signing"], ci.SIGNING[platform_name])
                self.assertEqual((manifest["status"], manifest["deviceTests"], manifest["runtimeTests"]),
                                 ("pending", "not_run", "not_run"))
                self.assertFalse(manifest["applicationPackage"])
                self.assertTrue((args.output / "reports").is_dir())

    def test_main_validation_failure_emits_sanitized_annotation(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "artifact"
            (output / "reports").mkdir(parents=True)
            manifest_path = output / "manifest.json"
            ci.write_json(manifest_path, {"status": "pending", "packages": []})
            argv = ["app_build.py", "build", "--platform", "windows", "--arch", "x86_64",
                    "--output-dir", str(output)]
            error = ValueError("Missing native runtime 50%\npassword=private-fixture-value")
            with patch.object(sys, "argv", argv), patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
                with patch.object(ci, "build", side_effect=error), patch("builtins.print") as printed:
                    with self.assertRaisesRegex(ValueError, "Missing native runtime"):
                        ci.main()
            annotations = [call.args[0] for call in printed.call_args_list
                           if call.args[0].startswith("::error::")]
            self.assertEqual(len(annotations), 1)
            self.assertIn("build-failure.txt", annotations[0])
            self.assertIn("Missing native runtime 50%25%0A", annotations[0])
            self.assertNotIn("private-fixture-value", annotations[0])
            self.assertNotIn("\n", annotations[0])
            self.assertEqual(json.loads(manifest_path.read_text())["status"], "failed")
            self.assertIn("Missing native runtime", (output / "reports/build-failure.txt").read_text())

    def test_sdk_fetch_preserves_release_tag_for_git_version_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            upstream = root / "upstream"
            sdk = root / "sdk"
            upstream.mkdir()
            sdk.mkdir()

            def git(cwd, *args):
                return subprocess.check_output(["git", *args], cwd=cwd, text=True,
                                               stderr=subprocess.STDOUT).strip()

            git(upstream, "init")
            git(upstream, "-c", "user.name=CI Test", "-c", "user.email=ci@example.invalid",
                "commit", "--allow-empty", "-m", "Create release fixture")
            git(upstream, "tag", ci.FLUTTER_TAG)
            expected = git(upstream, "rev-parse", "HEAD")
            git(sdk, "init")
            git(sdk, "remote", "add", "origin", str(upstream))
            with patch.object(ci, "FLUTTER_COMMIT", expected):
                ci.checkout_flutter_release(sdk, root / "reports")
            self.assertEqual(git(sdk, "describe", "--tags", "--exact-match"), ci.FLUTTER_TAG)
            self.assertEqual(git(sdk, "rev-parse", "refs/tags/" + ci.FLUTTER_TAG + "^{commit}"), expected)
            self.assertEqual(ci.git_head(sdk), expected)

    def test_network_commands_retry_with_one_log_per_attempt(self):
        log = Path("reports/flutter-config.log")
        failure = RuntimeError("Command failed (1); see flutter-config-1.log")
        with patch.object(ci.time, "sleep") as sleep:
            with patch.object(ci, "run", side_effect=[failure, "ready"]) as run:
                self.assertEqual(ci.run_with_retries(["flutter", "config"], log, delay=20, env={}), "ready")
            self.assertEqual([call.args[1].name for call in run.call_args_list],
                             ["flutter-config-1.log", "flutter-config-2.log"])
            self.assertEqual(run.call_args.kwargs, {"env": {}})
            sleep.assert_called_once_with(20)
            # A persistent failure still fails the job after the last attempt.
            with patch.object(ci, "run", side_effect=[failure] * 3) as run:
                with self.assertRaisesRegex(RuntimeError, "Command failed"):
                    ci.run_with_retries(["flutter", "config"], log)
            self.assertEqual(run.call_count, 3)
            self.assertEqual(sleep.call_count, 3)

    def test_sdk_version_rejects_unknown_despite_correct_revision(self):
        version = {"frameworkRevision": ci.FLUTTER_COMMIT,
                   "frameworkVersion": "0.0.0-unknown", "dartSdkVersion": "3.11.5"}
        with self.assertRaisesRegex(RuntimeError, "differs from the pinned release"):
            ci.validate_flutter_version(version)
        version["frameworkVersion"] = ci.FLUTTER_TAG
        ci.validate_flutter_version(version)

    def test_native_setup_requires_the_pinned_go_release(self):
        with tempfile.TemporaryDirectory() as directory:
            args = self.arguments(Path(directory), "macos", "x86_64")
            with patch.object(ci.shutil, "which", side_effect=lambda name: "/usr/bin/" + name):
                with patch.object(ci, "publish_environment") as publish:
                    with patch.object(ci, "run", return_value="go version go1.26.0 linux/amd64\n"):
                        with self.assertRaisesRegex(RuntimeError, "Expected Go 1.27.1"):
                            ci.setup_native(args, {})
                    publish.assert_not_called()
                    manifest = {}
                    with patch.object(ci, "run", return_value="go version go1.27.1 linux/amd64\n"):
                        ci.setup_native(args, manifest)
            publish.assert_called_once_with({"QFLI_GO_EXECUTABLE": "/usr/bin/go"})
            self.assertEqual(manifest["goToolchain"]["version"], "go version go1.27.1 linux/amd64")
            with self.assertRaisesRegex(ValueError, "needs no Go toolchain"):
                ci.setup_native(self.arguments(Path(directory), "android", "universal"), {})

    def test_artifact_platforms_do_not_provision_a_go_compiler(self):
        for platform_name in ("windows", "linux", "android", "ohos"):
            with self.subTest(platform=platform_name), tempfile.TemporaryDirectory() as directory:
                args = self.arguments(Path(directory), platform_name, "x86_64")
                with patch.object(ci, "run") as run, patch.object(ci, "publish_environment") as publish:
                    with self.assertRaisesRegex(ValueError, "needs no Go toolchain"):
                        ci.setup_native(args, {})
                run.assert_not_called()
                publish.assert_not_called()
        workflow = (ci.ROOT / ".github/workflows/native-runtime.yml").read_text(encoding="utf-8")
        self.assertIn("CGO_LDFLAGS: -static", workflow)

    def test_validate_native_exports_the_exact_validated_desktop_library(self):
        for platform_name in ("windows", "linux"):
            with self.subTest(platform=platform_name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                args = self.arguments(root, platform_name, "x86_64")
                seed = native_manifest(root, platform_name)
                library = root / seed["nativeRuntime"]["artifactPath"]
                artifact = library.parent
                (artifact / "manifest.json").write_text("native manifest", encoding="utf-8")
                native = {"sourceSha": "0" * 40, "nativeSourceSha256": "b" * 64,
                          "platform": platform_name, "abiSet": ["x86_64"], "requiredExports": EXPORTS,
                          "sourceChecksRunURL": "https://github.com/example/project/actions/runs/123",
                          "runId": "123", "runAttempt": "2"}
                manifest = {"sourceCommit": "0" * 40}
                env_file = root / "github-env"
                with patch.object(ci, "ROOT", root), patch.object(ci, "git_head", return_value="0" * 40):
                    with patch.dict(os.environ, {"QFLI_NATIVE_ARTIFACT_DIR": str(artifact),
                                                "GITHUB_ENV": str(env_file)}):
                        with patch.object(collector, "validate_artifact", return_value=native) as validate:
                            ci.validate_native(args, manifest)
                        self.assertEqual(os.environ["QFLI_GO_RUNTIME_ARTIFACT"], str(library.resolve()))
                validate.assert_called_once_with(artifact.resolve(), platform_name, "0" * 40, ["x86_64"])
                self.assertIn("QFLI_GO_RUNTIME_ARTIFACT=" + str(library.resolve()), env_file.read_text())
                self.assertEqual(manifest["nativeRuntime"]["artifactPath"], library.relative_to(root).as_posix())
                self.assertEqual(manifest["nativeRuntime"]["librarySha256"], ci.digest(library))
                self.assertTrue((args.output / "reports/native-runtime-consumption.json").is_file())

    def test_validation_failure_never_enables_desktop_artifact_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "build/native-artifacts/linux"
            artifact.mkdir(parents=True)
            args = self.arguments(root, "linux", "x86_64")
            with patch.object(ci, "ROOT", root), patch.object(ci, "git_head", return_value="0" * 40):
                with patch.dict(os.environ, {"QFLI_NATIVE_ARTIFACT_DIR": str(artifact)}):
                    with patch.object(collector, "validate_artifact", side_effect=ValueError("wrong run")):
                        with self.assertRaisesRegex(ValueError, "wrong run"):
                            ci.validate_native(args, {})
            self.assertNotIn("QFLI_GO_RUNTIME_ARTIFACT", os.environ)
            self.assertFalse((args.output / "reports/native-runtime-consumption.json").exists())

    def test_consume_native_overwrites_mobile_staging_only_with_validated_artifacts(self):
        for platform_name in ("android", "ohos"):
            with self.subTest(platform=platform_name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                args = self.arguments(root, platform_name, "universal" if platform_name == "android" else "arm64-v8a")
                artifact = root / "build/native-artifacts" / platform_name
                artifact.mkdir(parents=True)
                (artifact / "manifest.json").write_text("manifest", encoding="utf-8")
                abis = list(ci.ANDROID_ABIS) if platform_name == "android" else ["arm64-v8a", "x86_64"]
                for abi in abis:
                    (artifact / abi).mkdir()
                    (artifact / abi / ci.RUNTIME_LIBRARY).write_bytes(
                        make_elf(ci.MACHINES[abi], wide=abi != "armeabi-v7a", symbols=EXPORTS))
                    (artifact / abi / "libqfli_go_runtime.h").write_text("header", encoding="utf-8")
                native = {"sourceSha": "0" * 40, "nativeSourceSha256": "b" * 64,
                          "platform": platform_name, "abiSet": sorted(abis), "requiredExports": EXPORTS,
                          "sourceChecksRunURL": "https://github.com/example/project/actions/runs/123",
                          "runId": "123", "runAttempt": "2"}
                manifest = {"sourceCommit": "0" * 40}
                with patch.object(ci, "ROOT", root), patch.object(ci, "git_head", return_value="0" * 40):
                    with patch.dict(os.environ, {"QFLI_NATIVE_ARTIFACT_DIR": str(artifact)}):
                        with patch.object(collector, "validate_artifact", side_effect=ValueError("tampered")):
                            with self.assertRaisesRegex(ValueError, "tampered"):
                                ci.consume_native(args, manifest)
                        self.assertFalse((root / ci.MOBILE_RUNTIME_DIRS[platform_name]).exists())
                        with patch.object(collector, "validate_artifact", return_value=native) as validate:
                            ci.consume_native(args, manifest)
                validate.assert_called_once_with(artifact, platform_name, "0" * 40, abis)
                for item in manifest["nativeRuntime"]["files"]:
                    staged = root / ci.MOBILE_RUNTIME_DIRS[platform_name] / item["path"]
                    self.assertEqual(ci.digest(staged), item["sha256"])
                self.assertEqual(len(manifest["nativeRuntime"]["files"]), len(abis) * 2)

    def test_desktop_bundle_must_match_the_validated_artifact_not_a_rebuild(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = write_linux_bundle(root)
            manifest = native_manifest(root, "linux")
            args = self.arguments(root, "linux", "x86_64")
            library = bundle / "lib" / ci.RUNTIME_LIBRARY
            original = library.read_bytes()
            with patch.object(ci, "ROOT", root):
                ci.assert_bundle_runtime_matches_artifact(bundle, args, manifest)
                self.assertTrue(manifest["nativeRuntime"]["bundledArtifactMatch"])
                library.write_bytes(original + b"separate rebuild")
                with self.assertRaisesRegex(RuntimeError, "differs from the validated"):
                    ci.assert_bundle_runtime_matches_artifact(bundle, args, manifest)
                manifest["nativeRuntime"]["sourceSha"] = "1" * 40
                with self.assertRaisesRegex(RuntimeError, "validated same-SHA"):
                    ci.assert_bundle_runtime_matches_artifact(bundle, args, manifest)

    def test_cmake_artifact_mode_stages_the_normal_target_and_preserves_source_mode(self):
        # Execute only on hosted Actions, where this suite is invoked.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            cmake = ci.ROOT / "native/go_runtime/desktop.cmake"
            if os.name == "nt":
                name = "qfli_go_runtime.dll"
            else:
                name = ci.RUNTIME_LIBRARY
            artifact = root / name
            artifact.write_bytes(b"validated fixture runtime")
            (source / "CMakeLists.txt").write_text(
                'cmake_minimum_required(VERSION 3.14)\nproject(RuntimeContract NONE)\n'
                'set(BINARY_NAME fixture)\nadd_custom_target(fixture ALL)\n'
                f'include("{cmake.as_posix()}")\n'
                'install(FILES "${QFLI_GO_RUNTIME_LIBRARY}" DESTINATION lib)\n', encoding="utf-8")
            env = os.environ.copy()
            env.update(QFLI_GO_RUNTIME_ARTIFACT=str(artifact),
                       QFLI_GO_EXECUTABLE="missing-go-must-not-run", QFLI_GO_CC="missing-cc-must-not-run")

            def configure(label, value):
                build = root / label
                env["QFLI_GO_RUNTIME_ARTIFACT"] = value
                result = subprocess.run(["cmake", "-S", str(source), "-B", str(build)], env=env,
                                        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
                return build, result

            build, result = configure("artifact", str(artifact))
            self.assertEqual(result.returncode, 0, result.stdout)
            subprocess.run(["cmake", "--build", str(build), "--config", "Release"], env=env, check=True)
            self.assertEqual((build / name).read_bytes(), artifact.read_bytes())
            destination = root / "installed"
            subprocess.run(["cmake", "--install", str(build), "--config", "Release", "--prefix", str(destination)],
                           env=env, check=True)
            self.assertEqual((destination / "lib" / name).read_bytes(), artifact.read_bytes())
            wrong = root / "wrong-library.so"
            wrong.write_bytes(b"wrong")
            empty = root / "empty" / name
            empty.parent.mkdir()
            empty.write_bytes(b"")
            for label, value in (("relative", name), ("missing", str(root / "absent" / name)),
                                 ("directory", str(root)), ("wrong", str(wrong)), ("empty", str(empty)),
                                 ("false-like", "OFF")):
                with self.subTest(label=label):
                    _, result = configure(label, value)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("QFLI_GO_RUNTIME_ARTIFACT", result.stdout)
            # Without artifact mode, retain the Go build rule instead of a copy rule.
            source_build, result = configure("source", "")
            self.assertEqual(result.returncode, 0, result.stdout)
            generated = "\n".join(path.read_text(encoding="utf-8", errors="replace")
                                  for path in source_build.rglob("*")
                                  if path.is_file() and (path.suffix in (".make", ".vcxproj")
                                                        or path.name == "build.ninja"))
            self.assertIn("-buildmode=c-shared", generated)
            self.assertIn("missing-go-must-not-run", generated)

    def test_workflows_wire_same_run_artifacts_and_immutable_app_outputs(self):
        native = (ci.ROOT / ".github/workflows/native-runtime.yml").read_text(encoding="utf-8")
        app = (ci.ROOT / ".github/workflows/app-packages.yml").read_text(encoding="utf-8")
        quality = (ci.ROOT / ".github/workflows/quality.yml").read_text(encoding="utf-8")
        for workflow in (native, app):
            self.assertIn("workflow_call:", workflow)
        self.assertIn("uses: ./.github/workflows/native-runtime.yml", app)
        workflows = (("native-runtime", native), ("app-packages", app), ("quality", quality))
        expected_groups = {}
        for role, workflow in workflows:
            self.assertIn("  pull_request:\n", workflow)
            self.assertIn("ref: ${{ github.sha }}", workflow)
            group = (role + "-${{ github.workflow }}-${{ github.event_name }}-"
                     "${{ github.event.pull_request.number || github.ref }}")
            expected_groups[role] = group
            self.assertIn("  group: " + group + "\n", workflow)
        self.assertEqual(len(set(expected_groups.values())), 3)
        self.assertNotEqual(expected_groups["native-runtime"], expected_groups["app-packages"])
        quality_gate_match = re.search(r"(?ms)^  all-success:\n(.*?)(?=^  \S|\Z)", quality)
        self.assertIsNotNone(quality_gate_match, "Quality must have an all-success job")
        quality_gate = quality_gate_match.group(1)
        self.assertIn("if: ${{ always() }}", quality_gate)
        self.assertIn("working-directory: ${{ github.workspace }}\n", quality_gate)
        self.assertIn("needs: [policy, flutter]", quality_gate)
        self.assertIn("POLICY_RESULT: ${{ needs.policy.result }}", quality_gate)
        self.assertIn("FLUTTER_RESULT: ${{ needs.flutter.result }}", quality_gate)
        self.assertIn("test \"$POLICY_RESULT\" = success", quality_gate)
        self.assertIn("test \"$FLUTTER_RESULT\" = success", quality_gate)

        self.assertIn("needs: native", app)
        self.assertIn("name: native-${{ matrix.platform }}-${{ github.sha }}", app)
        self.assertIn("app_build.py consume-native", app)
        self.assertIn("app_build.py validate-native", app)
        self.assertNotIn("tracked Go runtime", app)
        self.assertIn("name: app-${{ matrix.platform }}-${{ matrix.arch }}-${{ github.sha }}", app)
        self.assertIn("TestDebugStoppedScalarSnapshotExcludesNewCallbackEntry", native)
        self.assertIn("go test -json -race -mod=vendor -timeout=20m -run '^TestDebug'", native)
        self.assertIn("path: ${{ runner.temp }}/go-*", native)
        self.assertGreaterEqual(native.count("set -o pipefail"), 4)
        self.assertIn('collect_native.py stage --platform "$TARGET"', native)

        source_check_match = re.search(
            r"(?ms)^  toolchain-android-source-check:\n(.*?)(?=^  \S|\Z)", app)
        self.assertIsNotNone(source_check_match, "App packages must check Android toolchain sources")
        source_check = source_check_match.group(1)
        self.assertIn("needs: native", source_check)
        self.assertIn("runs-on: ubuntu-24.04", source_check)

        app_gate_match = re.search(r"(?ms)^  all-success:\n(.*?)(?=^  \S|\Z)", app)
        self.assertIsNotNone(app_gate_match, "App packages must have an all-success job")
        app_gate = app_gate_match.group(1)
        self.assertIn("needs: [native, package, toolchain-android-source-check]", app_gate)
        self.assertIn("NATIVE_RESULT: ${{ needs.native.result }}", app_gate)
        self.assertIn("PACKAGE_RESULT: ${{ needs.package.result }}", app_gate)
        self.assertIn(
            "TOOLCHAIN_RESULT: ${{ needs.toolchain-android-source-check.result }}", app_gate)
        self.assertIn('test "$NATIVE_RESULT" = success', app_gate)
        self.assertIn('test "$PACKAGE_RESULT" = success', app_gate)
        self.assertIn('test "$TOOLCHAIN_RESULT" = success', app_gate)

    def test_workflows_and_package_helper_pin_the_accepted_core_revision(self):
        accepted_core = "97cad7ed134f6f9f3f1dae00a1a4a51586b4a524"
        self.assertEqual(ci.CORE_COMMIT, accepted_core)
        for filename, variable in (("quality.yml", "CORE_REF"),
                                   ("app-packages.yml", "CORE_REVISION")):
            with self.subTest(workflow=filename):
                workflow = (ci.ROOT / ".github/workflows" / filename).read_text(encoding="utf-8")
                environment = re.search(r"(?ms)^env:\n(.*?)(?=^\S|\Z)", workflow)
                self.assertIsNotNone(environment, "The Core pin must be a workflow environment value")
                pins = re.findall(r"(?m)^  " + variable + r": ([0-9a-f]{40})$",
                                  environment.group(1))
                self.assertEqual(pins, [accepted_core])

    def test_ohos_package_syncs_and_checks_the_pinned_core_receiver_before_build(self):
        workflow = (ci.ROOT / ".github/workflows/app-packages.yml").read_text(encoding="utf-8")
        package = re.search(r"(?ms)^  package:\n(.*?)(?=^  \S|\Z)", workflow)
        self.assertIsNotNone(package, "App packages must retain the package job")
        steps = re.findall(r"(?ms)^      - name: (.*?)(?=^      - name: |\Z)",
                           package.group(1))
        script = "../qflistudio-core/tool/interop/sync_ohos_receiver.py"
        sync_steps = [(index, step) for index, step in enumerate(steps) if script in step]
        self.assertEqual(len(sync_steps), 1, "Use one official Core receiver sync/check step")
        sync_index, sync_step = sync_steps[0]
        self.assertRegex(sync_step, r"(?m)^        if: matrix.platform == 'ohos'$")
        self.assertIn("          set -euo pipefail\n", sync_step)
        self.assertNotIn("continue-on-error:", sync_step)

        prepare = [index for index, step in enumerate(steps)
                   if "../qflistudio-core/tool/ci/prepare_flutter_core.py" in step]
        build = [index for index, step in enumerate(steps)
                 if "run: python tool/ci/app_build.py build\n" in step]
        self.assertEqual(len(prepare), 1)
        self.assertEqual(len(build), 1)
        self.assertLess(prepare[0], sync_index, "Prepare Core before synchronizing its receiver")
        self.assertLess(sync_index, build[0], "Verify receiver sources before building the app")

        commands = [shlex.split(line.strip())
                    for line in re.sub(r"\\\n\s*", " ", sync_step).splitlines()
                    if script in line]
        self.assertEqual(len(commands), 2, "Synchronize once, then check the resulting source tree")
        for mode, command in zip(("--sync", "--check"), commands):
            with self.subTest(mode=mode):
                arguments = command[:command.index("|")] if "|" in command else command
                if arguments[-1:] == ["2>&1"]:
                    arguments = arguments[:-1]
                self.assertEqual(arguments[:3], ["python", "-B", script])
                arguments = arguments[3:]
                self.assertCountEqual(arguments, [mode, "--core-root", "../qflistudio-core",
                                                  "--core-ref", "$CORE_REVISION",
                                                  "--consumer-root", "ohos/entry/src/main/ets"])
                pairs = list(zip(arguments, arguments[1:]))
                self.assertIn(("--core-root", "../qflistudio-core"), pairs)
                self.assertIn(("--core-ref", "$CORE_REVISION"), pairs)
                self.assertIn(("--consumer-root", "ohos/entry/src/main/ets"), pairs)

    def test_release_descriptor_matches_the_exact_flat_mobile_upload_contract(self):
        descriptor = json.loads((ci.ROOT / ".github/release-artifacts.json").read_text(encoding="utf-8"))
        self.assertEqual(descriptor, {
            "schema": 1,
            "branch": "main",
            "android": {
                "workflow": "app-packages.yml",
                "artifact": "qfli-go-android-*",
                "files": ["*.apk"],
                "applicationId": "com.azurekiln.qfli.goshift",
            },
            "androidToolchain": {
                "workflow": "app-packages.yml",
                "artifact": "qfli-toolchain-go-android",
                "files": ["packages/qfli-toolchain-go-*-android-arm64-x64.apk"],
                "applicationId": "com.azurekiln.qfli.go.toolchain",
            },
            "ohos": {
                "workflow": "app-packages.yml",
                "artifact": "qfli-go-ohos-*",
                "bundleName": "com.azurekiln.qfli.go",
                "hap": ["*.hap"],
                "app": ["*.app"],
            },
        })
        # These root globs are consumed by central signing. Upload packages/,
        # not the surrounding evidence tree, and never publish failed packages.
        workflow = (ci.ROOT / ".github/workflows/app-packages.yml").read_text(encoding="utf-8")
        upload = workflow.split("      - name: Upload successful mobile release packages\n", 1)[1]
        upload = upload.split("\n  all-success:", 1)[0]
        self.assertIn("if: ${{ success() && (matrix.platform == 'android' || matrix.platform == 'ohos') }}", upload)
        self.assertIn("name: qfli-go-${{ matrix.platform }}-${{ github.sha }}", upload)
        self.assertIn("path: qfli_go/build/app-artifacts/app-${{ matrix.platform }}-${{ matrix.arch }}/packages/\n",
                      upload)
        self.assertIn("if-no-files-found: error", upload)

    def test_elf_exports_are_read_for_both_classes(self):
        for abi, wide in (("arm64-v8a", True), ("x86_64", True), ("armeabi-v7a", False)):
            with self.subTest(abi=abi):
                data = make_elf(ci.MACHINES[abi], wide=wide, alignment=16384 if wide else 4096,
                                symbols=EXPORTS, imported=["malloc"])
                info = ci.inspect_elf(data, abi, android=True)
                self.assertEqual(info["symbols"], EXPORTS)
                self.assertEqual(info["elfClass"], 64 if wide else 32)
                ci.require_exports(info["symbols"], "fixture")

    def test_elf_rejects_wrong_machine_alignment_and_truncation(self):
        with self.assertRaisesRegex(RuntimeError, "Wrong ELF machine 62 for arm64-v8a"):
            ci.inspect_elf(make_elf(62), "arm64-v8a")
        with self.assertRaisesRegex(RuntimeError, "Unexpected ELF class"):
            ci.inspect_elf(make_elf(183, wide=False), "arm64-v8a")
        with self.assertRaisesRegex(RuntimeError, "loadable shared library"):
            ci.inspect_elf(make_elf(183, kind=2), "arm64-v8a")
        small = make_elf(183, alignment=4096)
        with self.assertRaisesRegex(RuntimeError, "below 16 KiB"):
            ci.inspect_elf(small, "arm64-v8a", android=True)
        self.assertEqual(ci.inspect_elf(small, "arm64-v8a")["machine"], 183)
        with self.assertRaisesRegex(RuntimeError, "Truncated or malformed ELF"):
            ci.elf_info(make_elf(183, symbols=EXPORTS)[:-10])
        with self.assertRaisesRegex(RuntimeError, "Expected little-endian ELF"):
            ci.elf_info(make_pe())

    def test_runtime_artifact_fixtures_cover_every_mobile_abi(self):
        for abi in ci.ANDROID_ABIS:
            with self.subTest(abi=abi):
                data = make_elf(ci.MACHINES[abi], wide=abi != "armeabi-v7a", symbols=EXPORTS)
                info = ci.inspect_elf(data, abi, android=True)
                ci.require_exports(info["symbols"], ci.RUNTIME_LIBRARY)

    def test_runtime_export_check_names_the_missing_symbols(self):
        with self.assertRaisesRegex(RuntimeError, "Missing Go runtime exports in fixture: QfliGoDebugClose"):
            ci.require_exports([name for name in EXPORTS if name != "QfliGoDebugClose"], "fixture")

    def test_pe_exports_and_imports_are_read(self):
        info = ci.pe_info(make_pe(exports=EXPORTS, imports=["KERNEL32.dll", "libwinpthread-1.dll"]), "fixture.dll")
        self.assertEqual(info["exports"], EXPORTS)
        self.assertEqual(info["imports"], ["KERNEL32.dll", "libwinpthread-1.dll"])
        self.assertEqual(ci.pe_info(make_pe(), "empty.dll"), {"exports": [], "imports": []})
        with self.assertRaisesRegex(RuntimeError, "Not an x64 PE image: x86.dll"):
            ci.pe_info(make_pe(machine=0x14C), "x86.dll")
        with self.assertRaisesRegex(RuntimeError, "Truncated or malformed PE image"):
            ci.pe_info(make_pe(exports=EXPORTS)[:0x420], "short.dll")
        with self.assertRaisesRegex(RuntimeError, "PE image"):
            ci.pe_info(make_elf(62), "app.so")

    @unittest.skipUnless(os.name == "nt" and platform.machine().lower() in ("amd64", "x86_64"),
                         "needs an x64 Windows interpreter")
    def test_pe_parser_reads_a_real_windows_image(self):
        executable = Path(sys.executable)
        imports = ci.pe_info(executable.read_bytes(), executable.name)["imports"]
        self.assertIn("kernel32.dll", [name.lower() for name in imports])
        library = Path(sys.base_prefix) / f"python{sys.version_info.major}{sys.version_info.minor}.dll"
        if library.is_file():
            self.assertIn("Py_Initialize", ci.pe_info(library.read_bytes(), library.name)["exports"])

    def test_declared_assets_follow_the_pubspec_rules(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "pubspec.yaml").write_text(
                "name: fixture\n"
                "dependencies:\n"
                "  assets:\n"
                "    - not/an/asset.txt\n"
                "flutter:\n"
                "  uses-material-design: true\n"
                "  assets:\n"
                "    # A comment between entries.\n"
                "    - assets/icon.png\n"
                "    - 'assets/lessons/'\n"
                "  fonts:\n"
                "    - family: Fixture\n", encoding="utf-8")
            (root / "assets/lessons/nested").mkdir(parents=True)
            for name in ("icon.png", "lessons/a.json", "lessons/.hidden", "lessons/nested/b.json"):
                (root / "assets" / name).write_bytes(b"fixture")
            with patch.object(ci, "ROOT", root):
                self.assertEqual(ci.declared_assets(), ["assets/icon.png", "assets/lessons/"])
                self.assertEqual(sorted(ci.expected_assets()), ["assets/icon.png", "assets/lessons/a.json"])
        declared = ci.declared_assets()
        self.assertIn("assets/curriculum/", declared)
        assets = ci.expected_assets()
        self.assertGreater(len(assets), len(declared))
        self.assertTrue(all(path.is_file() for path in assets.values()))

    def test_packaged_assets_must_match_current_source(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "lesson.json"
            source.write_text("current", encoding="utf-8")
            with patch.object(ci, "expected_assets", return_value={"assets/lesson.json": source}):
                name = "data/flutter_assets/assets/lesson.json"
                with self.assertRaisesRegex(RuntimeError, "differs from source"):
                    ci.inspect_assets([name], lambda _: b"old")
                with self.assertRaisesRegex(RuntimeError, "Expected one packaged asset"):
                    ci.inspect_assets([], lambda _: b"current")
                receipt = ci.inspect_assets([name], lambda _: b"current")
            self.assertEqual(receipt, [{"path": name, "sha256": ci.digest(source), "sourceMatches": True}])

    def test_core_binding_requires_all_three_pinned_sibling_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "qfli_go"
            core = Path(directory) / ci.CORE_DIRECTORY
            (root / ".dart_tool").mkdir(parents=True)
            for name in ("re_editor", "xterm"):
                (core / "vendor" / name).mkdir(parents=True)
            config = root / ".dart_tool/package_config.json"
            expected = {"qfli_studio_core": core, "re_editor": core / "vendor/re_editor",
                        "xterm": core / "vendor/xterm"}

            def configure(uris):
                ci.write_json(config, {"packages": [{"name": name, "rootUri": uri}
                                                    for name, uri in uris.items()]})

            with patch.object(ci, "ROOT", root):
                relative = {name: "../../" + path.relative_to(root.parent).as_posix()
                            for name, path in expected.items()}
                configure(relative)
                self.assertTrue(all(entry["resolvesToPinnedCheckout"]
                                    for entry in ci.core_source_binding(core).values()))
                configure({name: path.resolve().as_uri() for name, path in expected.items()})
                self.assertEqual(set(ci.core_source_binding(core)), set(expected))
                for name in ("re_editor", "xterm"):
                    configure(dict(relative, **{name: f"file:///pub-cache/hosted/pub.dev/{name}-4.0.0"}))
                    with self.assertRaisesRegex(RuntimeError, name + " does not resolve to the pinned core"):
                        ci.core_source_binding(core)
                ci.write_json(config, {"packages": []})
                with self.assertRaisesRegex(RuntimeError, "does not contain qfli_studio_core"):
                    ci.core_source_binding(core)

    def test_mobile_package_rejects_missing_runtime_before_staging(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "app-arm64-v8a-release.apk"
            with zipfile.ZipFile(package, "w") as archive:
                for library in ("libflutter.so", "libapp.so"):
                    archive.writestr("lib/arm64-v8a/" + library, b"not-yet-inspected")
            with self.assertRaisesRegex(RuntimeError, "Missing arm64-v8a/libqfli_go_runtime.so"):
                ci.inspect_mobile(package, argparse.Namespace(platform="android"), ["arm64-v8a"])

    def test_mobile_package_rejects_unrequested_abi(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "app.apk"
            with zipfile.ZipFile(package, "w") as archive:
                archive.writestr("lib/x86_64/libflutter.so", b"not-yet-inspected")
            with self.assertRaisesRegex(RuntimeError, "Unexpected package ABIs"):
                ci.inspect_mobile(package, argparse.Namespace(platform="android"), ["arm64-v8a"])

    def test_mobile_package_rejects_runtime_without_exports(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "entry-default-unsigned.hap"
            write_mobile_package(package, "libs/", "arm64-v8a",
                                 runtime=make_elf(183, symbols=EXPORTS[:-1], imported=EXPORTS[-1:]))
            with patch.object(ci, "inspect_assets", return_value=[]):
                with self.assertRaisesRegex(RuntimeError, "Missing Go runtime exports"):
                    ci.inspect_mobile(package, argparse.Namespace(platform="ohos"), ["arm64-v8a"])

    def test_mobile_report_requires_artifact_provenance_and_matching_load_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "app-arm64-v8a-release.apk"
            runtime = write_mobile_package(package, "lib/", "arm64-v8a")
            manifest = native_manifest(root, "android")
            args = argparse.Namespace(platform="android")
            with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                with self.assertRaisesRegex(RuntimeError, "validated same-SHA"):
                    ci.inspect_mobile(package, args, ["arm64-v8a"])
                for content, identical in ((runtime, True), (runtime + b"debug sections", False)):
                    write_mobile_package(package, "lib/", "arm64-v8a", runtime=content)
                    report = ci.inspect_mobile(package, args, ["arm64-v8a"], manifest)
                    receipt = next(item for item in report["libraries"]
                                   if item["path"].endswith(ci.RUNTIME_LIBRARY))
                    self.assertEqual(receipt["byteIdenticalToArtifact"], identical)
                    self.assertTrue(receipt["loadSegmentsMatchArtifact"])
                tampered = bytearray(runtime)
                tampered[8] ^= 1  # Mapped bytes, without changing the ELF architecture or exports.
                write_mobile_package(package, "lib/", "arm64-v8a", runtime=bytes(tampered))
                with self.assertRaisesRegex(RuntimeError, "Packaged runtime differs"):
                    ci.inspect_mobile(package, args, ["arm64-v8a"], manifest)
                write_mobile_package(package, "lib/", "arm64-v8a", runtime=runtime)
                staged = root / ci.MOBILE_RUNTIME_DIRS["android"] / "arm64-v8a" / ci.RUNTIME_LIBRARY
                staged.write_bytes(runtime + b"changed staging")
                with self.assertRaisesRegex(RuntimeError, "Staged runtime differs"):
                    ci.inspect_mobile(package, args, ["arm64-v8a"], manifest)

    def test_android_job_stages_one_verified_package_per_abi(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for abi in ci.ANDROID_ABIS:
                write_mobile_package(root / f"build/app/outputs/flutter-apk/app-{abi}-release.apk", "lib/", abi)
            args = self.arguments(root, "android", "universal")
            manifest = native_manifest(root, "android")
            with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                with patch.object(ci, "android_build_tool", side_effect=lambda name: Path(name)):
                    with patch.object(ci, "run", return_value="") as run:
                        ci.collect(args, manifest)
            self.assertEqual(sorted(path.name for path in (args.output / "packages").iterdir()),
                             [f"qfligoshift-android-{abi}.apk" for abi in ci.ANDROID_ABIS])
            self.assertEqual([package["path"] for package in manifest["packages"]],
                             [f"packages/qfligoshift-android-{abi}.apk" for abi in ci.ANDROID_ABIS])
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual(sum(command[:4] == [Path("zipalign"), "-c", "-P", "16"] for command in commands), 3)
            self.assertEqual(sum(command[:2] == [Path("apksigner"), "verify"] for command in commands), 3)
            self.assertTrue(manifest["applicationPackage"])

    def test_android_build_tool_selects_the_newest_numeric_version(self):
        with tempfile.TemporaryDirectory() as directory:
            for version in ("9.0.0", "35.0.0", "34.0.0"):
                tool = Path(directory) / "build-tools" / version / "zipalign"
                tool.parent.mkdir(parents=True)
                tool.write_bytes(b"fixture")
            with patch.dict(os.environ, {"ANDROID_HOME": directory}):
                self.assertEqual(ci.android_build_tool("zipalign").parent.name, "35.0.0")
                with self.assertRaisesRegex(RuntimeError, "apksigner is unavailable"):
                    ci.android_build_tool("apksigner")

    def test_ohos_job_stages_hap_and_app_with_identical_or_repacked_entry(self):
        for pack_info in (False, True):
            with self.subTest(pack_info=pack_info), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                args = self.arguments(root, "ohos", "arm64-v8a")
                manifest = native_manifest(root, "ohos")
                asset = root / "assets/example.json"
                asset.parent.mkdir()
                asset.write_bytes(b'{"example":"current source"}\n')
                (root / "pubspec.yaml").write_text("flutter:\n  assets:\n    - assets/example.json\n", encoding="utf-8")
                # Flutter and Hvigor both expose the standalone module output.
                hap = root / ("ohos/entry/build/default/outputs/default/entry-default-unsigned.hap" if pack_info
                              else "build/ohos/hap/entry-default-unsigned.hap")
                write_mobile_package(hap, "libs/", "arm64-v8a", assets={"assets/example.json": asset.read_bytes()})
                app = root / "ohos/build/outputs/default/qfli-unsigned.app"
                write_ohos_app(app, hap, pack_info=pack_info)
                with patch.object(ci, "ROOT", root):
                    ci.collect(args, manifest)
                self.assertEqual([package["path"] for package in manifest["packages"]],
                                 ["packages/qfligoshift-ohos-arm64-v8a-unsigned.hap",
                                  "packages/qfligoshift-ohos-arm64-v8a-unsigned.app"])
                self.assertEqual(sorted(path.name for path in (args.output / "packages").iterdir()),
                                 ["qfligoshift-ohos-arm64-v8a-unsigned.app",
                                  "qfligoshift-ohos-arm64-v8a-unsigned.hap"])
                for receipt, source in zip(manifest["packages"], (hap, app)):
                    staged = args.output / receipt["path"]
                    self.assertEqual(staged.read_bytes(), source.read_bytes())
                    self.assertEqual(receipt["sha256"], ci.digest(source))
                    self.assertEqual(receipt["bytes"], source.stat().st_size)
                inventories = json.loads((args.output / "reports/package-inspection.json").read_text())
                standalone, application = inventories
                self.assertEqual(standalone["bundleName"], ci.OHOS_BUNDLE_NAME)
                nested = application["entryHap"]
                self.assertEqual(nested["byteIdenticalToStandalone"], not pack_info)
                self.assertEqual(nested["standaloneSha256"], ci.digest(hap))
                self.assertEqual(application["bundleName"], ci.OHOS_BUNDLE_NAME)
                self.assertEqual(application["packInfo"]["bundleName"], ci.OHOS_BUNDLE_NAME)
                self.assertEqual(application["packInfo"]["path"], "pack.info")
                self.assertEqual(nested["inspection"]["moduleType"], "entry")
                self.assertEqual(nested["inspection"]["assets"], standalone["assets"])
                self.assertTrue(nested["inspection"]["assets"][0]["sourceMatches"])
                self.assertEqual(nested["inspection"]["libraries"], standalone["libraries"])
                self.assertTrue(manifest["applicationPackage"])
                self.assertEqual(manifest["verification"], "release_compiled_and_package_inspected")

    def test_ohos_collection_requires_unsigned_hap_and_one_app(self):
        for case in ("missing-hap", "missing-app", "multiple-apps", "empty-app"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                args = self.arguments(root, "ohos", "arm64-v8a")
                manifest = native_manifest(root, "ohos")
                manifest.update(packages=[], applicationPackage=False)
                hap = root / "build/ohos/hap/entry-default-unsigned.hap"
                error = "did not produce an unsigned HAP"
                if case != "missing-hap":
                    write_mobile_package(hap, "libs/", "arm64-v8a")
                    error = "Expected one unsigned OHOS APP"
                if case == "multiple-apps":
                    for name in ("first", "second"):
                        write_ohos_app(root / f"ohos/build/outputs/default/{name}.app", hap)
                elif case == "empty-app":
                    app = root / "ohos/build/outputs/default/empty.app"
                    app.parent.mkdir(parents=True)
                    app.touch()
                    error = "Missing or empty application file"
                with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                    with self.assertRaisesRegex(RuntimeError, error):
                        ci.collect(args, manifest)
                self.assertFalse((args.output / "packages").exists())
                self.assertEqual(manifest["packages"], [])
                self.assertFalse(manifest["applicationPackage"])

    def test_ohos_app_requires_one_embedded_entry_hap(self):
        for entries in ((), ("entry.hap", "other.hap")):
            with self.subTest(entries=entries), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                args = self.arguments(root, "ohos", "arm64-v8a")
                manifest = native_manifest(root, "ohos")
                hap = root / "build/ohos/hap/entry-default-unsigned.hap"
                write_mobile_package(hap, "libs/", "arm64-v8a")
                write_ohos_app(root / "ohos/build/outputs/default/unsigned.app", hap, entries=entries)
                with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                    with self.assertRaisesRegex(RuntimeError, "Expected one embedded entry HAP"):
                        ci.collect(args, manifest)
                self.assertFalse((args.output / "packages").exists())

    def test_ohos_app_requires_valid_outer_pack_info_bundle_identity(self):
        cases = (
            ("missing", None, False, "Expected one root pack.info"),
            ("duplicate", None, True, "Expected one root pack.info"),
            ("malformed-json", b"{not json", True, "Malformed APP pack.info JSON"),
            ("invalid-encoding", b"\xff", True, "Malformed APP pack.info JSON"),
            ("null-root", b"null", True, "Malformed APP pack.info identity"),
            ("list-root", [], True, "Malformed APP pack.info identity"),
            ("list-summary", {"summary": []}, True, "Malformed APP pack.info identity"),
            ("list-app", {"summary": {"app": []}}, True, "Malformed APP pack.info identity"),
            ("numeric-bundle", {"summary": {"app": {"bundleName": 123}}}, True,
             "Malformed APP pack.info identity"),
            ("missing-summary", {"app": {"bundleName": ci.OHOS_BUNDLE_NAME}}, True,
             "Malformed APP pack.info identity"),
            ("missing-app", {"summary": {}}, True, "Malformed APP pack.info identity"),
            ("missing-bundle", {"summary": {"app": {}}}, True, "Malformed APP pack.info identity"),
            ("wrong-bundle", {"summary": {"app": {"bundleName": "other.bundle"}}}, True,
             "Unexpected APP pack.info bundleName"),
        )
        for case, pack_info, include, error in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                args = self.arguments(root, "ohos", "arm64-v8a")
                manifest = native_manifest(root, "ohos")
                manifest.update(packages=[], applicationPackage=False)
                hap = root / "build/ohos/hap/entry-default-unsigned.hap"
                write_mobile_package(hap, "libs/", "arm64-v8a")
                app = root / "ohos/build/outputs/default/unsigned.app"
                write_ohos_app(app, hap, outer_pack_info=pack_info, include_outer_pack_info=include,
                               duplicate_outer_pack_info=case == "duplicate")
                with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                    with self.assertRaisesRegex(RuntimeError, error):
                        ci.collect(args, manifest)
                self.assertFalse((args.output / "packages").exists())
                self.assertFalse(manifest["applicationPackage"])

    def test_ohos_app_rejects_nested_identity_native_and_asset_mismatches(self):
        cases = {"bundle": "Unexpected OHOS bundleName", "module": "Expected the OHOS entry module",
                 "abi": "Unexpected package ABIs", "machine": "Wrong ELF machine",
                 "exports": "Missing Go runtime exports", "runtime": "Packaged runtime differs",
                 "asset": "Packaged asset differs from source", "missing-asset": "Expected one packaged asset"}
        for case, error in cases.items():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                args = self.arguments(root, "ohos", "arm64-v8a")
                manifest = native_manifest(root, "ohos")
                manifest.update(packages=[], applicationPackage=False)
                asset = root / "assets/example.json"
                asset.parent.mkdir()
                asset.write_bytes(b'{"source":"current"}\n')
                (root / "pubspec.yaml").write_text("flutter:\n  assets:\n    - assets/example.json\n", encoding="utf-8")
                assets = {"assets/example.json": asset.read_bytes()}
                hap = root / "build/ohos/hap/entry-default-unsigned.hap"
                runtime = write_mobile_package(hap, "libs/", "arm64-v8a", assets=assets)
                nested = root / "nested.hap"
                options = {"assets": assets}
                abi = "arm64-v8a"
                if case == "bundle":
                    options["bundle_name"] = "example.wrong.bundle"
                elif case == "module":
                    options["module_type"] = "feature"
                elif case == "abi":
                    abi = "x86_64"
                elif case == "machine":
                    options["runtime"] = make_elf(62, symbols=EXPORTS)
                elif case == "exports":
                    options["runtime"] = make_elf(183, symbols=EXPORTS[:-1], imported=EXPORTS[-1:])
                elif case == "runtime":
                    changed = bytearray(runtime)
                    changed[8] ^= 1
                    options["runtime"] = bytes(changed)
                elif case == "asset":
                    options["assets"] = {"assets/example.json": b"stale asset"}
                elif case == "missing-asset":
                    options["assets"] = {}
                write_mobile_package(nested, "libs/", abi, **options)
                write_ohos_app(root / "ohos/build/outputs/default/unsigned.app", nested)
                with patch.object(ci, "ROOT", root):
                    with self.assertRaisesRegex(RuntimeError, error):
                        ci.collect(args, manifest)
                self.assertFalse((args.output / "packages").exists())
                self.assertFalse(manifest["applicationPackage"])
                self.assertEqual(manifest["packages"], [])

    def test_ohos_inspections_require_same_source_and_run_native_record(self):
        for field in ("sourceSha", "runId", "runAttempt"):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                args = self.arguments(root, "ohos", "arm64-v8a")
                manifest = native_manifest(root, "ohos")
                manifest["nativeRuntime"][field] = "mismatched"
                hap = root / "build/ohos/hap/entry-default-unsigned.hap"
                write_mobile_package(hap, "libs/", "arm64-v8a")
                app = root / "ohos/build/outputs/default/unsigned.app"
                write_ohos_app(app, hap)
                with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                    with self.assertRaisesRegex(RuntimeError, "validated same-SHA"):
                        ci.collect(args, manifest)
                    with self.assertRaisesRegex(RuntimeError, "validated same-SHA"):
                        ci.inspect_ohos_app(app, hap, args, manifest)
                self.assertFalse((args.output / "packages").exists())

    def test_ohos_copy_failure_publishes_neither_package(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = self.arguments(root, "ohos", "arm64-v8a")
            manifest = native_manifest(root, "ohos")
            manifest.update(packages=[], applicationPackage=False)
            hap = root / "build/ohos/hap/entry-default-unsigned.hap"
            write_mobile_package(hap, "libs/", "arm64-v8a")
            app = root / "ohos/build/outputs/default/unsigned.app"
            write_ohos_app(app, hap)
            copy = ci.shutil.copy2

            def fail_app(source, destination):
                if Path(source).suffix == ".app":
                    raise OSError("injected APP copy failure")
                return copy(source, destination)

            with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                with patch.object(ci.shutil, "copy2", side_effect=fail_app):
                    with self.assertRaisesRegex(OSError, "injected APP copy failure"):
                        ci.collect(args, manifest)
            self.assertFalse((args.output / "packages").exists())
            self.assertEqual(list(root.glob("app-package-*")), [])
            self.assertFalse(manifest["applicationPackage"])
            self.assertEqual(manifest["packages"], [])

    def test_windows_bundle_rejects_unshipped_toolchain_dll(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_windows_bundle(root, imports=("KERNEL32.dll", "libwinpthread-1.dll"))
            args = self.arguments(root, "windows", "x86_64")
            manifest = {"packages": [], "applicationPackage": False}
            with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                with self.assertRaisesRegex(RuntimeError, "does not ship: libwinpthread-1.dll"):
                    ci.collect(args, manifest)
            self.assertFalse((args.output / "packages").exists())
            self.assertFalse(manifest["applicationPackage"])

    def test_windows_job_stages_a_portable_zip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_windows_bundle(root, imports=("KERNEL32.dll", "libwinpthread-1.dll"),
                                 shipped=("LIBWINPTHREAD-1.DLL",))
            args = self.arguments(root, "windows", "x86_64")
            manifest = native_manifest(root, "windows")
            with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                ci.collect(args, manifest)
            package = args.output / "packages/qfligoshift-windows-x86_64.zip"
            with zipfile.ZipFile(package) as archive:
                names = archive.namelist()
            self.assertIn("qfligoshift-windows-x86_64/qfli_go.exe", names)
            self.assertIn("qfligoshift-windows-x86_64/data/app.so", names)
            self.assertTrue(all(name.startswith("qfligoshift-windows-x86_64/") for name in names))
            self.assertEqual(manifest["packages"][0]["sha256"], ci.digest(package))
            report = json.loads((args.output / "reports/package-inspection.json").read_text())[0]
            self.assertEqual(report["libraries"][0]["verification"], "pe_exports_and_imports_checked")

    def test_linux_job_stages_a_portable_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_linux_bundle(root)
            args = self.arguments(root, "linux", "x86_64")
            manifest = native_manifest(root, "linux")
            with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                ci.collect(args, manifest)
                with self.assertRaisesRegex(RuntimeError, "existing packages directory"):
                    ci.collect(args, manifest)
            with tarfile.open(args.output / "packages/qfligoshift-linux-x86_64.tar.gz") as archive:
                names = archive.getnames()
            self.assertIn("qfligoshift-linux-x86_64/qfli_go", names)
            self.assertIn("qfligoshift-linux-x86_64/lib/" + ci.RUNTIME_LIBRARY, names)
            self.assertEqual(manifest["verification"], "release_compiled_and_package_inspected")

    def test_linux_bundle_rejects_runtime_without_exports(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_linux_bundle(root, symbols=EXPORTS[:3])
            args = self.arguments(root, "linux", "x86_64")
            with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                with self.assertRaisesRegex(RuntimeError, "Missing Go runtime exports"):
                    ci.collect(args, {})
                (root / ci.BUNDLES["linux"] / "lib" / ci.RUNTIME_LIBRARY).unlink()
                with self.assertRaisesRegex(RuntimeError, "Missing or empty application file"):
                    ci.collect(args, {})
            self.assertFalse((args.output / "packages").exists())

    def test_ohos_profile_refuses_local_developer_execution(self):
        with self.assertRaisesRegex(RuntimeError, "requires a GitHub Actions checkout"):
            ci.unsigned_ohos_profile()

    def test_ohos_metadata_requires_structured_api26(self):
        for version in (26, "26"):
            ci.validate_ohos_sdk_metadata({"data": {"apiVersion": version}})
        for metadata in ({"data": {"apiVersion": 24}, "description": "API26"},
                         {"apiVersion": 26}, {"data": []}, {}, None):
            with self.subTest(metadata=metadata):
                with self.assertRaisesRegex(RuntimeError, "expected API26"):
                    ci.validate_ohos_sdk_metadata(metadata)

    def test_ohos_unsigned_profile_preserves_targets_and_unrelated_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "ohos/build-profile.json5"
            path.parent.mkdir()
            profile = {
                "app": {
                    "signingConfigs": [{"name": "fixture", "material": "synthetic-only"}],
                    "products": [
                        {"name": "default", "signingConfig": "fixture",
                         "targetSdkVersion": "6.1.1(24)", "compatibleSdkVersion": "5.1.0(18)",
                         "runtimeOS": "HarmonyOS", "buildOption": {"strictMode": True}},
                        {"name": "alternate", "compileSdkVersion": "6.1.1(24)",
                         "targetSdkVersion": "6.1.1(24)", "compatibleSdkVersion": "5.1.0(18)"},
                    ],
                    "buildModeSet": [{"name": "release"}],
                },
                "modules": [{"name": "entry", "srcPath": "./entry"}],
            }
            ci.write_json(path, profile)
            expected = json.loads(json.dumps(profile))
            expected["app"]["signingConfigs"] = []
            for product in expected["app"]["products"]:
                product.pop("signingConfig", None)
                product.pop("compileSdkVersion", None)
            # Fixtures use JSON, a JSON5 subset. Keep non-OHOS test runners free
            # of the parser installed only in the real OHOS build job.
            with patch.dict(sys.modules, {"json5": json}), patch.object(ci, "ROOT", root):
                with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
                    with patch.object(ci.subprocess, "check_output", return_value="") as status:
                        ci.unsigned_ohos_profile()
            status.assert_called_once_with(
                ["git", "status", "--porcelain", "--", "ohos/build-profile.json5"],
                cwd=root, text=True)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), expected)

    def test_ohos_profile_rejection_preserves_existing_bytes(self):
        for modified in (True, False):
            with self.subTest(modified=modified), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path = root / "ohos/build-profile.json5"
                path.parent.mkdir()
                before = (b'{"app":{"signingConfigs":[{"name":"synthetic"}],"products":['
                          b'{"targetSdkVersion":"5.1.0(18)","compatibleSdkVersion":"5.1.0(18)"}]}}\r\n')
                path.write_bytes(before)
                status = " M ohos/build-profile.json5\n" if modified else ""
                error = "modified OHOS build profile" if modified else "Unexpected OHOS SDK targets"
                with patch.dict(sys.modules, {"json5": json}), patch.object(ci, "ROOT", root):
                    with patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
                        with patch.object(ci.subprocess, "check_output", return_value=status):
                            with self.assertRaisesRegex(RuntimeError, error):
                                ci.unsigned_ohos_profile()
                self.assertEqual(path.read_bytes(), before)

    def run_build(self, root: Path, platform_name: str, arch: str, *, provision=True):
        args = self.arguments(root, platform_name, arch)
        manifest, values = {}, {}
        if provision and platform_name in ("windows", "linux", "android", "ohos"):
            manifest = native_manifest(root, platform_name)
            if platform_name in ("windows", "linux"):
                values["QFLI_GO_RUNTIME_ARTIFACT"] = str(root / manifest["nativeRuntime"]["artifactPath"])
        with patch.object(ci, "ROOT", root), patch.object(ci, "collect") as collect:
            with patch.object(ci, "git_head", side_effect=[ci.CORE_COMMIT, ci.FLUTTER_COMMIT]):
                with patch.object(ci, "core_source_binding", return_value={}):
                    with patch.object(ci, "run", return_value="") as run, patch.dict(os.environ, values):
                        try:
                            ci.build(args, manifest)
                        finally:
                            self.build_commands = [call.args[0] for call in run.call_args_list]
                            self.build_calls = run.call_args_list
        collect.assert_called_once_with(args, manifest)
        self.assertEqual(manifest["status"], "passed")
        build_call = next(call for call in run.call_args_list if "build" in call.args[0])
        return build_call.args[0], build_call.kwargs["env"]

    def test_hosted_pub_get_retains_its_lock_without_local_graph_synthesis(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = self.arguments(root, "android", "universal")
            manifest = native_manifest(root, "android")
            lock = root / "pubspec.lock"
            lock.write_bytes(b"existing path-only migration\n")

            def hosted(command, log, **kwargs):
                if command[1:] == ["pub", "get"]:
                    lock.write_bytes(b"lock generated by hosted pub get\n")
                elif command[1:3] == ["build", "apk"]:
                    lock.write_bytes(b"lock retained after release registrant resolution\n")
                return ""

            with patch.object(ci, "ROOT", root), patch.object(ci, "collect"):
                with patch.object(ci, "git_head", side_effect=[ci.CORE_COMMIT, ci.FLUTTER_COMMIT]):
                    with patch.object(ci, "core_source_binding", return_value={}), \
                            patch.object(ci, "run", side_effect=hosted):
                        ci.build(args, manifest)
            self.assertEqual((args.output / "reports/app-pubspec.lock").read_bytes(), lock.read_bytes())
            self.assertEqual(lock.read_bytes(), b"lock retained after release registrant resolution\n")

    def test_native_builds_refuse_to_start_without_the_go_toolchain(self):
        for platform_name in ci.NATIVE_BUILD_PLATFORMS:
            with self.subTest(platform=platform_name), tempfile.TemporaryDirectory() as directory:
                with self.assertRaisesRegex(RuntimeError, "run setup-native before build"):
                    self.run_build(Path(directory), platform_name, "x86_64")
                self.assertEqual(self.build_commands, [])
        for platform_name in ("windows", "linux", "android", "ohos"):
            with self.subTest(platform=platform_name), tempfile.TemporaryDirectory() as directory:
                with self.assertRaisesRegex(RuntimeError, "validated same-SHA"):
                    self.run_build(Path(directory), platform_name, "x86_64", provision=False)
                self.assertEqual(self.build_commands, [])

    def test_macos_build_requires_ad_hoc_signing_and_the_provisioned_go(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"QFLI_GO_EXECUTABLE": "/opt/go/bin/go"}):
                command, env = self.run_build(Path(directory), "macos", "x86_64")
            self.assertEqual(command[1:], ["build", "macos", "--release", "--target", "lib/main.dart", "--no-pub"])
            self.assertEqual(env["FLUTTER_XCODE_CODE_SIGNING_REQUIRED"], "YES")
            self.assertEqual(env["FLUTTER_XCODE_CODE_SIGN_IDENTITY"], "-")
            self.assertEqual(env["FLUTTER_XCODE_CODE_SIGN_STYLE"], "Manual")
            self.assertEqual(env["FLUTTER_XCODE_ARCHS"], "x86_64")
            self.assertEqual(env["FLUTTER_XCODE_MACOSX_DEPLOYMENT_TARGET"], "13.0")
            self.assertEqual(env["FLUTTER_XCODE_QFLI_GO_EXECUTABLE"], "/opt/go/bin/go")

    def test_platform_build_commands_match_the_package_contract(self):
        with patch.dict(os.environ, {"QFLI_GO_EXECUTABLE": "/opt/go/bin/go"}):
            with tempfile.TemporaryDirectory() as directory:
                command, env = self.run_build(Path(directory), "windows", "x86_64")
                self.assertEqual(command[2], "windows")
                self.assertTrue(env["QFLI_GO_RUNTIME_ARTIFACT"].endswith("qfli_go_runtime.dll"))
                self.assertNotIn("QFLI_GO_CC", env)
                self.assertNotIn("FLUTTER_XCODE_QFLI_GO_EXECUTABLE", env)
            with tempfile.TemporaryDirectory() as directory:
                command, env = self.run_build(Path(directory), "ios", "arm64")
                self.assertEqual(command[2:], ["ios", "--release", "--target", "lib/main.dart",
                                               "--no-pub", "--no-codesign"])
                self.assertEqual(env["FLUTTER_XCODE_QFLI_GO_EXECUTABLE"], "/opt/go/bin/go")
                self.assertNotIn("FLUTTER_XCODE_CODE_SIGN_IDENTITY", env)
        with tempfile.TemporaryDirectory() as directory:
            command, _ = self.run_build(Path(directory), "android", "universal")
            # Release Gradle omits dev-only plugins. The build must regenerate the
            # plugin registrant, which --no-pub prevents.
            self.assertEqual(command[2:], ["apk", "--release", "--target", "lib/main.dart",
                                           "--split-per-abi"])

    def test_ohos_build_assembles_release_app_after_unsigned_flutter_hap(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(ci, "unsigned_ohos_profile") as profile:
                command, env = self.run_build(root, "ohos", "arm64-v8a")
            profile.assert_called_once_with()
            self.assertEqual(command[2:], ["hap", "--release", "--target", "lib/main.dart", "--no-pub",
                                           "--no-codesign", "--target-platform", "ohos-arm64"])
            app = next(call for call in self.build_calls if call.args[0][0] == "hvigorw")
            self.assertEqual(app.args[0], ["hvigorw", "assembleApp", "--mode", "project", "-p", "product=default",
                                          "-p", "buildMode=release", "--no-daemon"])
            self.assertLess(self.build_commands.index(command), self.build_commands.index(app.args[0]))
            self.assertEqual(app.args[1], root / "artifact/reports/build-app.log")
            self.assertEqual(app.kwargs, {"cwd": root / "ohos", "env": env})

    def test_ohos_assemble_app_failure_prevents_collection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = self.arguments(root, "ohos", "arm64-v8a")
            manifest = native_manifest(root, "ohos")

            def hosted(command, log, **kwargs):
                if command[0] == "hvigorw":
                    raise RuntimeError("assembleApp failed")
                return ""

            with patch.object(ci, "ROOT", root), patch.object(ci, "unsigned_ohos_profile"):
                with patch.object(ci, "git_head", side_effect=[ci.CORE_COMMIT, ci.FLUTTER_COMMIT]):
                    with patch.object(ci, "core_source_binding", return_value={}):
                        with patch.object(ci, "collect") as collect, patch.object(ci, "run", side_effect=hosted):
                            with self.assertRaisesRegex(RuntimeError, "assembleApp failed"):
                                ci.build(args, manifest)
            collect.assert_not_called()
            self.assertFalse((args.output / "packages").exists())
            self.assertNotEqual(manifest.get("status"), "passed")

    def test_macos_package_requires_deep_signature_verification(self):
        for signed in (False, True):
            with self.subTest(signed=signed), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                bundle = write_apple_bundle(root, "macos")
                args = self.arguments(root, "macos", "x86_64")
                manifest = {"packages": [], "applicationPackage": False}
                with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                    with patch.object(ci, "run", side_effect=apple_tools("x86_64", signed=signed)) as run:
                        if signed:
                            ci.collect(args, manifest)
                        else:
                            with self.assertRaisesRegex(RuntimeError, "not signed at all"):
                                ci.collect(args, manifest)
                verify = next(call for call in run.call_args_list
                              if call.args[0][:2] == ["codesign", "--verify"])
                self.assertEqual(verify.args[0], ["codesign", "--verify", "--deep", "--strict",
                                                "--verbose=2", bundle])
                self.assertEqual(verify.args[1], args.output / "reports/codesign-verification.log")
                self.assertEqual((args.output / "packages").exists(), signed)
                self.assertEqual(manifest["applicationPackage"], signed)
                if signed:
                    report = json.loads((args.output / "reports/package-inspection.json").read_text())[0]
                    self.assertEqual(report["signingVerification"],
                                     "deep_strict_verification_passed_not_notarized")
                    with tarfile.open(args.output / "packages/qfligoshift-macos-x86_64.tar.gz") as archive:
                        self.assertIn("QFLIGoShift.app/Contents/Frameworks/libqfli_go_runtime.dylib",
                                      archive.getnames())

    def test_apple_bundle_rejects_foreign_architecture_and_missing_exports(self):
        for arch, symbols, error in (("arm64", EXPORTS, "framework does not support x86_64"),
                                     ("x86_64 arm64", EXPORTS, "Unexpected Runner architectures"),
                                     ("x86_64", EXPORTS[1:], "Missing Go runtime exports")):
            with self.subTest(error=error, arch=arch), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                write_apple_bundle(root, "macos")
                args = self.arguments(root, "macos", "x86_64")
                with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                    with patch.object(ci, "run", side_effect=apple_tools(arch, symbols=symbols)):
                        with self.assertRaisesRegex(RuntimeError, error):
                            ci.collect(args, {})
                self.assertFalse((args.output / "packages").exists())

    def test_ios_job_checks_the_runner_executable_and_stages_an_unsigned_ipa(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = write_apple_bundle(root, "ios")
            args = self.arguments(root, "ios", "arm64")
            manifest = {}
            with patch.object(ci, "ROOT", root), patch.object(ci, "inspect_assets", return_value=[]):
                with patch.object(ci, "run", side_effect=apple_tools("arm64")) as run:
                    ci.collect(args, manifest)
            commands = [call.args[0] for call in run.call_args_list]
            self.assertIn(["nm", "-arch", "arm64", "-gU", bundle / "Runner"], commands)
            self.assertFalse(any(command[0] == "codesign" for command in commands))
            package = args.output / "packages/qfligoshift-ios-arm64-unsigned.ipa"
            self.assertEqual(package.read_bytes(), b"ipa:fixture Mach-O")
            report = json.loads((args.output / "reports/package-inspection.json").read_text())[0]
            self.assertEqual(report["signingVerification"], "unsigned_device_signing_required")
            self.assertEqual([path.name for path in root.iterdir() if path.name.startswith("app-package-")], [])

    def test_failed_job_retains_reports_without_success_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "artifact"
            (output / "packages").mkdir(parents=True)
            (output / "packages/app.apk").write_bytes(b"partial")
            (output / "reports").mkdir()
            report = output / "reports/build.log"
            report.write_text("actual failure", encoding="utf-8")
            summary = Path(directory) / "summary.md"
            manifest = {"status": "passed", "applicationPackage": True,
                        "packages": [{"path": "packages/app.apk"}], "verification": "passed"}
            args = argparse.Namespace(output=output, job_status="failure", platform="android", arch="universal")
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
                ci.finalize(args, manifest)
            self.assertFalse((output / "packages").exists())
            self.assertEqual(report.read_text(), "actual failure")
            self.assertEqual(manifest["packages"], [])
            self.assertFalse(manifest["applicationPackage"])
            self.assertEqual(manifest["status"], "failed")
            self.assertTrue((output / "licenses/Go-LICENSE.txt").is_file())
            self.assertIn("No package was published", summary.read_text(encoding="utf-8"))

    def test_successful_job_summary_lists_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "artifact"
            (output / "packages").mkdir(parents=True)
            (output / "packages/app.zip").write_bytes(b"package")
            summary = Path(directory) / "summary.md"
            manifest = {"status": "passed", "applicationPackage": True, "signing": "unsigned_executable",
                        "goRuntime": "compiled_from_source_in_this_job",
                        "packages": [{"path": "packages/app.zip", "bytes": 7, "sha256": "ab" * 32}]}
            args = argparse.Namespace(output=output, job_status="success", platform="windows", arch="x86_64")
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
                ci.finalize(args, manifest)
            ci.write_checksums(output)
            self.assertTrue((output / "packages/app.zip").is_file())
            text = summary.read_text(encoding="utf-8")
            self.assertIn("| `packages/app.zip` | 7 | `" + "ab" * 32 + "` |", text)
            self.assertIn("unsigned_executable", text)
            checksums = (output / "SHA256SUMS").read_text(encoding="utf-8")
            self.assertIn(ci.digest(output / "packages/app.zip") + "  packages/app.zip\n", checksums)
            self.assertNotIn("SHA256SUMS\n", checksums)

    def assert_late_finalization_failure(self, fault):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "LICENSE").write_text("License fixture", encoding="utf-8")
            output = root / "artifact"
            (output / "packages").mkdir(parents=True)
            (output / "packages/app.apk").write_bytes(b"candidate package")
            (output / "reports").mkdir()
            (output / "reports/build.log").write_text("Build succeeded", encoding="utf-8")
            (output / "SHA256SUMS").write_text("stale checksums", encoding="utf-8")
            manifest_path = output / "manifest.json"
            ci.write_json(manifest_path, {"status": "passed", "applicationPackage": True,
                                         "packages": [{"path": "packages/app.apk"}],
                                         "verification": "release_compiled_and_package_inspected"})
            argv = ["app_build.py", "finalize", "--platform", "android", "--arch", "universal",
                    "--output-dir", str(output)]
            target = ci.shutil if fault == "copy2" else ci
            with patch.object(ci, "ROOT", root), patch.object(sys, "argv", argv):
                with patch.object(target, fault, side_effect=OSError("injected " + fault + " failure")):
                    with self.assertRaisesRegex(OSError, "injected " + fault + " failure"):
                        ci.main()
            actual = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(actual["status"], "failed")
            self.assertFalse(actual["applicationPackage"])
            self.assertEqual(actual["verification"], "failed_see_reports")
            self.assertEqual(actual["packages"], [])
            self.assertFalse((output / "packages").exists())
            self.assertFalse((output / "SHA256SUMS").exists())
            self.assertIn("injected " + fault + " failure", (output / "reports/finalize-failure.txt").read_text())
            self.assertEqual((output / "reports/build.log").read_text(), "Build succeeded")

    def test_license_copy_failure_revokes_package_success(self):
        self.assert_late_finalization_failure("copy2")

    def test_checksum_failure_revokes_package_success(self):
        self.assert_late_finalization_failure("digest")


if __name__ == "__main__":
    unittest.main()
