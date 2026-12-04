"""Hosted byte-fixture coverage for the narrow Go package helper.

The four canonical primitive vectors below are inlined from Next
``.trellis/tasks/12-02-cross-app-toolchains/research/capability-canonical-vectors.json``
at amendment 3 ``2ceb001003b4185b01544242116bb7fb0d07e1e4`` (blob
``e08296014837f5095f462db3e62af126d8a6bb85``). They are canonicalizer inputs,
not complete capability documents, so no Core schema is copied here.
"""
from __future__ import annotations

import copy
import hashlib
from pathlib import Path
import struct
import unittest

import toolchain_build as contract

ROOT = Path(__file__).resolve().parents[2]

# fixture "qfli-capability-canonical-strings/1". Each inputJson is the exact fixture
# token text; utf8Hex, byteLength and sha256 are the expected canonical output from
# exact 2ceb001. Canonical bytes carry no BOM and no final LF.
CANONICAL_VALID = (
    {
        "id": "escape-spelling",
        "inputJson": '{"s":"\\"\\\\\\/\\b\\t\\n\\f\\r\\u0001\\u001f"}',
        "utf8Hex": "7b2273223a225c225c5c2f5c625c745c6e5c665c725c75303030315c7530303166227d",
        "byteLength": 35,
        "sha256": "56b4b7ebd1f5728c1b15db55fc5817aea601450711bb434a11a57c60af0f17d6",
    },
    {
        "id": "literal-unicode",
        "inputJson": '{"s":"\\u00e9\\u4e2d\\u0065\\u0301\\u2028\\u2029\\ud83d\\ude00\\u007f"}',
        "utf8Hex": "7b2273223a22c3a9e4b8ad65cc81e280a8e280a9f09f98807f227d",
        "byteLength": 27,
        "sha256": "ee5ca9709ee6f94566ac103a2c469f1223458cb9463d027e4a5ea39ba78ec106",
    },
    {
        "id": "code-point-key-order",
        "inputJson": '{"\\ud800\\udc00":"supplementary","\\ue000":"bmp","a":"ascii"}',
        "utf8Hex": "7b2261223a226173636969222c22ee8080223a22626d70222c"
                   "22f0908080223a22737570706c656d656e74617279227d",
        "byteLength": 48,
        "sha256": "144a1806534e5d25e81ad0b41219da80b94a75a737eb6b43658f489a26861d24",
    },
    {
        "id": "recursive-order-and-array",
        "inputJson": '{"z":[{"b":2,"a":1},"e\\u0301","\\u00e9"],"a":true}',
        "utf8Hex": "7b2261223a747275652c227a223a5b7b2261223a312c2262223a327d2c"
                   "2265cc81222c22c3a9225d7d",
        "byteLength": 41,
        "sha256": "37a073eae0b076a8b80773178f658e64709ce6d9bdf5c18bfef2d85889386ad8",
    },
)
CANONICAL_REJECT = (
    ("nul-value", '{"s":"\\u0000"}'),
    ("nul-key", '{"\\u0000":"x"}'),
    ("lone-high-surrogate", '{"s":"\\ud800"}'),
    ("lone-low-surrogate", '{"s":"\\udc00"}'),
    ("decoded-duplicate", '{"a":1,"\\u0061":2}'),
    ("fraction-token", '{"n":1.0}'),
    ("exponent-token", '{"n":1e0}'),
)


