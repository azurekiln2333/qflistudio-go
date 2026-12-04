#!/usr/bin/env python3
"""Check Go capability identity and Android driver/runtime package bytes.

Frozen source: Next revision 1 amendment 5, ``67b384e0be946af43796852ceb920f15ee0b5c42``.
Core owns the shared capability codec and the request, lease and protocol
validators. This helper checks canonical source/resource byte equality, the
inactive Go profile projection, the exact two-ABI driver/runtime inventory,
Android PIE and 16 KiB ELF properties, runtime exports, DT_NEEDED reporting and
identity with the standalone runtime bytes. It implements no request-envelope
codec and no complete capability schema. Action engines, archive IDs and
output artifact IDs are not parsed here; actions and asset inventories remain
empty. Manifest packageName remains the exact Go APP_ID; amendment 5's generic
request/lease package grammar is outside this helper. Amendment 3 canonical
spelling and vector provenance remain unchanged.
"""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tool"))
from inspect_go_catalog_hap import SYMBOLS as GO_RUNTIME_EXPORTS

sys.path.insert(0, str(ROOT / "tool/ci"))
from app_build import elf_info as _app_elf_info
from collect_native import ABI_MACHINES

APP_ID = "com.azurekiln.qfli.go.toolchain"
DRIVER = "libqfli_toolchain.so"
RUNTIME = "libqfli_go_runtime.so"
ABIS = ("arm64-v8a", "x86_64")
TOOLCHAIN_RUNTIME_EXPORTS = set(GO_RUNTIME_EXPORTS) | {"QfliGoToolchainRun"}
PROTOCOL = "qfli-toolchain/1"
CAPABILITY_LIMIT = 16 * 1024
MANIFEST_LIMIT = 32 * 1024 * 1024
LOAD_ALIGNMENT = 16 * 1024
# Android driver limits from design section 4.2. OHOS keeps its own smaller caps.
HOST_LIMITS = {
    "assetBytes": (0, 2_147_483_648), "assetFiles": (0, 100_000),
    "stdinBytes": (0, 1_048_576), "argvCount": (0, 64), "argvBytes": (0, 16_384),
    "timeoutMs": (1_000, 120_000), "eventLineBytes": (1_024, 65_536),
    "retainedOutputBytes": (1_024, 131_072), "artifactBytes": (0, 33_554_432),
    "artifactFiles": (0, 64),
}
PROFILE_FIELDS = {"actions", "commands", "delivery", "presentation", "nestedPath"}
CAPABILITY_FIELDS = {"schema", "protocol", "revision", "language", "languages", "platforms"}
DIGEST = re.compile(r"[0-9a-f]{64}")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def _require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def _mapping(value: Any, label: str) -> Mapping:
    _require(isinstance(value, Mapping), f"{label} must be an object")
    return value


