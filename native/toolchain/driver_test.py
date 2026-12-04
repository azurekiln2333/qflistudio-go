"""Linux hosted integration tests; requires separately compiled driver/fixture."""

import json
import os
from pathlib import Path
import platform
import selectors
import shutil
import signal
import subprocess
import tempfile
import time
import unittest


class DriverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = Path(os.environ["QFLI_TOOLCHAIN_DRIVER"]).resolve()
        cls.runtime = Path(os.environ["QFLI_TOOLCHAIN_FIXTURE_RUNTIME"]).resolve()
        cls.abi = {"x86_64": "x86_64", "AMD64": "x86_64",
                   "aarch64": "arm64-v8a", "arm64": "arm64-v8a"}[platform.machine()]

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="qfli-driver-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.native = self.root / "native"
        self.native.mkdir(mode=0o700)
        self.driver = self.native / "libqfli_toolchain.so"
        shutil.copy2(self.binary, self.driver)
        shutil.copy2(self.runtime, self.native / "libqfli_go_runtime.so")
        self.project = self.root / "project"
        self.project.mkdir(mode=0o700)
        (self.project / "main.go").write_text("package main\nfunc main() {}\n")
        self.session = self.root / "session"
        self.session.mkdir(mode=0o700)
        self.output = self.session / "output"
        self.output.mkdir(mode=0o700)
        self.assets = self.root / "assets"
        self.assets.mkdir(mode=0o700)
        self.request = {
            "protocol": "qfli-toolchain/1",
            "sessionId": "0123456789abcdef0123456789abcdef",
            "action": "run", "language": "go", "projectRoot": str(self.project),
            "entry": "main.go", "outputDir": str(self.output),
            "assetsRoot": str(self.assets), "timeoutMs": 3000,
            "stdinPresent": True, "argv": ["a b", "quote\"", "中文"],
            "lease": {"packageName": "com.azurekiln.qfli.go.toolchain",
                      "longVersionCode": "1", "abi": self.abi,
                      "manifestSha256": "a" * 64},
        }
        self.request_file = self.session / "request.json"

    def write_request(self, request_text=None):
        self.request_file.write_text(
            json.dumps(self.request) if request_text is None else request_text, encoding="utf-8")
        self.request_file.chmod(0o600)

    def launch(self, mode="echo", data=b"", *, driver=None, request_text=None):
        self.write_request(request_text)
        return subprocess.run(
            [str(driver or self.driver), "--qfli-request", str(self.request_file)],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=self.root, env={**os.environ, "QFLI_DRIVER_FIXTURE": mode}, timeout=10)

    def frames(self, result):
        self.assertEqual(result.stderr, b"")
        frames = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(frames[0]["event"], "accepted")
        self.assertEqual([item["seq"] for item in frames], list(range(1, len(frames) + 1)))
        self.assertTrue(all(item["sessionId"] == self.request["sessionId"] for item in frames))
        self.assertEqual(frames[-1]["exitCode"], result.returncode)
        return frames

    def test_untrusted_cli_and_session_have_no_frames(self):
        result = subprocess.run([str(self.driver), "--worker"], capture_output=True, timeout=3)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b"", b"Invalid toolchain request.\n"))
        self.request["sessionId"] = "UNTRUSTED"
        result = self.launch()
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b"", b"Invalid toolchain request.\n"))

    def test_semantic_rejection_is_correlated(self):
        self.request["action"] = "compile"
        result = self.launch()
        frames = self.frames(result)
        self.assertEqual([item["event"] for item in frames], ["accepted", "error"])
        self.assertNotEqual(result.returncode, 0)

    def test_lease_abi_must_match_compiled_driver(self):
        self.request["lease"]["abi"] = "arm64-v8a" if self.abi == "x86_64" else "x86_64"
        result = self.launch()
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b"", b"Invalid toolchain request.\n"))

    def test_valid_package_name_is_echoed_before_owner_semantics(self):
        for package in ("a.b", "a.B", "com.Example_tool.V2",
                        "com.azurekiln.qfli.sql.toolchain",
                        "a." + "a" * 220, "a." + "a" * 221):
            for escaped in (False, True):
                with self.subTest(package=package, escaped=escaped):
                    self.request["lease"]["packageName"] = package
                    request_text = json.dumps(self.request)
                    if escaped:
                        encoded = '"' + "".join(f"\\u{ord(c):04x}" for c in package) + '"'
                        request_text = request_text.replace(json.dumps(package), encoded, 1)
                    result = self.launch("exit", request_text=request_text)
                    frames = self.frames(result)
                    self.assertEqual([item["event"] for item in frames], ["accepted", "error"])
                    self.assertEqual(frames[0]["lease"], self.request["lease"])
                    self.assertEqual(frames[-1]["code"], "package_changed")
                    self.assertEqual(result.returncode, 1)

    def test_escaped_owner_package_reaches_runtime(self):
        package = self.request["lease"]["packageName"]
        encoded = '"' + "".join(f"\\u{ord(c):04x}" for c in package) + '"'
        request_text = json.dumps(self.request).replace(json.dumps(package), encoded, 1)
        result = self.launch("exit", request_text=request_text)
        frames = self.frames(result)
        self.assertEqual(frames[0]["lease"], self.request["lease"])
        self.assertEqual(frames[-1]["event"], "done")
        self.assertEqual(result.returncode, 7)
        self.assertEqual("".join(item["text"] for item in frames if item["event"] == "stdout"),
                         "before-real-exit")

    def test_invalid_package_name_rejects_before_frames_or_input_consumption(self):
        payload = b"action input must remain unread"
        for package in ("a." + "a" * 222, "a." + "a" * 254, "a.b\n"):
            for escaped in (False, True):
                with self.subTest(package=package, escaped=escaped):
                    self.request["lease"]["packageName"] = package
                    request_text = json.dumps(self.request)
                    if escaped:
                        encoded = '"' + "".join(f"\\u{ord(c):04x}" for c in package) + '"'
                        request_text = request_text.replace(json.dumps(package), encoded, 1)
                    self.write_request(request_text)
                    read_fd, write_fd = os.pipe()
                    with os.fdopen(read_fd, "rb", buffering=0) as action_input:
                        with os.fdopen(write_fd, "wb", buffering=0) as writer:
                            writer.write(payload)
                        result = subprocess.run(
                            [str(self.driver), "--qfli-request", str(self.request_file)],
                            stdin=action_input, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=self.root, env={**os.environ, "QFLI_DRIVER_FIXTURE": "echo"},
                            timeout=10)
                        self.assertEqual((result.returncode, result.stdout, result.stderr),
                                         (2, b"", b"Invalid toolchain request.\n"))
                        self.assertLessEqual(len(result.stderr), 4096)
                        self.assertEqual(action_input.read(), payload)

    def test_escaped_semantic_nul_is_rejected_after_acceptance(self):
        original_entry = self.request["entry"]
        original_argv = self.request["argv"]
        for key, value in (("entry", "main\x00.go"), ("argv", ["arg\x00tail"])):
            with self.subTest(field=key):
                self.request["entry"] = original_entry
                self.request["argv"] = original_argv
                self.request[key] = value
                result = self.launch()
                self.assertIn("\\u0000", self.request_file.read_text(encoding="utf-8"))
                frames = self.frames(result)
                self.assertEqual([item["event"] for item in frames], ["accepted", "error"])
                self.assertEqual(frames[-1]["code"], "bad_request")
                self.assertNotEqual(result.returncode, 0)

    def test_raw_input_streams_and_empty_input(self):
        for payload in (b"", b"finite raw input\x00tail"):
            with self.subTest(payload=payload):
                result = self.launch(data=payload)
                frames = self.frames(result)
                self.assertEqual(result.returncode, 0)
                self.assertEqual("".join(item["text"] for item in frames if item["event"] == "stdout"),
                                 payload.decode())
                self.assertEqual("".join(item["text"] for item in frames if item["event"] == "stderr"),
                                 "fixture-stderr")
                self.assertEqual(frames[-1]["event"], "done")

    def test_private_config_uses_exact_keys_and_project_cwd(self):
        result = self.launch("config")
        frames = self.frames(result)
        config = json.loads("".join(item["text"] for item in frames if item["event"] == "stdout"))
        self.assertEqual(set(config), {"projectRoot", "entryPath", "temporaryDirectory", "argv",
                                       "projectFd", "entryFd", "temporaryFd"})
        self.assertEqual(config["argv"], self.request["argv"])
        self.assertEqual(config["projectRoot"], str(self.project))
        self.assertEqual(config["entryPath"], str(self.project / "main.go"))
        self.assertEqual(config["temporaryDirectory"], str(self.output))
        self.assertTrue(all(config[key] >= 3 for key in ("projectFd", "entryFd", "temporaryFd")))
        self.assertEqual("".join(item["text"] for item in frames if item["event"] == "stderr"),
                         str(self.project))

    def test_program_exit_is_distinct_from_runtime_error(self):
        for mode, exit_code, terminal in (("exit", 7, "done"), ("error", 1, "error"),
                                          ("signal", 137, "error"),
                                          ("invalid-receipt", 1, "error")):
            with self.subTest(mode=mode):
                result = self.launch(mode)
                frames = self.frames(result)
                self.assertEqual(result.returncode, exit_code)
                self.assertEqual(frames[-1]["event"], terminal)
                if mode == "signal":
                    self.assertEqual(frames[-1]["code"], "run_failed")

    def test_input_rejection_and_deadline(self):
        self.request["stdinPresent"] = False
        result = self.launch(data=b"not allowed")
        rejected = self.frames(result)[-1]
        self.assertEqual(rejected["event"], "error")
        self.assertEqual(rejected["code"], "bad_request")
        self.request["stdinPresent"] = True
        self.request["timeoutMs"] = 1000
        result = self.launch("hang")
        self.assertEqual(result.returncode, 124)
        self.assertEqual(self.frames(result)[-1]["event"], "error")

    def test_runtime_must_be_same_directory_regular_file(self):
        runtime = self.native / "libqfli_go_runtime.so"
        runtime.unlink()
        runtime.symlink_to(self.runtime)
        result = self.launch()
        self.assertEqual(self.frames(result)[-1]["event"], "error")
        self.assertNotEqual(result.returncode, 0)

    def test_timeout_drains_incomplete_utf8_before_terminal(self):
        self.request["timeoutMs"] = 1000
        result = self.launch("timeout-incomplete-utf8")
        frames = self.frames(result)
        self.assertEqual(result.returncode, 124)
        self.assertEqual(frames[-1]["event"], "error")
        self.assertEqual(frames[-1]["code"], "timeout")
        self.assertEqual("".join(item["text"] for item in frames if item["event"] == "stdout"),
                         "\ufffd")
        self.assertEqual("".join(item["text"] for item in frames if item["event"] == "stderr"),
                         "\ufffd")

    def test_signal_cancellation_is_correlated_after_cleanup(self):
        self.write_request()
        process = subprocess.Popen(
            [str(self.driver), "--qfli-request", str(self.request_file)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=self.root, env={**os.environ, "QFLI_DRIVER_FIXTURE": "hang"})
        try:
            process.stdin.close()
            process.stdin = None
            # accepted is emitted before any runtime side effect. A cancellation
            # at this boundary either prevents spawn or reaps the started child.
            first = process.stdout.readline()
            self.assertEqual(json.loads(first)["event"], "accepted")
            process.send_signal(signal.SIGTERM)
            remaining, error = process.communicate(timeout=8)
            frames = self.frames(subprocess.CompletedProcess(
                process.args, process.returncode, first + remaining, error))
            self.assertEqual(process.returncode, 130)
            self.assertEqual(frames[-1]["event"], "error")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)

    def test_cancellation_before_acceptance_preserves_correlation(self):
        self.write_request()
        read_fd, write_fd = os.pipe()
        os.set_blocking(write_fd, False)
        padding = bytearray()
        while True:
            try:
                count = os.write(write_fd, b"p" * 4096)
                padding.extend(b"p" * count)
            except BlockingIOError:
                break
        process = subprocess.Popen(
            [str(self.driver), "--qfli-request", str(self.request_file)],
            stdin=subprocess.PIPE, stdout=write_fd, stderr=subprocess.PIPE,
            cwd=self.root, env={**os.environ, "QFLI_DRIVER_FIXTURE": "hang"})
        os.close(write_fd)
        try:
            process.stdin.close()
            # Wait for the driver's own SIGINT/SIGTERM handlers, not a timing
            # guess. Its accepted write cannot finish in the full stdout pipe.
            deadline = time.monotonic() + 3
            handled = (1 << (signal.SIGINT - 1)) | (1 << (signal.SIGTERM - 1))
            while True:
                status = Path(f"/proc/{process.pid}/status").read_text()
                caught = next(line.split()[1] for line in status.splitlines()
                              if line.startswith("SigCgt:"))
                if int(caught, 16) & handled == handled:
                    break
                self.assertLess(time.monotonic(), deadline, "driver handlers not installed")
                time.sleep(0.001)
            process.send_signal(signal.SIGTERM)
            received = bytearray()
            with selectors.DefaultSelector() as ready:
                ready.register(read_fd, selectors.EVENT_READ)
                while True:
                    self.assertTrue(ready.select(timeout=5), "cancelled driver did not drain/exit")
                    chunk = os.read(read_fd, 65536)
                    if not chunk:
                        break
                    received.extend(chunk)
            self.assertEqual(received[:len(padding)], padding)
            process.wait(timeout=3)
            frames = self.frames(subprocess.CompletedProcess(
                process.args, process.returncode, bytes(received[len(padding):]),
                process.stderr.read()))
            self.assertEqual([item["event"] for item in frames], ["accepted", "error"])
            self.assertEqual(frames[-1]["code"], "cancelled")
            self.assertEqual(process.returncode, 130)
        finally:
            os.close(read_fd)
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)
            process.stderr.close()

    def test_cancellation_drains_both_streams_before_terminal(self):
        # The fixture ignores TERM so the parent exercises its bounded KILL,
        # reap and drain path while both streams still contain program bytes.
        self.request["timeoutMs"] = 6000
        result = self.launch("cancel-with-output")
        frames = self.frames(result)
        self.assertEqual(result.returncode, 130)
        self.assertEqual(frames[-1]["event"], "error")
        self.assertEqual(frames[-1]["code"], "cancelled")
        self.assertEqual("".join(item["text"] for item in frames if item["event"] == "stdout"),
                         "stdout-before-cancelstdout-after-cancel")
        self.assertEqual("".join(item["text"] for item in frames if item["event"] == "stderr"),
                         "stderr-before-cancelstderr-after-cancel")

    def test_stdout_backpressure_does_not_block_cleanup(self):
        self.write_request()
        process = subprocess.Popen(
            [str(self.driver), "--qfli-request", str(self.request_file)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=self.root, env={**os.environ, "QFLI_DRIVER_FIXTURE": "flood"})
        try:
            process.stdin.close()
            # Intentionally never drain stdout until the driver has exited.
            self.assertNotEqual(process.wait(timeout=8), 0)
            self.assertEqual(process.stderr.read(), b"")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)
            process.stdout.close()
            process.stderr.close()


if __name__ == "__main__":
    unittest.main()
