#!/usr/bin/env python3
"""Build and inspect the inactive Android Go extension on hosted Actions."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))
sys.path.insert(0, str(ROOT / "tool/ci"))

import collect_native
import toolchain_build

ABIS = ("arm64-v8a", "x86_64")
PRODUCER_ABIS = ("arm64-v8a", "armeabi-v7a", "x86_64")
ABI_TRIPLES = {"arm64-v8a": "aarch64-linux-android", "x86_64": "x86_64-linux-android"}
CONTRACT_SHA = "bd9a9e5fd29ed2fbdaef3309efb719ea43fcbfcd"
CAPABILITY_PATH = "qfli-toolchain/capabilities.json"
MANIFEST_PATH = "qfli-toolchain/manifest.json"
APK_NAME = "qfli-toolchain-go-inactive-android-arm64-x64.apk"
ANDROID_NS = "http://schemas.android.com/apk/res/android"
META_PREFIX = "com.azurekiln.qfli.toolchain."
EXPECTED_METADATA = {
    META_PREFIX + "protocol": "qfli-toolchain/1",
    META_PREFIX + "language": "go",
    META_PREFIX + "version": "1.0.0",
    META_PREFIX + "actions": "[]",
    META_PREFIX + "commands": "{}",
    META_PREFIX + "assetsVersion": "qfli-go-toolchain-1",
    META_PREFIX + "manifest": MANIFEST_PATH,
}
NATIVE_ASSET_PREFIX = "assets/"
NATIVE_ZIP_PREFIX = "lib/"
DIAGNOSTIC_OUTPUT_LIMIT = 8192
DEBUG_KEYSTORE_PASSWORD = "android"
DEBUG_KEY_ALIAS = "androiddebugkey"
DEBUG_KEY_DNAME = "CN=Android Debug,O=Android,C=US"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def canonical_json(document: Any) -> bytes:
    return json.dumps(document, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8", "strict")


def require_hosted_runner() -> Path:
    require(os.environ.get("GITHUB_ACTIONS") == "true"
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted",
            "Toolchain packaging runs only on GitHub-hosted Actions.")
    raw = os.environ.get("RUNNER_TEMP", "")
    require(raw, "RUNNER_TEMP is required.")
    runner_temp = Path(raw).resolve(strict=True)
    require(runner_temp.is_dir(), "RUNNER_TEMP must be a directory.")
    return runner_temp


def runner_path(value: str | Path, runner_temp: Path, label: str) -> Path:
    path = Path(value).resolve(strict=False)
    require(path.is_relative_to(runner_temp), f"{label} must stay inside RUNNER_TEMP.")
    return path


def regular_file(path: Path, label: str) -> bytes:
    require(not path.is_symlink() and path.is_file(), f"{label} must be a regular file.")
    return path.read_bytes()


def verify_driver_outputs(directory: Path) -> dict[str, bytes]:
    expected = {"SHA256SUMS"}
    expected.update(f"{abi}/{toolchain_build.DRIVER}" for abi in ABIS)
    require(directory.is_dir() and not directory.is_symlink(), "Driver output directory is invalid.")
    files = [path for path in directory.rglob("*") if path.is_file() or path.is_symlink()]
    actual = {path.relative_to(directory).as_posix() for path in files}
    require(actual == expected, "Driver output inventory must contain only both PIEs and SHA256SUMS.")
    for path in files:
        require(not path.is_symlink() and path.is_file(), "Driver output contains a symlink or non-file.")

    checksum_path = directory / "SHA256SUMS"
    sums: dict[str, str] = {}
    for line in regular_file(checksum_path, "Driver SHA256SUMS").decode("utf-8", "strict").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([^\r\n]+)", line)
        require(match is not None and match.group(2) not in sums, "Driver SHA256SUMS is malformed.")
        sums[match.group(2)] = match.group(1)
    names = {f"{abi}/{toolchain_build.DRIVER}" for abi in ABIS}
    require(set(sums) == names, "Driver SHA256SUMS does not list exactly both PIEs.")

    payloads: dict[str, bytes] = {}
    for abi in ABIS:
        name = f"{abi}/{toolchain_build.DRIVER}"
        payload = regular_file(directory / name, f"{abi} driver")
        require(payload and sha256(payload) == sums[name], f"{abi} driver checksum differs.")
        payloads[abi] = payload
    return payloads


def manifest_for(capabilities: Any, native_by_abi: dict[str, dict[str, bytes]]) -> dict[str, Any]:
    rows = []
    for abi in ABIS:
        for name, kind in ((toolchain_build.DRIVER, "pie"), (toolchain_build.RUNTIME, "shared")):
            payload = native_by_abi[abi][name]
            rows.append({"file": name, "abi": abi, "kind": kind, "size": len(payload),
                         "sha256": sha256(payload)})
    return {
        "schema": 1,
        "platform": "android",
        "packageName": toolchain_build.APP_ID,
        "languages": ["go"],
        "toolchainVersion": "1.0.0",
        "capabilities": capabilities,
        "actions": [],
        "commands": {},
        "driver": {"file": toolchain_build.DRIVER, "kind": "pie"},
        "nativeFiles": rows,
        "assets": {"version": "qfli-go-toolchain-1", "archives": [], "files": [], "links": []},
        "limits": {name: maximum for name, (_, maximum) in toolchain_build.HOST_LIMITS.items()},
    }


def validate_api29_dependencies(report: dict[str, Any], ndk: Path) -> dict[str, list[dict[str, str]]]:
    ndk = ndk.resolve(strict=True)
    properties = regular_file(ndk / "source.properties", "NDK source.properties").decode("utf-8", "strict")
    revisions = re.findall(r"(?m)^\s*Pkg\.Revision\s*=\s*(\S+)\s*$", properties)
    require(revisions == ["28.2.13676358"], "Dependency inspection requires NDK 28.2.13676358.")
    sysroot = (ndk / "toolchains/llvm/prebuilt/linux-x86_64/sysroot").resolve(strict=True)
    require(sysroot.is_relative_to(ndk), "NDK sysroot resolves outside the selected NDK.")

    result: dict[str, list[dict[str, str]]] = {}
    for abi in ABIS:
        directory = sysroot / "usr/lib" / ABI_TRIPLES[abi] / "29"
        require(directory.is_dir() and directory.resolve(strict=True).is_relative_to(sysroot),
                f"NDK API 29 sysroot library directory is missing for {abi}.")
        needed = sorted({name for item in report["abis"][abi] for name in item["elf"]["neededLibraries"]})
        rows = []
        for name in needed:
            require(re.fullmatch(r"[A-Za-z0-9_.+-]+", name) is not None,
                    f"Invalid DT_NEEDED library name for {abi}: {name!r}.")
            candidate = directory / name
            require(candidate.exists(), f"{abi} DT_NEEDED library is absent from NDK API 29 sysroot: {name}.")
            resolved = candidate.resolve(strict=True)
            require(resolved.is_file() and resolved.is_relative_to(sysroot),
                    f"{abi} DT_NEEDED library escapes the NDK API 29 sysroot: {name}.")
            rows.append({"name": name, "sysrootPath": resolved.relative_to(sysroot).as_posix()})
        result[abi] = rows
    return result


def prepare(args: argparse.Namespace) -> None:
    runner_temp = require_hosted_runner()
    output = runner_path(args.output, runner_temp, "Package output")
    native_directory = runner_path(args.native_artifact, runner_temp, "Native artifact")
    driver_directory = runner_path(args.drivers, runner_temp, "Driver outputs")
    ndk = Path(args.ndk).resolve(strict=True)
    require(ndk.is_dir(), "Android NDK must be a directory.")
    require(not output.exists(), "Package output directory must be new.")
    output.mkdir(parents=True, exist_ok=False)

    source_sha = collect_native.source_sha()
    expected_sha = os.environ.get("GITHUB_SHA", "")
    require(re.fullmatch(r"[0-9a-f]{40}", expected_sha) and source_sha == expected_sha,
            "Checked-out source SHA differs from GITHUB_SHA.")
    native_manifest = collect_native.validate_artifact(
        native_directory, "android", source_sha, list(PRODUCER_ABIS))
    require(native_manifest.get("abiSet") == sorted(PRODUCER_ABIS),
            "Native artifact ABI set differs from the three-ABI producer contract.")
    records = native_manifest.get("files")
    require(isinstance(records, list), "Native artifact file inventory is missing.")
    validated_files: dict[str, dict[str, Any]] = {}
    for record in records:
        require(isinstance(record, dict) and isinstance(record.get("path"), str)
                and record["path"] not in validated_files,
                "Native artifact file inventory has an invalid or duplicate path.")
        validated_files[record["path"]] = record
    runtime_records: dict[str, dict[str, Any]] = {}
    for abi in PRODUCER_ABIS:
        relative = f"{abi}/{toolchain_build.RUNTIME}"
        record = validated_files.get(relative)
        require(record is not None and type(record.get("bytes")) is int and record["bytes"] > 0
                and isinstance(record.get("sha256"), str)
                and re.fullmatch(r"[0-9a-f]{64}", record["sha256"]) is not None,
                f"Native artifact validation record is missing or invalid for {relative}.")
        runtime_records[abi] = record
    driver_payloads = verify_driver_outputs(driver_directory)
    capability_bytes = regular_file(ROOT / "toolchain/capabilities.json", "Canonical capabilities")
    capabilities = toolchain_build.check_capability_bytes(capability_bytes)

    native_by_abi: dict[str, dict[str, bytes]] = {}
    standalone_runtimes: dict[str, bytes] = {}
    for abi in ABIS:
        runtime = regular_file(native_directory / abi / toolchain_build.RUNTIME, f"{abi} runtime artifact")
        record = runtime_records[abi]
        require(len(runtime) == record["bytes"] and sha256(runtime) == record["sha256"],
                f"{abi} runtime bytes differ from the validated native artifact record.")
        standalone_runtimes[abi] = runtime
        native_by_abi[abi] = {toolchain_build.DRIVER: driver_payloads[abi],
                              toolchain_build.RUNTIME: runtime}

    manifest = manifest_for(capabilities, native_by_abi)
    native_report = toolchain_build.inspect_package(native_by_abi, standalone_runtimes,
                                                    manifest, capability_bytes)
    dependencies = validate_api29_dependencies(native_report, ndk)

    staging = output / "staging"
    jni_root = staging / "jniLibs"
    assets_root = staging / "assets"
    for abi in ABIS:
        abi_root = jni_root / abi
        abi_root.mkdir(parents=True)
        for name, payload in native_by_abi[abi].items():
            (abi_root / name).write_bytes(payload)
    asset_root = assets_root / "qfli-toolchain"
    asset_root.mkdir(parents=True)
    (asset_root / "capabilities.json").write_bytes(capability_bytes)
    manifest_bytes = canonical_json(manifest)
    (asset_root / "manifest.json").write_bytes(manifest_bytes)

    # Re-read the exact Gradle inputs so the receipt describes the staged bytes.
    staged_capability = regular_file(asset_root / "capabilities.json", "Staged capabilities")
    staged_manifest = regular_file(asset_root / "manifest.json", "Staged manifest")
    require(staged_capability == capability_bytes, "Staged capability bytes changed.")
    checked_manifest = toolchain_build.check_manifest_bytes(staged_manifest, capability_bytes)
    require(checked_manifest == manifest, "Staged manifest differs from its source projection.")

    run_id = os.environ.get("GITHUB_RUN_ID", "")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    require(re.fullmatch(r"[1-9][0-9]*", run_id) and re.fullmatch(r"[1-9][0-9]*", attempt),
            "Current GitHub run ID and attempt are required.")
    source_check = {
        "purpose": "inactive-android-source-package-check",
        "sourceSha": source_sha,
        "workflowRunId": run_id,
        "workflowRunAttempt": attempt,
        "contractSha": CONTRACT_SHA,
        "capabilitiesSha256": sha256(capability_bytes),
        "manifestSha256": sha256(manifest_bytes),
        "ndkRevision": "28.2.13676358",
        "validatedNativeAbiSet": native_manifest["abiSet"],
        "runtimeSha256": {abi: sha256(standalone_runtimes[abi]) for abi in ABIS},
        "driverSha256": {abi: sha256(driver_payloads[abi]) for abi in ABIS},
        "api29SysrootDependencies": dependencies,
        "nativeInspection": native_report,
    }
    (output / "source-check.json").write_bytes(canonical_json(source_check) + b"\n")


def sdk_root() -> Path:
    value = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    require(value, "ANDROID_HOME or ANDROID_SDK_ROOT is required.")
    return Path(value).resolve(strict=True)


def build_tool(name: str, version: str) -> Path:
    path = sdk_root() / "build-tools" / version / name
    require(path.is_file() and os.access(path, os.X_OK), f"Android build tool is unavailable: {path}.")
    return path


def apkanalyzer_path(sdk: Path) -> Path:
    candidates = [sdk / "cmdline-tools/latest/bin/apkanalyzer"]
    candidates.extend(sorted(sdk.glob("cmdline-tools/*/bin/apkanalyzer"), reverse=True))
    path = next((candidate for candidate in candidates
                 if candidate.is_file() and os.access(candidate, os.X_OK)), None)
    require(path is not None, "Android SDK apkanalyzer is unavailable.")
    return path


def bounded_output(value: str, limit: int = DIAGNOSTIC_OUTPUT_LIMIT) -> str:
    encoded = value.encode("utf-8", "replace")
    if len(encoded) <= limit:
        return value
    prefix = encoded[:limit].decode("utf-8", "ignore")
    return prefix + f"\n...[output truncated at {limit} bytes]\n"


def run_logged(command: list[str], logfile: Path, *, timeout: int = 1800) -> str:
    logfile.parent.mkdir(parents=True, exist_ok=True)
    try:
        completed = subprocess.run(command, cwd=ROOT, text=True, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        logfile.write_text(str(error) + "\n", encoding="utf-8")
        print(f"Command could not complete: {Path(command[0]).name}: {error}",
              file=sys.stderr)
        raise ValueError(f"Command could not complete: {Path(command[0]).name}.") from error
    logfile.write_text(completed.stdout, encoding="utf-8")
    if completed.returncode:
        print(
            f"Command failed ({completed.returncode}): {Path(command[0]).name}; output:\n"
            + bounded_output(completed.stdout),
            file=sys.stderr,
        )
        raise ValueError(f"Command failed ({completed.returncode}): {Path(command[0]).name}; see {logfile.name}.")
    return completed.stdout


def validate_manifest_xml(raw: bytes) -> dict[str, Any]:
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as error:
        raise ValueError(f"apkanalyzer returned invalid merged manifest XML: {error}.") from error
    require(root.tag == "manifest", "APK merged manifest root must be <manifest>.")
    android = f"{{{ANDROID_NS}}}"
    require(root.attrib.get("package") == toolchain_build.APP_ID, "APK application ID differs.")
    require(root.attrib.get(android + "versionCode") == "1"
            and root.attrib.get(android + "versionName") == "1.0.0",
            "APK extension version differs from the inactive source profile.")
    children = list(root)
    permissions = [item.tag for item in children if item.tag.rsplit("}", 1)[-1].startswith("uses-permission")]
    require(not permissions, f"Pure extension APK declares permissions: {permissions}.")
    sdk = next((item for item in children if item.tag.rsplit("}", 1)[-1] == "uses-sdk"), None)
    require(sdk is not None and sdk.attrib.get(android + "minSdkVersion") == "29"
            and sdk.attrib.get(android + "targetSdkVersion") == "36",
            "APK minSdk/targetSdk differs from the extension contract.")
    app = next((item for item in children if item.tag.rsplit("}", 1)[-1] == "application"), None)
    require(app is not None and app.attrib.get(android + "hasCode") == "false"
            and app.attrib.get(android + "extractNativeLibs") == "true",
            "APK application must disable Dex and extract native libraries.")
    forbidden = {"activity", "activity-alias", "service", "receiver", "provider", "instrumentation"}
    components = [item.tag.rsplit("}", 1)[-1] for item in root.iter()
                  if item is not root and item.tag.rsplit("}", 1)[-1] in forbidden]
    require(not components, f"Pure extension APK declares components: {components}.")
    metadata: dict[str, str] = {}
    for item in app:
        if item.tag.rsplit("}", 1)[-1] != "meta-data":
            continue
        name = item.attrib.get(android + "name")
        value = item.attrib.get(android + "value")
        require(name is not None and value is not None and name not in metadata,
                "APK toolchain metadata is malformed or duplicated.")
        metadata[name] = value
    require(metadata == EXPECTED_METADATA,
            "APK toolchain metadata differs from the frozen inactive profile.")
    return {"applicationId": root.attrib["package"], "versionCode": 1, "versionName": "1.0.0",
            "minSdk": 29, "targetSdk": 36, "hasCode": False,
            "permissions": permissions, "components": components, "metadata": metadata}


def _safe_zip_names(names: list[str]) -> None:
    duplicates = sorted(name for name, count in Counter(names).items() if count > 1)
    require(not duplicates, f"APK ZIP contains duplicate member names: {duplicates[:5]}.")
    for name in names:
        path = PurePosixPath(name)
        require("\\" not in name and not path.is_absolute()
                and all(part not in ("", ".", "..") for part in path.parts),
                f"APK ZIP contains an unsafe member path: {name!r}.")


def inspect_apk_zip(apk: Path, capability_bytes: bytes, manifest_bytes: bytes,
                    standalone_runtimes: dict[str, bytes], ndk: Path,
                    dex_diagnostic: Callable[[Path, list[str]], Any] | None = None) -> dict[str, Any]:
    with zipfile.ZipFile(apk) as archive:
        infos = archive.infolist()
        names = [item.filename for item in infos]
        _safe_zip_names(names)
        bad = archive.testzip()
        require(bad is None, f"APK ZIP CRC check failed at {bad}.")
        dex = [name for name in names if not name.endswith("/")
               and re.fullmatch(r"classes(?:[0-9]+)?\.dex", PurePosixPath(name).name)]
        if dex and dex_diagnostic is not None:
            dex_diagnostic(apk, dex)
        require(not dex, f"Pure native extension APK contains Dex files: {dex}.")

        expected_native = {
            f"{NATIVE_ZIP_PREFIX}{abi}/{name}"
            for abi in ABIS for name in (toolchain_build.DRIVER, toolchain_build.RUNTIME)
        }
        actual_native = {name for name in names
                         if name.startswith(NATIVE_ZIP_PREFIX) and not name.endswith("/")}
        require(actual_native == expected_native,
                f"APK native inventory differs: expected {sorted(expected_native)}, got {sorted(actual_native)}.")
        expected_assets = {NATIVE_ASSET_PREFIX + CAPABILITY_PATH, NATIVE_ASSET_PREFIX + MANIFEST_PATH}
        actual_assets = {name for name in names
                         if name.startswith(NATIVE_ASSET_PREFIX + "qfli-toolchain/")
                         and not name.endswith("/")}
        require(actual_assets == expected_assets,
                f"APK toolchain asset inventory differs: {sorted(actual_assets)}.")
        embedded_capabilities = archive.read(NATIVE_ASSET_PREFIX + CAPABILITY_PATH)
        embedded_manifest = archive.read(NATIVE_ASSET_PREFIX + MANIFEST_PATH)
        require(embedded_capabilities == capability_bytes, "APK capability bytes differ from canonical source.")
        require(embedded_manifest == manifest_bytes, "APK manifest bytes differ from staged source.")
        manifest = toolchain_build.check_manifest_bytes(embedded_manifest, capability_bytes)

        native_by_abi = {
            abi: {
                name: archive.read(f"{NATIVE_ZIP_PREFIX}{abi}/{name}")
                for name in (toolchain_build.DRIVER, toolchain_build.RUNTIME)
            }
            for abi in ABIS
        }
        native_report = toolchain_build.inspect_package(
            native_by_abi, standalone_runtimes, manifest, capability_bytes)
        dependencies = validate_api29_dependencies(native_report, ndk)
        return {"native": native_report, "api29SysrootDependencies": dependencies,
                "dex": dex, "nativeMembers": sorted(actual_native),
                "assets": sorted(actual_assets), "zipMembers": len(names)}


def diagnose_apk_dex(apk: Path, dex: list[str], analyzer: Path, reports: Path) -> dict[str, Any]:
    reports.mkdir(parents=True, exist_ok=True)
    logfile = reports / "apkanalyzer-dex-packages.log"
    jsonfile = reports / "apkanalyzer-dex-packages.json"
    command = [str(analyzer), "dex", "packages", "--defined-only", str(apk)]
    output = ""
    record: dict[str, Any] = {
        "apk": apk.name,
        "dex": dex,
        "command": command[1:],
    }
    try:
        output = run_logged(command, logfile, timeout=180)
        record["state"] = "success"
    except Exception as error:
        record["state"] = "failed"
        record["error"] = str(error)
        print(f"APK Dex diagnostic failed: {error}", file=sys.stderr)
    if not output and logfile.is_file():
        try:
            output = logfile.read_text(encoding="utf-8")
        except OSError as error:
            record["readError"] = str(error)
    record["output"] = bounded_output(output)
    try:
        jsonfile.write_bytes(canonical_json(record) + b"\n")
    except OSError as error:
        print(f"Could not retain APK Dex diagnostic report: {error}", file=sys.stderr)
    if record["state"] == "success":
        print("APK Dex diagnostic output:\n" + record["output"], file=sys.stderr)
    return record


def inspect_apk(args: argparse.Namespace) -> None:
    output = Path(args.output).resolve(strict=True)
    runner_temp = require_hosted_runner()
    require(output.is_relative_to(runner_temp), "Package output must stay inside RUNNER_TEMP.")
    report_dir = output / "reports"
    source_check_path = output / "source-check.json"
    source_check = json.loads(regular_file(source_check_path, "Source-check receipt"))
    require(source_check.get("purpose") == "inactive-android-source-package-check"
            and source_check.get("contractSha") == CONTRACT_SHA,
            "Source-check receipt identity differs from the inactive contract.")
    require(source_check.get("sourceSha") == collect_native.source_sha()
            and source_check.get("sourceSha") == os.environ.get("GITHUB_SHA"),
            "Source checkout changed after native validation.")
    require(source_check.get("workflowRunId") == os.environ.get("GITHUB_RUN_ID")
            and source_check.get("workflowRunAttempt") == os.environ.get("GITHUB_RUN_ATTEMPT"),
            "Source-check receipt belongs to another workflow run or attempt.")

    stage = output / "staging"
    capability_bytes = regular_file(stage / "assets/qfli-toolchain/capabilities.json", "Staged capabilities")
    manifest_bytes = regular_file(stage / "assets/qfli-toolchain/manifest.json", "Staged manifest")
    capabilities = toolchain_build.check_capability_bytes(capability_bytes)
    manifest = toolchain_build.check_manifest_bytes(manifest_bytes, capability_bytes)
    require(sha256(capability_bytes) == source_check.get("capabilitiesSha256")
            and sha256(manifest_bytes) == source_check.get("manifestSha256"),
            "Staged capability or manifest digest differs from source check.")
    native_by_abi = {
        abi: {
            name: regular_file(stage / "jniLibs" / abi / name, f"Staged {abi}/{name}")
            for name in (toolchain_build.DRIVER, toolchain_build.RUNTIME)
        }
        for abi in ABIS
    }
    standalone = {abi: native_by_abi[abi][toolchain_build.RUNTIME] for abi in ABIS}
    staged_report = toolchain_build.inspect_package(native_by_abi, standalone, manifest, capability_bytes)
    dependencies = validate_api29_dependencies(staged_report, Path(args.ndk))
    for abi in ABIS:
        require(sha256(standalone[abi]) == source_check["runtimeSha256"][abi],
                f"Staged runtime bytes differ from the validated native artifact for {abi}.")
        require(sha256(native_by_abi[abi][toolchain_build.DRIVER]) == source_check["driverSha256"][abi],
                f"Staged PIE bytes differ from the built driver for {abi}.")

    gradle = shutil.which(args.gradle) if not Path(args.gradle).is_absolute() else args.gradle
    require(gradle and Path(gradle).is_file(), "Gradle 8.14 executable is unavailable.")
    version = run_logged([str(gradle), "--version"], report_dir / "gradle-version.log", timeout=120)
    require(re.search(r"(?m)^Gradle 8\.14(?:\s|$)", version) is not None,
            "Standalone extension build requires Gradle 8.14.")
    signing_keystore = create_debug_keystore(output, report_dir, runner_temp)
    build_root = output / "gradle"
    require(not build_root.exists(), "Gradle output directory must be new.")
    command = [str(gradle), "--no-daemon", "--stacktrace", "--project-dir",
               str(ROOT / "android/toolchain"),
               f"-PqfliToolchainInputs={stage}", f"-PqfliToolchainBuildDir={build_root}",
               f"-PqfliToolchainDebugKeystore={signing_keystore}",
               ":assembleRelease"]
    run_logged(command, report_dir / "gradle-build.log", timeout=3600)

    apk_output = build_root / "outputs/apk/release"
    apk_paths = sorted(path for path in apk_output.glob("*.apk") if path.is_file() and not path.is_symlink())
    require(len(apk_paths) == 1, f"Gradle must produce exactly one universal APK, found {len(apk_paths)}.")
    apk = apk_paths[0]
    analyzer = apkanalyzer_path(sdk_root())
    manifest_xml = run_logged([str(analyzer), "manifest", "print", str(apk)],
                              report_dir / "apkanalyzer-manifest.log", timeout=180)
    manifest_report = validate_manifest_xml(manifest_xml.encode("utf-8"))
    apk_report = inspect_apk_zip(
        apk, capability_bytes, manifest_bytes, standalone, Path(args.ndk),
        dex_diagnostic=lambda diagnostic_apk, dex: diagnose_apk_dex(
            diagnostic_apk, dex, analyzer, report_dir),
    )

    zipalign = build_tool("zipalign", args.build_tools_version)
    run_logged([str(zipalign), "-c", "-P", "16", "-v", "4", str(apk)],
               report_dir / "zipalign.log", timeout=180)
    apksigner = build_tool("apksigner", args.build_tools_version)
    signing = verify_debug_signature(apk, apksigner, signing_keystore, report_dir)

    package_dir = output / "source-checks"
    package_dir.mkdir(parents=True, exist_ok=False)
    destination = package_dir / APK_NAME
    shutil.copyfile(apk, destination)
    report = {
        "purpose": "inactive-android-source-package-inspection",
        "sourceSha": source_check["sourceSha"],
        "workflowRunId": source_check["workflowRunId"],
        "workflowRunAttempt": source_check["workflowRunAttempt"],
        "contractSha": CONTRACT_SHA,
        "applicationId": toolchain_build.APP_ID,
        "abis": list(ABIS),
        "capabilitiesSha256": sha256(capability_bytes),
        "manifestSha256": sha256(manifest_bytes),
        "manifest": manifest_report,
        "package": {"file": destination.name, "size": destination.stat().st_size,
                    "sha256": sha256_file(destination), "signing": signing,
                    "zipalign16KiB": "success", "dex": [],
                    "native": apk_report["native"],
                    "api29SysrootDependencies": apk_report["api29SysrootDependencies"]},
    }
    (output / "inspection.json").write_bytes(canonical_json(report) + b"\n")


def create_debug_keystore(output: Path, reports: Path, runner_temp: Path) -> Path:
    signing_directory = runner_path(output / "signing", runner_temp, "Signing directory")
    keystore = runner_path(signing_directory / "debug.keystore", runner_temp, "Debug keystore")
    require(not signing_directory.exists(), "Signing directory must be new.")
    keytool = shutil.which("keytool")
    require(keytool, "Java keytool is unavailable to create the hosted debug keystore.")
    signing_directory.mkdir(parents=True, exist_ok=False)
    run_logged([
        keytool, "-genkeypair", "-noprompt", "-keystore", str(keystore),
        "-storepass", DEBUG_KEYSTORE_PASSWORD, "-alias", DEBUG_KEY_ALIAS,
        "-keypass", DEBUG_KEYSTORE_PASSWORD, "-dname", DEBUG_KEY_DNAME,
        "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
    ], reports / "debug-keystore-create.log", timeout=120)
    require(keystore.is_file() and not keystore.is_symlink(),
            "Hosted debug keystore was not created as a regular file.")
    return keystore


def verify_debug_signature(apk: Path, apksigner: Path, keystore: Path,
                           reports: Path) -> dict[str, str]:
    require(keystore.is_file() and not keystore.is_symlink(),
            "Hosted debug keystore is missing or invalid.")
    signer_output = run_logged([str(apksigner), "verify", "--verbose", "--print-certs", str(apk)],
                               reports / "apksigner-verify.log", timeout=180)
    fingerprints = re.findall(r"(?m)^Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})$",
                              signer_output)
    require(len(fingerprints) == 1, "APK must have one verifiable debug signer.")
    keytool = shutil.which("keytool")
    require(keytool, "Java keytool is unavailable for debug signer verification.")
    key_output = run_logged([keytool, "-list", "-v", "-keystore", str(keystore),
                             "-storepass", DEBUG_KEYSTORE_PASSWORD, "-alias", DEBUG_KEY_ALIAS],
                            reports / "debug-keystore-certificate.log", timeout=120)
    key_fingerprints = re.findall(r"(?m)^\s*SHA256:\s*((?:[0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2})\s*$",
                                  key_output)
    require(len(key_fingerprints) == 1, "Default Gradle debug certificate is unavailable.")
    expected = key_fingerprints[0].replace(":", "").lower()
    actual = fingerprints[0].lower()
    require(actual == expected, "APK is not signed with this runner's Gradle debug key.")
    return {"state": "debug", "certificateSha256": actual}


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    commands = result.add_subparsers(dest="command", required=True)
    prepare_parser = commands.add_parser("prepare", help="validate same-run inputs and stage inactive package")
    prepare_parser.add_argument("--native-artifact", required=True)
    prepare_parser.add_argument("--drivers", required=True)
    prepare_parser.add_argument("--ndk", required=True)
    prepare_parser.add_argument("--output", required=True)
    inspect_parser = commands.add_parser("build-inspect", help="build and inspect the universal APK")
    inspect_parser.add_argument("--output", required=True)
    inspect_parser.add_argument("--ndk", required=True)
    inspect_parser.add_argument("--gradle", default="gradle")
    inspect_parser.add_argument("--build-tools-version", required=True)
    return result


def main() -> int:
    args = parser().parse_args()
    output_arg = getattr(args, "output", None)
    try:
        if args.command == "prepare":
            prepare(args)
        elif args.command == "build-inspect":
            inspect_apk(args)
        else:
            raise ValueError(f"Unsupported command: {args.command}.")
    except Exception as error:
        if output_arg:
            try:
                output = runner_path(output_arg, require_hosted_runner(), "Package output")
            except (OSError, RuntimeError, ValueError):
                output = None
            if output is not None and output.is_dir() and not output.is_symlink():
                reports = output / "reports"
                reports.mkdir(parents=True, exist_ok=True)
                (reports / "error.txt").write_text(f"{type(error).__name__}: {error}\n", encoding="utf-8")
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