def _json_bytes(raw: bytes, label: str, limit: int) -> Any:
    """Parse closed, duplicate-free JSON without floats or decoded NUL."""
    _require(isinstance(raw, (bytes, bytearray)) and len(raw) <= limit,
             f"{label} must fit within {limit} bytes")
    raw = bytes(raw)
    _require(not raw.startswith(b"\xef\xbb\xbf") and b"\0" not in raw,
             f"{label} has a BOM or NUL byte")

    def unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            _require(key not in result, f"{label} contains duplicate key {key!r}")
            result[key] = value
        return result

    def reject_float(value: str) -> None:
        raise ValueError(f"{label} contains a JSON float")

    def reject_constant(value: str) -> None:
        raise ValueError(f"{label} contains a non-finite JSON constant")

    try:
        document = json.loads(raw.decode("utf-8", "strict"), object_pairs_hook=unique_pairs,
                              parse_float=reject_float, parse_constant=reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError(f"{label} is not valid UTF-8 JSON: {error}") from error
    _check_strings(document, label)
    return document


def _check_strings(value: Any, label: str) -> None:
    """Reject decoded NUL and unpaired surrogates in keys and values."""
    if isinstance(value, str):
        _require("\0" not in value, f"{label} contains a decoded NUL character")
        _require(not any(0xD800 <= ord(point) <= 0xDFFF for point in value),
                 f"{label} contains an unpaired surrogate")
    elif isinstance(value, Mapping):
        for key, child in value.items():
            _check_strings(key, label)
            _check_strings(child, label)
    elif isinstance(value, list):
        for child in value:
            _check_strings(child, label)


def _canonical_bytes(document: Any) -> bytes:
    """Serialize canonical capability UTF-8 bytes.

    Standard ``json.dumps`` already matches the frozen amendment 3 spelling:
    ``sort_keys`` orders Python strings by Unicode scalar value,
    ``ensure_ascii=False`` keeps slash, U+007F, U+2028/U+2029, combining marks
    and supplementary characters literal, and the encoder emits the short
    control escapes plus lowercase ``\\u00xx`` for the rest. The frozen
    primitive vectors are asserted in ``test_toolchain_build.py``.
    """
    try:
        return json.dumps(document, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8", "strict")
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError) as error:
        raise ValueError(f"capabilities cannot be serialized canonically: {error}") from error


def _go_profile(document: Any) -> Mapping:
    """Check Go's frozen inactive subset only; do not implement Core's codec."""
    root = _mapping(document, "capabilities")
    _require(set(root) == CAPABILITY_FIELDS,
             "Go capability fields differ from the frozen contract")
    _require(root.get("schema") == 1 and type(root.get("schema")) is int,
             "Go capabilities require schema 1")
    _require(root.get("protocol") == PROTOCOL, "Go capability protocol differs")
    _require(type(root.get("revision")) is int and 1 <= root["revision"] <= 2_147_483_647,
             "Go capability revision is invalid")
    _require(root.get("language") == "go" and root.get("languages") == ["go"],
             "Go capability identity must contain only Go")
    platforms = _mapping(root.get("platforms"), "capabilities.platforms")
    _require(set(platforms) == {"android", "ohos"},
             "Go capabilities must contain Android and OHOS profiles")

    for name, presentation in (("android", "caller"), ("ohos", "receiver")):
        profile = _mapping(platforms[name], f"platforms.{name}")
        _require("queryModes" not in profile,
                 f"Go {name} profile must not declare queryModes")
        _require(set(profile) == PROFILE_FIELDS,
                 f"Go {name} profile fields differ from the frozen contract")
        _require(profile["commands"] == {} and profile["nestedPath"] is False,
                 f"Go {name} profile cannot advertise commands or nested PATH")
        _require(profile["presentation"] == presentation,
                 f"Go {name} presentation differs from the frozen contract")
        _require(isinstance(profile["actions"], list) and not profile["actions"],
                 f"Go {name} profile must remain inactive")
        _require(profile["delivery"] == "none",
                 f"inactive Go {name} profile must use delivery=none")
    return root


def check_capability_bytes(raw: bytes) -> Mapping:
    """Require canonical capability bytes and the Go-specific inactive subset."""
    document = _go_profile(_json_bytes(raw, "capabilities", CAPABILITY_LIMIT))
    _require(bytes(raw) == _canonical_bytes(document),
             "capabilities are not canonical UTF-8 bytes")
    return document


def verify_capability_copies(source: bytes, android: bytes, ohos: bytes) -> str:
    """Compare platform resources to canonical source bytes and return their digest."""
    document = check_capability_bytes(source)
    canonical = _canonical_bytes(document)
    _require(bytes(android) == canonical and bytes(ohos) == canonical,
             "Android and OHOS capability copies differ from canonical source bytes")
    return hashlib.sha256(canonical).hexdigest()


def _native_rows(value: Any) -> dict[tuple[str, str], Mapping]:
    """Require exactly one driver and one runtime row for each supported ABI."""
    expected = {(abi, DRIVER): "pie" for abi in ABIS}
    expected.update({(abi, RUNTIME): "shared" for abi in ABIS})
    _require(isinstance(value, list) and len(value) == len(expected),
             "manifest must declare both Go files for both ABIs")
    result: dict[tuple[str, str], Mapping] = {}
    for index, raw in enumerate(value):
        row = _mapping(raw, f"nativeFiles[{index}]")
        _require(set(row) == {"file", "abi", "kind", "size", "sha256"},
                 f"nativeFiles[{index}] fields differ")
        abi, name, kind = row["abi"], row["file"], row["kind"]
        _require(isinstance(abi, str) and abi in ABIS, f"nativeFiles[{index}].abi is invalid")
        _require(isinstance(name, str) and name in {DRIVER, RUNTIME},
                 f"nativeFiles[{index}].file is not a Go native file")
        key = (abi, name)
        _require(key in expected and key not in result,
                 f"unexpected or duplicate native row {key}")
        _require(kind == expected[key], f"{abi}/{name} must be kind={expected[key]}")
        _require(type(row["size"]) is int and 1 <= row["size"] <= 2_147_483_648,
                 f"{abi}/{name} size is invalid")
        _require(isinstance(row["sha256"], str) and DIGEST.fullmatch(row["sha256"]),
                 f"{abi}/{name} SHA-256 is invalid")
        result[key] = row
    _require(set(result) == set(expected), "manifest Go ABI inventory is incomplete")
    return result


def validate_manifest(manifest: Any, capability_source: bytes) -> Mapping:
    """Check Go package identity and its frozen capability/native projections."""
    root = _mapping(manifest, "manifest")
    required = {"schema", "platform", "packageName", "languages", "toolchainVersion",
                "capabilities", "actions", "commands", "driver", "nativeFiles", "assets", "limits"}
    _require(required <= set(root), "manifest is missing required Go package fields")
    _require(type(root.get("schema")) is int and root.get("schema") == 1
             and root.get("platform") == "android" and root.get("packageName") == APP_ID,
             "manifest Android identity differs from the Go extension")
    source = check_capability_bytes(capability_source)
    _require(_canonical_bytes(root.get("capabilities")) == _canonical_bytes(source),
             "manifest capabilities differ from canonical source bytes")
    _require(isinstance(root.get("toolchainVersion"), str)
             and re.fullmatch(r"[ -~]{1,128}", root["toolchainVersion"]),
             "manifest toolchainVersion must be printable ASCII")
    _require(root.get("languages") == ["go"], "manifest languages differ from Go capabilities")
    android = source["platforms"]["android"]
    _require(root.get("actions") == [item["action"] for item in android["actions"]]
             and root.get("commands") == {},
             "manifest actions or commands differ from Go Android capabilities")
    _require(root.get("driver") == {"file": DRIVER, "kind": "pie"},
             "manifest driver must be the Go Android PIE")
    assets = _mapping(root.get("assets"), "assets")
    _require(set(assets) == {"version", "archives", "files", "links"},
             "manifest asset fields differ")
    _require(isinstance(assets["version"], str) and VERSION.fullmatch(assets["version"]),
             "manifest asset version is invalid")
    _require(all(isinstance(assets[key], list) and not assets[key]
                 for key in ("archives", "files", "links")),
             "inactive Go manifest assets must be empty")
    limits = _mapping(root.get("limits"), "limits")
    _require(set(limits) == set(HOST_LIMITS), "manifest limit fields differ from contract")
    for name, (minimum, maximum) in HOST_LIMITS.items():
        _require(type(limits[name]) is int and minimum <= limits[name] <= maximum,
                 f"manifest limit {name} is outside {minimum}..{maximum}")
    _native_rows(root.get("nativeFiles"))
    return root


def check_manifest_bytes(raw: bytes, capability_source: bytes) -> Mapping:
    return validate_manifest(_json_bytes(raw, "manifest", MANIFEST_LIMIT), capability_source)


def _dynamic_info(data: bytes, offset: int, size: int,
                  loads: list[tuple[int, int, int]]) -> tuple[bool, tuple[str, ...], bool]:
    """Read DF_1_PIE, DT_NEEDED names and text-relocation markers from PT_DYNAMIC."""
    _require(size > 0 and size % 16 == 0 and offset + size <= len(data),
             "ELF PT_DYNAMIC is malformed")
    pie = textrel = terminated = False
    needed_offsets: list[int] = []
    string_tables: list[int] = []
    string_sizes: list[int] = []
    for position in range(offset, offset + size, 16):
        tag, value = struct.unpack_from("<qQ", data, position)
        if tag == 0:
            terminated = True
            break
        if tag == 1:  # DT_NEEDED
            needed_offsets.append(value)
        elif tag == 5:  # DT_STRTAB
            string_tables.append(value)
        elif tag == 10:  # DT_STRSZ
            string_sizes.append(value)
        elif tag == 22 or (tag == 30 and value & 4):  # DT_TEXTREL / DF_TEXTREL
            textrel = True
        elif tag == 0x6FFFFFFB and value & 0x08000000:  # DF_1_PIE
            pie = True
    _require(terminated, "ELF PT_DYNAMIC lacks DT_NULL")

    needed: list[str] = []
    if needed_offsets:
        _require(len(string_tables) == 1 and len(string_sizes) == 1,
                 "ELF DT_NEEDED requires one DT_STRTAB and DT_STRSZ")
        table_address, table_size = string_tables[0], string_sizes[0]
        table_offset = None
        for address, file_offset, file_size in loads:
            if address <= table_address < address + file_size:
                candidate = file_offset + table_address - address
                if candidate + table_size <= file_offset + file_size:
                    table_offset = candidate
                    break
        _require(table_offset is not None and table_size > 0
                 and table_offset + table_size <= len(data),
                 "ELF dynamic string table exceeds a file-backed PT_LOAD")
        table = data[table_offset:table_offset + table_size]
        for string_offset in needed_offsets:
            _require(string_offset < len(table), "ELF DT_NEEDED offset exceeds DT_STRSZ")
            end = table.find(b"\0", string_offset)
            _require(end > string_offset, "ELF DT_NEEDED name is empty or unterminated")
            try:
                needed.append(table[string_offset:end].decode("utf-8", "strict"))
            except UnicodeDecodeError as error:
                raise ValueError("ELF DT_NEEDED name is not valid UTF-8") from error
    return pie, tuple(needed), textrel


def inspect_android_elf(data: bytes, abi: str) -> dict[str, Any]:
    """Classify Android ELF and require valid PIE markers and 16 KiB loads."""
    _require(abi in ABIS, f"unsupported Android ABI {abi}")
    _require(isinstance(data, (bytes, bytearray)) and len(data) >= 64
             and bytes(data[:4]) == b"\x7fELF", "expected complete ELF bytes")
    data = bytes(data)
    elf_class, byte_order = data[4], data[5]
    expected_class, machine = ABI_MACHINES[abi]
    _require(elf_class == expected_class and byte_order == 1,
             f"wrong ELF class or byte order for {abi}")
    try:
        elf_type, actual_machine = struct.unpack_from("<HH", data, 16)
        entry, phoff = struct.unpack_from("<QQ", data, 24)
        ehsize, phentsize, phnum = struct.unpack_from("<HHH", data, 52)
    except struct.error as error:
        raise ValueError(f"malformed ELF header: {error}") from error
    _require(elf_type == 3 and actual_machine == machine, f"wrong ELF type or machine for {abi}")
    _require(ehsize >= 64 and phentsize >= 56 and phnum > 0
             and phoff + phentsize * phnum <= len(data), "ELF program headers are truncated")

    loads: list[int] = []
    load_segments: list[tuple[int, int, int]] = []
    executable: list[tuple[int, int]] = []
    interpreters: list[str] = []
    dynamic: list[tuple[int, int]] = []
    for index in range(phnum):
        offset = phoff + index * phentsize
        try:
            kind, flags = struct.unpack_from("<II", data, offset)
            file_offset, address, _, file_size, memory_size, alignment = struct.unpack_from(
                "<QQQQQQ", data, offset + 8)
        except struct.error as error:
            raise ValueError(f"malformed ELF program header: {error}") from error
        if kind in (1, 2, 3):
            _require(file_offset + file_size <= len(data) and memory_size >= file_size,
                     "ELF segment exceeds file or memory bounds")
        if kind == 1:
            _require(alignment >= LOAD_ALIGNMENT and alignment & (alignment - 1) == 0,
                     "ELF PT_LOAD alignment is below 16 KiB")
            _require(address % alignment == file_offset % alignment,
                     "ELF PT_LOAD address and offset are incongruent")
            loads.append(alignment)
            load_segments.append((address, file_offset, file_size))
            if flags & 1:
                executable.append((address, address + memory_size))
        elif kind == 2:
            dynamic.append((file_offset, file_size))
        elif kind == 3:
            raw = data[file_offset:file_offset + file_size]
            _require(raw.endswith(b"\0") and b"\0" not in raw[:-1], "ELF PT_INTERP is malformed")
            try:
                interpreters.append(raw[:-1].decode("ascii", "strict"))
            except UnicodeDecodeError as error:
                raise ValueError("ELF PT_INTERP is not ASCII") from error

    _require(bool(loads) and len(dynamic) == 1 and len(interpreters) <= 1,
             "ELF needs PT_LOAD, one PT_DYNAMIC and at most one PT_INTERP")
    pie_flag, needed, textrel = _dynamic_info(data, *dynamic[0], load_segments)
    _require(not textrel, "ELF declares text relocations")
    interpreter = interpreters[0] if interpreters else None
    if interpreter:
        _require(interpreter == "/system/bin/linker64", "ELF interpreter is not Android linker64")
    entry_executable = any(start <= entry < end for start, end in executable)
    pie = bool(entry and entry_executable and interpreter and pie_flag)
    if interpreter or pie_flag:
        _require(pie, "Android PIE requires executable entry, linker64 and DF_1_PIE")
    return {"abi": abi, "kind": "pie" if pie else "shared", "entry": entry,
            "entryExecutable": entry_executable, "interpreter": interpreter,
            "neededLibraries": list(needed), "loadAlignments": loads}


def inspect_package(native_by_abi: Mapping[str, Mapping[str, bytes]],
                    standalone_runtimes: Mapping[str, bytes], manifest: Any,
                    capability_source: bytes) -> dict[str, Any]:
    """Check manifest bytes, exact ABI members, ELF kinds and runtime identity."""
    root = validate_manifest(manifest, capability_source)
    _require(isinstance(native_by_abi, Mapping) and set(native_by_abi) == set(ABIS),
             "native package must contain exactly arm64-v8a and x86_64")
    _require(isinstance(standalone_runtimes, Mapping) and set(standalone_runtimes) == set(ABIS),
             "standalone runtimes must contain exactly both ABIs")
    declared = _native_rows(root["nativeFiles"])
    report: dict[str, list[dict[str, Any]]] = {}

    for abi in ABIS:
        members = _mapping(native_by_abi[abi], f"{abi} native members")
        abi_rows = {name: row for (row_abi, name), row in declared.items() if row_abi == abi}
        _require(set(members) == set(abi_rows), f"{abi} members differ from manifest nativeFiles")
        runtime = members[RUNTIME]
        standalone = standalone_runtimes[abi]
        _require(isinstance(runtime, (bytes, bytearray))
                 and isinstance(standalone, (bytes, bytearray))
                 and bytes(runtime) == bytes(standalone),
                 f"{abi} extension runtime differs from standalone runtime bytes")

        report[abi] = []
        for name, payload in members.items():
            _require(isinstance(payload, (bytes, bytearray)), f"{abi}/{name} must be bytes")
            row = abi_rows[name]
            digest = hashlib.sha256(payload).hexdigest()
            _require(len(payload) == row["size"] and digest == row["sha256"],
                     f"{abi}/{name} differs from manifest size or SHA-256")
            elf = inspect_android_elf(payload, abi)
            _require(elf["kind"] == row["kind"], f"{abi}/{name} ELF kind differs from manifest")
            if name == DRIVER:
                _require(elf["kind"] == "pie", f"{abi} Go driver must be PIE")
            else:
                _require(name == RUNTIME and elf["kind"] == "shared",
                         f"{abi} Go runtime must be shared")
                exports = set(_app_elf_info(bytes(payload))["symbols"])
                missing = TOOLCHAIN_RUNTIME_EXPORTS - exports
                _require(not missing,
                         f"{abi} Go runtime misses required exports: {sorted(missing)}")
            report[abi].append({"file": name, "kind": elf["kind"], "size": len(payload),
                                "sha256": digest, "elf": elf})
    # No frozen dependency allowlist exists. Report DT_NEEDED instead of inventing one.
    return {"applicationId": APP_ID, "abis": report,
            "dependencyPolicy": "reported_not_allowlisted"}


__all__ = [
    "ABIS", "APP_ID", "CAPABILITY_LIMIT", "DRIVER", "GO_RUNTIME_EXPORTS", "HOST_LIMITS",
    "TOOLCHAIN_RUNTIME_EXPORTS",
    "LOAD_ALIGNMENT", "MANIFEST_LIMIT", "PROTOCOL", "RUNTIME", "check_capability_bytes",
    "check_manifest_bytes", "inspect_android_elf", "inspect_package", "validate_manifest",
    "verify_capability_copies",
]