def make_elf(abi: str, *, pie: bool, alignment: int = contract.LOAD_ALIGNMENT,
             machine: int | None = None, textrel: bool = False,
             executable_entry: bool = True, wrong_interpreter: bool = False,
             incongruent: bool = False, needed: tuple[str, ...] = (),
             exports: tuple[str, ...] = (), bad_needed_offset: bool = False) -> bytes:
    """Build an ELF64 fixture with PT_LOAD, PT_DYNAMIC and optional exports."""
    expected_machine = {"arm64-v8a": 183, "x86_64": 62}[abi]
    machine = expected_machine if machine is None else machine
    data = bytearray(4096)
    data[0:6] = b"\x7fELF\x02\x01"  # ELF magic, ELF64, little-endian
    phoff, phsize = 64, 56
    interpreter = (b"/system/bin/linker\0" if wrong_interpreter else b"/system/bin/linker64\0")
    interpreter_offset = 0x200
    dynamic_offset = 0x240
    string_offset = 0x300
    symbol_offset = 0x400
    section_offset = 0x600
    dynstr = bytearray(b"\0")
    names: dict[str, int] = {}
    for name in (*needed, *exports):
        if name not in names:
            names[name] = len(dynstr)
            dynstr.extend(name.encode("utf-8") + b"\0")
    dynamic = bytearray()
    if pie:
        dynamic.extend(struct.pack("<qQ", 0x6FFFFFFB, 0x08000000))
    if textrel:
        dynamic.extend(struct.pack("<qQ", 30, 4))
    for name in needed:
        offset = len(dynstr) + 1 if bad_needed_offset else names[name]
        dynamic.extend(struct.pack("<qQ", 1, offset))
    if needed or exports:
        dynamic.extend(struct.pack("<qQ", 5, string_offset))
        dynamic.extend(struct.pack("<qQ", 10, len(dynstr)))
    dynamic.extend(struct.pack("<qQ", 0, 0))
    entries = [(1, 5 if pie and executable_entry else 4, 0, len(data), alignment)]
    if pie:
        entries.append((3, 4, interpreter_offset, len(interpreter), 1))
    entries.append((2, 6, dynamic_offset, len(dynamic), 8))
    entry = 0x100 if pie else 0
    struct.pack_into("<HHIQQQIHHHHHH", data, 16, 3, machine, 1, entry, phoff, section_offset,
                     0, 64, phsize, len(entries), 64, 3, 0)
    for index, (kind, flags, offset, size, align) in enumerate(entries):
        address = offset + (1 if kind == 1 and incongruent else 0)
        struct.pack_into("<IIQQQQQQ", data, phoff + index * phsize, kind, flags,
                         offset, address, 0, size, size, align)
    if pie:
        data[interpreter_offset:interpreter_offset + len(interpreter)] = interpreter
    data[dynamic_offset:dynamic_offset + len(dynamic)] = dynamic
    data[string_offset:string_offset + len(dynstr)] = dynstr
    symbols = bytearray(24)  # null symbol first
    for name in exports:
        symbols.extend(struct.pack("<IBBHQQ", names[name], 0x12, 0, 1, 0, 0))
    data[symbol_offset:symbol_offset + len(symbols)] = symbols
    # ELF64 section headers: null, .dynstr, .dynsym.
    struct.pack_into("<IIQQQQIIQQ", data, section_offset + 64, 0, 3, 0, 0,
                     string_offset, len(dynstr), 0, 0, 1, 0)
    struct.pack_into("<IIQQQQIIQQ", data, section_offset + 128, 0, 11, 0, 0,
                     symbol_offset, len(symbols), 1, 1, 8, 24)
    return bytes(data)


def native_record(name: str, abi: str, kind: str, payload: bytes) -> dict:
    return {"file": name, "abi": abi, "kind": kind, "size": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest()}


