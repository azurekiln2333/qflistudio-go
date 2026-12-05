"""Hosted source-package checks for the inactive Android extension."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

import toolchain_package as package
import toolchain_build as contract
import test_toolchain_build as build_fixtures


ROOT = Path(__file__).resolve().parents[2]
EXPECTED_ABIS = ("arm64-v8a", "x86_64")
EXPECTED_PRODUCER_ABIS = ("arm64-v8a", "armeabi-v7a", "x86_64")
EXPECTED_ABI_TRIPLES = {
    "arm64-v8a": "aarch64-linux-android",
    "x86_64": "x86_64-linux-android",
}


def native_fixture() -> dict[str, dict[str, bytes]]:
    return build_fixtures.package_fixture()[2]


def dependency_report(names: tuple[str, ...] = ("libc.so",)) -> dict:
    return {
        "abis": {
            abi: [{"elf": {"neededLibraries": list(names)}}]
            for abi in EXPECTED_ABIS
        }
    }


def make_ndk(root: Path, *, dependencies: tuple[str, ...] = ("libc.so",)) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "source.properties").write_text(
        "Pkg.Revision = 28.2.13676358\n", encoding="utf-8")
    sysroot = root / "toolchains/llvm/prebuilt/linux-x86_64/sysroot"
    for abi, triple in EXPECTED_ABI_TRIPLES.items():
        library_dir = sysroot / "usr/lib" / triple / "29"
        library_dir.mkdir(parents=True)
        for name in dependencies:
            (library_dir / name).write_bytes(b"ndk-api-29-library")
    return root


def write_driver_outputs(directory: Path) -> dict[str, bytes]:
    directory.mkdir(parents=True)
    payloads = {}
    rows = []
    for abi in EXPECTED_ABIS:
        payload = f"pie-{abi}".encode("ascii")
        payloads[abi] = payload
        path = directory / abi / contract.DRIVER
        path.parent.mkdir(parents=True)
        path.write_bytes(payload)
        rows.append(f"{hashlib.sha256(payload).hexdigest()}  {abi}/{contract.DRIVER}\n")
    (directory / "SHA256SUMS").write_text("".join(rows), encoding="utf-8")
    return payloads


def package_fixture():
    capability_bytes = (ROOT / "toolchain/capabilities.json").read_bytes()
    capabilities = contract.check_capability_bytes(capability_bytes)
    native_by_abi = native_fixture()
    manifest = package.manifest_for(capabilities, native_by_abi)
    manifest_bytes = package.canonical_json(manifest)
    runtimes = {abi: native_by_abi[abi][contract.RUNTIME] for abi in EXPECTED_ABIS}
    return capability_bytes, capabilities, native_by_abi, manifest, manifest_bytes, runtimes


def merged_manifest_xml(*, permission: str = "", component: str = "",
                        metadata: dict[str, str] | None = None,
                        min_sdk: str = "29", target_sdk: str = "36",
                        has_code: str = "false") -> bytes:
    metadata = package.EXPECTED_METADATA if metadata is None else metadata
    meta_xml = "".join(
        f'<meta-data android:name="{name}" android:value="{value}" />'
        for name, value in metadata.items())
    permission_xml = f"<{permission} />" if permission else ""
    component_xml = f"<{component} android:name=\"fixture\" />" if component else ""
    return (
        f'<manifest xmlns:android="{package.ANDROID_NS}" '
        f'package="{contract.APP_ID}" android:versionCode="1" android:versionName="1.0.0">'
        f'{permission_xml}'
        f'<uses-sdk android:minSdkVersion="{min_sdk}" android:targetSdkVersion="{target_sdk}" />'
        f'<application android:hasCode="{has_code}" android:extractNativeLibs="true">'
        f'{meta_xml}{component_xml}</application></manifest>'
    ).encode("utf-8")


class DriverOutputTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(
            prefix="qfli-toolchain-package-", dir=os.environ.get("RUNNER_TEMP"))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_driver_inventory_and_sha256_sums_match_both_pies(self) -> None:
        directory = self.root / "drivers"
        expected = write_driver_outputs(directory)

        self.assertEqual(package.verify_driver_outputs(directory), expected)

    def test_driver_inventory_rejects_extra_file_and_checksum_mismatch(self) -> None:
        directory = self.root / "drivers"
        write_driver_outputs(directory)
        (directory / "unexpected.txt").write_text("extra", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "inventory"):
            package.verify_driver_outputs(directory)

        (directory / "unexpected.txt").unlink()
        (directory / "arm64-v8a" / contract.DRIVER).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "checksum differs"):
            package.verify_driver_outputs(directory)

    def test_driver_checksum_file_must_list_exact_paths(self) -> None:
        directory = self.root / "drivers"
        write_driver_outputs(directory)
        (directory / "SHA256SUMS").write_text("0" * 64 + "  x86_64/other.so\n", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "does not list exactly"):
            package.verify_driver_outputs(directory)


class InactiveManifestTests(unittest.TestCase):
    def test_manifest_contains_only_the_inactive_profile_and_four_native_files(self) -> None:
        _, capabilities, native_by_abi, manifest, manifest_bytes, _ = package_fixture()

        self.assertEqual(manifest["schema"], 1)
        self.assertEqual(manifest["platform"], "android")
        self.assertEqual(manifest["packageName"], contract.APP_ID)
        self.assertEqual(manifest["capabilities"], capabilities)
        self.assertEqual(manifest["actions"], [])
        self.assertEqual(manifest["commands"], {})
        self.assertEqual(manifest["driver"], {"file": contract.DRIVER, "kind": "pie"})
        self.assertEqual(set(native_by_abi), set(EXPECTED_ABIS))
        self.assertEqual(len(manifest["nativeFiles"]), 4)
        self.assertEqual(
            {(row["abi"], row["file"], row["kind"]) for row in manifest["nativeFiles"]},
            {
                (abi, contract.DRIVER, "pie") for abi in EXPECTED_ABIS
            } | {
                (abi, contract.RUNTIME, "shared") for abi in EXPECTED_ABIS
            },
        )
        for row in manifest["nativeFiles"]:
            payload = native_by_abi[row["abi"]][row["file"]]
            self.assertEqual(row["size"], len(payload))
            self.assertEqual(row["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(manifest_bytes, package.canonical_json(manifest))
        self.assertFalse(manifest_bytes.endswith(b"\n"))


class MergedManifestTests(unittest.TestCase):
    def test_accepts_the_permission_free_inactive_application(self) -> None:
        report = package.validate_manifest_xml(merged_manifest_xml())

        self.assertEqual(report["applicationId"], contract.APP_ID)
        self.assertEqual(report["minSdk"], 29)
        self.assertEqual(report["targetSdk"], 36)
        self.assertFalse(report["hasCode"])
        self.assertEqual(report["permissions"], [])
        self.assertEqual(report["components"], [])
        self.assertEqual(report["metadata"], package.EXPECTED_METADATA)

    def test_rejects_permissions_components_wrong_sdk_code_or_metadata(self) -> None:
        cases = (
            (merged_manifest_xml(permission="uses-permission"), "permissions"),
            (merged_manifest_xml(component="service"), "components"),
            (merged_manifest_xml().replace(
                b"</manifest>", b'<instrumentation android:name="fixture" /></manifest>'), "components"),
            (merged_manifest_xml(min_sdk="28"), "minSdk/targetSdk"),
            (merged_manifest_xml(has_code="true"), "disable Dex"),
        )
        changed_metadata = dict(package.EXPECTED_METADATA)
        changed_metadata[package.META_PREFIX + "version"] = "2.0.0"
        cases += ((merged_manifest_xml(metadata=changed_metadata), "metadata differs"),)
        for xml, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                package.validate_manifest_xml(xml)


class Api29DependencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(
            prefix="qfli-toolchain-api29-", dir=os.environ.get("RUNNER_TEMP"))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ndk = make_ndk(self.root / "ndk", dependencies=("libc.so", "libm.so"))
        self.report = dependency_report(("libm.so", "libc.so", "libc.so"))

    def test_resolves_unique_dependencies_from_each_api29_sysroot(self) -> None:
        resolved = package.validate_api29_dependencies(self.report, self.ndk)

        for abi, triple in EXPECTED_ABI_TRIPLES.items():
            self.assertEqual(
                resolved[abi],
                [
                    {"name": "libc.so", "sysrootPath": f"usr/lib/{triple}/29/libc.so"},
                    {"name": "libm.so", "sysrootPath": f"usr/lib/{triple}/29/libm.so"},
                ],
            )

    def test_rejects_wrong_revision_missing_library_and_unsafe_name(self) -> None:
        properties = self.ndk / "source.properties"
        properties.write_text("Pkg.Revision = 27.2.0\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "requires NDK 28.2.13676358"):
            package.validate_api29_dependencies(self.report, self.ndk)

        properties.write_text("Pkg.Revision = 28.2.13676358\n", encoding="utf-8")
        (self.ndk / "toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/x86_64-linux-android/29/libm.so").unlink()
        with self.assertRaisesRegex(ValueError, "absent from NDK API 29 sysroot"):
            package.validate_api29_dependencies(self.report, self.ndk)

        with self.assertRaisesRegex(ValueError, "Invalid DT_NEEDED"):
            package.validate_api29_dependencies(dependency_report(("../libc.so",)), self.ndk)


class ApkZipTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(
            prefix="qfli-toolchain-apk-", dir=os.environ.get("RUNNER_TEMP"))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ndk = make_ndk(self.root / "ndk", dependencies=("libc.so", "libm.so"))
        self.driver_payloads = write_driver_outputs(self.root / "driver-output")
        (self.capabilities, _, self.native_by_abi, _, self.manifest_bytes,
         self.runtimes) = package_fixture()
        self.assert_package_abi_fixture()

    def assert_package_abi_fixture(self) -> None:
        if set(self.native_by_abi) != set(EXPECTED_ABIS):
            raise AssertionError("Shared ELF fixture does not contain the two package ABIs")

    def make_apk(self, *, extra: dict[str, bytes] | None = None) -> Path:
        apk = self.root / "fixture.apk"
        members = {
            **{
                f"lib/{abi}/{filename}": payload
                for abi in EXPECTED_ABIS for filename, payload in self.native_by_abi[abi].items()
            },
            f"assets/{package.CAPABILITY_PATH}": self.capabilities,
            f"assets/{package.MANIFEST_PATH}": self.manifest_bytes,
        }
        members.update(extra or {})
        with zipfile.ZipFile(apk, "w", compression=zipfile.ZIP_STORED) as archive:
            for name, payload in members.items():
                archive.writestr(name, payload)
        return apk

    def inspect(self, apk: Path) -> dict:
        return package.inspect_apk_zip(
            apk, self.capabilities, self.manifest_bytes, self.runtimes, self.ndk)

    def test_accepts_exact_native_and_toolchain_asset_inventory(self) -> None:
        report = self.inspect(self.make_apk())

        self.assertEqual(report["dex"], [])
        self.assertEqual(len(report["nativeMembers"]), 4)
        self.assertEqual(set(report["nativeMembers"]), {
            f"lib/{abi}/{name}"
            for abi in EXPECTED_ABIS for name in (contract.DRIVER, contract.RUNTIME)
        })
        self.assertEqual(set(report["assets"]), {
            f"assets/{package.CAPABILITY_PATH}", f"assets/{package.MANIFEST_PATH}"
        })

    def test_runs_dex_diagnostic_before_rejecting_dex(self) -> None:
        calls = []
        with self.assertRaisesRegex(ValueError, "Dex files"):
            package.inspect_apk_zip(
                self.make_apk(extra={"classes.dex": b"dex"}),
                self.capabilities, self.manifest_bytes, self.runtimes, self.ndk,
                dex_diagnostic=lambda apk, dex: calls.append((apk, dex)),
            )

        self.assertEqual(calls, [(self.root / "fixture.apk", ["classes.dex"])])

    def test_rejects_dex_extra_lib_members_and_changed_assets(self) -> None:
        for extra, message in (
            ({"classes.dex": b"dex"}, "Dex files"),
            ({"lib/arm64-v8a/README": b"extra"}, "native inventory differs"),
            ({"lib/x86_64/libunexpected.so": b"extra"}, "native inventory differs"),
            ({f"assets/{package.CAPABILITY_PATH}": b"changed"}, "capability bytes differ"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.inspect(self.make_apk(extra=extra))


class DebugSigningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(
            prefix="qfli-toolchain-signing-", dir=os.environ.get("RUNNER_TEMP"))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.output = self.root / "package"
        self.output.mkdir()
        self.reports = self.output / "reports"

    def test_creates_debug_keystore_under_runner_temp(self) -> None:
        def create_key(command, logfile, *, timeout):
            self.assertEqual(command[0], "/usr/bin/keytool")
            self.assertEqual(timeout, 120)
            keystore = Path(command[command.index("-keystore") + 1])
            keystore.write_bytes(b"hosted debug key fixture")
            return ""

        with mock.patch.object(package.shutil, "which", return_value="/usr/bin/keytool"), \
                mock.patch.object(package, "run_logged", side_effect=create_key) as run:
            keystore = package.create_debug_keystore(self.output, self.reports, self.root)

        self.assertEqual(keystore, self.output / "signing/debug.keystore")
        self.assertTrue(keystore.is_relative_to(self.root))
        self.assertTrue(keystore.is_file())
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("-alias") + 1], "androiddebugkey")
        self.assertEqual(command[command.index("-storepass") + 1], "android")
        self.assertEqual(command[command.index("-keypass") + 1], "android")

    def test_verifies_apk_against_the_explicit_keystore_path(self) -> None:
        keystore = self.output / "signing/debug.keystore"
        keystore.parent.mkdir()
        keystore.write_bytes(b"hosted debug key fixture")
        fingerprint = "A1" * 32
        keytool_fingerprint = ":".join(fingerprint[index:index + 2]
                                          for index in range(0, len(fingerprint), 2))
        commands = []

        def command_output(command, logfile, *, timeout):
            commands.append(command)
            if command[0] == "apksigner":
                return f"Signer #1 certificate SHA-256 digest: {fingerprint}\n"
            return f"    SHA256: {keytool_fingerprint}\n"

        with mock.patch.object(package.shutil, "which", return_value="/usr/bin/keytool"), \
                mock.patch.object(package, "run_logged", side_effect=command_output):
            result = package.verify_debug_signature(
                self.output / "fixture.apk", Path("apksigner"), keystore, self.reports)

        self.assertEqual(result, {"state": "debug", "certificateSha256": fingerprint.lower()})
        self.assertIn(str(self.output / "fixture.apk"), commands[0])
        self.assertEqual(commands[1][commands[1].index("-keystore") + 1], str(keystore))
        self.assertEqual(commands[1][commands[1].index("-alias") + 1], "androiddebugkey")

    def test_requires_the_created_keystore_and_keytool(self) -> None:
        with mock.patch.object(package.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "keytool is unavailable"):
                package.create_debug_keystore(self.output, self.reports, self.root)

        with self.assertRaisesRegex(ValueError, "keystore is missing or invalid"):
            package.verify_debug_signature(
                self.output / "fixture.apk", Path("apksigner"),
                self.output / "signing/debug.keystore", self.reports)


class PrepareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(
            prefix="qfli-toolchain-prepare-", dir=os.environ.get("RUNNER_TEMP"))
        self.addCleanup(self.temp.cleanup)
        self.runner = Path(self.temp.name)
        self.native_artifact = self.runner / "native-artifact"
        self.native_artifact.mkdir()
        for abi in EXPECTED_PRODUCER_ABIS:
            abi_dir = self.native_artifact / abi
            abi_dir.mkdir()
            (abi_dir / contract.RUNTIME).write_bytes(f"runtime-{abi}".encode("ascii"))
        self.drivers = self.runner / "driver-output"
        self.driver_payloads = write_driver_outputs(self.drivers)
        self.ndk = make_ndk(self.runner / "ndk")
        self.output = self.runner / "package-output"
        self.source_sha = "a" * 40
        self.run_id = "4815162342"
        self.attempt = "2"
        for name in ("QFLI_NATIVE_ARTIFACT_RUN_ID", "QFLI_NATIVE_ARTIFACT_RUN_ATTEMPT",
                     "QFLI_NATIVE_ARTIFACT_RUN_URL"):
            os.environ.pop(name, None)

    def validated_native_manifest(self) -> dict:
        records = []
        for abi in EXPECTED_PRODUCER_ABIS:
            payload = (self.native_artifact / abi / contract.RUNTIME).read_bytes()
            records.append({
                "path": f"{abi}/{contract.RUNTIME}",
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
        return {"abiSet": sorted(EXPECTED_PRODUCER_ABIS), "files": records}

    def test_prepare_validates_all_producer_abis_and_records_same_run_identity(self) -> None:
        def validate_artifact(directory, platform, expected_sha, expected_abis):
            self.assertEqual(Path(directory), self.native_artifact.resolve())
            self.assertEqual(platform, "android")
            self.assertEqual(expected_sha, self.source_sha)
            self.assertEqual(expected_abis, list(EXPECTED_PRODUCER_ABIS))
            self.assertEqual(os.environ["GITHUB_RUN_ID"], self.run_id)
            self.assertEqual(os.environ["GITHUB_RUN_ATTEMPT"], self.attempt)
            return self.validated_native_manifest()

        report = dependency_report()
        args = package.parser().parse_args([
            "prepare", "--native-artifact", str(self.native_artifact),
            "--drivers", str(self.drivers), "--ndk", str(self.ndk),
            "--output", str(self.output),
        ])
        env = {
            "GITHUB_ACTIONS": "true",
            "RUNNER_ENVIRONMENT": "github-hosted",
            "RUNNER_TEMP": str(self.runner),
            "GITHUB_SHA": self.source_sha,
            "GITHUB_RUN_ID": self.run_id,
            "GITHUB_RUN_ATTEMPT": self.attempt,
        }
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(package.collect_native, "source_sha", return_value=self.source_sha), \
                mock.patch.object(package.collect_native, "validate_artifact",
                                  side_effect=validate_artifact) as validate_artifact_call, \
                mock.patch.object(package.toolchain_build, "inspect_package", return_value=report):
            package.prepare(args)

        validate_artifact_call.assert_called_once_with(
            self.native_artifact.resolve(), "android", self.source_sha, list(EXPECTED_PRODUCER_ABIS))
        receipt = json.loads((self.output / "source-check.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["sourceSha"], self.source_sha)
        self.assertEqual(receipt["contractSha"], "67b384e0be946af43796852ceb920f15ee0b5c42")
        self.assertEqual(receipt["workflowRunId"], self.run_id)
        self.assertEqual(receipt["workflowRunAttempt"], self.attempt)
        self.assertEqual(receipt["validatedNativeAbiSet"], sorted(EXPECTED_PRODUCER_ABIS))
        self.assertEqual(set(receipt["runtimeSha256"]), set(EXPECTED_ABIS))
        self.assertEqual(set(receipt["driverSha256"]), set(EXPECTED_ABIS))
        staged_jni = self.output / "staging/jniLibs"
        self.assertEqual({path.name for path in staged_jni.iterdir()}, set(EXPECTED_ABIS))
        for abi in EXPECTED_ABIS:
            self.assertEqual(
                {path.name for path in (staged_jni / abi).iterdir()},
                {contract.DRIVER, contract.RUNTIME},
            )
            expected_runtime = f"runtime-{abi}".encode("ascii")
            self.assertEqual((staged_jni / abi / contract.RUNTIME).read_bytes(), expected_runtime)
            self.assertEqual(receipt["runtimeSha256"][abi], hashlib.sha256(expected_runtime).hexdigest())
            expected_driver = self.driver_payloads[abi]
            self.assertEqual((staged_jni / abi / contract.DRIVER).read_bytes(), expected_driver)
            self.assertEqual(receipt["driverSha256"][abi], hashlib.sha256(expected_driver).hexdigest())
        self.assertTrue((self.output / "staging/assets" / package.CAPABILITY_PATH).is_file())
        self.assertTrue((self.output / "staging/assets" / package.MANIFEST_PATH).is_file())

    def test_prepare_rejects_runtime_changed_after_artifact_validation(self) -> None:
        def validate_then_mutate(directory, platform, expected_sha, expected_abis):
            self.assertEqual(platform, "android")
            self.assertEqual(expected_sha, self.source_sha)
            self.assertEqual(expected_abis, list(EXPECTED_PRODUCER_ABIS))
            manifest = self.validated_native_manifest()
            path = self.native_artifact / "arm64-v8a" / contract.RUNTIME
            path.write_bytes(path.read_bytes() + b"changed-after-validation")
            return manifest

        args = package.parser().parse_args([
            "prepare", "--native-artifact", str(self.native_artifact),
            "--drivers", str(self.drivers), "--ndk", str(self.ndk),
            "--output", str(self.output),
        ])
        env = {
            "GITHUB_ACTIONS": "true",
            "RUNNER_ENVIRONMENT": "github-hosted",
            "RUNNER_TEMP": str(self.runner),
            "GITHUB_SHA": self.source_sha,
            "GITHUB_RUN_ID": self.run_id,
            "GITHUB_RUN_ATTEMPT": self.attempt,
        }
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(package.collect_native, "source_sha", return_value=self.source_sha), \
                mock.patch.object(package.collect_native, "validate_artifact",
                                  side_effect=validate_then_mutate), \
                mock.patch.object(package.toolchain_build, "inspect_package",
                                  return_value=dependency_report()):
            with self.assertRaisesRegex(ValueError, "differ from the validated native artifact record"):
                package.prepare(args)


class ErrorReceiptTests(unittest.TestCase):
    def test_main_does_not_write_an_error_receipt_outside_runner_temp(self) -> None:
        with tempfile.TemporaryDirectory(
                prefix="qfli-toolchain-error-", dir=os.environ.get("RUNNER_TEMP")) as temp:
            root = Path(temp)
            runner = root / "runner-temp"
            runner.mkdir()
            external = root / "external-output"
            external.mkdir()
            env = {
                "GITHUB_ACTIONS": "true",
                "RUNNER_ENVIRONMENT": "github-hosted",
                "RUNNER_TEMP": str(runner),
            }
            argv = [
                "toolchain_package.py", "prepare", "--native-artifact", str(external),
                "--drivers", str(external), "--ndk", str(external), "--output", str(external),
            ]
            with mock.patch.dict(os.environ, env), mock.patch.object(sys, "argv", argv):
                self.assertEqual(package.main(), 1)

            self.assertFalse((external / "reports").exists())


if __name__ == "__main__":
    unittest.main()