def package_fixture(dependencies: tuple[str, ...] = ("libc.so", "libm.so")):
    capability_bytes = (ROOT / "toolchain/capabilities.json").read_bytes()
    capabilities = contract.check_capability_bytes(capability_bytes)
    members: dict[str, dict[str, bytes]] = {}
    rows = []
    for abi in contract.ABIS:
        driver = make_elf(abi, pie=True, needed=dependencies)
        runtime = make_elf(abi, pie=False, needed=dependencies,
                           exports=tuple(sorted(contract.TOOLCHAIN_RUNTIME_EXPORTS)))
        members[abi] = {contract.DRIVER: driver, contract.RUNTIME: runtime}
        rows.extend((native_record(contract.DRIVER, abi, "pie", driver),
                     native_record(contract.RUNTIME, abi, "shared", runtime)))
    manifest = {
        "schema": 1, "platform": "android", "packageName": contract.APP_ID,
        "languages": ["go"], "toolchainVersion": "1.0.0", "capabilities": capabilities,
        "actions": [], "commands": {}, "driver": {"file": contract.DRIVER, "kind": "pie"},
        "nativeFiles": rows,
        "assets": {"version": "qfli-go-toolchain-1", "archives": [], "files": [], "links": []},
        "limits": {name: upper for name, (_, upper) in contract.HOST_LIMITS.items()},
    }
    return capability_bytes, capabilities, members, manifest


def runtimes_of(members):
    return {abi: members[abi][contract.RUNTIME] for abi in contract.ABIS}


class CanonicalVectorTests(unittest.TestCase):
    def test_frozen_primitive_vectors_match_bytes_and_digests(self):
        for vector in CANONICAL_VALID:
            with self.subTest(vector=vector["id"]):
                source = contract._json_bytes(vector["inputJson"].encode("utf-8"),
                                             vector["id"], contract.CAPABILITY_LIMIT)
                actual = contract._canonical_bytes(source)
                self.assertEqual(actual.hex(), vector["utf8Hex"])
                self.assertEqual(len(actual), vector["byteLength"])
                self.assertEqual(hashlib.sha256(actual).hexdigest(), vector["sha256"])
                self.assertFalse(actual.startswith(b"\xef\xbb\xbf"))
                self.assertFalse(actual.endswith(b"\n"))

    def test_frozen_reject_vectors_are_all_rejected(self):
        for name, raw in CANONICAL_REJECT:
            with self.subTest(vector=name), self.assertRaises(ValueError):
                contract._json_bytes(raw.encode("utf-8"), name, contract.CAPABILITY_LIMIT)

    def test_key_order_is_scalar_value_not_utf16_or_locale(self):
        data = contract._canonical_bytes({"\U00010000": 1, "\ue000": 2, "a": 3})
        self.assertEqual(data.decode("utf-8"), '{"a":3,"\ue000":2,"\U00010000":1}')


class CapabilityTests(unittest.TestCase):
    def test_source_has_go_identity_and_both_inactive_profiles(self):
        source = (ROOT / "toolchain/capabilities.json").read_bytes()
        document = contract.check_capability_bytes(source)
        self.assertEqual(document["language"], "go")
        self.assertEqual(set(document["platforms"]), {"android", "ohos"})
        for profile in document["platforms"].values():
            self.assertEqual(profile["actions"], [])
            self.assertEqual(profile["commands"], {})
            self.assertEqual(profile["delivery"], "none")
        self.assertLessEqual(len(source), contract.CAPABILITY_LIMIT)

    def test_resources_must_match_source_bytes_and_digest(self):
        source = (ROOT / "toolchain/capabilities.json").read_bytes()
        self.assertEqual(contract.verify_capability_copies(source, source, source),
                         hashlib.sha256(source).hexdigest())
        with self.assertRaisesRegex(ValueError, "differ from canonical source bytes"):
            contract.verify_capability_copies(source, source + b" ", source)

    def test_json_parser_rejects_duplicates_floats_constants_and_nul(self):
        for raw, message in (
            (b'{"schema":1,"schema":1}', "duplicate"),
            (b'{"schema":1.0}', "float"),
            (b'{"schema":NaN}', "constant"),
            (b'{"schema":"\\ud800"}', "surrogate"),
            (b'{"schema":"\\u0000"}', "NUL"),
            (b'{"\\u0000":1}', "NUL"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                contract._json_bytes(raw, "fixture", 64)

    def test_any_advertised_action_or_delivery_is_rejected(self):
        source = (ROOT / "toolchain/capabilities.json").read_bytes()
        active = copy.deepcopy(contract.check_capability_bytes(source))
        active["platforms"]["android"]["actions"] = [{
            "action": "run", "languages": ["go"], "engine": "yaegi",
            "mode": "source-interpreter", "inputs": ["source"], "outputs": [],
        }]
        active["platforms"]["android"]["delivery"] = "jsonl"
        with self.assertRaisesRegex(ValueError, "must remain inactive"):
            contract._go_profile(active)
        for platform in ("android", "ohos"):
            document = copy.deepcopy(contract.check_capability_bytes(source))
            document["platforms"][platform]["actions"] = [{"action": "query"}]
            with self.subTest(platform=platform), \
                    self.assertRaisesRegex(ValueError, "must remain inactive"):
                contract._go_profile(document)

    def test_go_profile_declares_no_query_modes_or_extra_fields(self):
        source = (ROOT / "toolchain/capabilities.json").read_bytes()
        queried = copy.deepcopy(contract.check_capability_bytes(source))
        queried["platforms"]["android"]["queryModes"] = ["statement"]
        with self.assertRaisesRegex(ValueError, "must not declare queryModes"):
            contract._go_profile(queried)
        extra = copy.deepcopy(contract.check_capability_bytes(source))
        extra["platforms"]["ohos"]["extra"] = True
        with self.assertRaisesRegex(ValueError, "profile fields differ"):
            contract._go_profile(extra)

    def test_active_delivery_or_wrong_presentation_is_rejected(self):
        source = (ROOT / "toolchain/capabilities.json").read_bytes()
        for platform, field, value, message in (
            ("android", "delivery", "jsonl", "delivery=none"),
            ("ohos", "presentation", "caller", "presentation differs"),
            ("android", "nestedPath", True, "nested PATH"),
            ("ohos", "commands", {"go": "libgo.so"}, "nested PATH"),
        ):
            document = copy.deepcopy(contract.check_capability_bytes(source))
            document["platforms"][platform][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, message):
                contract._go_profile(document)

    def test_go_profile_rejects_unknown_root_fields(self):
        source = (ROOT / "toolchain/capabilities.json").read_bytes()
        extra = copy.deepcopy(contract.check_capability_bytes(source))
        extra["extra"] = True
        with self.assertRaisesRegex(ValueError, "capability fields differ"):
            contract._go_profile(extra)
        missing = copy.deepcopy(contract.check_capability_bytes(source))
        del missing["languages"]
        with self.assertRaisesRegex(ValueError, "capability fields differ"):
            contract._go_profile(missing)

    def test_capability_bytes_must_be_canonical(self):
        source = (ROOT / "toolchain/capabilities.json").read_bytes()
        contract.check_capability_bytes(source)
        with self.assertRaisesRegex(ValueError, "not canonical UTF-8 bytes"):
            contract.check_capability_bytes(source.replace(b",", b", ", 1))


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.source, self.capabilities, self.members, self.manifest = package_fixture()

    def test_manifest_and_two_abi_inventory_match(self):
        report = contract.inspect_package(self.members, runtimes_of(self.members),
                                          self.manifest, self.source)
        self.assertEqual(report["applicationId"], contract.APP_ID)
        self.assertEqual(report["dependencyPolicy"], "reported_not_allowlisted")
        for abi, records in report["abis"].items():
            self.assertIn(abi, contract.ABIS)
            self.assertEqual({row["file"]: row["kind"] for row in records},
                             {contract.DRIVER: "pie", contract.RUNTIME: "shared"})

    def test_manifest_rejects_identity_action_and_digest_mismatch(self):
        bad = copy.deepcopy(self.manifest)
        bad["packageName"] = "com.example.other"
        with self.assertRaisesRegex(ValueError, "identity"):
            contract.validate_manifest(bad, self.source)
        bad = copy.deepcopy(self.manifest)
        bad["actions"] = ["run"]
        with self.assertRaisesRegex(ValueError, "actions or commands differ"):
            contract.validate_manifest(bad, self.source)
        bad = copy.deepcopy(self.manifest)
        bad["nativeFiles"][0]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "size or SHA-256"):
            contract.inspect_package(self.members, runtimes_of(self.members), bad, self.source)

    def test_manifest_rejects_nonempty_assets_and_extra_limits(self):
        for key in ("archives", "files", "links"):
            bad = copy.deepcopy(self.manifest)
            bad["assets"][key] = [{"id": "unused"}]
            with self.subTest(asset=key), \
                    self.assertRaisesRegex(ValueError, "assets must be empty"):
                contract.validate_manifest(bad, self.source)
        bad = copy.deepcopy(self.manifest)
        bad["limits"]["extra"] = 1
        with self.assertRaisesRegex(ValueError, "limit fields differ"):
            contract.validate_manifest(bad, self.source)
        bad = copy.deepcopy(self.manifest)
        bad["limits"]["argvCount"] = 65
        with self.assertRaisesRegex(ValueError, "argvCount is outside"):
            contract.validate_manifest(bad, self.source)

    def test_manifest_bytes_reject_duplicate_keys(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            contract.check_manifest_bytes(b'{"schema":1,"schema":1}', self.source)

    def test_package_requires_both_abis_and_same_runtime_bytes(self):
        with self.assertRaisesRegex(ValueError, "exactly arm64-v8a and x86_64"):
            contract.inspect_package({"arm64-v8a": self.members["arm64-v8a"]},
                                     runtimes_of(self.members), self.manifest, self.source)
        wrong = dict(runtimes_of(self.members))
        wrong["x86_64"] += b"different"
        with self.assertRaisesRegex(ValueError, "differs from standalone"):
            contract.inspect_package(self.members, wrong, self.manifest, self.source)

    def test_manifest_requires_exact_driver_runtime_rows(self):
        bad = copy.deepcopy(self.manifest)
        bad["nativeFiles"].pop()
        with self.assertRaisesRegex(ValueError, "both Go files"):
            contract.validate_manifest(bad, self.source)
        bad = copy.deepcopy(self.manifest)
        bad["nativeFiles"][0]["kind"] = "shared"
        with self.assertRaisesRegex(ValueError, "must be kind=pie"):
            contract.validate_manifest(bad, self.source)
        bad = copy.deepcopy(self.manifest)
        bad["nativeFiles"][1] = copy.deepcopy(bad["nativeFiles"][0])
        with self.assertRaisesRegex(ValueError, "duplicate native row"):
            contract.validate_manifest(bad, self.source)

    def test_runtime_export_inventory_is_checked(self):
        incomplete = make_elf("arm64-v8a", pie=False, exports=("QfliGoRun",))
        members = copy.deepcopy(self.members)
        members["arm64-v8a"][contract.RUNTIME] = incomplete
        bad = copy.deepcopy(self.manifest)
        bad["nativeFiles"] = [
            row for row in bad["nativeFiles"]
            if not (row["abi"] == "arm64-v8a" and row["file"] == contract.RUNTIME)
        ] + [native_record(contract.RUNTIME, "arm64-v8a", "shared", incomplete)]
        with self.assertRaisesRegex(ValueError, "misses required exports"):
            contract.inspect_package(members, runtimes_of(members), bad, self.source)

    def test_legacy_runtime_without_private_toolchain_export_is_rejected(self):
        legacy_runtime = make_elf(
            "arm64-v8a", pie=False, exports=tuple(sorted(contract.GO_RUNTIME_EXPORTS)))
        members = copy.deepcopy(self.members)
        members["arm64-v8a"][contract.RUNTIME] = legacy_runtime
        manifest = copy.deepcopy(self.manifest)
        manifest["nativeFiles"] = [
            row for row in manifest["nativeFiles"]
            if not (row["abi"] == "arm64-v8a" and row["file"] == contract.RUNTIME)
        ] + [native_record(contract.RUNTIME, "arm64-v8a", "shared", legacy_runtime)]
        with self.assertRaisesRegex(ValueError, "QfliGoToolchainRun"):
            contract.inspect_package(members, runtimes_of(members), manifest, self.source)


class NativeDependencyTests(unittest.TestCase):
    def test_dependency_names_are_reported_without_a_frozen_allowlist(self):
        for dependencies in (("libc.so", "libdl.so"), ("libvendor_private_impl.so",)):
            source, _, members, manifest = package_fixture(dependencies)
            report = contract.inspect_package(members, runtimes_of(members), manifest, source)
            self.assertEqual(report["dependencyPolicy"], "reported_not_allowlisted")
            for records in report["abis"].values():
                for row in records:
                    self.assertEqual(row["elf"]["neededLibraries"], list(dependencies))

    def test_malformed_dynamic_strings_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "DT_NEEDED offset exceeds DT_STRSZ"):
            contract.inspect_android_elf(
                make_elf("x86_64", pie=False, needed=("libc.so",), bad_needed_offset=True),
                "x86_64")
        missing_table = bytearray(make_elf("x86_64", pie=False, needed=("libc.so",)))
        struct.pack_into("<Q", missing_table, 0x250, 9)  # DT_STRTAB tag -> DT_RELA
        with self.assertRaisesRegex(ValueError, "one DT_STRTAB and DT_STRSZ"):
            contract.inspect_android_elf(missing_table, "x86_64")


class AndroidElfTests(unittest.TestCase):
    def test_classifies_pie_and_shared_for_each_abi(self):
        for abi in contract.ABIS:
            with self.subTest(abi=abi):
                self.assertEqual(
                    contract.inspect_android_elf(make_elf(abi, pie=True), abi)["kind"], "pie")
                self.assertEqual(
                    contract.inspect_android_elf(make_elf(abi, pie=False), abi)["kind"], "shared")

    def test_rejects_wrong_machine_alignment_interpreter_and_textrel(self):
        with self.assertRaisesRegex(ValueError, "machine"):
            contract.inspect_android_elf(make_elf("arm64-v8a", pie=True, machine=62), "arm64-v8a")
        with self.assertRaisesRegex(ValueError, "below 16 KiB"):
            contract.inspect_android_elf(make_elf("x86_64", pie=False, alignment=4096), "x86_64")
        with self.assertRaisesRegex(ValueError, "linker64"):
            contract.inspect_android_elf(
                make_elf("x86_64", pie=True, wrong_interpreter=True), "x86_64")
        with self.assertRaisesRegex(ValueError, "text relocations"):
            contract.inspect_android_elf(
                make_elf("arm64-v8a", pie=True, textrel=True), "arm64-v8a")

    def test_rejects_non_elf_truncated_and_incongruent_loads(self):
        with self.assertRaisesRegex(ValueError, "expected complete ELF bytes"):
            contract.inspect_android_elf(b"not an elf", "x86_64")
        with self.assertRaisesRegex(ValueError, "program headers are truncated"):
            contract.inspect_android_elf(make_elf("x86_64", pie=True)[:100], "x86_64")
        with self.assertRaisesRegex(ValueError, "incongruent"):
            contract.inspect_android_elf(make_elf("x86_64", pie=False, incongruent=True), "x86_64")

    def test_pie_requires_executable_entry_linker_and_dynamic_flag(self):
        with self.assertRaisesRegex(ValueError, "executable entry"):
            contract.inspect_android_elf(
                make_elf("x86_64", pie=True, executable_entry=False), "x86_64")
        cleared = bytearray(make_elf("x86_64", pie=True))
        struct.pack_into("<Q", cleared, 0x240 + 8, 0)
        with self.assertRaisesRegex(ValueError, "DF_1_PIE"):
            contract.inspect_android_elf(cleared, "x86_64")

    def test_unsupported_abi_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unsupported Android ABI"):
            contract.inspect_android_elf(make_elf("x86_64", pie=True), "armeabi-v7a")


if __name__ == "__main__":
    unittest.main()
